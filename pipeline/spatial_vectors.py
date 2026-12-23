"""Aggregate local vector datasets onto hex grids L25 / L12 / L6 and build point/line/polygon overlay layers.

Strict rules:
- Only features intersecting hexagons contribute. Off-grid (neighbouring-country) points/lines never count.
- Missing or non-applicable values remain NaN (-> JSON null in build_web), never silently filled with 0.
- Explicitly excluded sources (WRI GPPD 404, per-airport throughput from blocked CAAC, unlocated ports)
  produce NaN columns and documented status files.
"""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import shapely
from shapely.geometry import LineString, Point

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.common import CRS_ALBERS, PROCESSED_DIR, RAW_DIR, WEB_DATA_DIR, setup_logger, utc_now_iso, write_json
from pipeline.spatial_core import (
    TO_ALBERS,
    counts_per_hex,
    line_intersect_lengths_km,
    load_hex_level,
    map_points_to_hex,
    max_per_hex,
    polygon_intersect_areas_km2,
)

LOG = setup_logger("spatial_vectors")

HEALTH_CATS = {"hospital", "specialty_hospital", "primary_care_or_general_clinic", "childrens_hospital", "public_health_clinic"}
CULTURE_CATS = {"historic_site", "museum", "monument", "history_museum", "art_museum", "science_museum"}
LEISURE_CATS = {"resort", "amusement_park", "recreational_trail_or_path", "hiking_trail"}

# One-to-one explicit MOT port label -> Natural Earth 10m ports name.
# Each NE name used at most once (asserted). Sub-items and totals already represented are excluded upstream.
MOT_TO_NE_PORT = {
    "上海": "Shanghai",
    "大连": "Dalian",
    "天津": "Tianjin",
    "青岛": "Qingdao",
    "宁波舟山": "Ningbo",
    "广州": "Guangzhou",
    "厦门": "Xiamen",
    "福州": "Fuzhou",
    "温州": "Wenzhou",
    "连云港": "Lianyungang",
    "烟台": "Yantai",
    "秦皇岛": "Qinhuangdao",
    "营口": "Yingkou",
    "湛江": "Zhanjiang",
    "珠海": "Zhuhai",
    "汕头": "Shantou",
    "海口": "Haikou",
    "三亚": "Sanya",
    "江门": "Jiangmen",
    "江阴": "Jiangyin",
    "南京": "Nanjing",
    "武汉": "Hankow",
    "长沙": "Chang Sha",
}

AIRPORT_TYPES = {"major", "mid", "major and military", "mid and military"}

# Approximate Albers inverse check helper via pyproj Transformer
import pyproj
TO_4326 = pyproj.Transformer.from_crs(CRS_ALBERS, "EPSG:4326", always_xy=True)


