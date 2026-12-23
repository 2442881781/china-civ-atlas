"""Stream Overture transportation segments, filter real railway/main-road classes, and compute exact
intersection lengths per hexagon on L25, L12 and L6 grids.

Method:
- Stream 50M+ segments in batches; filter by subtype/class before WKB decode.
- Railway: subtype='rail' AND class IN ('standard_gauge', 'narrow_gauge'). Excludes subway, tram,
  light_rail, monorail, funicular and unknown-gauge segments (caliber documented).
- Expressway: subtype='road' AND class='motorway'.
- Major road network: subtype='road' AND class IN ('motorway','trunk','primary','secondary').
  (Includes expressways; excludes residential/service/tertiary minor streets; differs from official
  total road mileage, which is reported separately in provincial bulletins.)
- Geometry projected once to CGCS2000 Albers equal-area CRS and cached in interim part files so
  offline rebuilds reuse exact geometries.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import shapely

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.common import CRS_ALBERS, PROCESSED_DIR, setup_logger, sha256_file, utc_now_iso, write_json
from pipeline.spatial_core import TO_ALBERS, load_hex_level

LOG = setup_logger("transport_lines")
SRC_PARQUET = ROOT / "data/raw/overture_extracts/transportation_segments_cn_bbox.parquet"
PART_DIR = ROOT / "data/interim/transport_lines_parts"
INTERIM_META = ROOT / "data/interim/transport_lines_meta.json"

RAIL_CLASSES = {"standard_gauge", "narrow_gauge"}
EXP_CLASSES = {"motorway"}
MAJOR_ROAD_CLASSES = {"motorway", "trunk", "primary", "secondary"}
LINE_TYPE_IDS = {1, 2, 5}  # LineString, LinearRing, MultiLineString


def extract_lines(force: bool = False) -> list[Path]:
    PART_DIR.mkdir(parents=True, exist_ok=True)
    existing = sorted(PART_DIR.glob("part_*.parquet"))
    if existing and INTERIM_META.exists() and not force:
        meta = json.loads(INTERIM_META.read_text())
        if meta.get("source_sha256") == sha256_file(SRC_PARQUET):
            LOG.info("Reusing %d cached Albers transport part files", len(existing))
            return existing

    for p in existing:
        p.unlink()

    pf = pq.ParquetFile(SRC_PARQUET)
    part_paths: list[Path] = []
    buf_wkb: list = []
    buf_rail: list[bool] = []
    buf_exp: list[bool] = []
    buf_major: list[bool] = []
    n_scanned = 0
    n_kept = 0
    n_rail = n_exp = n_major = 0
    part_idx = 0
    t0 = time.time()
    BUFFER_ROWS = 250_000

    def flush():
        nonlocal part_idx, buf_wkb, buf_rail, buf_exp, buf_major
        if not buf_wkb:
            return
        geoms_alb = shapely.transform(
            shapely.from_wkb(np.asarray(buf_wkb, dtype=object)),
            TO_ALBERS.transform,
            interleaved=False,
        )
        # Drop any empty geometries after projection
        ok = ~shapely.is_empty(geoms_alb)
        table = pa.table(
            {
                "geom_wkb": pa.array(shapely.to_wkb(geoms_alb[ok]), type=pa.binary()),
                "is_rail": pa.array(np.asarray(buf_rail, dtype=bool)[ok], type=pa.bool_()),
                "is_exp": pa.array(np.asarray(buf_exp, dtype=bool)[ok], type=pa.bool_()),
                "is_major": pa.array(np.asarray(buf_major, dtype=bool)[ok], type=pa.bool_()),
            }
        )
        out_p = PART_DIR / f"part_{part_idx:04d}.parquet"
        pq.write_table(table, out_p, compression="zstd")
        part_paths.append(out_p)
        part_idx += 1
        buf_wkb, buf_rail, buf_exp, buf_major = [], [], [], []

    for batch in pf.iter_batches(batch_size=200_000, columns=["geometry", "subtype", "class"]):
        df = batch.to_pandas()
        n_scanned += len(df)
        st = df["subtype"].values
        cl = df["class"].values
        is_rail = np.array([(s == "rail" and c in RAIL_CLASSES) for s, c in zip(st, cl)], dtype=bool)
        is_exp = np.array([(s == "road" and c in EXP_CLASSES) for s, c in zip(st, cl)], dtype=bool)
        is_major = np.array([(s == "road" and c in MAJOR_ROAD_CLASSES) for s, c in zip(st, cl)], dtype=bool)
        keep = is_rail | is_major
        if np.any(keep):
            sub_geom = df["geometry"].values[keep]
            # verify line type via vectorized WKB header-free from_wkb on a small check
            buf_wkb.extend(sub_geom.tolist())
            buf_rail.extend(is_rail[keep].tolist())
            buf_exp.extend(is_exp[keep].tolist())
            buf_major.extend(is_major[keep].tolist())
            n_kept += int(np.sum(keep))
            n_rail += int(np.sum(is_rail[keep]))
            n_exp += int(np.sum(is_exp[keep]))
            n_major += int(np.sum(is_major[keep]))
        if len(buf_wkb) >= BUFFER_ROWS:
            flush()
        if (n_scanned // 200_000) % 25 == 0 and n_scanned % 200_000 == 0:
            LOG.info(
                "Scanned %d / %d rows (%.1f%%), kept %d lines, elapsed %.1fs",
                n_scanned, pf.metadata.num_rows, 100.0 * n_scanned / pf.metadata.num_rows,
                n_kept, time.time() - t0,
            )
    flush()

    # Filter out non-line geometries safely in a post-pass (all Overture transportation are lines, verify)
    total_lines = 0
    for p in part_paths:
        t = pq.read_table(p)
        g = shapely.from_wkb(np.array(t["geom_wkb"].to_pylist(), dtype=object))
        tid = shapely.get_type_id(g)
        valid = np.isin(tid, list(LINE_TYPE_IDS))
        total_lines += int(np.sum(valid))
        if not np.all(valid):
            t = t.filter(pa.array(valid))
            pq.write_table(t, p, compression="zstd")
            LOG.warning("Filtered non-line geometries in %s: kept %d", p.name, int(np.sum(valid)))

    src_sha = sha256_file(SRC_PARQUET)
    meta = {
        "source_file": str(SRC_PARQUET.relative_to(ROOT)),
        "source_sha256": src_sha,
        "source_url": "s3://overturemaps-us-west-2/release/2026-12-16.0/theme=transportation/type=segment/*",
        "license": "ODbL-1.0",
        "built_at": utc_now_iso(),
        "rows_scanned": n_scanned,
        "lines_kept": n_kept,
        "rail_segment_rows": n_rail,
        "expressway_segment_rows": n_exp,
        "major_road_segment_rows": n_major,
        "part_files": len(part_paths),
        "rail_classes_included": sorted(RAIL_CLASSES),
        "rail_excluded_note": "剔除 subway/tram/light_rail/monorail/funicular 及轨距 unknown 段；城市轨道交通不计入铁路干线网长度",
        "road_classes_included": sorted(MAJOR_ROAD_CLASSES),
        "road_caliber_note": "主要公路网 = motorway+trunk+primary+secondary（含高速公路），不含 residential/tertiary/service 等支路，故不等于官方公路总里程",
    }
    write_json(INTERIM_META, meta)
    LOG.info("Extraction complete: scanned=%d kept=%d parts=%d elapsed=%.1fs", n_scanned, n_kept, len(part_paths), time.time() - t0)
    return part_paths


def accumulate_lengths(part_paths: list[Path]) -> dict:
    report = {}
    for tag in ["L25", "L12", "L6"]:
        out_path = PROCESSED_DIR / f"hex_transport_{tag}.parquet"
        t_start = time.time()
        gdf, hex_geoms, hex_tree = load_hex_level(tag)
        n_hex = len(gdf)
        # sort hex_geoms by hex_idx to guarantee row alignment
        order = np.argsort(gdf["hex_idx"].values)
        hex_geoms = hex_geoms[order]
        hex_idx_vals = gdf["hex_idx"].values[order]

        rail_acc = np.zeros(n_hex, dtype=np.float64)
        exp_acc = np.zeros(n_hex, dtype=np.float64)
        road_acc = np.zeros(n_hex, dtype=np.float64)

        for pi, p in enumerate(part_paths):
            t = pq.read_table(p)
            lines = shapely.from_wkb(np.array(t["geom_wkb"].to_pylist(), dtype=object))
            is_rail = np.array(t["is_rail"].to_pylist(), dtype=bool)
            is_exp = np.array(t["is_exp"].to_pylist(), dtype=bool)
            is_major = np.array(t["is_major"].to_pylist(), dtype=bool)

            l_idx, h_idx = hex_tree.query(lines, predicate="intersects")
            if len(l_idx) == 0:
                continue
            sub_l = lines[l_idx]
            sub_h = hex_geoms[h_idx]
            # batch intersection length
            for s in range(0, len(l_idx), 40_000):
                e = min(len(l_idx), s + 40_000)
                inter = shapely.intersection(sub_l[s:e], sub_h[s:e])
                km = shapely.length(inter) / 1000.0
                hh = h_idx[s:e]
                ll = l_idx[s:e]
                mr = is_major[ll]
                np.add.at(road_acc, hh[mr], km[mr])
                me = is_exp[ll]
                np.add.at(exp_acc, hh[me], km[me])
                ml = is_rail[ll]
                np.add.at(rail_acc, hh[ml], km[ml])
            if (pi + 1) % 10 == 0:
                LOG.info("[%s] processed %d/%d parts, elapsed %.1fs", tag, pi + 1, len(part_paths), time.time() - t_start)

        # Map back to original row order of gdf (gdf is sorted by hex_idx already, verify)
        df_out = pd.DataFrame(
            {
                "hex_idx": hex_idx_vals.astype(np.int64),
                "rail_length_km": rail_acc,
                "expressway_length_km": exp_acc,
                "road_length_km": road_acc,
            }
        )
        df_out = df_out.set_index("hex_idx").loc[gdf["hex_idx"].values].reset_index()
        df_out.to_parquet(out_path, index=False)
        report[tag] = {
            "n_hex": n_hex,
            "output": str(out_path.relative_to(ROOT)),
            "rail_total_km_in_grid": round(float(rail_acc.sum()), 1),
            "expressway_total_km_in_grid": round(float(exp_acc.sum()), 1),
            "major_road_total_km_in_grid": round(float(road_acc.sum()), 1),
            "rail_nonzero_hex": int(np.sum(rail_acc > 1e-6)),
            "road_nonzero_hex": int(np.sum(road_acc > 1e-6)),
            "elapsed_s": round(time.time() - t_start, 1),
        }
        LOG.info("[%s] done in %.1fs: %s", tag, time.time() - t_start, report[tag])
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force-extract", action="store_true")
    args = ap.parse_args()
    parts = extract_lines(force=args.force_extract)
    rep = accumulate_lengths(parts)
    rep["built_at"] = utc_now_iso()
    rep["source_meta"] = json.loads(INTERIM_META.read_text())
    write_json(PROCESSED_DIR / "transport_build_report.json", rep)
    LOG.info("Transport report written.")


if __name__ == "__main__":
    main()
