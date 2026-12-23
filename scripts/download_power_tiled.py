"""Download NASA POWER regional grids in <=10°x10° tiles (API max span limit)."""
from __future__ import annotations

import concurrent.futures as cf
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline.common import setup_logger
from pipeline.download import DownloadManager

logger = setup_logger("power_tiled")

dm = DownloadManager(
    sources_yaml=Path("config/sources.yaml"),
    manifest_name="download_manifest_power.json",
)
dm.register_source_meta(
    "nasa_power_grid",
    statistical_scope="0.625°×0.5° 格网再分析气象数据；区域接口单次限制 ≤10°×10°，按 10°×10° 分块请求（相邻块网格点坐标一致并在合并时去重）",
    unit="按响应 parameters.units 字段（T2M/°C, PRECTOTCORR/mm/day, ALLSKY_SFC_SW_DWN/kWh/m²/day, WS10M/m/s）",
    format="JSON",
)

LON_EDGES = [(72.5, 82.5), (82.5, 92.5), (92.5, 102.5), (102.5, 112.5), (112.5, 122.5), (122.5, 132.5), (132.5, 136.5)]
LAT_EDGES = [(17.0, 27.0), (27.0, 37.0), (37.0, 47.0), (47.0, 54.5)]
PARAMS = ["T2M", "PRECTOTCORR", "ALLSKY_SFC_SW_DWN", "WS10M", "T2M_MAX"]

_sem = threading.BoundedSemaphore(3)


def dl_one(url, fname, kind):
    with _sem:
        try:
            rec = dm.fetch(url, source_id="nasa_power_grid", subdir="nasa_power", filename=fname, timeout=240, max_retries=4, expected_content_marker=b'"features"')
            return (fname, rec["status"], rec.get("bytes"))
        except Exception as e:  # noqa: BLE001
            logger.error("POWER FAILED %s: %s", fname, e)
            return (fname, "failed", str(e)[:200])


tasks = []
for p in PARAMS:
    for i, (x0, x1) in enumerate(LON_EDGES):
        for j, (y0, y1) in enumerate(LAT_EDGES):
            q = f"parameters={p}&community=AG&longitude-min={x0}&longitude-max={x1}&latitude-min={y0}&latitude-max={y1}&format=JSON"
            uc = f"https://power.larc.nasa.gov/api/temporal/climatology/regional?{q}"
            um = f"https://power.larc.nasa.gov/api/temporal/monthly/regional?{q}&start=2001&end=2024"
            fname_tag = f"lon{i}_{j}"
            tasks.append((uc, f"climatology_{p}_{fname_tag}.json", "climatology"))
            tasks.append((um, f"monthly_2001_2024_{p}_{fname_tag}.json", "monthly"))


def main():
    results = []
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        for r in ex.map(lambda t: dl_one(*t), tasks):
            results.append(r)
            if len(results) % 20 == 0:
                logger.info("POWER progress %d/%d", len(results), len(tasks))
    ok = sum(1 for _, s, _ in results if s != "failed")
    logger.info("POWER tiled done: %d/%d ok", ok, len(tasks))
    import json
    Path("logs/power_tiled_results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
