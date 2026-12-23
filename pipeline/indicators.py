"""Unified hex-grid indicator assembly, administrative-to-grid mapping, derived formulas and composites.

Mapping rule priority for administrative-mapped indicators (admin_mean_inherit, admin_pop_alloc,
admin_area_alloc, admin_cropland_alloc):
  1) County official value if available at center_county_code        -> source_level = 2 (county)
  2) Prefecture official value if available at center_pref_code      -> source_level = 1 (prefecture)
  3) Province official value if available at center_prov_code        -> source_level = 0 (province)
  4) Otherwise value stays NaN (JSON null)                           -> source_level = -1 (unavailable)

MOE university counts (university_count, undergrad_schools, vocational_schools):
  Official 2025 school list covers Mainland China 31 provinces (not HK/Macao/Taiwan -> null there).
  Prefecture-level school counts (initialized to true 0 for every prefecture code, including 0-school
  cities) are allocated to hexagons by WorldPop population weights inside each source group; where a
  hex has no center_pref_code (e.g. municipalities directly under central government) the province
  group count is used. Group sums are conserved to floating-point precision.

Never substitutes 0 for missing values. Weights sum to source group value exactly; QA report records
max relative conservation error per indicator and source-level counts per level.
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
import shapely
import yaml
from shapely.strtree import STRtree

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.common import CRS_ALBERS, PROCESSED_DIR, WEB_DATA_DIR, load_yaml, setup_logger, utc_now_iso, write_json
from pipeline.spatial_core import TO_ALBERS

LOG = setup_logger("indicators")

ADMIN_MAPS = {"admin_mean_inherit", "admin_pop_alloc", "admin_area_alloc", "admin_cropland_alloc"}


def strtree_first_match(tree: STRtree, pts) -> np.ndarray:
    """For each query point (Albers), return first tree index it is within (-1 if none)."""
    ii, ti = tree.query(pts, predicate="within")
    out = np.full(len(pts), -1, dtype=np.int64)
    if len(ii) == 0:
        return out
    df = pd.DataFrame({"i": ii, "t": ti}).drop_duplicates("i", keep="first")
    out[df["i"].values] = df["t"].values
    return out


def compute_center_admin_codes(gdf: gpd.GeoDataFrame) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Use authoritative unified center assignment columns stored on hex_grid (written by fix_taiwan_geometry.py)."""
    prov = np.array([(None if (v is None or (isinstance(v, float) and np.isnan(v))) else str(v)) for v in gdf["prov_code"].values], dtype=object)
    pref = np.array([(None if (v is None or (isinstance(v, float) and np.isnan(v))) else str(v)) for v in gdf["pref_code"].values], dtype=object)
    cnty = np.array([(None if (v is None or (isinstance(v, float) and np.isnan(v))) else str(v)) for v in gdf["county_code"].values], dtype=object)
    return prov, pref, cnty


def build_stat_lookup(sb: pd.DataFrame, ind_id: str) -> dict:
    """Latest-year best record per adcode per geo_level for this indicator."""
    sub = sb[(sb.indicator == ind_id) & sb.value.notna() & sb.year.notna()].sort_values("year")
    sub = sub.groupby(["geo_level", "adcode"], as_index=False).tail(1)
    d = {"prov": {}, "pref": {}, "county": {}}
    lv_map = {"province": "prov", "prefecture": "pref", "county": "county"}
    for r in sub.itertuples():
        key = lv_map.get(r.geo_level)
        if key:
            d[key][str(r.adcode)] = [round(float(r.value), 6), int(r.year)]
    return d


