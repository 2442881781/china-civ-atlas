"""Build all static browser-ready datasets for the China Civ Atlas web app.

Output conventions:
- All vector overlay layers under web/data/** are GeoJSON FeatureCollections whose coordinates are
  CGCS2000 Albers equal-area meters (same CRS as hex center cx, cy and hillshade PNG), marked with
  "coord_crs": "CGCS2000_Albers_meter". No client-side map projection math is needed.
- Hex data uses compact parallel arrays:
    c: [[cx_m, cy_m], ...]
    m: [hex_id, prov_code, pref_code, county_code, center_prov, center_pref, center_county, land_area_km2, zone, sample_json_str|null]
    v: [[value_or_null_for_col0, ...], ...] aligned with levels[tag].cols / global cols in index.json
  Missing values are literal JSON null; json.dump uses allow_nan=False everywhere (hard guarantee).
"""
from __future__ import annotations

import json
import math
import shutil
import sys
import time
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyproj
import shapely
from shapely.strtree import STRtree

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.common import CRS_ALBERS, PROCESSED_DIR, RAW_DIR, WEB_DATA_DIR, load_yaml, setup_logger, utc_now_iso, write_json
from pipeline.indicators import norm_transform

LOG = setup_logger("build_web")
TO_ALBERS = pyproj.Transformer.from_crs("EPSG:4326", CRS_ALBERS, always_xy=True)
TILE_SIZE_M = 300_000.0

M_COLS = [
    "hex_id", "prov_code", "pref_code", "county_code",
    "center_prov_code", "center_pref_code", "center_county_code",
    "land_area_km2", "zone", "samples_json", "lon", "lat",
]


def clean_num(v):
    if v is None:
        return None
    try:
        fv = float(v)
    except Exception:
        return None
    if not math.isfinite(fv):
        return None
    if fv == int(fv) and abs(fv) < 1e7:
        return int(fv)
    return float(f"{fv:.4g}")


