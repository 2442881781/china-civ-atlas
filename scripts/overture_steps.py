"""Sequential Overture download & local extract steps (single-process manifest safety)."""
from __future__ import annotations

import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pyarrow.parquet as pq
from pipeline.common import setup_logger
from pipeline.overture_local import extract_local_bbox_parquet, get_china_raw_overture

logger = setup_logger("overture_steps")

# Exact verified taxonomy.primary categories from local scan of 8,068,234 China POIs (2026-12-22)
POI_TAXONOMY_KEEP = {
    # 医疗机构点位口径（不是卫健委登记机构总数）
    "hospital", "childrens_hospital", "primary_care_or_general_clinic", "public_health_clinic",
    # 高校与科研 POI 点位口径（与教育部官方名单“所”数并列分列）
    "college_university", "medical_research_institute",
    # 交通枢纽 POI
    "airport", "airport_terminal", "train_station", "railroad_freight",
    # 自然保护/公园与旅游资源 POI
    "national_park", "historic_site", "monument", "museum", "history_museum", "science_museum", "art_museum", "amusement_park", "resort", "hiking_trail",
}


def step_div():
    t0 = time.time()
    lf = get_china_raw_overture("divisions", "division_area", bbox=(73.0, 2.0, 135.5, 54.5), margin_deg=1.0)
    p1 = extract_local_bbox_parquet(
        lf, (73.0, 2.0, 135.5, 54.5),
        ["id", "geometry", "country", "subtype", "admin_level", "names", "is_land", "division_id", "bbox"],
        extract_name="division_area_cn_bbox",
    )
    logger.info("division_area local extract -> %s (%.1fs)", p1, time.time() - t0)
    lf_d = get_china_raw_overture("divisions", "division", bbox=(73.0, 2.0, 135.5, 54.5), margin_deg=1.0)
    p2 = extract_local_bbox_parquet(
        lf_d, (73.0, 2.0, 135.5, 54.5),
        ["id", "geometry", "country", "subtype", "admin_level", "names", "parent_division_id", "hierarchies", "local_type", "population", "bbox"],
        extract_name="division_points_cn_bbox",
    )
    logger.info("division points local extract -> %s (%.1fs)", p2, time.time() - t0)


def _map_get_pairs(m):
    """pyarrow map to_pylist can be list of tuples or dict."""
    if not m:
        return []
    if isinstance(m, dict):
        return list(m.items())
    out = []
    for it in m:
        if isinstance(it, (list, tuple)) and len(it) >= 2:
            out.append((it[0], it[1]))
    return out