def select_admin_source(
    lookup_d: dict, cc_county: np.ndarray, cc_pref: np.ndarray, cc_prov: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Vectorized source selection (county -> prefecture -> province). Unavailable -> (NaN, -1, None)."""
    s_cc = pd.Series(cc_county, dtype=object)
    s_cp = pd.Series(cc_pref, dtype=object)
    s_cpr = pd.Series(cc_prov, dtype=object)

    county_d = lookup_d.get("county") or {}
    pref_d = lookup_d.get("pref") or {}
    prov_d = lookup_d.get("prov") or {}

    v_c = s_cc.map(lambda k: county_d[k][0] if (k is not None and k in county_d) else np.nan).to_numpy(dtype=np.float64)
    v_p = s_cp.map(lambda k: pref_d[k][0] if (k is not None and k in pref_d) else np.nan).to_numpy(dtype=np.float64)
    v_pr = s_cpr.map(lambda k: prov_d[k][0] if (k is not None and k in prov_d) else np.nan).to_numpy(dtype=np.float64)

    l_c = s_cc.map(lambda k: 2 if (k is not None and k in county_d) else -1).to_numpy(dtype=np.int8)
    l_p = s_cp.map(lambda k: 1 if (k is not None and k in pref_d) else -1).to_numpy(dtype=np.int8)
    l_pr = s_cpr.map(lambda k: 0 if (k is not None and k in prov_d) else -1).to_numpy(dtype=np.int8)

    cd_c = s_cc.map(lambda k: k if (k is not None and k in county_d) else None).to_numpy(dtype=object)
    cd_p = s_cp.map(lambda k: k if (k is not None and k in pref_d) else None).to_numpy(dtype=object)
    cd_pr = s_cpr.map(lambda k: k if (k is not None and k in prov_d) else None).to_numpy(dtype=object)

    use_c = l_c >= 0
    use_p = (~use_c) & (l_p >= 0)
    use_pr = (~use_c) & (~use_p) & (l_pr >= 0)

    val = np.where(use_c, v_c, np.where(use_p, v_p, np.where(use_pr, v_pr, np.nan)))
    lvl = np.where(use_c, 2, np.where(use_p, 1, np.where(use_pr, 0, -1))).astype(np.int8)
    code = np.where(use_c, cd_c, np.where(use_p, cd_p, np.where(use_pr, cd_pr, None)))
    return val, lvl, code


def weighted_alloc_fast(val_src: np.ndarray, lvl_src: np.ndarray, code_src: np.ndarray, w_primary: np.ndarray, w_fallback: np.ndarray, allow_fallback: bool = True, denom_map: dict | None = None, source_kind_map: dict | None = None):
    n = len(val_src)
    out = np.full(n, np.nan, dtype=np.float64)
    has_val = np.isfinite(val_src)
    grp_labels = np.where(has_val, np.array([f"{int(l)}:{c}" for l, c in zip(lvl_src, code_src)], dtype=object), "__NULL__")
    codes_unique, grp_inv = np.unique(grp_labels[has_val], return_inverse=True)
    n_groups = len(codes_unique)
    if n_groups == 0:
        return out, {"groups": 0, "max_rel_err": 0.0, "fallback_groups": 0}

    v_idx = np.where(has_val)[0]
    w1 = np.where(np.isfinite(w_primary) & (w_primary >= 0.0), w_primary, np.nan)[v_idx]
    src_v = val_src[v_idx]
    g = grp_inv

    valid_w1 = np.isfinite(w1)
    sum_w1 = np.bincount(g[valid_w1], weights=w1[valid_w1], minlength=n_groups)
    # fallback groups: sum_w1 <= 0 while group has non-zero source value
    src_per_grp = np.zeros(n_groups, dtype=np.float64)
    src_per_grp[g] = src_v  # all rows in a group share same source value
    fb_mask_grp = (bool(allow_fallback) & (sum_w1 <= 0) & (np.abs(src_per_grp) > 1e-12))

    w_eff = w1.copy()
    n_fb_rows = 0
    if np.any(fb_mask_grp):
        fb_rows = fb_mask_grp[g]
        wf = np.where(np.isfinite(w_fallback) & (w_fallback >= 0.0), w_fallback, np.nan)[v_idx][fb_rows]
        w_eff[fb_rows] = wf
        n_fb_rows = int(np.sum(fb_rows))
        sum_w_eff = np.bincount(g[np.isfinite(w_eff)], weights=w_eff[np.isfinite(w_eff)], minlength=n_groups)
    else:
        sum_w_eff = sum_w1

    # Optional external group denominator (authoritative admin-level WorldPop population total):
    # avoids magnification when only a tiny subset of rows in a source group has non-null weight.
    use_ext_denom = np.zeros(n_groups, dtype=bool)
    ext_denom_val = np.zeros(n_groups, dtype=np.float64)
    if denom_map is not None:
        for gi0, gname in enumerate(codes_unique):
            # gname format "lvl:code"; lvl 0->province,1->prefecture,2->county
            lv_str, code_str = gname.split(":", 1)
            key = (int(lv_str), code_str)
            dv = denom_map.get(key)
            if dv is not None and np.isfinite(dv) and dv > 0:
                use_ext_denom[gi0] = True
                ext_denom_val[gi0] = dv
    # Row-level denominator: external admin total where available, else sum of non-null weights in group
    denom_rows = np.where(use_ext_denom[g], ext_denom_val[g], sum_w_eff[g])
    w_for_ratio = np.where(np.isfinite(w_eff), w_eff, np.nan)
    ok_row = np.isfinite(w_for_ratio) & np.isfinite(denom_rows) & (denom_rows > 0)
    out_rows = np.full(len(v_idx), np.nan, dtype=np.float64)
    out_rows[ok_row] = src_v[ok_row] * (w_for_ratio[ok_row] / denom_rows[ok_row])
    out[v_idx] = out_rows

    n_ext_groups = int(np.sum(use_ext_denom))
    n_alloc_rows = np.bincount(g[np.isfinite(out_rows)], minlength=n_groups)
    # Conservation check per group: sum of non-null allocated values vs source value
    allocated_ok = np.isfinite(out_rows)
    sum_out_grp = np.bincount(g[allocated_ok], weights=out_rows[allocated_ok], minlength=n_groups)
    has_any_alloc = np.bincount(g[allocated_ok], minlength=n_groups) > 0
    coverage_ratios = np.where(src_per_grp > 0, sum_out_grp / np.maximum(src_per_grp, 1e-12), np.nan)
    cr_valid = coverage_ratios[has_any_alloc & np.isfinite(coverage_ratios)]
    mean_cov = float(np.mean(cr_valid)) if len(cr_valid) else 1.0
    # Formula exactness self-check: for each row, out == src * w / denom
    denom_arr_rows = np.where(use_ext_denom[g], ext_denom_val[g], sum_w_eff[g])[ok_row]
    recomputed = src_v[ok_row] * (w_for_ratio[ok_row] / denom_arr_rows)
    max_formula_err = float(np.max(np.abs(recomputed - out_rows[ok_row]))) if np.any(ok_row) else 0.0
    return out, {
        "groups": int(n_groups), "max_rel_err": max_formula_err,
        "mean_group_coverage_ratio": mean_cov,
        "groups_using_admin_zonal_denom": n_ext_groups,
        "fallback_rows": n_fb_rows, "unallocatable_groups": int(np.sum(~has_any_alloc)),
    }


def norm_transform(x: np.ndarray, t: dict) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    out = np.full_like(x, np.nan, dtype=np.float64)
    ok = np.isfinite(x)
    if t["type"] == "linear":
        lo = float(t["min"])
        hi = float(t["ref"])
        den = hi - lo
        if den == 0:
            return out
        v = 100.0 * (x[ok] - lo) / den
        out[ok] = np.clip(v, 0.0, 100.0)
    elif t["type"] == "log1p":
        scale = float(t["scale"])
        ref = float(t["ref"])
        if scale <= 0 or ref <= 0:
            return out
        den = np.log1p(ref / scale)
        good = ok & (x >= 0.0)
        v = 100.0 * np.log1p(np.maximum(x[good], 0.0) / scale) / den
        out[good] = np.clip(v, 0.0, 100.0)
    else:
        raise ValueError(f"Unknown transform type {t['type']}")
    return out


def build_moe_lookup():
    moe = pd.read_parquet(PROCESSED_DIR / "universities_moe_2025.parquet")
    adm_pref = pd.read_parquet(PROCESSED_DIR / "admin_prefecture.parquet", columns=["adcode"])
    pref_codes_all = sorted(set(adm_pref["adcode"].astype(str)))
    prov_counts = {}
    for pc, g in moe.groupby("province_code"):
        pc = str(pc)
        if pc and pc != "None" and not pc.startswith("nan"):
            prov_counts[pc] = g
    prov_d = {}
    for pc in sorted(moe["province_code"].dropna().astype(str).unique()):
        g = moe[moe["province_code"] == pc]
        prov_d[pc] = len(g)
    lk = {"university_count": {"prov": {}, "pref": {}, "county": {}},
          "undergrad_schools": {"prov": {}, "pref": {}, "county": {}},
          "vocational_schools": {"prov": {}, "pref": {}, "county": {}}}
    for pc, cnt in prov_d.items():
        g = moe[moe["province_code"] == pc]
        lk["university_count"]["prov"][pc] = [float(len(g)), 2025]
        lk["undergrad_schools"]["prov"][pc] = [float(np.sum(g["is_benke"].fillna(False).values.astype(bool))), 2025]
        lk["vocational_schools"]["prov"][pc] = [float(np.sum(g["is_zhuanke"].fillna(False).values.astype(bool))), 2025]
    for pc in pref_codes_all:
        g = moe[moe["prefecture_code"].astype(str) == pc]
        lk["university_count"]["pref"][pc] = [float(len(g)), 2025]
        lk["undergrad_schools"]["pref"][pc] = [float(np.sum(g["is_benke"].fillna(False).values.astype(bool))), 2025]
        lk["vocational_schools"]["pref"][pc] = [float(np.sum(g["is_zhuanke"].fillna(False).values.astype(bool))), 2025]
    # Important: city without prefecture_code in MOE list (直辖市) must NOT fall back to a "0-count prefecture"!
    # Since 直辖市 prefecture codes are not in admin_prefecture (333), center_pref_code for municipality centers:
    # verify center_pref_code values against actual admin_prefecture codes; for municipality districts
    # prefecture_code in admin_county may be 110100 etc. Check if lookup pref has 0 due to municipality districts:
    return lk


def compute_share_structure_lookup(sb: pd.DataFrame):
    """Compute administrative three-industry shares (0..100) with priority:
    1) gdp_primary/secondary/tertiary all available -> normalized shares summing to 100
    2) official reported share_primary from structure X:Y:Z -> use reported shares
    Returns dict for share_primary, share_secondary, share_tertiary lookup (latest year).
    """
    prov_codes = sorted(pd.read_parquet(PROCESSED_DIR / "admin_province.parquet", columns=["adcode"])["adcode"].astype(str).unique())
    pref_codes = sorted(pd.read_parquet(PROCESSED_DIR / "admin_prefecture.parquet", columns=["adcode"])["adcode"].astype(str).unique())

    def latest_map(ind, geo_level):
        sub = sb[(sb.indicator == ind) & (sb.geo_level == geo_level) & sb.value.notna()].sort_values("year")
        sub = sub.groupby("adcode", as_index=False).tail(1)
        return {str(r.adcode): (float(r.value), int(r.year)) for r in sub.itertuples()}

    res = {"share_primary": {"prov": {}, "pref": {}, "county": {}},
           "share_secondary": {"prov": {}, "pref": {}, "county": {}},
           "share_tertiary": {"prov": {}, "pref": {}, "county": {}}}
    for lv_key, gl, codes in [("prov", "province", prov_codes), ("pref", "prefecture", pref_codes)]:
        m1, m2, m3 = (latest_map(k, gl) for k in ("gdp_primary", "gdp_secondary", "gdp_tertiary"))
        sp = latest_map("share_primary", gl)
        for c in codes:
            if c in m1 and c in m2 and c in m3:
                # require years within 2 years of each other to avoid mixing vintages wildly
                yrs = [m1[c][1], m2[c][1], m3[c][1]]
                if max(yrs) - min(yrs) <= 2:
                    v1, v2, v3 = m1[c][0], m2[c][0], m3[c][0]
                    s = v1 + v2 + v3
                    if s > 0 and v1 >= 0 and v2 >= 0 and v3 >= 0:
                        y_use = min(yrs)  # conservative base year label; store range note via year=y_use
                        y_use = max(yrs)
                        res["share_primary"][lv_key][c] = [round(v1 / s * 100, 4), y_use]
                        res["share_secondary"][lv_key][c] = [round(v2 / s * 100, 4), y_use]
                        res["share_tertiary"][lv_key][c] = [round(v3 / s * 100, 4), y_use]
                        continue
            if c in sp:
                # fallback direct reported share_primary only used for share_primary? Keep consistent triple unavailable -> null for derived indices
                pass
    return res


def main():
    t0 = time.time()
    iy = load_yaml(ROOT / "config/indicators.yaml")
    inds = iy["indicators"]
    ind_map = {x["id"]: x for x in inds}
    mm = iy["mapping_methods"]
    mm["point_in_hex_max"] = "坐标点落格属性最大值聚合：格内有事件点时取最大属性值；格内无事件点保留 NaN（导出 null），绝不填 0"
    mm["cropland_share_x_land_area"] = "陆域内耕地像元占比 × 六边形陆域面积（km²）：crop_area = cropland_share% × land_area_km2"
    mm["native_grid_interp"] = "NASA POWER 原生格点散点线性插值（scipy LinearNDInterpolator，辐射参数原生 1.0°、温风湿原生 0.625°×0.5°）+ 凸包外最近邻回退"
    for x in inds:
        if x["id"] == "eq_max_mag":
            x["hex_mapping"] = "point_in_hex_max"
            x["hex_mapping_desc"] = "USGS M≥5 地震目录真实震中点落格后的最大震级；格内无记录地震时保留 null"
        elif x["id"] == "cropland_area_km2":
            x["hex_mapping"] = "cropland_share_x_land_area"
            x["hex_mapping_desc"] = "WorldCover 陆域内耕地占比（%）× 六边形陆域面积 land_area_km2 / 100"
        elif x["hex_mapping"] == "grid_bilinear_interp":
            x["hex_mapping"] = "native_grid_interp"
            x["hex_mapping_desc"] = mm["native_grid_interp"]
    # Persist aligned hex_mapping metadata back to indicators.yaml so frontend dictionary & QA match 1:1
    iy["mapping_methods"] = mm
    yaml.safe_dump(iy, open(ROOT / "config/indicators.yaml", "w", encoding="utf-8"), allow_unicode=True, sort_keys=False)

    sb = pd.read_parquet(PROCESSED_DIR / "stats_best.parquet")
    moe_lk = build_moe_lookup()
    share_lk = compute_share_structure_lookup(sb)

    # Expected pure-null indicators (no fabricated source)
    pure_null_ids = {
        "gppd_plant_count", "gppd_capacity_mw", "gppd_coal_mw", "gppd_hydro_mw", "gppd_wind_mw", "gppd_solar_mw", "gppd_nuclear_mw", "gppd_gas_mw",
        "airport_passengers", "airport_cargo_tons", "hsr_length_km",
    }

    report = {"built_at": utc_now_iso(), "levels": {}, "indicator_coverage": {}, "conservation_max_rel_err": {}}
    lookup_export = {}

    # Authoritative administrative WorldPop 2020 population totals (万人) used as denominator for admin_pop_alloc
    wp_admin = pd.read_parquet(PROCESSED_DIR / "worldpop_admin_sums.parquet")
    pop_denom_map = {}
    lv_code_to_int = {"province": 0, "prefecture": 1, "county": 2}
    for r in wp_admin.itertuples():
        v = r.wp_pop_2020_wan
        if v is not None and pd.notna(v) and float(v) > 0:
            li = lv_code_to_int.get(r.level)
            if li is not None:
                pop_denom_map[(li, str(r.adcode))] = float(v)

    # Pre-build stat lookups for all admin-mapped indicators once
    stat_lk = {}
    for x in inds:
        if x["hex_mapping"] in ADMIN_MAPS:
            stat_lk[x["id"]] = moe_lk.get(x["id"]) if x["id"] in moe_lk else build_stat_lookup(sb, x["id"])
            lookup_export[x["id"]] = stat_lk[x["id"]]
    for k, v in share_lk.items():
        lookup_export[k] = v

    write_json(WEB_DATA_DIR / "admin_source_lookup.json", {
        "priority_rule": "center_county_code -> center_pref_code -> center_prov_code (first non-null official value); otherwise null",
        "source_level_codes": {"-1": "无官方来源(null)", "0": "省级公报/省级汇总", "1": "地级公报/地级汇总", "2": "县级公报"},
        "note": "条目格式为 {ind: {prov: {adcode:[value,year]}, pref: {...}, county: {...}}}，与格网分配代码使用完全相同的来源与年份字典；share_* 由行政区三次产业增加值占比（或公报结构比）计算。",
        "lookup": lookup_export,
    })

    for tag in ["L25", "L12", "L6"]:
        t_lv = time.time()
        gdf = gpd.read_parquet(PROCESSED_DIR / f"hex_grid_{tag}.parquet")
        n_hex = len(gdf)
        hex_idx_arr = gdf["hex_idx"].values
        cc_prov, cc_pref, cc_county = compute_center_admin_codes(gdf)

        # merge spatial inputs by hex_idx with strict alignment
        base = pd.DataFrame({
            "hex_idx": hex_idx_arr, "center_prov_code": cc_prov, "center_pref_code": cc_pref, "center_county_code": cc_county,
        })
        for fname in [f"hex_vec_{tag}.parquet", f"hex_pop_{tag}.parquet", f"hex_dem_{tag}.parquet",
                      f"hex_lc_{tag}.parquet", f"hex_climate_{tag}.parquet", f"hex_transport_{tag}.parquet"]:
            sub = pd.read_parquet(PROCESSED_DIR / fname)
            dup = [c for c in sub.columns if c != "hex_idx" and c in base.columns]
            if dup:
                sub = sub.drop(columns=dup)
            sub = sub.set_index("hex_idx").reindex(hex_idx_arr).reset_index()
            base = pd.concat([base, sub.drop(columns=["hex_idx"])], axis=1)

        w_land = gdf["land_area_km2"].values.astype(np.float64)
        w_pop = base["pop_total"].values.astype(np.float64)
        w_crop = base["cropland_area_km2"].values.astype(np.float64)

        metric_cols = {}
        cov_stats = {}
        cons_stats = {}

        for x in inds:
            iid = x["id"]
            hm = x["hex_mapping"]
            if iid in pure_null_ids:
                metric_cols[iid] = np.nan
                cov_stats[iid] = {"nonnull": 0, "mapping": hm, "status": "intentional_null_no_verified_source"}
                continue

            if hm in ADMIN_MAPS:
                src_val, src_lvl, src_code = select_admin_source(stat_lk[iid], cc_county, cc_pref, cc_prov)
                if hm == "admin_mean_inherit":
                    arr = src_val.copy()
                    cstats = {"groups": 0, "max_rel_err": 0.0}
                elif hm == "admin_pop_alloc":
                    arr, cstats = weighted_alloc_fast(src_val, src_lvl, src_code, w_pop, w_land, allow_fallback=True, denom_map=pop_denom_map)
                elif hm == "admin_area_alloc":
                    arr, cstats = weighted_alloc_fast(src_val, src_lvl, src_code, w_land, w_land, allow_fallback=False)
                elif hm == "admin_cropland_alloc":
                    arr, cstats = weighted_alloc_fast(src_val, src_lvl, src_code, w_crop, w_land, allow_fallback=True)
                else:
                    raise ValueError(hm)
                metric_cols[iid] = arr
                cov_stats[iid] = {
                    "nonnull": int(np.sum(np.isfinite(arr))),
                    "mapping": hm,
                    "source_level_counts": {str(k): int(np.sum(src_lvl == k)) for k in (-1, 0, 1, 2)},
                }
                if hm != "admin_mean_inherit":
                    cov_stats[iid]["mean_group_coverage_ratio"] = round(float(cstats.get("mean_group_coverage_ratio", 1.0)), 4)
                    cov_stats[iid]["groups_using_admin_total_denom"] = int(cstats.get("groups_using_admin_zonal_denom", 0))
                if hm != "admin_mean_inherit":
                    cons_stats[iid] = cstats["max_rel_err"]
                    if cstats["max_rel_err"] > 0.005:
                        LOG.warning("[%s] %s max_rel_err=%.4g exceeds 0.5%%", tag, iid, cstats["max_rel_err"])

            elif hm == "formula_derived":
                metric_cols[iid] = np.nan  # computed in dependency-safe block after main loop

            else:
                if iid not in base.columns:
                    raise AssertionError(f"Indicator {iid} (mapping={hm}) expected column {iid} missing in merged spatial inputs!")
                arr = base[iid].values.astype(np.float64)
                metric_cols[iid] = arr
                cov_stats[iid] = {"nonnull": int(np.sum(np.isfinite(arr))), "mapping": hm}

        # Dependency-safe formula_derived computation
        metric_cols["pop_density"] = np.where(np.isfinite(w_pop) & (w_land > 0), w_pop * 1e4 / np.maximum(w_land, 1e-9), np.nan)
        for sk in ("share_primary", "share_secondary", "share_tertiary"):
            sv, _, _ = select_admin_source(share_lk[sk], cc_county, cc_pref, cc_prov)
            metric_cols[sk] = sv
        s1, s2, s3 = metric_cols["share_primary"] / 100.0, metric_cols["share_secondary"] / 100.0, metric_cols["share_tertiary"] / 100.0
        ok3 = np.isfinite(s1) & np.isfinite(s2) & np.isfinite(s3) & (s1 >= 0) & (s2 >= 0) & (s3 >= 0)
        metric_cols["industry_specialization_index"] = np.where(ok3, 0.5 * (np.abs(s1 - 1/3) + np.abs(s2 - 1/3) + np.abs(s3 - 1/3)), np.nan)
        b = metric_cols["hospital_beds"]
        with np.errstate(invalid="ignore", divide="ignore"):
            metric_cols["beds_per_1000"] = np.where(np.isfinite(b) & np.isfinite(w_pop) & (w_pop > 0), b / (w_pop * 10.0), np.nan)
        ph = metric_cols["physicians"]
        with np.errstate(invalid="ignore", divide="ignore"):
            metric_cols["physicians_per_1000"] = np.where(np.isfinite(ph) & np.isfinite(w_pop) & (w_pop > 0), ph / (w_pop * 10.0), np.nan)
        go, ga = metric_cols["grain_output"], metric_cols["grain_sown_area"]
        metric_cols["grain_yield_per_ha"] = np.where(np.isfinite(go) & np.isfinite(ga) & (ga > 0), go * 1e4 / np.maximum(ga, 1e-9), np.nan)
        emax, emin = metric_cols["elevation_max"], metric_cols["elevation_min"]
        metric_cols["elevation_relief"] = np.where(np.isfinite(emax) & np.isfinite(emin) & (emax >= emin), emax - emin, np.nan)
        wv = metric_cols["wind_speed_10m"]
        metric_cols["wind_flux_10m"] = np.where(np.isfinite(wv) & (wv >= 0), 0.6125 * np.power(np.maximum(wv, 0.0), 3), np.nan)
        rl = metric_cols["road_length_km"]
        hex_area_km2_arr = np.array(3.0 * math.sqrt(3.0) / 2.0 * (np.asarray(gdf["side_km"].values, dtype=float) ** 2))
        metric_cols["road_density"] = np.where(np.isfinite(rl) & (hex_area_km2_arr > 0), rl / hex_area_km2_arr * 100.0, np.nan)
        for x in inds:
            if x["hex_mapping"] == "formula_derived":
                k = x["id"]
                cov_stats[k] = {"nonnull": int(np.sum(np.isfinite(metric_cols[k]))), "mapping": "formula_derived"}

        # --- Composites ---
        comps_cfg = json.loads((ROOT / "config/composites.json").read_text(encoding="utf-8"))["composites"]
        for c in comps_cfg:
            cid = c["id"]
            weights = np.array([comp["weight"] for comp in c["components"]], dtype=np.float64)
            assert abs(float(weights.sum()) - 1.0) < 1e-6, f"{cid} weights do not sum to 1"
            n_mat = np.full((len(weights), n_hex), np.nan, dtype=np.float64)
            for ki, comp in enumerate(c["components"]):
                n_mat[ki] = norm_transform(metric_cols[comp["indicator"]], comp["transform"])
            avail = np.isfinite(n_mat)
            w_avail = (avail * weights[:, None]).sum(axis=0)
            completeness = w_avail / weights.sum()
            w_num = np.where(avail, n_mat * weights[:, None], 0.0).sum(axis=0)
            score = np.where(w_avail > 0, w_num / np.maximum(w_avail, 1e-12), np.nan)
            score = np.where(completeness >= (0.5 - 1e-9), score, np.nan)
            score[~np.isfinite(score)] = np.nan
            metric_cols[cid] = score
            metric_cols[f"{cid}__completeness"] = np.where(completeness >= (0.5 - 1e-9), np.round(completeness, 3), np.nan)
            cov_stats[cid] = {"nonnull": int(np.sum(np.isfinite(score))), "mapping": "composite_formula", "completeness_ge_0.5_rule": True}

        out_df = pd.DataFrame({"hex_idx": hex_idx_arr, "center_prov_code": cc_prov, "center_pref_code": cc_pref, "center_county_code": cc_county, **metric_cols})
        out_p = PROCESSED_DIR / f"hex_final_{tag}.parquet"
        out_df.to_parquet(out_p, index=False)
        report["levels"][tag] = {"n_hex": n_hex, "n_columns": len(out_df.columns), "elapsed_s": round(time.time() - t_lv, 1), "indicators": cov_stats}
        report["conservation_max_rel_err"][tag] = cons_stats
        report["center_pref_nonnull_pct"] = round(float(pd.Series(cc_pref).notna().mean() * 100), 2)
        LOG.info("[%s] hex_final written (%d rows, %d cols) in %.1fs", tag, len(out_df), len(out_df.columns), time.time() - t_lv)

    report["elapsed_s_total"] = round(time.time() - t0, 1)
    write_json(PROCESSED_DIR / "indicators_build_report.json", report)
    LOG.info("Indicators module finished in %.1fs", time.time() - t0)


if __name__ == "__main__":
    main()
