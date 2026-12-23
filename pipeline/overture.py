"""Reproducible reader for public Overture Maps GeoParquet on S3.

- pyarrow S3FileSystem (anonymous, no credentials)
- metadata min/max pruning on bbox.xmin/xmax/ymin/ymax leaf columns
- narrow nested subfield projection (e.g. 'names.primary') to avoid downloading huge name rules
- parallel per-file row-group reads
- local raw-extract Parquet cache in data/raw/overture/ with SHA-256 provenance
"""
from __future__ import annotations

import concurrent.futures as cf
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.fs as fs
import pyarrow.parquet as pq
from shapely import wkb as shp_wkb

from .common import RAW_DIR, ROOT, setup_logger, sha256_file, utc_now_iso, write_json
from .download import DownloadManager

logger = setup_logger("overture")

OVERTURE_RELEASE = "2026-12-16.0"
OVERTURE_BUCKET = "overturemaps-us-west-2"
OVERTURE_REGION = "us-west-2"


def get_s3() -> fs.S3FileSystem:
    return fs.S3FileSystem(region=OVERTURE_REGION, anonymous=True, connect_timeout=15, request_timeout=120)


def parquet_paths(s3: fs.S3FileSystem, theme: str, type_: str) -> list[str]:
    prefix = f"{OVERTURE_BUCKET}/release/{OVERTURE_RELEASE}/theme={theme}/type={type_}"
    info = s3.get_file_info(fs.FileSelector(prefix, recursive=True, allow_not_found=True))
    paths = sorted(i.path for i in info if i.path.endswith(".parquet"))
    if not paths:
        raise RuntimeError(f"No parquet files found for {theme}/{type_}")
    return paths


def pruned_row_groups(pf: pq.ParquetFile, bbox: tuple[float, float, float, float]) -> list[int]:
    xmin, ymin, xmax, ymax = bbox
    md = pf.metadata
    paths = [pf.schema.column(j).path for j in range(md.num_columns)]
    try:
        ixmin = paths.index("bbox.xmin")
        iymin = paths.index("bbox.ymin")
        ixmax = paths.index("bbox.xmax")
        iymax = paths.index("bbox.ymax")
    except ValueError:
        return list(range(md.num_row_groups))
    out = []
    for r in range(md.num_row_groups):
        rg = md.row_group(r)
        s_xmin = rg.column(ixmin).statistics
        s_xmax = rg.column(ixmax).statistics
        s_ymin = rg.column(iymin).statistics
        s_ymax = rg.column(iymax).statistics
        if not all(s is not None and s.has_min_max and s.null_count < rg.num_rows for s in (s_xmin, s_xmax, s_ymin, s_ymax)):
            out.append(r)
            continue
        if s_xmax.max < xmin or s_xmin.min > xmax or s_ymax.max < ymin or s_ymin.min > ymax:
            continue
        out.append(r)
    return out


def _concat(tables: list[pa.Table]) -> pa.Table:
    try:
        return pa.concat_tables(tables, promote_options="permissive")
    except Exception:
        return pa.concat_tables(tables, promote=True)


def _read_one_file(path: str, rgs: list[int], columns: list[str], top_cols: list[str]) -> pa.Table:
    s3 = get_s3()
    pf = pq.ParquetFile(path, filesystem=s3)
    avail = set(pf.schema_arrow.names)
    # pass only top-level columns that exist; include dotted subfields so pyarrow projects leaves
    read_cols = []
    for c in columns:
        if c.split(".")[0] in avail and c not in read_cols:
            read_cols.append(c)
    parts = []
    for i in range(0, len(rgs), 20):
        parts.append(pf.read_row_groups(rgs[i:i + 20], columns=read_cols))
    if not parts:
        return pa.table({})
    return _concat(parts)


def _subfield(chunked: pa.ChunkedArray, sub: str) -> pa.ChunkedArray:
    return pa.chunked_array([c.field(sub) for c in chunked.chunks])


def _normalize_tables(tables: list[pa.Table], columns: list[str]) -> tuple[pa.Table, list[str]]:
    tops: list[str] = []
    for c in columns:
        top = c.split(".")[0]
        if top not in tops:
            tops.append(top)
    narrow = []
    for t in tables:
        keep = [c for c in tops if c in t.column_names]
        narrow.append(t.select(keep))
    combined = _concat(narrow)

    subfield_map: dict[str, list[str]] = defaultdict(list)
    for c in columns:
        if "." in c:
            top, sub = c.split(".", 1)
            if sub not in subfield_map[top]:
                subfield_map[top].append(sub)

    out_names, out_cols, out_cols_meta = [], [], []
    for top in tops:
        if top not in combined.column_names:
            continue
        col = combined.column(top)
        if top in subfield_map:
            for sub in subfield_map[top]:
                try:
                    arr = _subfield(col, sub)
                except Exception:
                    continue
                name = f"{top}__{sub}" if "." not in sub else f"{top}__{sub.replace('.', '_')}"
                out_names.append(name)
                out_cols.append(arr)
                out_cols_meta.append(f"{top}.{sub}")
        else:
            out_names.append(top)
            out_cols.append(col)
            out_cols_meta.append(top)
    return pa.table(out_cols, names=out_names), out_cols_meta


