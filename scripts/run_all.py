#!/usr/bin/env python3
"""Reproducible pipeline orchestrator for China Civ Atlas (post-download build, QA and tests).

Usage (with project virtualenv interpreter):
    .venv/bin/python scripts/run_all.py --offline
    .venv/bin/python scripts/run_all.py --offline --verify-reproducibility
    .venv/bin/python scripts/run_all.py --offline --stages parse,spatial,indicators,web,docs,qa,test

Raw-download boundary building and initial boundary grids are upstream stages already cached in
data/processed (admin_master, hex_grid_*). This orchestrator re-runs the deterministic cleaning,
spatial aggregation, indicator mapping, web packaging, documentation, QA and unit tests from raw
cached inputs without requiring network access in --offline mode.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
PY = str(ROOT / ".venv/bin/python") if (ROOT / ".venv/bin/python").exists() else sys.executable

STAGE_ORDER = ["parse", "spatial_vec", "transport", "raster_cog", "fix_admin", "pop_climate", "indicators", "web", "qa", "docs", "test"]


def run_cmd(name: str, cmd: list[str]) -> dict:
    t0 = time.time()
    print(f"\n[{name}] >>> {' '.join(cmd)}", flush=True)
    p = subprocess.run(cmd, cwd=str(ROOT), env={**os.environ, "PYTHONUNBUFFERED": "1"})
    dt = time.time() - t0
    print(f"[{name}] exit={p.returncode} elapsed={dt:.1f}s", flush=True)
    if p.returncode != 0:
        raise SystemExit(f"Stage {name} failed with exit code {p.returncode} (耗时 {dt:.1f}s)")
    return {"stage": name, "exit_code": p.returncode, "elapsed_s": round(dt, 1), "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


def run_inline(name: str, code: str) -> dict:
    return run_cmd(name, [PY, "-c", code])


def run_stages(selected: set[str], offline: bool, fast_qa: bool, force_transport_extract: bool = False):
    timings = []
    for st in STAGE_ORDER:
        if st not in selected:
            continue
        if st == "parse":
            timings.append(run_cmd("parse", [PY, "-m", "pipeline.parse_stats"]))
        elif st == "spatial_vec":
            timings.append(run_cmd("spatial_vec", [PY, "-m", "pipeline.spatial_vectors"]))
        elif st == "transport":
            cmd = [PY, str(ROOT / "scripts/compute_transport_lines.py")]
            if force_transport_extract:
                cmd.append("--force-extract")
            timings.append(run_cmd("transport", cmd))
        elif st == "raster_cog":
            timings.append(run_cmd("raster_cog", [PY, "-m", "pipeline.raster_cog_themes", "--skip-download"]))
        elif st == "fix_admin":
            timings.append(run_cmd("fix_admin", [PY, "-m", "pipeline.fix_taiwan_geometry"]))
        elif st == "pop_climate":
            timings.append(run_inline("pop_climate", "from pipeline.pop_climate_local import compute_worldpop, compute_climate; compute_worldpop(); compute_climate()"))
        elif st == "indicators":
            timings.append(run_cmd("indicators", [PY, "-m", "pipeline.indicators"]))
        elif st == "web":
            timings.append(run_cmd("web", [PY, "-m", "pipeline.build_web"]))
        elif st == "docs":
            timings.append(run_cmd("docs", [PY, str(ROOT / "scripts/generate_docs.py")]))
        elif st == "qa":
            cmd = [PY, "-m", "qa.checks"]
            if offline:
                cmd.append("--offline")
            if fast_qa:
                cmd.append("--skip-sha")
            # QA warns on preserved external/scope warnings but returns 0 when critical checks pass
            timings.append(run_cmd("qa", cmd))
        elif st == "test":
            timings.append(run_cmd("test", [PY, "-m", "pytest", "-q", "qa/test_pipeline.py"]))
    return timings


def hex_snapshot() -> dict:
    snap = {}
    for tag in ["L25", "L12", "L6"]:
        df = pd.read_parquet(ROOT / "data/processed" / f"hex_final_{tag}.parquet")
        # Exclude string columns; compute deterministic hash of float/int numpy bytes
        num_cols = sorted([c for c in df.columns if c != "hex_idx"])
        arr = np.ascontiguousarray(df.sort_values("hex_idx")[num_cols].to_numpy(dtype=np.float64))
        arr = np.where(np.isnan(arr), np.nan, arr)  # canonical NaN bit pattern below
        # standardize NaN bytes for exact hashing
        arr2 = arr.copy()
        arr2[np.isnan(arr2)] = np.nan
        h = hashlib.sha256(arr2.view(np.uint8).tobytes()).hexdigest()
        snap[tag] = {"rows": int(len(df)), "cols": len(num_cols), "sha256": h}
    return snap


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="build purely from cached data/raw inputs without network probing")
    ap.add_argument("--fast-qa", action="store_true", help="pass --skip-sha to QA (debug only; omit for full integrity build)")
    ap.add_argument("--force-transport-extract", action="store_true")
    ap.add_argument("--stages", type=str, default="", help="comma-separated subset of stages: " + ",".join(STAGE_ORDER))
    ap.add_argument("--verify-reproducibility", action="store_true", help="after full offline build, re-run aggregation stages and verify identical hex numeric outputs")
    args = ap.parse_args()

    t_all = time.time()
    selected = set(STAGE_ORDER) if not args.stages else {s.strip() for s in args.stages.split(",") if s.strip() in STAGE_ORDER}
    timings = run_stages(selected, offline=args.offline, fast_qa=args.fast_qa, force_transport_extract=args.force_transport_extract)

    repro_report = None
    if args.verify_reproducibility:
        print("\n[reproducibility] Capturing snapshot A, re-running deterministic aggregation stages...", flush=True)
        snap_a = hex_snapshot()
        repro_stages = {"spatial_vec", "transport", "raster_cog", "fix_admin", "pop_climate", "indicators", "web"}
        run_stages(repro_stages, offline=True, fast_qa=True)
        snap_b = hex_snapshot()
        identical = all(snap_a[k]["sha256"] == snap_b[k]["sha256"] and snap_a[k]["rows"] == snap_b[k]["rows"] for k in snap_a)
        repro_report = {"snapshot_a": snap_a, "snapshot_b": snap_b, "identical": identical, "verified_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        with open(ROOT / "data/processed/reproducibility_report.json", "w", encoding="utf-8") as f:
            json.dump(repro_report, f, ensure_ascii=False, indent=2)
        print(f"[reproducibility] identical={identical} ({json.dumps({k: v['sha256'][:16] for k, v in snap_a.items()})})", flush=True)
        if not identical:
            raise SystemExit("可重复构建验证失败：两次聚合的格网数值哈希不一致！")

    report = {
        "started_or_finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "offline_mode": args.offline, "total_elapsed_s": round(time.time() - t_all, 1),
        "stages_executed": [t["stage"] for t in timings], "timings": timings,
        "reproducibility_verified": repro_report["identical"] if repro_report else None,
    }
    with open(ROOT / "data/processed/run_all_report.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"\n[run_all] 构建成功完成，总耗时 {report['total_elapsed_s']} 秒，执行阶段: {', '.join(report['stages_executed'])}", flush=True)


if __name__ == "__main__":
    main()
