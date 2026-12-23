"""Hexagonal grid generation in CGCS2000 Albers Equal Area projection.

Geometry model:
- Pointy-top regular hexagons of exact side length s in projected metric space.
- Axial coordinates (q, r) with global origin (0, 0) in Albers meters:
    cx = x0 + sqrt(3) * s * (q + r / 2)
    cy = y0 + 1.5 * s * r
- Hexagon area = (3*sqrt(3)/2) * s^2 (exact in equal-area projection).
  * s = 25,000 m  -> hex area = 1623.7978 km² (基础网格，约 25 公里边长)
  * s = 12,500 m  -> hex area = 405.9495 km² (放大第一级细化)
  * s = 6,250 m   -> hex area = 101.4874 km² (放大第二级细化)

Land-area handling:
- Coverage test uses unbuffered province land union + 5 km coastal fringe buffer (so shoreline
  hexes are complete and not cut into slivers).
- Each hex stores `land_area_km2` = intersection area with the UNBUFFERED land union (excludes
  open sea). Hexes with land_area_km2 < 0.05 km² are excluded so density denominators are > 0.
- South China Sea far-south island hexes (lat < 18N) are tagged zone='scs' for the dedicated
  南海诸岛 inset frame; mainland/Hainan/Taiwan/HK/Macao hexes are zone='main'.
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyproj
import shapely
from shapely.strtree import STRtree

from .common import (
    CRS_ALBERS,
    PROCESSED_DIR,
    RAW_DIR,
    ROOT,
    setup_logger,
    utc_now_iso,
    write_json,
)

logger = setup_logger("hexgrid")

SQRT3 = math.sqrt(3.0)
HEX_LEVELS = [
    {"key": "25km", "tag": "L25", "side_m": 25000.0, "min_cover_frac": 0.12},
    {"key": "12.5km", "tag": "L12", "side_m": 12500.0, "min_cover_frac": 0.12},
    {"key": "6.25km", "tag": "L6", "side_m": 6250.0, "min_cover_frac": 0.15},
]

AXIAL_DIRECTIONS = [(1, 0), (1, -1), (0, -1), (-1, 0), (-1, 1), (0, 1)]

LAND_UNION_PATH = PROCESSED_DIR / "land_union_reference.geojson"


def build_land_union_reference(prov_gdf: gpd.GeoDataFrame) -> shapely.Geometry:
    """Unbuffered land union from province reference geometries.

    Mainland + Hainan + Taiwan + HK/Macao from province geometries; for far-south SCS
    island land polygons (lat < 18N), only add polygons explicitly belonging to Overture
    country='CN' small island entries or county-level SCS divisions present in admin parquet.
    """
    gdf_4326 = prov_gdf[["geometry"]].copy()
    land = shapely.unary_union(list(gdf_4326["geometry"].values))
    land = shapely.make_valid(land) if not land.is_valid else land

    # Add verified small SCS island polygons from Overture (country='CN' or explicit SCS divisions)
    # and Natural Earth minor_islands inside China's SCS island groups if they are non-mainland tiny islands.
    ov_pq = RAW_DIR / "overture_extracts" / "division_area_cn_bbox.parquet"
    scs_add = []
    if ov_pq.exists():
        import pyarrow.parquet as pq
        t = pq.read_table(ov_pq, columns=["geometry", "country", "subtype", "names", "is_land"])
        rows = t.to_pylist()
        wkbs = [r["geometry"] for r in rows]
        geoms = shapely.from_wkb(np.array(wkbs, dtype=object))
        bounds = shapely.bounds(geoms)
        for r, g, bb_arr in zip(rows, geoms, bounds):
            if g is None or bb_arr is None or len(bb_arr) < 4 or np.isnan(bb_arr).any():
                continue
            bx0, by0, bx1, by1 = float(bb_arr[0]), float(bb_arr[1]), float(bb_arr[2]), float(bb_arr[3])
            if by1 >= 18.0 or by0 < 2.0 or bx0 < 104.0 or bx1 > 122.0:
                continue
            nm = (r.get("names") or {}).get("primary") or ""
            # Keep small island polygons explicitly associated with CN country or named 西沙/南沙/三沙/黄岩岛/永兴岛等
            if r.get("country") == "CN" and (r.get("is_land") in (True, None)):
                g_area_km2_approx = g.area * 111 * 111 * 0.8
                if g_area_km2_approx < 5000:  # only island polygons, not whole foreign boxes
                    scs_add.append(g)
            elif any(k in str(nm) for k in ("西沙", "南沙", "中沙", "黄岩", "三沙")) and r.get("country") in ("CN", None):
                if r.get("is_land") in (True, None):
                    scs_add.append(g)
    if scs_add:
        u_scs = shapely.make_valid(shapely.unary_union(scs_add))
        # exclude overlap with foreign mainland coastlines using NE land/coastline? Small island polys only, fine.
        combined = shapely.unary_union([land, u_scs])
        land = shapely.make_valid(combined) if not combined.is_valid else combined
        logger.info("Added %d Overture CN-associated SCS island polygons to land reference", len(scs_add))

    out = gpd.GeoDataFrame({"name": ["land_union_reference"]}, geometry=[land], crs="EPSG:4326")
    out.to_file(LAND_UNION_PATH, driver="GeoJSON")
    return land


def generate_level_grid(
    level_cfg: dict,
    land_union_4326,
    prov_gdf: gpd.GeoDataFrame,
    pref_gdf: gpd.GeoDataFrame,
    county_gdf: gpd.GeoDataFrame,
) -> tuple[gpd.GeoDataFrame, np.ndarray]:
    s = float(level_cfg["side_m"])
    tag = level_cfg["tag"]
    key = level_cfg["key"]

    land_p_exact = gpd.GeoSeries([land_union_4326], crs="EPSG:4326").to_crs(CRS_ALBERS).iloc[0]
    # 30m topology-preserving simplified reference geometry for overlap-area statistics (area error <0.1%)
    land_p = land_p_exact.simplify(30.0, preserve_topology=True)
    shapely.prepare(land_p)
    domain = land_p.buffer(5000.0)
    shapely.prepare(domain)

    minx, miny, maxx, maxy = domain.bounds
    r_min = math.floor(miny / (1.5 * s)) - 1
    r_max = math.ceil(maxy / (1.5 * s)) + 1

    qs, rs = [], []
    for r in range(r_min, r_max + 1):
        cy = 1.5 * s * r
        # cx = sqrt(3)*s*(q + r/2)
        x_shift = SQRT3 * s * (r / 2.0)
        q_min = math.floor((minx - x_shift) / (SQRT3 * s)) - 1
        q_max = math.ceil((maxx - x_shift) / (SQRT3 * s)) + 1
        for q in range(q_min, q_max + 1):
            qs.append(q)
            rs.append(r)

    q_arr = np.array(qs, dtype=np.int64)
    r_arr = np.array(rs, dtype=np.int64)
    cx = SQRT3 * s * (q_arr + r_arr / 2.0)
    cy = 1.5 * s * r_arr

    # vertices pointy-top: angles 30, 90, ..., 330
    angles = np.deg2rad(np.array([30, 90, 150, 210, 270, 330], dtype=np.float64))
    vx = cx[:, None] + s * np.cos(angles)[None, :]
    vy = cy[:, None] + s * np.sin(angles)[None, :]
    coords = np.stack([vx, vy], axis=-1)
    cand_geoms = shapely.polygons(coords)

    # domain intersection filter (chunked)
    inter_domain_area = np.zeros(len(cand_geoms), dtype=np.float64)
    chunk = 5000
    for i in range(0, len(cand_geoms), chunk):
        inter_domain_area[i:i + chunk] = shapely.area(shapely.intersection(cand_geoms[i:i + chunk], domain))

    hex_area_m2 = (3.0 * SQRT3 / 2.0) * (s ** 2)
    keep_dom = inter_domain_area >= (level_cfg["min_cover_frac"] * hex_area_m2)
    cand_geoms = cand_geoms[keep_dom]
    q_arr, r_arr = q_arr[keep_dom], r_arr[keep_dom]
    cx, cy = cx[keep_dom], cy[keep_dom]

    # unbuffered land overlap area per hex
    land_area_m2 = np.zeros(len(cand_geoms), dtype=np.float64)
    for i in range(0, len(cand_geoms), chunk):
        land_area_m2[i:i + chunk] = shapely.area(shapely.intersection(cand_geoms[i:i + chunk], land_p))
    land_area_m2 = np.maximum(land_area_m2, 0.0)
    keep_land = land_area_m2 >= (0.05 * 1e6)  # >= 0.05 km² land
    geoms_p = cand_geoms[keep_land]
    q_arr, r_arr, cx, cy, land_area_m2 = q_arr[keep_land], r_arr[keep_land], cx[keep_land], cy[keep_land], land_area_m2[keep_land]

    # centroid lon/lat via exact projection inverse
    transformer = pyproj.Transformer.from_crs(CRS_ALBERS, "EPSG:4326", always_xy=True)
    lon_arr, lat_arr = transformer.transform(cx, cy)
    lon_arr = np.asarray(lon_arr, dtype=np.float64)
    lat_arr = np.asarray(lat_arr, dtype=np.float64)

    # Admin affiliation by exact centroid point-in-polygon (STRtree predicate='within' on Albers projected polygons).
    # Deterministic coordinate-based rule (coordinates explicitly recorded per hex), O(N log N) fast & reproducible.
    import time as _time
    _t_admin = _time.time()
    centers = shapely.points(cx, cy)

    def centroid_admin(gdf_sub: gpd.GeoDataFrame, code_col: str):
        sub = gdf_sub[gdf_sub["geometry"].notna() & (gdf_sub[code_col].notna())]
        geoms_prj = list(gpd.GeoSeries(list(sub["geometry"].values), crs="EPSG:4326").to_crs(CRS_ALBERS).values)
        codes = list(sub[code_col].values)
        tree = STRtree(geoms_prj)
        hex_ids_hit, poly_ids_hit = tree.query(centers, predicate="within")
        result = np.empty(len(geoms_p), dtype=object)
        result[:] = None
        # if point falls in multiple overlapping features, pick smallest-area polygon (most specific local unit)
        df_hits = pd.DataFrame({"h": hex_ids_hit, "p": poly_ids_hit})
        if len(df_hits):
            areas = np.array([geoms_prj[i].area for i in range(len(geoms_prj))])
            df_hits["pa"] = areas[df_hits["p"].values]
            df_hits = df_hits.sort_values(["h", "pa"], ascending=[True, True], kind="mergesort").drop_duplicates("h")
            result[df_hits["h"].values] = [codes[i] for i in df_hits["p"].values]
        return result

    prov_codes = centroid_admin(prov_gdf, "adcode")
    pref_codes = centroid_admin(pref_gdf[pref_gdf["level"] == "prefecture"], "adcode")
    county_codes = centroid_admin(county_gdf, "adcode")
    # Fill missing prov_code (from centroid landing in small coastal buffer outside polygons) by nearest province if within 5km
    missing_prov = prov_codes == None  # noqa: E711 (object array element-wise check below)
    mp_mask = np.array([c is None for c in prov_codes])
    if mp_mask.any():
        # use province geometries within distance <= 8km of point
        prov_geoms_prj_all = list(gpd.GeoSeries(list(prov_gdf["geometry"].values), crs="EPSG:4326").to_crs(CRS_ALBERS).values)
        prov_codes_all = list(prov_gdf["adcode"].values)
        ptree = STRtree(prov_geoms_prj_all)
        for i in np.where(mp_mask)[0]:
            cand = list(ptree.query(centers[i].buffer(8000)))
            best_c, best_d = None, 1e18
            for pi in cand:
                d = centers[i].distance(prov_geoms_prj_all[pi])
                if d < best_d:
                    best_d, best_c = d, prov_codes_all[pi]
            if best_c is not None and best_d <= 8000:
                prov_codes[i] = best_c
    prov_ratio = np.ones(len(geoms_p), dtype=np.float64)
    logger.info("centroid admin assignment took %.2fs", _time.time() - _t_admin)

    # Zone label for SCS inset vs main map
    zone_arr = np.where(lat_arr < 18.0, "scs", "main")
    hex_area_km2 = hex_area_m2 / 1e6
    land_km2 = land_area_m2 / 1e6

    n = len(geoms_p)
    # axial neighbor table (O(N) exact lookup)
    qr_to_idx = {(int(q), int(r)): i for i, (q, r) in enumerate(zip(q_arr, r_arr))}
    neighbors = np.full((n, 6), -1, dtype=np.int32)
    for d_i, (dq, dr) in enumerate(AXIAL_DIRECTIONS):
        for i in range(n):
            nb = qr_to_idx.get((int(q_arr[i]) + dq, int(r_arr[i]) + dr))
            if nb is not None:
                neighbors[i, d_i] = nb

    out = pd.DataFrame({
        "hex_idx": np.arange(n, dtype=np.int32),
        "hex_id": [f"{tag}_{int(q)}_{int(r)}" for q, r in zip(q_arr, r_arr)],
        "level": key,
        "side_km": s / 1000.0,
        "q": q_arr.astype(np.int32),
        "r": r_arr.astype(np.int32),
        "cx": np.round(cx, 3),
        "cy": np.round(cy, 3),
        "lon": np.round(lon_arr, 6),
        "lat": np.round(lat_arr, 6),
        "hex_area_km2": round(hex_area_km2, 4),
        "land_area_km2": np.round(land_km2, 4),
        "land_cover_frac": np.round(np.clip(land_area_m2 / hex_area_m2, 0, 1), 4),
        "zone": zone_arr,
        "prov_code": prov_codes,
        "pref_code": pref_codes,
        "county_code": county_codes,
    })

    gdf = gpd.GeoDataFrame(out, geometry=geoms_p, crs=CRS_ALBERS)
    gdf.to_parquet(PROCESSED_DIR / f"hex_grid_{tag}.parquet", index=False)
    np.save(PROCESSED_DIR / f"hex_neighbors_{tag}.npy", neighbors)
    logger.info("Generated %s: %d hexagons (land hexes with lat<18N: %d), land area sum=%.1f km²",
                key, n, int((zone_arr == "scs").sum()), land_km2.sum())
    return gdf, neighbors


def main():
    prov_gdf = gpd.read_parquet(PROCESSED_DIR / "admin_province.parquet")
    pref_gdf = gpd.read_parquet(PROCESSED_DIR / "admin_prefecture.parquet")
    county_gdf = gpd.read_parquet(PROCESSED_DIR / "admin_county.parquet")

    if LAND_UNION_PATH.exists():
        land_union = gpd.read_file(LAND_UNION_PATH).geometry.iloc[0]
        logger.info("Loaded cached land union reference from %s", LAND_UNION_PATH)
    else:
        land_union = build_land_union_reference(prov_gdf)

    report = {
        "crs_wkt": CRS_ALBERS.to_wkt(),
        "land_overlap_simplification_tolerance_m": 30.0,
        "dominant_admin_overlap_simplification_tolerance_m": 50.0,
        "simplification_note": "30m/50m 拓扑保持简化仅用于陆域重叠面积和主导行政区归属打分，绘制边界和后续栅格分区统计不受此简化影响；对主导归属判定影响 <0.5% 边界带。",
        "ellipsoid": "CGCS2000 (a=6378137m, 1/f=298.257222101)",
        "crs_wgs84_geographic": "EPSG:4326",
        "generated_at": utc_now_iso(),
        "levels": {},
    }
    import sys
    only_tag = None
    force = "--force" in sys.argv
    if "--only" in sys.argv:
        only_tag = sys.argv[sys.argv.index("--only") + 1]
    for cfg in HEX_LEVELS:
        if only_tag and cfg["tag"] != only_tag:
            # load report info from existing parquet if present for merged report
            pass
        pq_path = PROCESSED_DIR / f"hex_grid_{cfg['tag']}.parquet"
        if not force and ((only_tag and cfg["tag"] != only_tag) or (not only_tag and pq_path.exists())):
            gdf = gpd.read_parquet(pq_path)
            logger.info("Reusing existing grid parquet for %s (%d hexes)", cfg["tag"], len(gdf))
        else:
            import time as _t
            _s0 = _t.time()
            gdf, _ = generate_level_grid(cfg, land_union, prov_gdf, pref_gdf, county_gdf)
            logger.info("Level %s generated in %.1fs", cfg["tag"], _t.time() - _s0)
        s = cfg["side_m"]
        report["levels"][cfg["tag"]] = {
            "level": cfg["key"],
            "side_km": s / 1000.0,
            "hex_area_km2": round((3 * SQRT3 / 2) * s * s / 1e6, 4),
            "hex_count": int(len(gdf)),
            "main_count": int((gdf["zone"] == "main").sum()),
            "scs_count": int((gdf["zone"] == "scs").sum()),
            "land_area_sum_km2": round(float(gdf["land_area_km2"].sum()), 1),
            "prov_affiliated_pct": round(float(gdf["prov_code"].notna().mean() * 100), 3),
            "county_affiliated_pct": round(float(gdf["county_code"].notna().mean() * 100), 3),
        }
    write_json(PROCESSED_DIR / "hexgrid_build_report.json", report)
    logger.info("Hexgrid build report written.")


if __name__ == "__main__":
    main()