def step_rest():
    t0 = time.time()

    logger.info("=== places POIs (taxonomy.primary exact set) ===")
    def poi_keep(r):
        tx = r.get("taxonomy")
        prim = tx.get("primary") if isinstance(tx, dict) else None
        return prim in POI_TAXONOMY_KEEP

    lf_p = get_china_raw_overture("places", "place", bbox=(72.5, 16.5, 135.5, 54.5), margin_deg=0.5)
    p_poi = extract_local_bbox_parquet(
        lf_p, (72.5, 16.5, 135.5, 54.5),
        ["id", "geometry", "names", "taxonomy", "basic_category", "confidence", "bbox"],
        extra_predicate=poi_keep,
        extract_name="places_poi_cn_bbox",
        max_workers=4,
    )
    tp_c = pq.read_table(p_poi, columns=["taxonomy"])
    cats = Counter((c or {}).get("primary") if isinstance(c, dict) else None for c in tp_c.column("taxonomy").to_pylist())
    logger.info("places POI extract -> %s, top categories=%s (%.1fs)", p_poi.name, cats.most_common(30), time.time() - t0)

    logger.info("=== base infrastructure (power facilities via OSM source_tags & class) ===")
    def infra_keep(r):
        st_keys = {str(k).lower() for k, _ in _map_get_pairs(r.get("source_tags"))}
        st_vals = {str(v).lower() for _, v in _map_get_pairs(r.get("source_tags")) if isinstance(v, str)}
        s = (str(r.get("subtype") or "") + " " + str(r.get("class") or "")).lower()
        if "power" in st_keys or "substation" in s or "power_plant" in s or "powerplant" in s:
            return True
        if "plant:source" in st_keys or "generator:source" in st_keys:
            return True
        return False

    lf_i = get_china_raw_overture("base", "infrastructure", bbox=(72.5, 16.5, 135.5, 54.5), margin_deg=0.5)
    p_inf = extract_local_bbox_parquet(
        lf_i, (72.5, 16.5, 135.5, 54.5),
        ["id", "geometry", "subtype", "class", "names", "source_tags", "bbox"],
        extra_predicate=infra_keep,
        extract_name="infra_power_cn_bbox",
        max_workers=4,
    )
    pf_inf = pq.ParquetFile(p_inf)
    it_c = Counter()
    for batch in pf_inf.iter_batches(batch_size=50000, columns=["subtype", "class"]):
        for st, cl in zip(batch.column("subtype").to_pylist(), batch.column("class").to_pylist()):
            it_c[(str(st), str(cl))] += 1
    logger.info("infra power extract -> %s, top (subtype,class)=%s (%.1fs)", p_inf.name, it_c.most_common(30), time.time() - t0)

    logger.info("=== base land_use (parks/reserves/mines) ===")
    def lu_keep(r):
        s = (str(r.get("subtype") or "") + " " + str(r.get("class") or "")).lower()
        st = _map_get_pairs(r.get("source_tags"))
        st_s = " ".join(f"{k}={v}".lower() for k, v in st)
        if any(k in s for k in ("national_park", "protected", "nature_reserve", "quarr", "mine")):
            return True
        if any(k in st_s for k in ("boundary=protected_area", "boundary=national_park", "leisure=nature_reserve", "landuse=quarry", "power=plant")):
            return True
        # also OSM parks tagged leisure=park (top-level subtype/class check below)
        if s.strip() in ("park", "park landuse", "leisure_park"):
            return True
        return False

    lf_lu = get_china_raw_overture("base", "land_use", bbox=(72.5, 16.5, 135.5, 54.5), margin_deg=0.5)
    p_lu = extract_local_bbox_parquet(
        lf_lu, (72.5, 16.5, 135.5, 54.5),
        ["id", "geometry", "subtype", "class", "names", "source_tags", "bbox"],
        extra_predicate=lu_keep,
        extract_name="land_use_parks_mines_cn_bbox",
        max_workers=4,
    )
    pf_lu = pq.ParquetFile(p_lu)
    lu_c = Counter()
    for batch in pf_lu.iter_batches(batch_size=50000, columns=["subtype", "class"]):
        for st, cl in zip(batch.column("subtype").to_pylist(), batch.column("class").to_pylist()):
            lu_c[(str(st), str(cl))] += 1
    logger.info("land_use extract -> %s, top classes=%s (%.1fs)", p_lu.name, lu_c.most_common(40), time.time() - t0)

    logger.info("=== transportation segments ===")
    lf_t = get_china_raw_overture("transportation", "segment", bbox=(72.5, 16.5, 135.5, 54.5), margin_deg=0.5)
    logger.info("Transportation source files selected: %d, total %.2f GB",
                len(lf_t), sum(x["size"] for x in lf_t) / 1e9)
    p_t = extract_local_bbox_parquet(
        lf_t, (72.5, 16.5, 135.5, 54.5),
        ["id", "geometry", "subtype", "class", "subclass", "names", "rail_flags", "routes", "bbox"],
        extract_name="transportation_segments_cn_bbox",
        max_workers=4,
    )
    pf_t = pq.ParquetFile(p_t)
    sub_c, cls_c = Counter(), Counter()
    for batch in pf_t.iter_batches(batch_size=100000, columns=["subtype", "class"]):
        for st, cl in zip(batch.column("subtype").to_pylist(), batch.column("class").to_pylist()):
            sub_c[str(st)] += 1
            cls_c[str(cl)] += 1
    logger.info("transport segments extract -> %s, rows=%d, subtypes=%s, top classes=%s (%.1fs)",
                p_t.name, pf_t.metadata.num_rows, sub_c.most_common(20), cls_c.most_common(30), time.time() - t0)
    logger.info("ALL OVERTURE REST EXTRACTS COMPLETE")


if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "div"
    if which == "div":
        step_div()
    elif which == "rest":
        step_rest()