def fetch_bbox_table(
    theme: str,
    type_: str,
    bbox: tuple[float, float, float, float],
    columns: list[str],
    *,
    max_workers: int = 8,
    cache_name: str | None = None,
    refresh: bool = False,
    record_manifest: bool = True,
) -> tuple[pa.Table, dict[str, Any]]:
    """Fetch rows whose bbox overlaps query bbox, cached locally with SHA-256 provenance.

    Dotted columns like 'names.primary' are projected server-side to leaves and flattened
    in the returned table to 'names__primary'.
    """
    cache_dir = RAW_DIR / "overture" / theme
    cache_dir.mkdir(parents=True, exist_ok=True)
    safe_b = "_".join(str(x).replace(".", "p") for x in bbox)
    cname = cache_name or f"{type_}_bbox_{safe_b}.parquet"
    cpath = cache_dir / cname
    meta_path = cpath.with_suffix(".meta.json")
    source_url = f"https://{OVERTURE_BUCKET}.s3.{OVERTURE_REGION}.amazonaws.com/release/{OVERTURE_RELEASE}/theme={theme}/type={type_}/"

    if cpath.exists() and meta_path.exists() and not refresh:
        m = json.loads(meta_path.read_text(encoding="utf-8"))
        if m.get("sha256") == sha256_file(cpath) and m.get("requested_columns") == columns and m.get("query_bbox_wgs84") == list(bbox):
            logger.info("Overture cache hit %s (%s rows)", cname, m.get("rows"))
            return pq.read_table(cpath), m

    s3 = get_s3()
    files = parquet_paths(s3, theme, type_)

    def scan(fpath):
        pf = pq.ParquetFile(fpath, filesystem=s3)
        return fpath, pruned_row_groups(pf, bbox)

    with cf.ThreadPoolExecutor(max_workers=min(max_workers, 8)) as ex:
        scan_res = list(ex.map(scan, files))
    todo = [(fp, rgs) for fp, rgs in scan_res if rgs]
    logger.info("Overture %s/%s: reading %d/%d files (%d row groups)", theme, type_, len(todo), len(files), sum(len(r) for _, r in todo))

    tables: list[pa.Table] = []
    tops = []
    for c in columns:
        if c.split(".")[0] not in tops:
            tops.append(c.split(".")[0])
    with cf.ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = [ex.submit(_read_one_file, fp, rgs, columns, tops) for fp, rgs in todo]
        for fut in cf.as_completed(futs):
            t = fut.result()
            if t.num_rows:
                tables.append(t)

    if not tables:
        raise RuntimeError(f"Empty Overture result for {theme}/{type_} bbox={bbox}")

    combined, cols_meta = _normalize_tables(tables, columns)
    xmin, ymin, xmax, ymax = bbox
    if "bbox" in combined.column_names:
        bbs = combined.column("bbox").to_pylist()
        mask = []
        for bb in bbs:
            if not bb:
                mask.append(True)
            else:
                mask.append(not (bb["xmax"] < xmin or bb["xmin"] > xmax or bb["ymax"] < ymin or bb["ymin"] > ymax))
        combined = combined.filter(pa.array(mask))

    tmp_path = cpath.with_suffix(".parquet.tmp")
    pq.write_table(combined, tmp_path, compression="zstd")
    import os
    os.replace(tmp_path, cpath)
    sha = sha256_file(cpath)

    prov_extra = {
        "query_bbox_wgs84": list(bbox),
        "requested_columns": columns,
        "columns": cols_meta,
        "rows": combined.num_rows,
        "release": OVERTURE_RELEASE,
        "files_considered": len(files),
        "files_read": len(todo),
        "note": "Overture GeoParquet 经 bbox 元数据裁剪与子字段投影后的原始提取物缓存，未做数值改写。",
    }
    if record_manifest:
        dm = DownloadManager(sources_yaml=ROOT / "config" / "sources.yaml", manifest_name="download_manifest_overture.json")
        meta = dm.save_artifact_provenance(
            cpath,
            source_id="overture_divisions" if theme == "divisions" else f"overture_{theme}",
            url=source_url,
            retrieval_method="pyarrow_s3_bbox_pruned_row_groups",
            extra=prov_extra,
        )
    else:
        from .common import utc_now_iso as _now
        meta = {"sha256": sha, "bytes": cpath.stat().st_size, "retrieved_at": _now(), **prov_extra}
    write_json(meta_path, meta)
    logger.info("Cached Overture extract %s (%d rows)", cpath.name, combined.num_rows)
    return combined, meta


def decode_wkb_list(wkb_list: list[bytes | None]):
    return [shp_wkb.loads(v) if v is not None else None for v in wkb_list]