def save_overlay_albers(filename: str, gdf_4326: gpd.GeoDataFrame, simplify_m: float = 0.0):
    """Convert EPSG:4326 GeoDataFrame to Albers meter coordinates and write GeoJSON with explicit coord_crs."""
    out_dir = WEB_DATA_DIR / "layers"
    out_dir.mkdir(parents=True, exist_ok=True)
    ga = gdf_4326.to_crs(CRS_ALBERS).copy()
    if simplify_m > 0:
        ga["geometry"] = ga.geometry.simplify(simplify_m, preserve_topology=True)
    feats = []
    for _, row in ga.iterrows():
        if row.geometry is None or row.geometry.is_empty:
            continue
        props = {}
        for k, v in row.items():
            if k == "geometry":
                continue
            if isinstance(v, (np.integer,)):
                props[k] = int(v)
            elif isinstance(v, (np.floating, float)):
                props[k] = None if not np.isfinite(v) else round(float(v), 3)
            elif pd.isna(v):
                props[k] = None
            else:
                props[k] = str(v)
        gj_geom = shapely.geometry.mapping(row.geometry)
        # round coords to integer meters to shrink payload
        def round_coords(c):
            if isinstance(c[0], (int, float)):
                return [round(c[0]), round(c[1])]
            return [round_coords(x) for x in c]
        gj_geom["coordinates"] = round_coords(gj_geom["coordinates"])
        feats.append({"type": "Feature", "properties": props, "geometry": gj_geom})
    fc = {
        "type": "FeatureCollection",
        "coord_crs": "CGCS2000_Albers_meter",
        "feature_count": len(feats),
        "features": feats,
    }
    out_p = out_dir / filename
    with open(out_p, "w", encoding="utf-8") as f:
        json.dump(fc, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return str(out_p.relative_to(ROOT)), len(feats)


def build_poi_cache():
    cache = PROCESSED_DIR / "poi_local_cache.parquet"
    if cache.exists():
        return pd.read_parquet(cache)
    t0 = time.time()
    df = pd.read_parquet(
        RAW_DIR / "overture_extracts/places_poi_cn_bbox.parquet",
        columns=["id", "geometry", "names", "basic_category", "taxonomy"],
    )
    geoms = shapely.from_wkb(np.array(df["geometry"].values, dtype=object))
    ok = np.array([g is not None and not g.is_empty for g in geoms], dtype=bool)
    geoms = geoms[ok]
    df = df.loc[ok].reset_index(drop=True)
    df["lon"] = shapely.get_x(geoms)
    df["lat"] = shapely.get_y(geoms)
    df["name"] = [ (n or {}).get("primary") if isinstance(n, dict) else None for n in df["names"] ]
    # fill category from taxonomy.primary if basic_category null
    tax_prim = [ (t or {}).get("primary") if isinstance(t, dict) else None for t in df["taxonomy"] ]
    df["cat"] = df["basic_category"].fillna(pd.Series(tax_prim))
    out = df[["id", "lon", "lat", "name", "cat"]].copy()
    out.to_parquet(cache, index=False)
    LOG.info("POI cache built: %d rows in %.1fs", len(out), time.time() - t0)
    return out


def build_power_rep_cache():
    cache = PROCESSED_DIR / "power_rep_points.parquet"
    if cache.exists():
        return pd.read_parquet(cache)
    t0 = time.time()
    pf = pd.read_parquet(PROCESSED_DIR / "power_facilities_clean.parquet")
    nonline = pf[pf.power_type != "line"].copy().reset_index(drop=True)
    pts_geoms = np.empty(len(nonline), dtype=object)
    is_pt = nonline["is_point"].values
    lon_v = nonline["lon"].values
    lat_v = nonline["lat"].values
    for i in range(len(nonline)):
        if is_pt[i] and np.isfinite(lon_v[i]) and np.isfinite(lat_v[i]):
            pts_geoms[i] = Point(float(lon_v[i]), float(lat_v[i]))
    idx_need = np.where([g is None for g in pts_geoms])[0]
    if len(idx_need):
        wkbs = nonline["geometry_wkb"].values[idx_need]
        polys = shapely.from_wkb(np.array(wkbs, dtype=object))
        reps = shapely.point_on_surface(polys)
        for k, i in enumerate(idx_need):
            pts_geoms[i] = reps[k]
    valid = np.array([g is not None and not g.is_empty for g in pts_geoms])
    reps = pts_geoms[valid]
    sub = nonline.loc[valid, ["id", "power_type", "energy_source", "voltage_v", "name"]].copy()
    sub["lon_rep"] = shapely.get_x(reps)
    sub["lat_rep"] = shapely.get_y(reps)
    sub["is_poly"] = np.array([g.geom_type != "Point" for g in reps])
    sub.to_parquet(cache, index=False)
    LOG.info("Power representative points cached: %d in %.1fs", len(sub), time.time() - t0)
    return sub


def add_samples(sample_acc: dict, hex_of_pt: np.ndarray, mask: np.ndarray, names, kind: str, max_per: int = 6):
    sel = np.where((hex_of_pt >= 0) & mask)[0]
    buckets: dict[int, list[str]] = {}
    for i in sel:
        h = int(hex_of_pt[i])
        nm = names[i]
        if not nm or not isinstance(nm, str):
            continue
        lst = buckets.setdefault(h, [])
        if nm not in lst and len(lst) < max_per:
            lst.append(nm)
    for h, lst in buckets.items():
        d = sample_acc.get(h)
        if d is None:
            d = {}
            sample_acc[h] = d
        if kind in d:
            merged = list(dict.fromkeys(d[kind] + lst))[:max_per]
            d[kind] = merged
        else:
            d[kind] = lst


def main():
    t_all = time.time()
    levels = {}
    for tag in ["L25", "L12", "L6"]:
        gdf, hex_geoms, hex_tree = load_hex_level(tag)
        levels[tag] = (gdf, hex_geoms, hex_tree)

    # Accumulators per tag: dict of indicator -> np.ndarray aligned with gdf row order
    acc = {tag: {} for tag in levels}
    samples = {tag: {} for tag in levels}
    out_layers = {}

    # ---------- 1. POI points ----------
    LOG.info("Processing POIs...")
    poi = build_poi_cache()
    poi_alb = shapely.points(poi["lon"].values, poi["lat"].values)
    poi_alb = shapely.transform(poi_alb, TO_ALBERS.transform, interleaved=False)
    cat_arr = poi["cat"].values
    name_arr = poi["name"].values
    for tag, (gdf, _, tree) in levels.items():
        n_hex = len(gdf)
        h_of_p = map_points_to_hex(poi_alb, tree, n_hex)
        masks = {
            "health_poi_count": np.isin(cat_arr, list(HEALTH_CATS)),
            "university_poi_count": cat_arr == "college_university",
            "train_station_poi_count": cat_arr == "train_station",
            "cultural_heritage_poi_count": np.isin(cat_arr, list(CULTURE_CATS)),
            "leisure_tourism_poi_count": np.isin(cat_arr, list(LEISURE_CATS)),
            "research_institute_poi_count": cat_arr == "research_institute",
        }
        for ind, m in masks.items():
            acc[tag][ind] = counts_per_hex(h_of_p, mask=m, n_hex=n_hex)
        add_samples(samples[tag], h_of_p, masks["health_poi_count"], name_arr, "医院/诊所POI", 4)
        add_samples(samples[tag], h_of_p, masks["train_station_poi_count"], name_arr, "火车站POI", 4)
        add_samples(samples[tag], h_of_p, cat_arr == "college_university", name_arr, "高校POI(OSM)", 4)
        add_samples(samples[tag], h_of_p, np.isin(cat_arr, list(CULTURE_CATS)), name_arr, "文博/历史遗址POI", 4)

    # ---------- 2. MOE official universities (admin representative point rule) ----------
    LOG.info("Processing MOE universities...")
    moe = pd.read_parquet(PROCESSED_DIR / "universities_moe_2025.parquet")
    moe_cols = set(moe.columns)
    # Load admin geometries in EPSG:4326 for representative points
    adm_c = gpd.read_parquet(PROCESSED_DIR / "admin_county.parquet", columns=["adcode", "geometry"])
    adm_p = gpd.read_parquet(PROCESSED_DIR / "admin_prefecture.parquet", columns=["adcode", "geometry"])
    adm_pr = gpd.read_parquet(PROCESSED_DIR / "admin_province.parquet", columns=["adcode", "geometry"])
    c_map = dict(zip(adm_c.adcode.astype(str), adm_c.geometry.values))
    p_map = dict(zip(adm_p.adcode.astype(str), adm_p.geometry.values))
    pr_map = dict(zip(adm_pr.adcode.astype(str), adm_pr.geometry.values))

    rep_lons = np.full(len(moe), np.nan)
    rep_lats = np.full(len(moe), np.nan)
    prec = []
    for i, r in moe.iterrows():
        g = None
        prec_lab = "none"
        cc = str(r["county_code"]) if pd.notna(r["county_code"]) else None
        pc = str(r["prefecture_code"]) if pd.notna(r["prefecture_code"]) else None
        prc = str(r["province_code"]) if pd.notna(r["province_code"]) else None
        if cc and cc in c_map and c_map[cc] is not None:
            g = c_map[cc].representative_point()
            prec_lab = "county_representative_point"
        elif pc and pc in p_map and p_map[pc] is not None:
            g = p_map[pc].representative_point()
            prec_lab = "prefecture_representative_point"
        elif prc and prc in pr_map and pr_map[prc] is not None:
            g = pr_map[prc].representative_point()
            prec_lab = "province_representative_point"
        else:
            prec_lab = "unmapped_null"
        if g is not None:
            rep_lons[i] = g.x
            rep_lats[i] = g.y
        prec.append(prec_lab)
    moe_rep = moe.copy()
    moe_rep["rep_lon"] = rep_lons
    moe_rep["rep_lat"] = rep_lats
    moe_rep["rep_precision"] = prec
    univ_names = moe["school_name"].values
    is_bk = moe["is_benke"].fillna(False).values.astype(bool)
    is_zk = moe["is_zhuanke"].fillna(False).values.astype(bool)

    univ_pts_alb = shapely.transform(
        shapely.points(np.nan_to_num(rep_lons, nan=0.0), np.nan_to_num(rep_lats, nan=0.0)),
        TO_ALBERS.transform, interleaved=False,
    )
    # mask out unmapped by setting hex_of_p = -1 explicitly
    for tag, (gdf, _, tree) in levels.items():
        n_hex = len(gdf)
        h_of_p = map_points_to_hex(univ_pts_alb, tree, n_hex)
        h_of_p = np.where(np.isnan(rep_lons), -1, h_of_p).astype(np.int32)
        acc[tag]["university_count"] = counts_per_hex(h_of_p, n_hex=n_hex)
        acc[tag]["undergrad_schools"] = counts_per_hex(h_of_p, mask=is_bk, n_hex=n_hex)
        acc[tag]["vocational_schools"] = counts_per_hex(h_of_p, mask=is_zk, n_hex=n_hex)
        add_samples(samples[tag], h_of_p, np.ones(len(moe), dtype=bool), univ_names, "教育部高校(代表点)", 10)
    h_l25 = map_points_to_hex(univ_pts_alb, levels["L25"][2], len(levels["L25"][0]))
    h_l25 = np.where(np.isnan(rep_lons), -1, h_l25).astype(np.int32)
    moe_rep["hex_idx_L25"] = h_l25
    moe_rep.to_parquet(PROCESSED_DIR / "university_rep_points.parquet", index=False)

    # ---------- 3. Power facilities ----------
    LOG.info("Processing power facilities...")
    prep = build_power_rep_cache()
    ppt_alb = shapely.transform(
        shapely.points(prep["lon_rep"].values, prep["lat_rep"].values),
        TO_ALBERS.transform, interleaved=False,
    )
    ptype = prep["power_type"].values
    esrc = prep["energy_source"].fillna("").values
    volt = prep["voltage_v"].values
    pname = prep["name"].values

    for tag, (gdf, _, tree) in levels.items():
        n_hex = len(gdf)
        hp = map_points_to_hex(ppt_alb, tree, n_hex)
        m_plant = ptype == "plant"
        acc[tag]["power_plant_count"] = counts_per_hex(hp, mask=m_plant, n_hex=n_hex)
        acc[tag]["power_plant_coal_count"] = counts_per_hex(hp, mask=m_plant & (esrc == "coal"), n_hex=n_hex)
        acc[tag]["power_plant_hydro_count"] = counts_per_hex(hp, mask=m_plant & (esrc == "hydro"), n_hex=n_hex)
        acc[tag]["power_plant_solar_count"] = counts_per_hex(hp, mask=m_plant & (esrc == "solar"), n_hex=n_hex)
        acc[tag]["wind_turbine_count"] = counts_per_hex(hp, mask=(ptype == "generator") & (esrc == "wind"), n_hex=n_hex)
        acc[tag]["substation_count"] = counts_per_hex(hp, mask=ptype == "substation", n_hex=n_hex)
        acc[tag]["substation_hv_count"] = counts_per_hex(hp, mask=(ptype == "substation") & np.isfinite(volt) & (volt >= 200000.0), n_hex=n_hex)
        add_samples(samples[tag], hp, m_plant, pname, "电厂(OSM)", 4)

    # Transmission lines (vectorized WKB decode, Albers length)
    pf_lines = pd.read_parquet(PROCESSED_DIR / "power_facilities_clean.parquet", columns=["power_type", "geometry_wkb", "voltage_v"])
    pf_lines = pf_lines[pf_lines.power_type == "line"]
    lwkb = np.array(pf_lines["geometry_wkb"].values, dtype=object)
    lgeoms = shapely.from_wkb(lwkb)
    lgeoms = lgeoms[np.isin(shapely.get_type_id(lgeoms), [1, 2, 5])]
    lgeoms_alb = shapely.transform(lgeoms, TO_ALBERS.transform, interleaved=False)
    LOG.info("Transmission line segments valid: %d", len(lgeoms_alb))
    for tag, (gdf, hex_geoms, tree) in levels.items():
        acc[tag]["transmission_line_length_km"] = line_intersect_lengths_km(lgeoms_alb, hex_geoms, tree, len(gdf))

    # Solar power plant polygons intersect area (power=plant & source=solar, non-point polygons)
    pf_sp = pd.read_parquet(PROCESSED_DIR / "power_facilities_clean.parquet", columns=["power_type", "energy_source", "geometry_wkb", "is_point"])
    sp_mask = (pf_sp["power_type"].values == "plant") & (pf_sp["energy_source"].fillna("").values == "solar")
    sp_wkb = pf_sp["geometry_wkb"].values[sp_mask]
    sp_geoms = shapely.from_wkb(np.array(sp_wkb, dtype=object))
    sp_geoms = sp_geoms[np.isin(shapely.get_type_id(sp_geoms), [3, 6])]
    sp_alb = shapely.transform(sp_geoms, TO_ALBERS.transform, interleaved=False)
    for tag, (gdf, hex_geoms, tree) in levels.items():
        acc[tag]["solar_pv_area_km2"] = polygon_intersect_areas_km2(sp_alb, hex_geoms, tree, len(gdf))

    # ---------- 4. Protected polygons & quarry polygons & national parks ----------
    LOG.info("Processing protected areas and quarries...")
    pp = pd.read_parquet(PROCESSED_DIR / "protected_polygons_clean.parquet")
    p_geoms_all = shapely.from_wkb(np.array(pp["geometry_wkb"].values, dtype=object))
    p_names_all = pp["name"].values
    p_valid = np.array([g is not None and not g.is_empty for g in p_geoms_all]) & np.isin(shapely.get_type_id(p_geoms_all), [3, 6])
    p_geoms_all = p_geoms_all[p_valid]
    p_names_all = p_names_all[p_valid]
    p_alb_all = shapely.transform(p_geoms_all, TO_ALBERS.transform, interleaved=False)

    # Candidate filter against L25 hexagons (covers all L12/L6 spatial extent as superset)
    l25_geoms = levels["L25"][1]
    l25_tree = levels["L25"][2]
    hit_idx = np.unique(l25_tree.query(p_alb_all, predicate="intersects")[0])
    p_cand_alb = p_alb_all[hit_idx]
    p_cand_names = p_names_all[hit_idx]
    LOG.info("Protected polygons intersecting hex grid extent: %d / %d", len(p_cand_alb), len(p_alb_all))
    # Dissolve overlaps for area (note: union of many multipolygons can be done in chunks for memory safety)
    t_u = time.time()
    # group dissolve in chunks of 300 to bound GEOS overlay cost, then union chunk results
    chunks = []
    for i in range(0, len(p_cand_alb), 300):
        chunks.append(shapely.union_all(p_cand_alb[i : i + 300]))
    p_dissolved_alb = shapely.union_all(np.array(chunks, dtype=object))
    LOG.info("Protected polygons dissolved in %.1fs", time.time() - t_u)

    # Rep points for count (from pre-dissolve candidate features, 1 per source feature)
    p_rep_alb = shapely.point_on_surface(p_cand_alb)
    _stack = list(p_dissolved_alb.geoms) if hasattr(p_dissolved_alb, "geoms") else [p_dissolved_alb]
    _parts = []
    while _stack:
        _g0 = _stack.pop()
        if _g0.is_empty:
            continue
        if _g0.geom_type == "Polygon":
            _parts.append(_g0)
        elif hasattr(_g0, "geoms"):
            _stack.extend(list(_g0.geoms))
    p_parts_arr = np.array(_parts, dtype=object)
    LOG.info("Protected dissolved polygon parts count: %d", len(p_parts_arr))

    # National parks exact OSM name matches
    np_exact_names = {"三江源国家公园": "三江源国家公园", "大熊猫国家公园": "大熊猫国家公园"}
    np_geoms_list = []
    np_labels = []
    for cn, exact in np_exact_names.items():
        m = p_cand_names == exact
        if np.any(m):
            # union all parts of exact name
            u = shapely.union_all(p_cand_alb[m])
            np_geoms_list.append(u)
            np_labels.append(cn)
    # Convert unioned park geometries to a single list of polygon/multipolygon pieces for count
    np_count_geoms = []
    np_count_names = []
    for u, lab in zip(np_geoms_list, np_labels):
        parts = list(u.geoms) if u.geom_type == "MultiPolygon" else [u]
        # each contiguous polygon piece counts as presence; per park per hex deduped below
        for part in parts:
            np_count_geoms.append(part)
            np_count_names.append(lab)

    # Export matched national park polygons in Albers
    if np_geoms_list:
        gp = gpd.GeoDataFrame({"name": np_labels, "area_note": "OSM/Overture同名范围面；官方面积见名录卡"}, geometry=np_geoms_list, crs=CRS_ALBERS).to_crs("EPSG:4326")
        out_layers["national_parks.geojson"] = save_overlay_albers("national_parks.geojson", gp, simplify_m=200.0)

    for tag, (gdf, hex_geoms, tree) in levels.items():
        n_hex = len(gdf)
        acc[tag]["protected_area_km2"] = polygon_intersect_areas_km2(p_parts_arr, hex_geoms, tree, n_hex)
        # protected_area_km2 must never exceed hex land area? It can include small marine parts within hex polygon;
        # keep geometric intersection area with hex polygon (not capped, documented).
        hp_rep = map_points_to_hex(p_rep_alb, tree, n_hex)
        acc[tag]["protected_area_count"] = counts_per_hex(hp_rep, n_hex=n_hex)
        add_samples(samples[tag], hp_rep, np.ones(len(p_cand_names), dtype=bool), p_cand_names, "保护地(OSM)", 4)

        # national_park_count: per unique park name with intersection area >= 1 km2 in this hex
        npc = np.zeros(n_hex, dtype=np.float64)
        for u, lab in zip(np_geoms_list, np_labels):
            u_arr = np.array([u], dtype=object)
            areas = polygon_intersect_areas_km2(u_arr, hex_geoms, tree, n_hex)
            npc += (areas >= 1.0).astype(np.float64)
        acc[tag]["national_park_count"] = npc

    qp = pd.read_parquet(PROCESSED_DIR / "quarry_polygons_clean.parquet")
    q_cols = qp.columns.tolist()
    q_geoms = shapely.from_wkb(np.array(qp["geometry_wkb"].values, dtype=object))
    q_ok = np.array([g is not None and not g.is_empty for g in q_geoms]) & np.isin(shapely.get_type_id(q_geoms), [3, 6])
    q_geoms = q_geoms[q_ok]
    q_alb = shapely.transform(q_geoms, TO_ALBERS.transform, interleaved=False)
    q_rep = shapely.point_on_surface(q_alb)
    q_areas_km2 = shapely.area(q_alb) / 1e6
    for tag, (gdf, hex_geoms, tree) in levels.items():
        hq = map_points_to_hex(q_rep, tree, len(gdf))
        acc[tag]["quarry_site_count"] = counts_per_hex(hq, n_hex=len(gdf))
        acc[tag]["quarry_area_km2"] = polygon_intersect_areas_km2(q_alb, hex_geoms, tree, len(gdf))

    # quarry overlay: top 8000 by area that fall inside a grid hex
    hq25 = map_points_to_hex(q_rep, l25_tree, len(l25_geoms))
    q_keep = np.where(hq25 >= 0)[0]
    order_q = q_keep[np.argsort(-q_areas_km2[q_keep])[:8000]]
    gq = gpd.GeoDataFrame(
        {"area_km2": q_areas_km2[order_q]},
        geometry=[g for g in q_geoms[order_q]],
        crs="EPSG:4326",
    )
    # q_geoms is EPSG:4326? Wait: q_geoms decoded from geometry_wkb is EPSG:4326! q_alb is Albers.
    out_layers["quarries_top.geojson"] = save_overlay_albers("quarries_top.geojson", gq, simplify_m=30.0)

    # ---------- 5. Natural Earth airports, ports, rivers, lakes, cities ----------
    LOG.info("Processing Natural Earth layers...")
    ne_ap = gpd.read_file(f"zip://{RAW_DIR}/ne/ne_10m_airports.zip")
    ne_ap = ne_ap[ne_ap["type"].isin(AIRPORT_TYPES)].copy().reset_index(drop=True)
    ap_alb = shapely.transform(np.asarray(ne_ap.geometry.values, dtype=object), TO_ALBERS.transform, interleaved=False)
    for tag, (gdf, _, tree) in levels.items():
        ha = map_points_to_hex(ap_alb, tree, len(gdf))
        acc[tag]["airport_count"] = counts_per_hex(ha, n_hex=len(gdf))
    ha25 = map_points_to_hex(ap_alb, l25_tree, len(l25_geoms))
    ne_ap_show = ne_ap.loc[ha25 >= 0, ["name", "type", "iata_code", "geometry"]].copy()
    ne_ap_show["iata_code"] = ne_ap_show["iata_code"].fillna("")
    out_layers["airports.geojson"] = save_overlay_albers("airports.geojson", ne_ap_show, simplify_m=0.0)

    # MOT ports matched to NE ports coordinates
    ne_ports = gpd.read_file(f"zip://{RAW_DIR}/ne/ne_10m_ports.zip")
    assert len(MOT_TO_NE_PORT.values()) == len(set(MOT_TO_NE_PORT.values())), "NE port name reused!"
    po = pd.read_parquet(PROCESSED_DIR / "ports_annual.parquet")
    p_latest = po[po.year == po.year.max()].copy()
    cand = p_latest[
        ~p_latest["raw_label"].str.startswith(("其中", "#"))
        & ~p_latest["raw_label"].str.endswith("市港口")
        & ~p_latest["raw_label"].str.contains("内河", na=False)
    ].copy()
    # deduplicate raw_label keep first
    cand = cand.drop_duplicates("raw_label", keep="first")
    ne_name_to_idx = {}
    for idx, nm in enumerate(ne_ports["name"].values):
        if pd.notna(nm) and nm not in ne_name_to_idx:
            ne_name_to_idx[nm] = idx

    matched_rows = []
    status_rows = []
    cand_labels = set(cand["raw_label"].tolist())
    for raw_label, ne_nm in MOT_TO_NE_PORT.items():
        sub = cand[cand["raw_label"] == raw_label]
        if len(sub) == 0:
            status_rows.append({"mot_label": raw_label, "ne_name": ne_nm, "matched": False, "reason": "MOT候选主行中未找到该标签"})
            continue
        r = sub.iloc[0]
        if ne_nm not in ne_name_to_idx:
            status_rows.append({"mot_label": raw_label, "ne_name": ne_nm, "matched": False, "reason": "NE ports无此名称点", "cargo_wan_ton": r["cargo_wan_ton"], "teu_wan": r["teu_wan"]})
            continue
        nr = ne_ports.iloc[ne_name_to_idx[ne_nm]]
        geom_pt = nr.geometry
        matched_rows.append({
            "port_name": raw_label, "ne_name": ne_nm, "year": int(r["year"]),
            "cargo_wan_ton": float(r["cargo_wan_ton"]) if pd.notna(r["cargo_wan_ton"]) else np.nan,
            "teu_wan": float(r["teu_wan"]) if pd.notna(r["teu_wan"]) else np.nan,
            "geometry": geom_pt,
        })
        status_rows.append({"mot_label": raw_label, "ne_name": ne_nm, "matched": True, "reason": "显式一一别名匹配", "cargo_wan_ton": r["cargo_wan_ton"], "teu_wan": r["teu_wan"]})

    # Record remaining unmatched candidate MOT ports (never given invented coordinates)
    matched_labels = {m["port_name"] for m in matched_rows}
    for _, r in cand.iterrows():
        if r["raw_label"] not in matched_labels:
            reason = "NE 10m ports 无可靠同名代表点，未绘制坐标且未计入格网港口吞吐（省级吞吐汇总见省表）"
            if r["raw_label"] == "深圳":
                reason = "NE 仅有 Yantian(盐田港区) 点，非深圳港全域代表点，为避免以偏概全未匹配"
            if r["raw_label"] == "舟山":
                reason = "舟山吞吐已包含在宁波舟山港合计内，未重复计入"
            status_rows.append({"mot_label": r["raw_label"], "ne_name": None, "matched": False, "reason": reason, "cargo_wan_ton": r["cargo_wan_ton"], "teu_wan": r["teu_wan"]})

    # Also include pure reference NE port points for HK/TW without cargo numbers (explicit caliber)
    port_df = gpd.GeoDataFrame(matched_rows, crs="EPSG:4326")
    out_layers["ports.geojson"] = save_overlay_albers("ports.geojson", port_df[["port_name", "ne_name", "year", "cargo_wan_ton", "teu_wan", "geometry"]], simplify_m=0.0)
    pd.DataFrame(status_rows).sort_values(["matched", "cargo_wan_ton"], ascending=[False, False]).to_csv(PROCESSED_DIR / "ports_matched_status.csv", index=False)
    LOG.info("Ports matched with real coords: %d / %d candidate MOT rows", len(matched_rows), len(cand))

    p_alb_pts = shapely.transform(np.asarray(port_df.geometry.values, dtype=object), TO_ALBERS.transform, interleaved=False)
    p_cargo = port_df["cargo_wan_ton"].values.astype(float)
    p_teu = port_df["teu_wan"].values.astype(float)
    for tag, (gdf, _, tree) in levels.items():
        n_hex = len(gdf)
        hp_pt = map_points_to_hex(p_alb_pts, tree, n_hex)
        acc[tag]["port_count"] = counts_per_hex(hp_pt, n_hex=n_hex)
        acc[tag]["port_cargo_tons"] = counts_per_hex(hp_pt, weights=np.nan_to_num(p_cargo, nan=0.0), n_hex=n_hex)
        acc[tag]["port_container_teu"] = counts_per_hex(hp_pt, weights=np.nan_to_num(p_teu, nan=0.0), n_hex=n_hex)

    # HK/TW reference port points (no MOT throughput -> cargo fields null)
    ref_names = ["Hong Kong", "Keelung", "Kaohsiung", "Taichung"]
    ref_sub = ne_ports[ne_ports["name"].isin(ref_names)][["name", "geometry"]].copy()
    ref_sub["note"] = "NE真实港口点位；不在大陆MOT港口吞吐公报口径内，吞吐保留null"
    out_layers["ports_hk_tw_ref.geojson"] = save_overlay_albers("ports_hk_tw_ref.geojson", ref_sub, simplify_m=0.0)

    # Rivers & lakes
    ne_riv = gpd.read_file(f"zip://{RAW_DIR}/ne/ne_10m_rivers_lake_centerlines.zip")
    ne_riv = ne_riv.cx[72:136, 2:55].copy()
    riv_alb = shapely.transform(np.asarray(ne_riv.geometry.values, dtype=object), TO_ALBERS.transform, interleaved=False)
    for tag, (gdf, hex_geoms, tree) in levels.items():
        acc[tag]["river_length_km"] = line_intersect_lengths_km(riv_alb, hex_geoms, tree, len(gdf))
    out_layers["rivers.geojson"] = save_overlay_albers("rivers.geojson", ne_riv[["name", "geometry"]].dropna(subset=["geometry"]), simplify_m=100.0)

    ne_lk = gpd.read_file(f"zip://{RAW_DIR}/ne/ne_10m_lakes.zip")
    ne_lk = ne_lk.cx[72:136, 2:55].copy()
    lk_alb = shapely.transform(np.asarray(ne_lk.geometry.values, dtype=object), TO_ALBERS.transform, interleaved=False)
    for tag, (gdf, hex_geoms, tree) in levels.items():
        acc[tag]["lake_area_km2"] = polygon_intersect_areas_km2(lk_alb, hex_geoms, tree, len(gdf))
    out_layers["lakes.geojson"] = save_overlay_albers("lakes.geojson", ne_lk[["name", "geometry"]], simplify_m=100.0)

    # NE populated places inside hex grid -> city candidates table
    ne_cities = gpd.read_file(f"zip://{RAW_DIR}/ne/ne_10m_populated_places.zip")
    city_alb = shapely.transform(np.asarray(ne_cities.geometry.values, dtype=object), TO_ALBERS.transform, interleaved=False)
    for tag, (gdf, _, tree) in levels.items():
        if tag != "L25":
            continue
        hc = map_points_to_hex(city_alb, tree, len(gdf))
        keep = hc >= 0
        sub = ne_cities.loc[keep].copy()
        sub["hex_idx_L25"] = hc[keep]
        keep_cols = [c for c in ["name", "name_en", "featurecla", "scalerank", "pop_max", "pop_min", "megacity", "adm0name", "adm0_a3", "sov0name", "adm1name"] if c in sub.columns]
        sub = sub[keep_cols + ["hex_idx_L25", "geometry"]]
        sub.to_parquet(PROCESSED_DIR / "ne_cities_in_grid.parquet", index=False)
        out_layers["cities.geojson"] = save_overlay_albers("cities.geojson", sub, simplify_m=0.0)
        LOG.info("NE cities inside hex grid: %d", len(sub))

    # ---------- 6. USGS earthquakes ----------
    LOG.info("Processing USGS earthquakes...")
    eq_records = []
    seen_ids = set()
    for p in sorted((RAW_DIR / "usgs_eq").glob("*.geojson")):
        data = json.loads(p.read_text())
        for f in data.get("features", []):
            fid = f.get("id")
            if fid in seen_ids:
                continue
            seen_ids.add(fid)
            pr = f.get("properties") or {}
            coords = (f.get("geometry") or {}).get("coordinates") or []
            if len(coords) < 2:
                continue
            mag = pr.get("mag")
            if mag is None or pr.get("mag") != pr.get("mag"):
                continue
            eq_records.append({
                "id": fid, "mag": float(mag), "lon": float(coords[0]), "lat": float(coords[1]),
                "depth_km": float(coords[2]) if len(coords) > 2 and coords[2] is not None else np.nan,
                "place": pr.get("place"), "time_ms": pr.get("time"), "mag_type": pr.get("magType"),
            })
    eq = pd.DataFrame(eq_records)
    eq["year"] = pd.to_datetime(eq["time_ms"], unit="ms", utc=True).dt.year
    eq_m5 = eq[(eq["mag"] >= 5.0) & (eq["year"] >= 1900) & (eq["year"] <= 2025)].copy()
    eq_m4_2000 = eq[(eq["mag"] >= 4.0) & (eq["year"] >= 2000) & (eq["year"] <= 2025)].copy()
    LOG.info("USGS dedup events: total=%d, M>=5 (1900-2025)=%d, M>=4 (2000-2025)=%d", len(eq), len(eq_m5), len(eq_m4_2000))

    for sub_df, prefix in [(eq_m5, "m5"), (eq_m4_2000, "m4")]:
        pts = shapely.transform(shapely.points(sub_df["lon"].values, sub_df["lat"].values), TO_ALBERS.transform, interleaved=False)
        for tag, (gdf, _, tree) in levels.items():
            n_hex = len(gdf)
            h = map_points_to_hex(pts, tree, n_hex)
            if prefix == "m5":
                acc[tag]["eq_count_m5"] = counts_per_hex(h, n_hex=n_hex)
                energy_j = 10.0 ** (1.5 * sub_df["mag"].values + 4.8)
                energy_tj = energy_j / 1e12
                acc[tag]["eq_energy_tj"] = counts_per_hex(h, weights=energy_tj, n_hex=n_hex)
                acc[tag]["eq_max_mag"] = max_per_hex(h, sub_df["mag"].values, n_hex)
            else:
                acc[tag]["eq_count_m4_2000"] = counts_per_hex(h, n_hex=n_hex)
        if prefix == "m5":
            m6 = sub_df[sub_df["mag"] >= 6.0].copy()
            mg = gpd.GeoDataFrame(
                {"mag": m6["mag"], "year": m6["year"], "place": m6["place"], "depth_km": m6["depth_km"]},
                geometry=gpd.points_from_xy(m6["lon"], m6["lat"]), crs="EPSG:4326",
            )
            out_layers["earthquakes_m6.geojson"] = save_overlay_albers("earthquakes_m6.geojson", mg, simplify_m=0.0)

    # ---------- 7. IBTrACS typhoons ----------
    LOG.info("Processing IBTrACS typhoons...")
    ib_path = RAW_DIR / "ibtracs/ibtracs.WP.list.v04r01.csv"
    with open(ib_path, "r", encoding="utf-8") as f:
        hdr = f.readline().strip().split(",")
        unit_row = f.readline().strip().split(",")
    wmo_j = hdr.index("WMO_WIND")
    assert unit_row[wmo_j].strip().lower() in ("kts", "kt"), f"Unexpected WMO_WIND unit: {unit_row[wmo_j]}"

    ib = pd.read_csv(
        ib_path, skiprows=[1],
        usecols=["SID", "SEASON", "ISO_TIME", "NAME", "LAT", "LON", "WMO_WIND"],
        dtype=str, low_memory=False,
    )
    ib["SEASON"] = pd.to_numeric(ib["SEASON"], errors="coerce")
    for c in ["LAT", "LON", "WMO_WIND"]:
        ib[c] = pd.to_numeric(ib[c], errors="coerce")
    ib = ib[(ib["SEASON"] >= 1950) & (ib["SEASON"] <= 2025) & ib["LAT"].between(0, 50) & ib["LON"].between(95, 140)].copy()
    ib = ib.sort_values(["SID", "ISO_TIME"]).reset_index(drop=True)
    ib["wind_ms"] = ib["WMO_WIND"] * 0.514444  # knots -> m/s (1 kt = 0.514444 m/s exact convention)

    # Track points per hex count (all WMO track positions inside hexagons)
    tpts_alb = shapely.transform(shapely.points(ib["LON"].values, ib["LAT"].values), TO_ALBERS.transform, interleaved=False)
    # Max wind per hex within 50 km (only winds >= 10 m/s; hexes with no nearby wind >=10 get NaN, never 0)
    winds_ms = ib["wind_ms"].values
    wind_valid = np.isfinite(winds_ms) & (winds_ms >= 10.0) & (winds_ms <= 130.0)

    # Build storm tracks (SID groups) projected to Albers with 50 km buffer
    storm_bufs_alb = []
    storm_meta = []
    for sid, g in ib.groupby("SID", sort=False):
        lons = g["LON"].values
        lats = g["LAT"].values
        if len(lons) == 1:
            geom = Point(float(lons[0]), float(lats[0]))
        else:
            # drop consecutive duplicate coords
            keep = np.ones(len(lons), dtype=bool)
            keep[1:] = (np.diff(lons) != 0) | (np.diff(lats) != 0)
            pts_xy = np.column_stack([lons[keep], lats[keep]])
            if len(pts_xy) < 2:
                geom = Point(float(pts_xy[0, 0]), float(pts_xy[0, 1]))
            else:
                geom = LineString(pts_xy)
        g_alb = shapely.transform(np.array([geom], dtype=object), TO_ALBERS.transform, interleaved=False)[0]
        storm_bufs_alb.append(g_alb.buffer(50_000.0))
        wmax = np.nanmax(g["wind_ms"].values) if np.any(np.isfinite(g["wind_ms"].values)) else np.nan
        storm_meta.append({"sid": sid, "name": str(g["NAME"].iloc[0]), "year": int(g["SEASON"].iloc[0]), "wmo_max_wind_ms": float(wmax) if np.isfinite(wmax) else np.nan, "geom_alb": g_alb})

    storm_bufs_alb = np.array(storm_bufs_alb, dtype=object)
    for tag, (gdf, hex_geoms, tree) in levels.items():
        n_hex = len(gdf)
        ht = map_points_to_hex(tpts_alb, tree, n_hex)
        acc[tag]["typhoon_point_count"] = counts_per_hex(ht, n_hex=n_hex)
        # storm count via 50km buffer intersection (dedup per storm per hex)
        scount = np.zeros(n_hex, dtype=np.float64)
        for buf in storm_bufs_alb:
            # scalar query geometry: returns 1D array of tree (hex) indices directly
            hh = tree.query(buf, predicate="intersects")
            assert hh.ndim == 1
            if len(hh):
                u = np.unique(hh)
                scount[u] += 1.0
        acc[tag]["typhoon_storm_count"] = scount

        # max wind within 50km
        p_q, h_q = tree.query(tpts_alb[wind_valid], predicate="dwithin", distance=50_000.0)
        wmax_hex = np.full(n_hex, -np.inf, dtype=np.float64)
        if len(h_q):
            np.maximum.at(wmax_hex, h_q, winds_ms[wind_valid][p_q])
        wmax_hex[~np.isfinite(wmax_hex)] = np.nan
        acc[tag]["typhoon_max_wind_ms"] = wmax_hex
        LOG.info("[%s] typhoon max wind nonnull hexes: %d (null elsewhere, never 0)", tag, int(np.sum(np.isfinite(wmax_hex))))

    # Typhoon track overlay: significant storms (WMO max wind >= 32.7 m/s i.e. typhoon category) from 2000-2025, simplified
    tfeats = []
    for sm in storm_meta:
        if sm["year"] >= 2000 and np.isfinite(sm["wmo_max_wind_ms"]) and sm["wmo_max_wind_ms"] >= 32.7:
            ga = sm["geom_alb"].simplify(5000.0)
            coords = [[round(x), round(y)] for x, y in (list(ga.coords) if ga.geom_type == "LineString" else list(ga.geoms[0].coords) if ga.geom_type == "MultiLineString" else [])]
            if len(coords) >= 2:
                tfeats.append({
                    "type": "Feature",
                    "properties": {"sid": sm["sid"], "name": sm["name"], "year": sm["year"], "wmo_max_wind_ms": round(sm["wmo_max_wind_ms"], 1)},
                    "geometry": {"type": "LineString", "coordinates": coords},
                })
    (WEB_DATA_DIR / "layers").mkdir(parents=True, exist_ok=True)
    with open(WEB_DATA_DIR / "layers/typhoon_tracks.json", "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "coord_crs": "CGCS2000_Albers_meter", "note": "2000-2025年 WMO最大持续风速≥32.7m/s 的热带气旋最佳路径(5km简化, 50km缓冲仅用于统计非路径线宽)", "feature_count": len(tfeats), "features": tfeats}, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)

    # Power plant point overlay: named or major thermal/hydro/nuclear plants that fall inside hex grid
    m_show_plant = (ptype == "plant") & (
        np.array([(isinstance(n, str) and len(n.strip()) > 0) for n in pname]) | np.isin(esrc, ["coal", "nuclear", "hydro", "gas", "oil"])
    )
    hp_plant25 = map_points_to_hex(ppt_alb, l25_tree, len(l25_geoms))
    sel_idx = np.where(m_show_plant & (hp_plant25 >= 0))[0]
    # build GeoDataFrame from representative points in EPSG:4326
    gp_pts = gpd.points_from_xy(prep["lon_rep"].values[sel_idx], prep["lat_rep"].values[sel_idx])
    g_plant = gpd.GeoDataFrame(
        {
            "name": np.where(pd.isna(pname[sel_idx]), "", pname[sel_idx]),
            "source": np.where(pd.isna(esrc[sel_idx]), "", esrc[sel_idx]),
        },
        geometry=gp_pts, crs="EPSG:4326",
    )
    out_layers["power_plants.geojson"] = save_overlay_albers("power_plants.geojson", g_plant, simplify_m=0.0)
    LOG.info("Power plant overlay points: %d (named or major source types within grid)", len(g_plant))

    # ---------- 8. Explicitly unavailable indicators -> NaN (null in JSON) ----------
    null_only_cols = [
        "gppd_plant_count", "gppd_capacity_mw", "gppd_coal_mw", "gppd_hydro_mw", "gppd_wind_mw", "gppd_solar_mw", "gppd_nuclear_mw", "gppd_gas_mw",
        "airport_passengers", "airport_cargo_tons",
    ]

    for tag, (gdf, _, _) in levels.items():
        df = pd.DataFrame({"hex_idx": gdf["hex_idx"].values})
        for k, v in acc[tag].items():
            arr = np.asarray(v, dtype=np.float64)
            df[k] = arr
        for k in null_only_cols:
            df[k] = np.nan
        df.to_parquet(PROCESSED_DIR / f"hex_vec_{tag}.parquet", index=False)

        # sample JSON parquet (keyed by hex_idx)
        rows_s = []
        s_map = samples[tag]
        for h_idx_val, hex_i in enumerate(gdf["hex_idx"].values):
            d = s_map.get(h_idx_val)
            if d:
                rows_s.append((int(hex_i), json.dumps(d, ensure_ascii=False, allow_nan=False)))
        pd.DataFrame(rows_s, columns=["hex_idx", "sample_json"]).to_parquet(PROCESSED_DIR / f"hex_samples_{tag}.parquet", index=False)
        LOG.info("[%s] hex_vec written: %d rows, %d metric columns, samples rows=%d", tag, len(df), len(df.columns) - 1, len(rows_s))

    write_json(PROCESSED_DIR / "spatial_vectors_report.json", {
        "built_at": utc_now_iso(),
        "elapsed_s": round(time.time() - t_all, 1),
        "overlays": out_layers,
        "ports_matched_count": len(matched_rows),
        "poi_total_rows": len(poi),
        "usgs_m5_dedup": len(eq_m5),
        "usgs_m4_2000_dedup": len(eq_m4_2000),
        "ibtracs_points_1950_2025": len(ib),
        "ibtracs_storms_1950_2025": len(storm_bufs_alb),
        "typhoon_wind_caliber": "WMO_WIND (10分钟持续风速, 单位kts按0.514444换算m/s); 格内最大风速取距格多边形≤50km轨迹点最大值，无满足条件点保留null",
        "national_parks_vectorized": np_labels,
        "null_only_columns": null_only_cols,
    })
    LOG.info("All vector spatial aggregation finished in %.1fs", time.time() - t_all)


if __name__ == "__main__":
    main()