def json_safe(v):
    if v is None:
        return None
    if isinstance(v, (np.bool_, bool)):
        return bool(v)
    if isinstance(v, (np.integer, int)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        fv = float(v)
        return round(fv, 4) if math.isfinite(fv) else None
    if isinstance(v, str):
        return v
    try:
        if pd.isna(v):
            return None
    except Exception:
        pass
    return str(v)


def write_albers_geojson(gdf_4326: gpd.GeoDataFrame, out_path: Path, simplify_m: float = 0.0, keep_cols=None, extra_props=None):
    ga = gdf_4326.to_crs(CRS_ALBERS).copy()
    if simplify_m and simplify_m > 0:
        ga["geometry"] = ga.geometry.simplify(simplify_m, preserve_topology=True)
    feats = []
    for _, row in ga.iterrows():
        geom = row.geometry
        if geom is None or not hasattr(geom, "geom_type") or geom.is_empty:
            continue
        props = {}
        if keep_cols is None:
            cols_iter = [c for c in row.index if c != "geometry"]
        else:
            cols_iter = [c for c in keep_cols if c in row.index]
        for c in cols_iter:
            props[c] = json_safe(row[c])
        if extra_props:
            props.update(extra_props)
        feats.append({
            "type": "Feature",
            "properties": props,
            "geometry": shapely.geometry.mapping(geom),
        })
    fc = {"type": "FeatureCollection", "coord_crs": "CGCS2000_Albers_meter", "feature_count": len(feats), "features": feats}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(out_path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(fc, f, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    import os
    os.replace(tmp, out_path)
    return len(feats), round(out_path.stat().st_size / 1024, 1)


def build_hex_slices(ind_ids, civ_ids, civ_comp_ids):
    hex_dir = WEB_DATA_DIR / "hex"
    hex_dir.mkdir(parents=True, exist_ok=True)
    climate_trend_cols = []
    for y in [2001, 2005, 2010, 2015, 2020, 2023, 2024]:
        climate_trend_cols.extend([f"temp_{y}", f"precip_{y}"])
    num_cols = ind_ids + civ_ids + civ_comp_ids + climate_trend_cols

    index_levels = {}
    total_files = 0
    total_mb = 0.0

    for tag, side_km in [("L25", 25.0), ("L12", 12.5), ("L6", 6.25)]:
        t0 = time.time()
        g = pd.read_parquet(PROCESSED_DIR / f"hex_grid_{tag}.parquet", columns=[
            "hex_idx", "hex_id", "cx", "cy", "q", "r", "lon", "lat", "land_area_km2", "zone", "prov_code", "pref_code", "county_code",
        ])
        f = pd.read_parquet(PROCESSED_DIR / f"hex_final_{tag}.parquet")
        cs = pd.read_parquet(PROCESSED_DIR / f"hex_climate_series_{tag}.parquet")
        f = f.merge(cs, on="hex_idx", how="left", suffixes=("", "_cs")).set_index("hex_idx").reindex(g["hex_idx"].values).reset_index()
        smp = pd.read_parquet(PROCESSED_DIR / f"hex_samples_{tag}.parquet")
        smp_map = dict(zip(smp["hex_idx"].astype(int), smp["sample_json"]))
        assert f["hex_idx"].tolist() == g["hex_idx"].tolist(), f"Alignment mismatch in {tag}"

        cx_v = np.rint(g["cx"].values.astype(float)).astype(np.int64)
        cy_v = np.rint(g["cy"].values.astype(float)).astype(np.int64)
        c_arr = np.column_stack([cx_v, cy_v]).tolist()

        def s_list(colname):
            out = []
            for v in g[colname].values:
                if v is None or (isinstance(v, float) and np.isnan(v)) or v is pd.NA:
                    out.append(None)
                else:
                    out.append(str(v))
            return out
        def fs_list(s):
            out = []
            for v in s.values:
                if v is None or pd.isna(v):
                    out.append(None)
                else:
                    out.append(str(v))
            return out

        m_arr = np.column_stack([
            s_list("hex_id"), s_list("prov_code"), s_list("pref_code"), s_list("county_code"),
            fs_list(f["center_prov_code"]), fs_list(f["center_pref_code"]), fs_list(f["center_county_code"]),
        ]).tolist()
        land_r = np.round(g["land_area_km2"].values.astype(float), 1)
        land_l = [None if np.isnan(x) else float(x) for x in land_r]
        zone_l = s_list("zone")
        smp_l = [smp_map.get(int(h)) for h in g["hex_idx"].values]
        lon_l = [round(float(x), 4) for x in g["lon"].values]
        lat_l = [round(float(x), 4) for x in g["lat"].values]
        m_arr = [
            [m_row[0], m_row[1], m_row[2], m_row[3], m_row[4], m_row[5], m_row[6], lk, zl, sl, ln, lt]
            for m_row, lk, zl, sl, ln, lt in zip(m_arr, land_l, zone_l, smp_l, lon_l, lat_l)
        ]

        V = f[num_cols].to_numpy(dtype=np.float64)
        V_clean = V.copy()
        with np.errstate(all="ignore"):
            abs_v = np.abs(V_clean)
            non_int = np.isfinite(V_clean) & (V_clean != np.round(V_clean))
            dec = np.floor(np.log10(np.maximum(abs_v, 1e-30)))
            factor = np.power(10.0, 3.0 - dec)
            vr = np.where(non_int, np.round(V_clean * factor) / factor, V_clean)
        V_obj = vr.astype(object)
        V_obj[np.isnan(V)] = None
        v_arr = V_obj.tolist()

        level_entry = {"side_km": side_km, "hex_area_km2": float(3 * math.sqrt(3) / 2 * (side_km ** 2)), "cols": num_cols}
        if tag == "L25":
            out_p = hex_dir / "L25_full.json"
            with open(out_p, "w", encoding="utf-8") as fp:
                json.dump({"tag": tag, "m_cols": M_COLS, "cols": num_cols, "c": c_arr, "m": m_arr, "v": v_arr}, fp, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
            sz_mb = round(out_p.stat().st_size / (1024 * 1024), 2)
            total_files += 1
            total_mb += sz_mb
            level_entry.update({"mode": "single", "file": "hex/L25_full.json", "n_hex": len(g), "size_mb": sz_mb, "file_size_bytes": out_p.stat().st_size})
        else:
            sub_dir = hex_dir / tag
            sub_dir.mkdir(parents=True, exist_ok=True)
            for old in sub_dir.glob("t_*.json"):
                old.unlink()
            cx_v = g["cx"].values
            cy_v = g["cy"].values
            ix_arr = np.floor(cx_v / TILE_SIZE_M).astype(int)
            iy_arr = np.floor(cy_v / TILE_SIZE_M).astype(int)
            tiles = {}
            keys = sorted(set(zip(ix_arr.tolist(), iy_arr.tolist())))
            sub_total_mb = 0.0
            for ix, iy in keys:
                sel = np.where((ix_arr == ix) & (iy_arr == iy))[0]
                xs = cx_v[sel]
                ys = cy_v[sel]
                b = [int(xs.min() - side_km * 2000), int(ys.min() - side_km * 2000), int(xs.max() + side_km * 2000), int(ys.max() + side_km * 2000)]
                fn = f"t_{ix}_{iy}.json"
                outp = sub_dir / fn
                with open(outp, "w", encoding="utf-8") as fp:
                    json.dump({"t": f"{ix},{iy}", "c": [c_arr[i] for i in sel], "m": [m_arr[i] for i in sel], "v": [v_arr[i] for i in sel]}, fp, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                sb_mb = outp.stat().st_size / (1024 * 1024)
                sub_total_mb += sb_mb
                total_mb += sb_mb
                total_files += 1
                tiles[f"{ix},{iy}"] = {"f": f"hex/{tag}/{fn}", "b": b, "n": int(len(sel))}
            level_entry.update({"mode": "tiled", "tile_size_m": TILE_SIZE_M, "n_hex": len(g), "tiles": tiles, "total_size_mb": round(sub_total_mb, 2)})
        index_levels[tag] = level_entry
        LOG.info("[%s] hex slice built in %.1fs (mode=%s, size~%.2f MB)", tag, time.time() - t0, level_entry["mode"], level_entry.get("size_mb") or level_entry.get("total_size_mb"))

    # field stats on L25 non-null values for stable legend scales (read parquet numpy directly)
    stat_cols = [c for c in num_cols if not (c.startswith("temp_20") or c.startswith("precip_20"))]
    f25_np = pd.read_parquet(PROCESSED_DIR / "hex_final_L25.parquet", columns=stat_cols).to_numpy(dtype=np.float64)
    fstats = {}
    for j, cid in enumerate(stat_cols):
        col = f25_np[:, j]
        fin = col[np.isfinite(col)]
        if len(fin) == 0:
            fstats[cid] = {"nonnull": 0, "min": None, "p5": None, "p25": None, "p50": None, "p75": None, "p95": None, "max": None}
        else:
            qs = np.percentile(fin, [0, 5, 25, 50, 75, 95, 100])
            fstats[cid] = {
                "nonnull": int(len(fin)),
                "min": round(float(qs[0]), 4), "p5": round(float(qs[1]), 4), "p25": round(float(qs[2]), 4),
                "p50": round(float(qs[3]), 4), "p75": round(float(qs[4]), 4), "p95": round(float(qs[5]), 4),
                "max": round(float(qs[6]), 4),
            }
    write_json(WEB_DATA_DIR / "field_stats.json", fstats)

    write_json(hex_dir / "index.json", {
        "projection": "CGCS2000 Albers equal-area (lon_0=105, lat_1=25, lat_2=47, meters)",
        "m_cols": M_COLS,
        "num_cols": num_cols,
        "hex_point_top": True,
        "vertex_offsets_factor": [[math.sqrt(3)/2, 0.5], [0, 1], [-math.sqrt(3)/2, 0.5], [-math.sqrt(3)/2, -0.5], [0, -1], [math.sqrt(3)/2, -0.5]],
        "vertex_offsets_note": "pointy-top 六边形顶点 (x,y) = (cx + s*vx, cy - s*vy) 其中 (vx,vy) 见 vertex_offsets_factor（屏幕坐标 y 向下时对应翻转）",
        "levels": index_levels,
    })
    return index_levels, fstats


def build_geo_layers():
    LOG.info("Building Albers vector boundary and reference layers...")
    prov = gpd.read_parquet(PROCESSED_DIR / "admin_province.parquet")
    pref = gpd.read_parquet(PROCESSED_DIR / "admin_prefecture.parquet")
    county = gpd.read_parquet(PROCESSED_DIR / "admin_county.parquet")

    n_p, kb_p = write_albers_geojson(prov[["adcode", "name", "level", "geometry"]], WEB_DATA_DIR / "geo/provinces_alb.json", 1200, ["adcode", "name"])
    n_f, kb_f = write_albers_geojson(pref[["adcode", "name", "geometry"]], WEB_DATA_DIR / "geo/prefectures_alb.json", 800, ["adcode", "name"])

    cdir = WEB_DATA_DIR / "geo/counties_alb"
    cdir.mkdir(parents=True, exist_ok=True)
    for old in cdir.glob("*.json"):
        old.unlink()
    cnt_prov_files = 0
    for pc, g in county.groupby("province_code"):
        if g["province_code"].iloc[0] is None:
            continue
        write_albers_geojson(g[["adcode", "name", "county_type", "province_code", "geometry"]], cdir / f"{pc}.json", 400, ["adcode", "name", "county_type", "province_code"])
        cnt_prov_files += 1

    # Township partial OSM polygons by province
    t = gpd.read_parquet(PROCESSED_DIR / "township_osm_partial.parquet")
    tdir = WEB_DATA_DIR / "geo/townships_alb"
    tdir.mkdir(parents=True, exist_ok=True)
    for old in tdir.glob("*.json"):
        old.unlink()
    cnt_tw_files = 0
    for pc, g in t.groupby("province_code"):
        if pc is None or (isinstance(pc, float) and np.isnan(pc)):
            continue
        keep = [c for c in ["name", "township_osm_key", "county_code", "province_code"] if c in g.columns]
        write_albers_geojson(g[keep + ["geometry"]], tdir / f"{pc}.json", 300, keep, extra_props={"coverage": "OSM众包部分覆盖，非完整乡镇名录"})
        cnt_tw_files += 1

    # SCS admin polygons (Sansha, Xisha, Nansha)
    scs_codes = ["460300", "460302", "460303"]
    scs_adm = county[county["adcode"].isin(["460302", "460303"])]
    scs_pref = pref[pref["adcode"].isin(["460300"])]
    scs_all = pd.concat([scs_pref[["adcode", "name", "geometry"]], scs_adm[["adcode", "name", "geometry"]]], ignore_index=True)
    write_albers_geojson(gpd.GeoDataFrame(scs_all, crs=pref.crs), WEB_DATA_DIR / "geo/scs_admin_alb.json", 300, ["adcode", "name"])

    # NE maritime boundary indicator lines (_chn) -> SCS dashed line reference
    ne_dash = gpd.read_file(f"zip://{RAW_DIR}/ne/ne_10m_admin_0_boundary_lines_maritime_indicator_chn.zip")
    write_albers_geojson(ne_dash[["geometry"]].assign(kind="maritime_boundary_indicator_chn"), WEB_DATA_DIR / "layers/scs_dashed_lines.json", 500, ["kind"], extra_props={"note": "Natural Earth _chn maritime boundary indicator 制图示意参考线，非精确法定坐标"})

    # NE coastline clipped to China surroundings
    ne_coast = gpd.read_file(f"zip://{RAW_DIR}/ne/ne_10m_coastline.zip")
    ne_coast = ne_coast.cx[72:136, 2:55]
    write_albers_geojson(ne_coast[["geometry"]], WEB_DATA_DIR / "layers/coastline.json", 250, [])

    # NE minor islands polygons in SCS & coastal area
    mi = gpd.read_file(f"zip://{RAW_DIR}/ne/ne_10m_minor_islands.zip")
    mi_scs = mi.cx[105:123, 3:23]
    write_albers_geojson(mi_scs[["featurecla", "geometry"]], WEB_DATA_DIR / "layers/scs_islands.json", 200, ["featurecla"])

    return {
        "provinces_features": n_p, "provinces_kb": kb_p, "prefectures_features": n_f, "prefectures_kb": kb_f,
        "county_prov_files": cnt_prov_files, "township_prov_files": cnt_tw_files,
        "ne_dashed_lines": len(ne_dash), "coastline_segments": len(ne_coast), "scs_minor_island_polys": len(mi_scs),
    }


def build_admin_tables():
    LOG.info("Building province/prefecture/county tables and series...")
    sb = pd.read_parquet(PROCESSED_DIR / "stats_best.parquet")
    iy = load_yaml(ROOT / "config/indicators.yaml")["indicators"]
    ind_meta = {x["id"]: x for x in iy}

    # Latest record per (geo_level, adcode, indicator)
    latest = sb.sort_values("year").groupby(["geo_level", "adcode", "indicator"], as_index=False).tail(1)

    wp = pd.read_parquet(PROCESSED_DIR / "worldpop_admin_sums.parquet")
    wp_map = {lv: {} for lv in ["province", "prefecture", "county"]}
    for r in wp.itertuples():
        wp_map[r.level][str(r.adcode)] = {
            "wp_pop_2000_wan": round(r.wp_pop_2000_wan, 2) if r.wp_pop_2000_wan is not None and pd.notna(r.wp_pop_2000_wan) else None,
            "wp_pop_2010_wan": round(r.wp_pop_2010_wan, 2) if r.wp_pop_2010_wan is not None and pd.notna(r.wp_pop_2010_wan) else None,
            "wp_pop_2020_wan": round(r.wp_pop_2020_wan, 2) if r.wp_pop_2020_wan is not None and pd.notna(r.wp_pop_2020_wan) else None,
            "wp_pop_2024_wan": round(r.wp_pop_2024_wan, 2) if r.wp_pop_2024_wan is not None and pd.notna(r.wp_pop_2024_wan) else None,
        }

    moe = pd.read_parquet(PROCESSED_DIR / "universities_moe_2025.parquet")
    moe_prov = moe.groupby("province_code")["school_name"].count().to_dict()
    moe_pref = moe[moe["prefecture_code"].notna()].groupby("prefecture_code")["school_name"].count().to_dict()

    prov_df = pd.read_parquet(PROCESSED_DIR / "admin_province.parquet", columns=["adcode", "name", "area_km2_geom"])
    import pyarrow.parquet as _pq
    def _safe_read(fn, want):
        have = set(_pq.ParquetFile(PROCESSED_DIR / fn).schema_arrow.names)
        cols = [c for c in want if c in have]
        df = gpd.read_parquet(PROCESSED_DIR / fn, columns=cols) if "geometry" in cols else pd.read_parquet(PROCESSED_DIR / fn, columns=cols)
        for c in want:
            if c not in df.columns:
                if c == "prefecture_code" and "adcode" in df.columns:
                    df[c] = df["adcode"]
                else:
                    df[c] = None
        return df
    pref_df = _safe_read("admin_prefecture.parquet", ["adcode", "name", "province_code", "prefecture_code", "area_km2_geom"])
    county_df = _safe_read("admin_county.parquet", ["adcode", "name", "province_code", "prefecture_code", "area_km2_geom", "county_type", "is_county_equiv"])
    # boundary_note from admin_master
    master = pd.read_parquet(PROCESSED_DIR / "admin_master.parquet", columns=["adcode", "boundary_note", "boundary_source"])
    bnote_map = dict(zip(master["adcode"].astype(str), master["boundary_note"].fillna("")))
    bsrc_map = dict(zip(master["adcode"].astype(str), master["boundary_source"].fillna("")))
    prov_name_map = dict(zip(prov_df["adcode"].astype(str), prov_df["name"].astype(str)))
    pref_name_map = dict(zip(pref_df["adcode"].astype(str), pref_df["name"].astype(str)))

    # latest maps by geo_level -> adcode -> indicator -> row
    latest_map = {}
    for gl in ["province", "prefecture", "county"]:
        sub = latest[latest["geo_level"] == gl]
        latest_map[gl] = {}
        for r in sub.itertuples():
            latest_map[gl].setdefault(str(r.adcode), {})[r.indicator] = r

    prov_pop_latest = {}
    for r in sb[(sb.indicator == "pop_total") & (sb.geo_level == "province")].sort_values("year").groupby("adcode").tail(1).itertuples():
        prov_pop_latest[str(r.adcode)] = (float(r.value), int(r.year))

    # Prefecture GDP/pop/income reference lookup (latest available official year for that prefecture)
    pref_ref_map = {}
    for ind in ["gdp", "pop_total", "income_per_capita", "gdp_per_capita"]:
        m_ind = {}
        sub = sb[(sb.indicator == ind) & (sb.geo_level == "prefecture") & sb.value.notna()].sort_values("year").groupby("adcode").tail(1)
        for r in sub.itertuples():
            m_ind[str(r.adcode)] = (float(r.value), int(r.year))
        pref_ref_map[ind] = m_ind

    col_defs = {}
    for x in iy:
        col_defs[x["id"]] = {
            "name_zh": x["name_zh"], "unit": x["unit"], "kind": "official_stats",
            "desc": x["caliber_note"], "zero_policy": x["zero_policy"], "quality_grade": x["quality_grade"],
        }
    spatial_cols = [
        ("wp_pop_2000_wan", "WorldPop 2000人口(万人)", "万人", "2000年 WorldPop 1km 栅格在行政区面内分区求和（模型口径，非普查公报口径；覆盖不足保留null）"),
        ("wp_pop_2010_wan", "WorldPop 2010人口(万人)", "万人", "2010年 WorldPop 1km 栅格分区求和（模型口径）"),
        ("wp_pop_2020_wan", "WorldPop 2020人口(万人)", "万人", "2020年 WorldPop 1km 栅格分区求和（模型口径，可与七普同年对照）"),
        ("wp_pop_2024_wan", "WorldPop 2024人口(万人)", "万人", "WorldPop R2024B UA 2024 栅格分区求和（模型版本不同，跨年对比注意）"),
        ("area_km2_geom", "区划几何面积(km²)", "km²", "行政区边界多边形在等积投影下的几何面积（含陆域，边界众包来源精度有限）"),
        ("moe_univ_count", "MOE高校数(本层级直接归属)", "所", "教育部2025名单中本行政区码直接归属的学校数（高校所在地多仅到地级市，故县级多数无直接县码学校→null而非0）"),
        ("official_coverage_n", "有值公报指标数", "项", "本行政区在 stats_best 中拥有官方公报代表值的指标项数（反映统计机读覆盖度）"),
        ("pref_gdp_ref", "所属市GDP参考(亿元)", "亿元", "所属地级行政区最新官方公报 GDP（仅作上级参考，不是本县 GDP！无值显示—）"),
        ("pref_gdp_ref_year", "所属市GDP参考年份", "年", "所属市 GDP 参考值的数据年份"),
        ("pref_pop_ref", "所属市人口参考(万人)", "万人", "所属地级行政区最新官方公报常住人口（参考口径，非本县人口）"),
        ("pref_income_ref", "所属市人均收入参考(元)", "元/人·年", "所属地级行政区最新公报居民人均可支配收入（参考口径）"),
    ]
    for k, nm, u, d in spatial_cols:
        kind = "ref" if k.endswith("_ref") or "_ref_" in k else "spatial"
        col_defs[k] = {"name_zh": nm, "unit": u, "kind": kind, "desc": d}

    scope_note_special = {
        "810000": "香港特别行政区：大陆国家/省统计公报不含香港口径，官方公报经济人口列保留空值；WorldPop CHN 栅格实测未覆盖香港陆地（人口为null）；自然物理层（地形/气候/地表覆盖/灾害）空间连续覆盖。边界来自 Overture dependency 陆域面。",
        "820000": "澳门特别行政区：大陆统计公报不含澳门口径，官方公报列保留空值；WorldPop CHN 栅格未覆盖澳门陆地（人口为null）；L25 大格按中心点归属广东（几何上澳门陆域被六边形100%覆盖），可切换至省级澳门卡片查看说明。边界来自 Overture dependency 陆域面。",
        "710000": "台湾省：大陆统计公报不含台湾地区统计口径，官方公报列保留空值（不混入）；WorldPop CHN 栅格实测未覆盖台湾陆地（人口为null）；地形/气候/土地覆盖/能源交通设施点位/灾害等空间连续指标正常覆盖。边界为 Overture 岛内区划面合并（与 Natural Earth 交叉核对 IoU≈0.963）。",
    }

    def build_level(level_name, gdf, include_pref_ref=False):
        rows_out = []
        meta_out = {}
        for r in gdf.itertuples():
            ac = str(r.adcode)
            v = {}
            y = {}
            meta_row = {}
            off_map = latest_map[level_name].get(ac, {})
            for ind, rr in off_map.items():
                if pd.notna(rr.value):
                    v[ind] = round(float(rr.value), 6)
                    y[ind] = int(rr.year)
                    meta_row[ind] = {
                        "yr": int(rr.year), "u": rr.unit, "g": rr.quality_grade,
                        "url": rr.source_url if pd.notna(rr.source_url) else None,
                        "snip": rr.snippet if pd.notna(rr.snippet) else "",
                        "cal": (rr.caliber_note if pd.notna(rr.caliber_note) else "")[:180],
                        "src_file": rr.source_file if pd.notna(rr.source_file) else "",
                        "ysrc": rr.year_source if pd.notna(rr.year_source) else "",
                        "sha8": (rr.sha256 or "")[:12] if pd.notna(rr.sha256) else "",
                    }
            wpd = wp_map[level_name].get(ac, {})
            v.update({k: val for k, val in wpd.items() if val is not None})
            area_val = float(getattr(r, "area_km2_geom")) if pd.notna(getattr(r, "area_km2_geom", np.nan)) else None
            if area_val is not None:
                v["area_km2_geom"] = round(area_val, 2)
            if level_name == "province":
                mc = moe_prov.get(ac)
                if mc is not None:
                    v["moe_univ_count"] = int(mc)
            elif level_name == "prefecture":
                mc = moe_pref.get(ac)
                if mc is not None:
                    v["moe_univ_count"] = int(mc)
            else:
                mc = moe_county.get(ac) if False else None
            v["official_coverage_n"] = len(off_map)

            pc = str(r.province_code) if getattr(r, "province_code", None) is not None and pd.notna(getattr(r, "province_code")) else None
            pref_c = str(r.prefecture_code) if getattr(r, "prefecture_code", None) is not None and pd.notna(getattr(r, "prefecture_code")) else None
            pref_name = pref_name_map.get(pref_c, "") if pref_c else (prov_name_map.get(ac, "") if level_name == "province" else "")
            if include_pref_ref and pref_c:
                for ref_ind, col_key, y_key in [
                    ("gdp", "pref_gdp_ref", "pref_gdp_ref_year"),
                    ("pop_total", "pref_pop_ref", "pref_pop_ref_year"),
                    ("income_per_capita", "pref_income_ref", "pref_income_ref_year"),
                ]:
                    if pref_c in pref_ref_map[ref_ind]:
                        val_r, yr_r = pref_ref_map[ref_ind][pref_c]
                        v[col_key] = round(val_r, 4)
                        y[y_key] = yr_r

            # ensure None values omitted from v (never turn into 0)
            v_clean = {k: val for k, val in v.items() if val is not None}
            row = {
                "adcode": ac,
                "name": r.name if isinstance(r.name, str) else prov_name_map.get(ac, ac),
                "prov_name": prov_name_map.get(pc, "") if pc else (r.name if level_name == "province" else ""),
                "pref_name": pref_name,
                "v": v_clean,
                "y": y,
            }
            if ac in scope_note_special:
                row["scope_note"] = scope_note_special[ac]
            bn = bnote_map.get(ac, "")
            if bn and ac not in ("500105", "500112") and "未匹配" in str(bn)[:20]:
                pass
            if bnote_map.get(ac):
                row["boundary_note"] = str(bnote_map[ac])[:260]
            rows_out.append(row)
            if meta_row:
                meta_out[ac] = meta_row
        rows_out.sort(key=lambda x: x["adcode"])
        # All indicator ids that appear at least once in this level's v
        used_inds = sorted({k for row in rows_out for k in row["v"].keys()})
        return {
            "level": level_name, "count": len(rows_out),
            "official_adcode_count": sum(1 for x in rows_out if x["v"].get("official_coverage_n", 0) > 1 or (x["v"].get("official_coverage_n", 0) == 1)),
            "used_indicator_ids": used_inds, "col_defs": {k: col_defs[k] for k in used_inds if k in col_defs},
            "rows": rows_out,
        }, meta_out

    # county exact MOE county counts only where county_code present (do not treat unmapped as 0)
    moe_county = moe[moe["county_code"].notna()].groupby("county_code")["school_name"].count().to_dict()

    p_pkg, p_meta = build_level("province", prov_df)
    f_pkg, f_meta = build_level("prefecture", pref_df)
    c_pkg, c_meta = build_level("county", county_df, include_pref_ref=True)
    # add county exact moe counts where available
    for row in c_pkg["rows"]:
        mc = moe_county.get(row["adcode"])
        if mc is not None:
            row["v"]["moe_univ_count"] = int(mc)
    c_pkg["used_indicator_ids"] = sorted({k for row in c_pkg["rows"] for k in row["v"].keys()})
    c_pkg["col_defs"] = {k: col_defs[k] for k in c_pkg["used_indicator_ids"] if k in col_defs}

    out_dir = WEB_DATA_DIR / "admin"
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, pkg in [("province", p_pkg), ("prefecture", f_pkg), ("county", c_pkg)]:
        write_json(out_dir / f"table_{name}.json", pkg)
    write_json(out_dir / "meta_province.json", p_meta)
    write_json(out_dir / "meta_prefecture.json", f_meta)

    # National series
    nat = sb[sb["geo_level"] == "national"].sort_values(["indicator", "year"])
    nat_out = {}
    for ind, g in nat.groupby("indicator"):
        pts = []
        for r in g.itertuples():
            pts.append({
                "year": int(r.year), "value": round(float(r.value), 6), "unit": r.unit, "grade": r.quality_grade,
                "url": r.source_url if pd.notna(r.source_url) else None, "snippet": r.snippet if pd.notna(r.snippet) else "",
                "method": r.method,
            })
        nat_out[ind] = {
            "name_zh": ind_meta.get(ind, {}).get("name_zh", ind),
            "unit": g["unit"].iloc[0],
            "points": pts,
        }
    write_json(out_dir / "national_series.json", nat_out)

    # Multi-year series per administrative code (for province/prefecture/county trend charts)
    for lv_name, lv_gl in [("province", "province"), ("prefecture", "prefecture"), ("county", "county")]:
        sub = sb[(sb["geo_level"] == lv_gl) & sb["value"].notna()].sort_values(["adcode", "indicator", "year"])
        ser = {}
        for (ac, ind_k), g in sub.groupby(["adcode", "indicator"]):
            ac_s = str(ac)
            pts = [[int(r.year), round(float(r.value), 6)] for r in g.itertuples()]
            ser.setdefault(ac_s, {})[ind_k] = pts
        # For county level also add real WorldPop multi-period population as model-caliber series
        if lv_name == "county":
            for r in wp[wp["level"] == "county"].itertuples():
                ac_s = str(r.adcode)
                pts = []
                for ycol, yv in [("wp_pop_2000_wan", 2000), ("wp_pop_2010_wan", 2010), ("wp_pop_2020_wan", 2020), ("wp_pop_2024_wan", 2024)]:
                    v = getattr(r, ycol)
                    if v is not None and pd.notna(v):
                        pts.append([yv, round(float(v), 4)])
                if pts:
                    ser.setdefault(ac_s, {})["wp_pop_series"] = pts
        write_json(out_dir / f"series_{lv_name}.json", ser)
    LOG.info("Admin tables written: prov rows=%d (with official stats=%d), pref rows=%d, county rows=%d, national inds=%d",
             len(p_pkg["rows"]), sum(1 for r in p_pkg["rows"] if "gdp" in r["v"] or "pop_total" in r["v"]),
             len(f_pkg["rows"]), len(c_pkg["rows"]), len(nat_out))


def nm_zh_raw_ish(df_nc, idx, a, b):
    s = str(df_nc["name_zh_raw"].iloc[idx] or "") + str(df_nc["name_en"].iloc[idx] or "")
    return (a in s) or (b in s) or ("Taipei" in s)


def build_cities():
    LOG.info("Building city profiles and functional classifications...")
    cf_cfg = json.loads((ROOT / "config/city_functions.json").read_text(encoding="utf-8"))

    nc = gpd.read_file(f"zip://{RAW_DIR}/ne/ne_10m_populated_places.zip")
    # Keep NE populated places within China-related adm0 codes or intersecting hex grid (spatial test below is authoritative)
    keep_fields = ["name_en", "name_zh_raw", "featurecla", "scalerank", "pop_max", "pop_min", "megacity", "adm0name", "adm0_a3", "adm1name"]
    df_nc = pd.DataFrame({
        "name_en": nc["NAME"],
        "name_zh_raw": nc["NAME_ZH"],
        "featurecla": nc["FEATURECLA"],
        "scalerank": nc["SCALERANK"],
        "pop_max": nc["POP_MAX"],
        "pop_min": nc["POP_MIN"],
        "megacity": nc["MEGACITY"],
        "adm0name": nc["ADM0NAME"],
        "adm0_a3": nc["ADM0_A3"],
        "adm1name": nc["ADM1NAME"],
    })
    lons = np.array([p.x for p in nc.geometry.values], dtype=float)
    lats = np.array([p.y for p in nc.geometry.values], dtype=float)
    # Quick geographic window to speed point-in-hex on China bbox
    bbox_m = (lons > 72) & (lons < 136) & (lats > 2) & (lats < 55)
    df_nc = df_nc.loc[bbox_m].reset_index(drop=True)
    lons = lons[bbox_m]
    lats = lats[bbox_m]

    pts_4326 = shapely.points(lons, lats)
    pts_alb = shapely.transform(pts_4326, TO_ALBERS.transform, interleaved=False)

    g25_full = gpd.read_parquet(PROCESSED_DIR / "hex_grid_L25.parquet", columns=["hex_idx", "geometry"])
    tree25 = STRtree(np.asarray(g25_full.geometry.values, dtype=object))
    ii, ti = tree25.query(pts_alb, predicate="intersects")
    hit_map = {}
    for p_i, h_i in zip(ii.tolist(), ti.tolist()):
        if p_i not in hit_map:
            hit_map[p_i] = int(h_i)
    keep_idx = sorted(hit_map.keys())
    LOG.info("NE candidate cities inside L25 grid: %d / %d bbox candidates", len(keep_idx), len(df_nc))

    # Load L12 grid geometry tree and L12/L25 hex_final metrics
    f25 = pd.read_parquet(PROCESSED_DIR / "hex_final_L25.parquet").set_index("hex_idx")
    f12_df = pd.read_parquet(PROCESSED_DIR / "hex_final_L12.parquet")
    f12 = f12_df.set_index("hex_idx")
    g12_full = gpd.read_parquet(PROCESSED_DIR / "hex_grid_L12.parquet", columns=["hex_idx", "geometry"])
    tree12 = STRtree(np.asarray(g12_full.geometry.values, dtype=object))
    g25_by_idx = g25_full.set_index("hex_idx")

    # Admin boundaries for city affiliation
    adm_lvls = []
    for fn in ["admin_county.parquet", "admin_prefecture.parquet", "admin_province.parquet"]:
        a = gpd.read_parquet(PROCESSED_DIR / fn, columns=["adcode", "name", "geometry"])
        a = a[a.geometry.notna() & ~a.geometry.is_empty].reset_index(drop=True)
        a_alb = a.to_crs(CRS_ALBERS)
        adm_lvls.append((a, STRtree(np.asarray(a_alb.geometry.values, dtype=object))))

    def point_admin(geom_alb):
        out = []
        for a, tree in adm_lvls:
            res = tree.query(geom_alb, predicate="within")
            if len(res):
                # tree.query scalar returns 1D tree indices
                codes = a["adcode"].astype(str).values
                names = a["name"].values
                i0 = int(np.min(res))
                out.append((str(codes[i0]), str(names[i0])))
            else:
                out.append((None, None))
        return out  # county, pref, prov

    cities_out = []
    for p_i in keep_idx:
        geom_pt = pts_alb[p_i]
        h25_idx = int(g25_full.iloc[hit_map[p_i]]["hex_idx"])
        # find L12 containing point for finer local metrics
        h12_hits = tree12.query(geom_pt, predicate="intersects")
        if len(h12_hits):
            h12_row = g12_full.iloc[int(np.min(h12_hits))]
            h12_idx = int(h12_row["hex_idx"])
            src_metrics_row = f12.loc[h12_idx] if h12_idx in f12.index else f25.loc[h25_idx]
            grid_level_used = "L12"
        else:
            h12_idx = None
            src_metrics_row = f25.loc[h25_idx]
            grid_level_used = "L25"

        (cc_code, cc_name), (cp_code, cp_name), (cpr_code, cpr_name) = point_admin(geom_pt)
        # Only include cities physically inside one of the 34 provincial boundary polygons (excludes neighboring-country towns in hex buffers)
        if not cpr_code:
            continue

        scores = {}
        detail = {}
        for fn_cfg in cf_cfg["functions"]:
            comps = fn_cfg["components"]
            ws = np.array([c["weight"] for c in comps], dtype=float)
            n_vals = []
            x_vals = []
            for c in comps:
                iid = c["indicator"]
                x = float(src_metrics_row[iid]) if iid in src_metrics_row.index and pd.notna(src_metrics_row[iid]) else np.nan
                x_vals.append(x)
                n_vals.append(float(norm_transform(np.array([x]), c["transform"])[0]) if np.isfinite(x) else np.nan)
            n_arr = np.array(n_vals, dtype=float)
            avail = np.isfinite(n_arr)
            w_sum = float((ws * avail).sum())
            completeness = w_sum / float(ws.sum())
            if completeness >= 0.5 and w_sum > 0:
                s = float((np.where(avail, n_arr * ws, 0.0)).sum() / w_sum)
            else:
                s = np.nan
            scores[fn_cfg["id"]] = round(s, 2) if np.isfinite(s) else None
            detail[fn_cfg["id"]] = {
                "name_zh": fn_cfg["name_zh"], "color": fn_cfg["color"], "score": round(s, 2) if np.isfinite(s) else None,
                "completeness": round(completeness, 3), "grid_level_used": grid_level_used,
                "components": [
                    {
                        "indicator": c["indicator"], "weight": c["weight"], "x": clean_num(x), "norm_score": round(float(nv), 2) if np.isfinite(nv) else None,
                        "transform": c["transform"],
                    }
                    for c, x, nv in zip(comps, x_vals, n_vals)
                ],
            }

        valid_fn_scores = [(k, v) for k, v in scores.items() if v is not None]
        valid_fn_scores.sort(key=lambda kv: (-kv[1], kv[0]))
        fn_name_map = {f["id"]: (f["name_zh"], f["color"]) for f in cf_cfg["functions"]}
        if valid_fn_scores and valid_fn_scores[0][1] >= 20.0:
            pf_id, pf_score = valid_fn_scores[0]
        else:
            pf_id = "general"
            pf_score = valid_fn_scores[0][1] if valid_fn_scores else None
        sf_id = valid_fn_scores[1][0] if len(valid_fn_scores) >= 2 else None

        fe = str(df_nc["featurecla"].iloc[p_i] or "")
        fe_low = fe.lower()
        adm0 = str(df_nc["adm0name"].iloc[p_i] or "")
        pop_max_v = float(df_nc["pop_max"].iloc[p_i]) if pd.notna(df_nc["pop_max"].iloc[p_i]) else None
        meg_v = int(df_nc["megacity"].iloc[p_i]) if pd.notna(df_nc["megacity"].iloc[p_i]) else 0

        if cpr_code == "810000":
            tier_code = "hk_sar"
            tier_label = "香港特别行政区（行政中心；NE原值附列）"
        elif cpr_code == "820000":
            tier_code = "mo_sar"
            tier_label = "澳门特别行政区（行政中心；NE原值附列）"
        elif cpr_code == "710000":
            tier_code = "tw_city"
            tier_label = ("台湾省省会（区划归属口径；NE原值附列）" if nm_zh_raw_ish(df_nc, p_i, "台北", "臺北") else "台湾省城市（NE点位；区划归属说明见详情）")
        elif cpr_code in ("110000", "120000", "310000", "500000") and "capital" in fe_low:
            tier_code = "capital_muni" if (cpr_code == "110000" and "admin-1" not in fe_low) else "muni"
            tier_label = "国家首都 · 直辖市" if tier_code == "capital_muni" else "直辖市（省级行政中心）"
        elif "capital" in fe_low and "admin-1" not in fe_low:
            tier_code = "capital"
            tier_label = "国家首都（NE featurecla）"
        elif "admin-1" in fe_low or "provincial" in fe_low:
            tier_code = "prov_capital"
            tier_label = "省会/首府（NE Admin-1 capital）"
        elif pop_max_v is not None and pop_max_v >= 1_000_000:
            tier_code = "tier1m"
            tier_label = "百万级人口城市（NE pop_max）"
        elif pop_max_v is not None and pop_max_v >= 200_000:
            tier_code = "tier200k"
            tier_label = "20万–100万级城市（NE pop_max）"
        else:
            tier_code = "small"
            tier_label = "一般居民点（NE）"

        nm_en = str(df_nc["name_en"].iloc[p_i] or "")
        nm_zh = str(df_nc["name_zh_raw"].iloc[p_i]) if pd.notna(df_nc["name_zh_raw"].iloc[p_i]) and str(df_nc["name_zh_raw"].iloc[p_i]).strip() else nm_en
        if cpr_name and cpr_name not in ("北京市",) and False:
            pass
        region_note = ""
        if cpr_code == "710000" or adm0.lower() in ("taiwan",):
            region_note = "位于台湾省范围（边界/统计口径说明见范围面板）"
        elif cpr_code == "810000":
            region_note = "位于香港特别行政区范围（大陆统计公报不含香港）"
        elif cpr_code == "820000":
            region_note = "位于澳门特别行政区范围（大陆统计公报不含澳门）"

        if cp_name is None and cpr_code in ("110000", "120000", "310000", "500000"):
            cp_name = cpr_name
        cities_out.append({
            "id": f"C{p_i}",
            "name": nm_zh, "name_en": nm_en,
            "lon": round(float(lons[p_i]), 5), "lat": round(float(lats[p_i]), 5),
            "x": round(float(geom_pt.coords[0][0]), 1), "y": round(float(geom_pt.coords[0][1]), 1),
            "hex_idx_L25": h25_idx, "hex_idx_L12": h12_idx,
            "prov_code": cpr_code, "prov_name": cpr_name, "pref_code": cp_code, "pref_name": cp_name,
            "county_code": cc_code, "county_name": cc_name,
            "featurecla": fe, "pop_max": pop_max_v, "megacity": meg_v,
            "tier_code": tier_code, "tier_label": tier_label,
            "primary_function": pf_id, "primary_function_name": fn_name_map.get(pf_id, (cf_cfg["general_fallback_label"], "#9a927e"))[0],
            "primary_color": fn_name_map.get(pf_id, (cf_cfg["general_fallback_label"], "#9a927e"))[1],
            "primary_score": pf_score,
            "secondary_function": sf_id,
            "secondary_function_name": fn_name_map[sf_id][0] if sf_id in fn_name_map else None,
            "scores": scores, "detail": detail, "region_note": region_note,
        })

    write_json(WEB_DATA_DIR / "cities.json", {
        "count": len(cities_out), "coord_crs": "CGCS2000_Albers_meter (x, y fields; lon/lat WGS84 also included)",
        "method": cf_cfg["description"], "missing_rule": cf_cfg["missing_rule"],
        "tier_rule": cf_cfg["city_tier_rule"], "functions": cf_cfg["functions"], "general_fallback_label": cf_cfg["general_fallback_label"],
        "cities": cities_out,
    })
    LOG.info("cities.json written: %d cities", len(cities_out))
    return len(cities_out)


def build_search_index(city_doc):
    master = gpd.read_parquet(PROCESSED_DIR / "admin_master.parquet", columns=["adcode", "name", "short_name", "level", "province_code", "prefecture_code", "geometry"])
    master = master.to_crs(CRS_ALBERS)
    prov_name_map = dict(zip(master["adcode"].astype(str), master["name"].astype(str)))
    # use admin_province for province names to avoid suffix collisions
    ap = pd.read_parquet(PROCESSED_DIR / "admin_province.parquet", columns=["adcode", "name"])
    prov_names = dict(zip(ap["adcode"].astype(str), ap["name"].astype(str)))
    af = pd.read_parquet(PROCESSED_DIR / "admin_prefecture.parquet", columns=["adcode", "name"])
    pref_names = dict(zip(af["adcode"].astype(str), af["name"].astype(str)))

    entries = []
    for r in master.itertuples():
        geom = r.geometry
        if geom is None or not hasattr(geom, "is_empty") or geom.is_empty:
            continue
        pt = geom.representative_point()
        short_nm = r.short_name if isinstance(r.short_name, str) and r.short_name else r["name"]
        reg = ""
        if r.level == "province":
            reg = "省级行政区"
        elif r.level == "prefecture":
            reg = prov_names.get(str(r.province_code), "")
        else:
            reg = (prov_names.get(str(r.province_code), "") + " " + pref_names.get(str(r.prefecture_code), "")).strip()
        entries.append({
            "name": r.name, "short": short_nm, "adcode": str(r.adcode), "kind": r.level,
            "x": round(float(pt.x), 1), "y": round(float(pt.y), 1),
            "region": reg,
        })
    # For 3 unmapped-geometry counties, still allow search -> jump to province or known lat/lon from division point? Use province center if not geometry with explicit note
    # Add 3 unmapped counties by rough known admin code fallback from master non-geometry -> get province center so search still finds them with note
    unmapped = master[master.geometry.isna() | (master.geometry.apply(lambda g: (not hasattr(g, "is_empty")) or g.is_empty))]
    for ac_u, nm_u, sn_u, lv_u, pc_u in zip(unmapped["adcode"].values, unmapped["name"].values, unmapped["short_name"].values, unmapped["level"].values, unmapped["province_code"].values):
        prov_g = prov_geo_center(str(pc_u))
        entries.append({
            "name": str(nm_u), "short": str(sn_u) if sn_u and str(sn_u) != "nan" else str(nm_u),
            "adcode": str(ac_u), "kind": str(lv_u),
            "x": round(prov_g[0], 1), "y": round(prov_g[1], 1),
            "region": "边界未单独匹配（定位至省域，详情见说明）",
        })

    for c in city_doc["cities"]:
        entries.append({
            "name": c["name"], "short": c["name_en"], "adcode": None, "kind": "city",
            "x": c["x"], "y": c["y"],
            "region": (c["prov_name"] or "") + (" " + c["pref_name"] if c["pref_name"] else "") + " · 城市点",
            "city_id": c["id"],
        })
    write_json(WEB_DATA_DIR / "search_index.json", entries)
    return len(entries)


def prov_geo_center(pc):
    global _PROV_CENTERS
    if "_PROV_CENTERS" not in globals():
        ap = gpd.read_parquet(PROCESSED_DIR / "admin_province.parquet", columns=["adcode", "geometry"]).to_crs(CRS_ALBERS)
        _PROV_CENTERS = {str(r.adcode): (r.geometry.representative_point().x, r.geometry.representative_point().y) for r in ap.itertuples()}
    return _PROV_CENTERS.get(pc, (0.0, 0.0))


def build_meta_bundle(fstats):
    iy_full = load_yaml(ROOT / "config/indicators.yaml")
    sy_full = load_yaml(ROOT / "config/sources.yaml")
    comp_full = json.loads((ROOT / "config/composites.json").read_text(encoding="utf-8"))
    views_full = json.loads((ROOT / "config/views.json").read_text(encoding="utf-8"))
    city_fn_full = json.loads((ROOT / "config/city_functions.json").read_text(encoding="utf-8"))

    np_json = json.loads((PROCESSED_DIR / "national_parks_official.json").read_text(encoding="utf-8"))
    skipped = json.loads((PROCESSED_DIR / "skipped_image_pdfs.json").read_text(encoding="utf-8")) if (PROCESSED_DIR / "skipped_image_pdfs.json").exists() else []
    ind_build_rep = json.loads((PROCESSED_DIR / "indicators_build_report.json").read_text(encoding="utf-8"))
    trans_rep = json.loads((PROCESSED_DIR / "transport_build_report.json").read_text(encoding="utf-8")) if (PROCESSED_DIR / "transport_build_report.json").exists() else {}
    wp_rep = json.loads((PROCESSED_DIR / "worldpop_report.json").read_text(encoding="utf-8")) if (PROCESSED_DIR / "worldpop_report.json").exists() else {}
    adm_build_rep = json.loads((PROCESSED_DIR / "admin_build_report.json").read_text(encoding="utf-8")) if (PROCESSED_DIR / "admin_build_report.json").exists() else {}

    # Sources list flattened to dict list from sources.yaml structure
    sources_active = sy_full.get("sources", [])
    sources_excluded = sy_full.get("excluded_sources", [])
    # field_stats all-null indicator summary for warnings
    all_null_inds = sorted([k for k, v in fstats.items() if not k.endswith("__completeness") and v["nonnull"] == 0])

    bundle = {
        "generated_at": utc_now_iso(),
        "title": "中国文明风格互动地图 · 真实公开数据 Atlas",
        "indicators": iy_full["indicators"],
        "mapping_methods": iy_full["mapping_methods"],
        "missing_policy": iy_full.get("missing_policy"),
        "composites_meta": {k: v for k, v in comp_full.items() if k != "composites"},
        "composites": comp_full["composites"],
        "views": views_full["views"],
        "palettes": views_full["palettes"],
        "city_function_config": city_fn_full,
        "sources": sources_active,
        "excluded_sources": sources_excluded,
        "scope_hk_macao_taiwan_scs": sy_full.get("hk_macao_taiwan_scs_scope"),
        "national_parks_official": np_json,
        "skipped_image_pdfs": skipped,
        "all_null_hex_indicators": all_null_inds,
        "quality_and_method_notes": {
            "indicators_conservation_max_err": {tag: max(d.values()) if d else 0 for tag, d in ind_build_rep.get("conservation_max_rel_err", {}).items()},
            "transport_source_meta": trans_rep.get("source_meta"),
            "worldpop_version_compare": wp_rep.get("worldpop_2020_version_compare"),
            "admin_boundary_unmatched_note": "县级等价视图 2,850 个中 2,847 个匹配到边界，3 个未匹配（350527 金门县、500105 江北区、500112 渝北区）保留边界空几何并说明原因，绝不伪造多边形。",
            "admin_report_counts": adm_build_rep.get("counts"),
            "taiwan_boundary_clean": (json.loads((PROCESSED_DIR / "taiwan_boundary_clean_report.json").read_text(encoding="utf-8")) if (PROCESSED_DIR / "taiwan_boundary_clean_report.json").exists() else None),
        },
    }
    write_json(WEB_DATA_DIR / "meta_bundle.json", bundle)
    LOG.info("meta_bundle.json written (%.2f MB)", (WEB_DATA_DIR / "meta_bundle.json").stat().st_size / 1048576)
    return len(iy_full["indicators"]), len(comp_full["composites"]), len(views_full["views"])


def main():
    t0 = time.time()
    iy = load_yaml(ROOT / "config/indicators.yaml")["indicators"]
    ind_ids = [x["id"] for x in iy]
    comp_full = json.loads((ROOT / "config/composites.json").read_text(encoding="utf-8"))
    civ_ids = [c["id"] for c in comp_full["composites"]]
    civ_comp_ids = [f"{cid}__completeness" for cid in civ_ids]

    index_levels, fstats = build_hex_slices(ind_ids, civ_ids, civ_comp_ids)
    geo_info = build_geo_layers()
    build_admin_tables()
    build_cities()
    city_doc = json.loads((WEB_DATA_DIR / "cities.json").read_text(encoding="utf-8"))
    n_search = build_search_index(city_doc)
    n_ind, n_civ, n_view = build_meta_bundle(fstats)

    # Clean stale pre-existing EPSG:4326 geo json files that are no longer used by front-end to avoid confusion
    # Keep county township original? Remove legacy geo files that had 4326 coordinates to enforce single coordinate convention
    for old_name in ["provinces.geojson", "prefectures.geojson", "counties_all.geojson"]:
        p_old = WEB_DATA_DIR / "geo" / old_name
        if p_old.exists():
            p_old.unlink()
    for sub_old in ["counties", "townships_partial"]:
        p_sub = WEB_DATA_DIR / "geo" / sub_old
        if p_sub.exists():
            shutil.rmtree(p_sub)

    rep = {
        "built_at": utc_now_iso(), "elapsed_s": round(time.time() - t0, 1),
        "n_indicators": n_ind, "n_composites": n_civ, "n_views": n_view,
        "search_index_entries": n_search, "geo_layers": geo_info,
        "hex_levels": {k: {kk: vv for kk, vv in v.items() if kk not in ("tiles", "cols")} for k, v in index_levels.items()},
        "hex_tile_counts": {k: (len(v.get("tiles", {})) if v["mode"] == "tiled" else 1) for k, v in index_levels.items()},
        "cities_count": city_doc["count"],
    }
    write_json(PROCESSED_DIR / "build_web_report.json", rep)
    LOG.info("build_web completed in %.1fs: %s", time.time() - t0, json.dumps(rep, ensure_ascii=False)[:800])


if __name__ == "__main__":
    main()
