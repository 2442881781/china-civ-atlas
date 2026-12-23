"""Download complete Overture GeoParquet source files locally with parallel HTTP Range
chunks (os.pwrite thread-safe positional writes), then do all filtering locally.

Why: Overture GeoParquet files are spatially clustered (Hilbert order); metadata bbox
row-group statistics let us download only the few source files overlapping China while
keeping every downloaded file a complete, SHA-256-verifiable original Parquet file.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from .common import RAW_DIR, ROOT, USER_AGENT, setup_logger, sha256_file, utc_now_iso, write_json
from .download import DownloadManager
from .http_parquet import HTTPRangeFile, list_public_s3_parquets

logger = setup_logger("overture_local")

OVERTURE_RELEASE = "2026-12-16.0"
BUCKET_URL = "https://overturemaps-us-west-2.s3.amazonaws.com"
OVERTURE_RAW_DIR = RAW_DIR / "overture_s3"
OVERTURE_EXTRACT_DIR = RAW_DIR / "overture_extracts"

SOURCES_CACHE: dict[str, list[tuple[str, int, str]]] = {}
_slock = threading.Lock()


def source_files(theme: str, type_: str) -> list[tuple[str, int, str]]:
    key = f"{theme}/{type_}"
    with _slock:
        if key not in SOURCES_CACHE:
            SOURCES_CACHE[key] = list_public_s3_parquets(BUCKET_URL, f"release/{OVERTURE_RELEASE}/theme={theme}/type={type_}/")
        return SOURCES_CACHE[key]


def select_source_files_by_bbox(
    theme: str,
    type_: str,
    bbox: tuple[float, float, float, float],
    *,
    margin_deg: float = 1.0,
) -> list[dict[str, Any]]:
    """Metadata-only scan (sequential per file, locked via single-thread read) of row-group bboxes."""
    xmin, ymin, xmax, ymax = bbox[0] - margin_deg, bbox[1] - margin_deg, bbox[2] + margin_deg, bbox[3] + margin_deg
    out = []

    def scan(it):
        u, sz, k = it
        t0 = time.time()
        hf = HTTPRangeFile(u, sz, block_size=4 * 1024 * 1024)
        pf = pq.ParquetFile(hf)
        md = pf.metadata
        paths = [pf.schema.column(j).path for j in range(md.num_columns)]
        try:
            ixmin, iymin, ixmax, iymax = [paths.index(n) for n in ("bbox.xmin", "bbox.ymin", "bbox.xmax", "bbox.ymax")]
        except ValueError:
            return {"url": u, "size": sz, "key": k, "overlap_row_groups": md.num_row_groups, "num_row_groups": md.num_row_groups, "selected_all": True}
        n_hit = 0
        for r in range(md.num_row_groups):
            rg = md.row_group(r)
            s0, s1, s2, s3 = [rg.column(i).statistics for i in (ixmin, ixmax, iymin, iymax)]
            if not all(s is not None and s.has_min_max for s in (s0, s1, s2, s3)):
                n_hit += 1
                continue
            if s0.min <= xmax and s1.max >= xmin and s2.min <= ymax and s3.max >= ymin:
                n_hit += 1
        dt = time.time() - t0
        logger.info("Overture file %s: overlap row groups %d/%d (scan %.1fs)", Path(k).name[:24], n_hit, md.num_row_groups, dt)
        if n_hit == 0:
            return None
        return {
            "url": u, "size": sz, "key": k,
            "overlap_row_groups": n_hit, "num_row_groups": md.num_row_groups,
            "fraction_overlap": n_hit / max(1, md.num_row_groups),
        }

    files = source_files(theme, type_)
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for res in ex.map(scan, files):
            if res is not None:
                out.append(res)
    out.sort(key=lambda x: x["key"])
    return out


def download_full_file_parallel(
    url: str,
    size: int,
    dest_path: Path,
    *,
    chunk_bytes: int = 32 * 1024 * 1024,
    max_workers: int = 6,
    timeout: int = 180,
    max_retries: int = 4,
) -> Path:
    """Download whole file in byte-range chunks in parallel and write via os.pwrite."""
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if dest_path.exists() and dest_path.stat().st_size == size:
        return dest_path
    part = dest_path.with_suffix(dest_path.suffix + ".part")

    ranges = [(s, min(size, s + chunk_bytes) - 1) for s in range(0, size, chunk_bytes)]
    import requests
    from requests.adapters import HTTPAdapter

    local = threading.local()

    def sess():
        s = getattr(local, "s", None)
        if s is None:
            s = requests.Session()
            s.headers.update({"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
            ad = HTTPAdapter(pool_connections=16, pool_maxsize=16, max_retries=2)
            s.mount("https://", ad)
            s.mount("http://", ad)
            local.s = s
        return s

    fd = os.open(str(part), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        os.ftruncate(fd, size)
        done = [0]
        done_lock = threading.Lock()
        t0 = time.time()

        def fetch_chunk(idx_rng):
            idx, (a, b) = idx_rng
            last_err = None
            for att in range(1, max_retries + 1):
                try:
                    r = sess().get(url, headers={"Range": f"bytes={a}-{b}"}, timeout=(15, timeout))
                    if r.status_code not in (200, 206):
                        raise RuntimeError(f"HTTP {r.status_code}")
                    data = r.content
                    expected = b - a + 1
                    if len(data) != expected:
                        if r.status_code == 200 and len(data) == size:
                            data = data[a:b + 1]
                        else:
                            raise RuntimeError(f"short chunk {len(data)} != {expected}")
                    os.pwrite(fd, data, a)
                    with done_lock:
                        done[0] += len(data)
                        if done[0] - getattr(fetch_chunk, "_last_log", 0) > 512 * 1024 * 1024:
                            fetch_chunk._last_log = done[0]
                            dt = time.time() - t0
                            logger.info("Downloading %s: %.0f/%.0f MB (%.1f MB/s)",
                                        dest_path.name[:30], done[0] / 1e6, size / 1e6, done[0] / 1e6 / max(0.1, dt))
                    return True
                except Exception as exc:  # noqa: BLE001
                    last_err = exc
                    time.sleep(min(20, 2.0 * att))
            raise RuntimeError(f"Chunk {a}-{b} failed after retries: {last_err}")

        with cf.ThreadPoolExecutor(max_workers=max_workers) as ex:
            futs = [ex.submit(fetch_chunk, (i, rng)) for i, rng in enumerate(ranges)]
            for f in cf.as_completed(futs):
                f.result()
    finally:
        os.close(fd)

    assert part.stat().st_size == size
    os.replace(part, dest_path)
    return dest_path


def get_china_raw_overture(
    theme: str,
    type_: str,
    *,
    bbox: tuple[float, float, float, float] = (73.0, 2.0, 135.5, 54.5),
    margin_deg: float = 1.0,
    refresh: bool = False,
) -> list[dict[str, Any]]:
    """Ensure all Overture source Parquet files overlapping China bbox are cached locally."""
    OVERTURE_RAW_DIR.mkdir(parents=True, exist_ok=True)
    tag = f"{theme}_{type_}_bbox_" + "_".join(str(x).replace(".", "p") for x in bbox)
    sel_cache = OVERTURE_RAW_DIR / f"{tag}_selection.json"
    if sel_cache.exists() and not refresh:
        sel = json.loads(sel_cache.read_text(encoding="utf-8"))
    else:
        sel = select_source_files_by_bbox(theme, type_, bbox, margin_deg=margin_deg)
        write_json(sel_cache, sel)
        logger.info("Selected %d source Parquet files for %s/%s (%.2f GB total)",
                    len(sel), theme, type_, sum(x["size"] for x in sel) / 1e9)

    dm = DownloadManager(
        sources_yaml=ROOT / "config" / "sources.yaml",
        manifest_name="download_manifest_overture_files.json",
    )
    dm.register_source_meta(
        "overture_divisions", title="Overture Maps GeoParquet 原始文件", license="ODbL-1.0 / CDLA-Permissive-2.0"
    )
    sid_map = {
        ("divisions", "division_area"): "overture_divisions",
        ("divisions", "division"): "overture_divisions",
        ("transportation", "segment"): "overture_transport",
        ("places", "place"): "overture_places",
        ("base", "infrastructure"): "overture_base_infra",
        ("base", "land_use"): "overture_base_infra",
        ("base", "water"): "overture_base_infra",
    }
    sid = sid_map.get((theme, type_), "overture_divisions")

    results: list[dict[str, Any]] = [dict(x) for x in sel]
    def dl_one(idx_item):
        idx, item = idx_item
        rel = Path(item["key"]).name
        sub = f"{theme}_{type_}"
        dest = OVERTURE_RAW_DIR / sub / rel
        if dest.exists() and dest.stat().st_size == item["size"] and not refresh:
            # verify against manifest if already hashed previously (avoid rehashing GBs repeatedly? hash once for integrity)
            logger.info("Local raw Parquet exists: %s", rel)
        else:
            download_full_file_parallel(item["url"], item["size"], dest, max_workers=4)
        rec = dm.record_file(
            dest, item["url"], source_id=sid, retrieval_method="parallel_http_range_full_file",
            extra={"overture_release": OVERTURE_RELEASE, "theme": theme, "type": type_, "bbox_selection": list(bbox)},
        )
        item["local_path"] = str(dest.relative_to(ROOT))
        item["sha256"] = rec["sha256"]
        return item

    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(dl_one, enumerate(results)))
    write_json(sel_cache, results)
    return results


def extract_local_bbox_parquet(
    local_files: list[dict[str, Any]],
    bbox: tuple[float, float, float, float],
    columns: list[str],
    *,
    extra_predicate=None,
    extract_name: str,
    max_workers: int = 4,
) -> pa.Table:
    """Local fast Parquet read with row-group bbox pruning + exact bbox/predicate filter."""
    OVERTURE_EXTRACT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OVERTURE_EXTRACT_DIR / f"{extract_name}.parquet"
    meta_path = out_path.with_suffix(".meta.json")
    if out_path.exists() and meta_path.exists():
        m = json.loads(meta_path.read_text(encoding="utf-8"))
        if m.get("columns") == columns and m.get("bbox") == list(bbox) and m.get("sha256") == sha256_file(out_path):
            logger.info("Using cached local extract %s (%d rows)", out_path.name, m["rows"])
            return out_path

    import pyarrow.compute as pc
    import pyarrow.dataset as pads

    xmin, ymin, xmax, ymax = bbox
    paths = []
    use_cols = None
    for item in local_files:
        p = Path(item["local_path"])
        fp = str(p if p.is_absolute() else ROOT / p)
        paths.append(fp)
        pf = pq.ParquetFile(fp)
        avail = set(pf.schema_arrow.names)
        cols_now = [c for c in columns if c in avail]
        if use_cols is None:
            use_cols = cols_now
        else:
            use_cols = [c for c in use_cols if c in cols_now]
    if use_cols is None or not use_cols:
        raise RuntimeError(f"No requested columns present locally for {extract_name}")

    ds = pads.dataset(paths, format="parquet")
    filt = (
        (pc.field("bbox", "xmax") >= xmin) & (pc.field("bbox", "xmin") <= xmax)
        & (pc.field("bbox", "ymax") >= ymin) & (pc.field("bbox", "ymin") <= ymax)
    )
    tmp_out = out_path.with_suffix(".parquet.tmp")
    writer = None
    n_rows = 0
    sc = ds.scanner(filter=filt, columns=use_cols, use_threads=True, batch_size=32768)
    for batch in sc.to_batches():
        t = pa.Table.from_batches([batch])
        if extra_predicate is not None:
            rows = t.to_pylist()
            keep = [bool(extra_predicate(r)) for r in rows]
            mask_arr = pa.array(keep, type=pa.bool_())
            t = t.filter(mask_arr)
        if t.num_rows == 0:
            continue
        if writer is None:
            writer = pq.ParquetWriter(tmp_out, t.schema, compression="zstd")
        writer.write_table(t)
        n_rows += t.num_rows
    if writer is not None:
        writer.close()
    if n_rows == 0:
        if tmp_out.exists():
            tmp_out.unlink()
        raise RuntimeError(f"Local extract produced 0 rows: {extract_name}")

    os.replace(tmp_out, out_path)
    sha = sha256_file(out_path)
    write_json(meta_path, {
        "extract_name": extract_name,
        "columns": use_cols,
        "bbox": list(bbox),
        "rows": n_rows,
        "sha256": sha,
        "created_at": utc_now_iso(),
        "source_files": [{"local_path": i.get("local_path"), "url": i.get("url"), "sha256": i.get("sha256")} for i in local_files],
        "note": "由本地完整 Overture Parquet 原始文件做向量化 bbox 过滤流式提取，原始整文件已另存于 data/raw/overture_s3/ 并附 SHA-256。",
    })
    logger.info("Saved local extract %s (%d rows)", out_path.name, n_rows)
    return out_path
