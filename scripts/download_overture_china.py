"""Download China-overlapping Overture raw Parquet files and extract spatial subsets."""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from collections import Counter

from pipeline.common import setup_logger
from pipeline.overture_local import extract_local_bbox_parquet, get_china_raw_overture

logger = setup_logger("overture_dl")


def main():
    t0 = time.time()

    # 1. division_area (polygons)
    logger.info("=== 1. Overture division_area ===")
    lf = get_china_raw_overture("divisions", "division_area", bbox=(73.0, 2.0, 135.5, 54.5), margin_deg=1.0)
    tbl = extract_local_bbox_parquet(
        lf, (73.0, 2.0, 135.5, 54.5),
        ["id", "geometry", "country", "subtype", "admin_level", "names", "is_land", "division_id", "bbox"],
        extract_name="division_area_cn_bbox",
    )
    logger.info("division_area extract rows=%d subtypes=%s (%.1fs)",
                tbl.num_rows, dict(Counter(tbl.column("subtype").to_pylist())), time.time() - t0)

    # 2. division (points + hierarchy)
    logger.info("=== 2. Overture division ===")
    lf_d = get_china_raw_overture("divisions", "division", bbox=(73.0, 2.0, 135.5, 54.5), margin_deg=1.0)
    tdiv = extract_local_bbox_parquet(
        lf_d, (73.0, 2.0, 135.5, 54.5),
        ["id", "geometry", "country", "subtype", "admin_level", "names", "parent_division_id", "hierarchies", "local_type", "population", "bbox"],
        extract_name="division_points_cn_bbox",
    )
    logger.info("division points extract rows=%d (%.1fs)", tdiv.num_rows, time.time() - t0)

    # 3. places POIs of interest
    logger.info("=== 3. Overture places POIs ===")
    kw_poi = (
        "hospital", "clinic", "universit", "college", "school", "airport", "port", "harbor", "harbour",
        "train_station", "railway", "power", "mine", "quarr", "tourist_attraction", "scenic", "national_park",
        "museum", "monument", "heritage",
    )

    def poi_keep(r):
        c = ((r.get("categories") or {}).get("primary") or "").lower()
        return any(k in c for k in kw_poi)

    lf_p = get_china_raw_overture("places", "place", bbox=(72.5, 16.5, 135.5, 54.5), margin_deg=0.5)
    tp = extract_local_bbox_parquet(
        lf_p, (72.5, 16.5, 135.5, 54.5),
        ["id", "geometry", "names", "categories", "confidence", "bbox"],
        extra_predicate=poi_keep,
        extract_name="places_poi_cn_bbox",
        max_workers=4,
    )
    cats = Counter((c or {}).get("primary") for c in tp.column("categories").to_pylist())
    logger.info("places POI extract rows=%d, top categories=%s (%.1fs)", tp.num_rows, cats.most_common(60), time.time() - t0)

    # 4. base infrastructure (power grid lines / substations / power plants / airports etc.)
    logger.info("=== 4. Overture base infrastructure ===")
    def infra_keep(r):
        s = str(r.get("subtype") or "").lower() + " " + str(r.get("class") or "").lower()
        return any(k in s for k in ("power", "electric", "substation", "transformer", "plant", "aerial", "line", "generator"))

    lf_i = get_china_raw_overture("base", "infrastructure", bbox=(72.5, 16.5, 135.5, 54.5), margin_deg=0.5)
    ti = extract_local_bbox_parquet(
        lf_i, (72.5, 16.5, 135.5, 54.5),
        ["id", "geometry", "subtype", "class", "names", "bbox"],
        extra_predicate=infra_keep,
        extract_name="infra_power_cn_bbox",
        max_workers=4,
    )
    it = Counter((str(r.get("subtype")), str(r.get("class"))) for r in ti.to_pylist())
    logger.info("infra power extract rows=%d, subtype/class=%s (%.1fs)", ti.num_rows, it.most_common(40), time.time() - t0)

    # 5. base land_use (national parks, protected areas, quarries/mines)
    logger.info("=== 5. Overture base land_use ===")
    def lu_keep(r):
        s = str(r.get("subtype") or "").lower() + " " + str(r.get("class") or "").lower()
        return any(k in s for k in ("protected", "national_park", "nature_reserve", "quarr", "mine", "park"))

    lf_lu = get_china_raw_overture("base", "land_use", bbox=(72.5, 16.5, 135.5, 54.5), margin_deg=0.5)
    tlu = extract_local_bbox_parquet(
        lf_lu, (72.5, 16.5, 135.5, 54.5),
        ["id", "geometry", "subtype", "class", "names", "bbox"],
        extra_predicate=lu_keep,
        extract_name="land_use_parks_mines_cn_bbox",
        max_workers=4,
    )
    lu_c = Counter((str(r.get("subtype")), str(r.get("class"))) for r in tlu.to_pylist())
    logger.info("land_use extract rows=%d, classes=%s (%.1fs)", tlu.num_rows, lu_c.most_common(40), time.time() - t0)

    # 6. transportation segments (roads + railways)
    logger.info("=== 6. Overture transportation segments ===")
    lf_t = get_china_raw_overture("transportation", "segment", bbox=(72.5, 16.5, 135.5, 54.5), margin_deg=0.5)
    logger.info("Transportation source files selected: %d, total %.2f GB",
                len(lf_t), sum(x["size"] for x in lf_t) / 1e9)
    tt = extract_local_bbox_parquet(
        lf_t, (72.5, 16.5, 135.5, 54.5),
        ["id", "geometry", "subtype", "class", "subclass", "names", "routes", "bbox"],
        extract_name="transportation_segments_cn_bbox",
        max_workers=4,
    )
    sub_c = Counter(str(x) for x in tt.column("subtype").to_pylist())
    cls_c = Counter(str(x) for x in tt.column("class").to_pylist())
    logger.info("transport segments extract rows=%d, subtypes=%s, top classes=%s (%.1fs)",
                tt.num_rows, sub_c.most_common(20), cls_c.most_common(30), time.time() - t0)
    logger.info("ALL OVERTURE CHINA EXTRACTS COMPLETE")


if __name__ == "__main__":
    main()
