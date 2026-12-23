"""WorldPop 1km population zonal sums (hex L25/L12/L6 and province/prefecture/county polygons) and
NASA POWER 2001-2024 monthly climate gridding + bilinear interpolation to hex centers.

Local-only script (reads cached raw GeoTIFF and NASA POWER GeoJSON files). Never substitutes 0 for
missing coverage: hexagons where valid (non-nodata) raster pixels cover <50% of pixels in the hex
footprint (or 0 valid pixels, or center belongs to HK/Macao/Taiwan which WorldPop CHN does not cover)
receive NaN population, explicitly flagged.
"""
from __future__ import annotations

import calendar
import json
import re
import sys
import time
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.features import rasterize

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.common import PROCESSED_DIR, RAW_DIR, setup_logger, utc_now_iso, write_json

LOG = setup_logger("pop_climate")

WP_FILES = {
    "pop_total": ("chn_ppp_2020_1km_Aggregated.tif", 2020),
    "pop_raster_persons": ("chn_ppp_2020_1km_Aggregated.tif", 2020),
    "pop_total_2000": ("chn_ppp_2000_1km_Aggregated.tif", 2000),
    "pop_total_2010": ("chn_ppp_2010_1km_Aggregated.tif", 2010),
    "pop_total_2020": ("chn_ppp_2020_1km_Aggregated.tif", 2020),
    "pop_total_2024": ("R2024B_2024_unconstrained_chn_pop_2024_UC_1km_R2024B_UA_v1.tif", 2024),
}

NASA_PARAMS = ["T2M", "PRECTOTCORR", "ALLSKY_SFC_SW_DWN", "WS10M"]
NASA_UNIT_CONVERT = {
    "T2M": {"C": (1.0, 0.0), "°C": (1.0, 0.0), "K": (1.0, -273.15)},
    "PRECTOTCORR": {"mm/day": (1.0, 0.0)},
    "ALLSKY_SFC_SW_DWN": {"MJ/m^2/day": (1.0 / 3.6, 0.0), "kW-hr/m^2/day": (1.0, 0.0)},
    "WS10M": {"m/s": (1.0, 0.0)},
}
NASA_TARGET_UNIT = {
    "T2M": "°C",
    "PRECTOTCORR": "mm (由 mm/day × 当月天数求和)",
    "ALLSKY_SFC_SW_DWN": "kWh/m²/day (由 MJ/m²/day ÷ 3.6 换算)",
    "WS10M": "m/s",
}


def raster_hex_sums(arr, valid, shape, tr, crs, gdf):
    g_4326 = gdf.to_crs(crs) if gdf.crs != crs else gdf
    shapes = [(geom, i) for i, geom in enumerate(g_4326.geometry.values) if geom is not None and not geom.is_empty]
    idx = rasterize(shapes, out_shape=shape, transform=tr, fill=-1, dtype="int32", all_touched=False)
    n = len(gdf)
    n_px_grid = np.bincount(idx[idx >= 0], minlength=n)
    both = valid & (idx >= 0)
    n_px_valid = np.bincount(idx[both], minlength=n)
    psum = np.bincount(idx[both], weights=arr[both], minlength=n)
    frac = np.where(n_px_grid > 0, n_px_valid / np.maximum(n_px_grid, 1), 0.0)
    return psum, n_px_valid, n_px_grid, frac


def compute_worldpop():
    t0 = time.time()
    wp_dir = RAW_DIR / "worldpop"
    hex_levels = {tag: gpd.read_parquet(PROCESSED_DIR / f"hex_grid_{tag}.parquet") for tag in ["L25", "L12", "L6"]}

    admin_sets = {}
    for level_name, fname in [
        ("province", "admin_province.parquet"),
        ("prefecture", "admin_prefecture.parquet"),
        ("county", "admin_county.parquet"),
    ]:
        g = gpd.read_parquet(PROCESSED_DIR / fname, columns=["adcode", "name", "geometry"])
        g = g[g.geometry.notna() & ~g.geometry.is_empty].reset_index(drop=True)
        admin_sets[level_name] = g

    admin_sums_by_year = {}
    admin_meta_by_year = {}
    per_tag_parts = {tag: {} for tag in hex_levels}
    frac_saved = {}
    hk_saved = {}
    report = {
        "hex": {},
        "coverage_rule": "有效(非nodata且>=0)像元数 / 格落在栅格矩形范围内的像元数 >= 0.5 且有效像元数>0，否则人口为NaN(null)；中心归属台港澳(710000/810000/820000)的格人口强制为null（实测WorldPop CHN栅格在台北/香港/澳门陆地为nodata -99999）",
        "source_rasters": {},
    }

    for fname in sorted(set(v[0] for v in WP_FILES.values())):
        with rasterio.open(wp_dir / fname) as ds:
            arr = ds.read(1).astype(np.float64)
            nodata = ds.nodata
            tr = ds.transform
            shape = ds.shape
            crs = ds.crs
        valid = np.isfinite(arr) & (arr != nodata) & (arr >= 0) if nodata is not None else (np.isfinite(arr) & (arr >= 0))
        report["source_rasters"][fname] = {
            "global_valid_px_count": int(np.sum(valid)),
            "global_valid_px_pop_sum_persons": float(np.sum(arr[valid])),
            "nodata": nodata,
            "bounds_wgs84": [tr.c, tr.f + shape[0] * tr.e, tr.c + shape[1] * tr.a, tr.f],
        }

        # Admin zonal sums for all 4 periods (needed for multi-year admin population comparison & QA)
        for lv, g in admin_sets.items():
            psum, n_val_px, n_tot_px, frac = raster_hex_sums(arr, valid, shape, tr, crs, g)
            # Admin polygon sea margins: n_tot_px only counts pixels inside raster extent, not open sea outside grid.
            # Use valid pixel presence and >=0.5 valid fraction within grid footprint.
            usable = (n_val_px > 0) & (frac >= 0.5)
            pop_persons = np.where(usable, psum, np.nan)
            admin_sums_by_year.setdefault(lv, {})[fname] = pop_persons
            if fname == "chn_ppp_2020_1km_Aggregated.tif":
                admin_meta_by_year[lv] = (frac, n_val_px, n_tot_px, psum)

        for tag, gdf in hex_levels.items():
            psum, n_val_px, n_px_grid, frac = raster_hex_sums(arr, valid, shape, tr, crs, gdf)
            prov = gdf["prov_code"].fillna("").astype(str).values
            hk_mt_tw = np.isin(prov, ["710000", "810000", "820000"])
            usable = (n_val_px > 0) & (frac >= 0.5) & (~hk_mt_tw)
            for k, (fn, _) in WP_FILES.items():
                if fn != fname:
                    continue
                scale = 1.0 if k == "pop_raster_persons" else 1e-4
                per_tag_parts[tag][k] = np.where(usable, psum * scale, np.nan)
            frac_saved[tag] = frac
            hk_saved[tag] = hk_mt_tw.astype(int)

    for tag in hex_levels:
        d = {
            "hex_idx": hex_levels[tag]["hex_idx"].values,
            "pop_valid_px_frac": frac_saved[tag],
            "pop_is_hk_mt_tw_center": hk_saved[tag],
        }
        d.update(per_tag_parts[tag])
        pd.DataFrame(d).to_parquet(PROCESSED_DIR / f"hex_pop_{tag}.parquet", index=False)
        LOG.info(
            "[%s] pop_total nonnull: %d / %d (HK/MT/TW center forced null: %d; partial coverage <0.5 null: %d)",
            tag, int(np.isfinite(d["pop_total"]).sum()), len(d["hex_idx"]),
            int(hk_saved[tag].sum()), int(np.sum((frac_saved[tag] < 0.5) & (hk_saved[tag] == 0))),
        )

    # Build tidy admin WorldPop table with multiple periods
    period_cols = {
        "chn_ppp_2000_1km_Aggregated.tif": "pop_2000",
        "chn_ppp_2010_1km_Aggregated.tif": "pop_2010",
        "chn_ppp_2020_1km_Aggregated.tif": "pop_2020",
        "R2024B_2024_unconstrained_chn_pop_2024_UC_1km_R2024B_UA_v1.tif": "pop_2024",
    }
    rows_flat = []
    for lv, g in admin_sets.items():
        frac, n_val_px, n_tot_px, psum = admin_meta_by_year[lv]
        for i, row in g.iterrows():
            rec = {
                "adcode": str(row["adcode"]), "name": row["name"], "level": lv,
                "wp_valid_px": int(n_val_px[i]), "wp_px_in_grid_extent": int(n_tot_px[i]),
                "wp_valid_px_frac": round(float(frac[i]), 4),
                "wp_raw_sum_persons_in_valid_px": float(psum[i]),
            }
            for fn, col in period_cols.items():
                v = admin_sums_by_year[lv][fn][i]
                rec[f"wp_{col}_persons"] = float(v) if np.isfinite(v) else None
                rec[f"wp_{col}_wan"] = float(v / 1e4) if np.isfinite(v) else None
            rows_flat.append(rec)
    pd.DataFrame(rows_flat).to_parquet(PROCESSED_DIR / "worldpop_admin_sums.parquet", index=False)

    with rasterio.open(wp_dir / "R2024B_2020_unconstrained_chn_pop_2020_UC_1km_R2024B_UA_v1.tif") as ds:
        a2 = ds.read(1).astype(np.float64)
        nd2 = ds.nodata
        s2 = float(np.sum(a2[np.isfinite(a2) & (a2 != nd2) & (a2 >= 0)]))
    report["worldpop_2020_version_compare"] = {
        "chn_ppp_2020_valid_sum_persons": report["source_rasters"]["chn_ppp_2020_1km_Aggregated.tif"]["global_valid_px_pop_sum_persons"],
        "R2024B_2020_UC_UA_valid_sum_persons": s2,
        "note": "有效像元合计差异反映模型版本与空间约束不同；格网默认人口用 chn_ppp_2020 与七普同年份对照。",
    }
    # Check provincial WorldPop vs official census 2020
    sb = pd.read_parquet(PROCESSED_DIR / "stats_best.parquet")
    cen = sb[(sb.indicator == "pop_census_official") & (sb.year == 2020) & (sb.geo_level == "province")]
    cen_map = dict(zip(cen["adcode"].astype(str), cen["value"].astype(float)))
    prov_cmp = []
    prov_rows = [r for r in rows_flat if r["level"] == "province"]
    for r in prov_rows:
        c_val = cen_map.get(r["adcode"])
        wp_wan = r["wp_pop_2020_wan"]
        if c_val and wp_wan:
            prov_cmp.append({"adcode": r["adcode"], "name": r["name"], "wp_2020_wan": round(wp_wan, 2), "census_2020_wan": round(c_val, 2), "wp_to_census_ratio": round(wp_wan / c_val, 4)})
    report["province_wp_vs_census_2020"] = sorted(prov_cmp, key=lambda x: x["wp_to_census_ratio"])
    report["elapsed_s"] = round(time.time() - t0, 1)
    write_json(PROCESSED_DIR / "worldpop_report.json", report)
    LOG.info("WorldPop processing completed in %.1fs", time.time() - t0)
    return report


def load_nasa_points(param: str):
    pat = re.compile(rf"monthly_2001_2024_{re.escape(param)}_lon\d+_\d+\.json$")
    files = sorted(f for f in (RAW_DIR / "nasa_power").glob("*.json") if pat.match(f.name))
    assert len(files) == 28, f"Expected 28 monthly files for {param}, found {len(files)}"
    recs = {}
    units_seen = set()
    months = [f"{y}{m:02d}" for y in range(2001, 2025) for m in range(1, 13)]
    m_index = {k: i for i, k in enumerate(months)}
    for f in files:
        j = json.loads(f.read_text())
        u = j["parameters"][param]["units"]
        units_seen.add(u)
        factor, offset = NASA_UNIT_CONVERT[param][u]
        fill = float(j["header"].get("fill_value", -999.0))
        for feat in j["features"]:
            lon, lat = feat["geometry"]["coordinates"][:2]
            key = (round(float(lon), 4), round(float(lat), 4))
            vals = feat["properties"]["parameter"][param]
            for k, v in vals.items():
                if v is None or v <= fill + 1.0 or v < -900:
                    continue
                mi = m_index.get(k)
                if mi is None:
                    continue
                vv = float(v) * factor + offset
                recs.setdefault(key, {})[mi] = vv
    LOG.info("NASA %s: %d unique grid nodes from %d files, units=%s -> %s", param, len(recs), len(files), units_seen, NASA_TARGET_UNIT[param])
    return recs, sorted(units_seen)


def build_scipy_interpolators(recs_by_param):
    from scipy.interpolate import LinearNDInterpolator, NearestNDInterpolator
    interp = {}
    for param in NASA_PARAMS:
        recs = recs_by_param[param]
        pts = np.array(list(recs.keys()), dtype=np.float64)
        # collect monthly matrix (N, 288) and mean annual & annual series per point
        n_months = 288
        m_arr = np.full((len(pts), n_months), np.nan, dtype=np.float64)
        for i, k in enumerate(recs):
            for mi, v in recs[k].items():
                m_arr[i, mi] = v
        days_m = np.array([calendar.monthrange(int(m[:4]), int(m[4:6]))[1] for m in [f"{y}{mo:02d}" for y in range(2001, 2025) for mo in range(1, 13)]], dtype=np.float64)
        annual_m = np.full((len(pts), 24), np.nan, dtype=np.float64)
        for yi in range(24):
            sl = slice(yi * 12, (yi + 1) * 12)
            d = days_m[sl]
            v = m_arr[:, sl]
            ok = np.isfinite(v)
            nok = ok.sum(axis=1)
            if param == "PRECTOTCORR":
                psum = np.where(ok, v * d[None, :], 0.0).sum(axis=1)
                annual_m[:, yi] = np.where(nok == 12, psum, np.nan)
            else:
                wsum = np.where(ok, v * d[None, :], 0.0).sum(axis=1)
                dw = np.where(ok, np.broadcast_to(d[None, :], v.shape), 0.0).sum(axis=1)
                annual_m[:, yi] = np.where(nok >= 11, wsum / np.maximum(dw, 1e-9), np.nan)
        okm = np.isfinite(annual_m)
        nokm = okm.sum(axis=1)
        mean_ann = np.where(nokm >= 18, np.nansum(annual_m, axis=1) / np.maximum(nokm, 1), np.nan)

        def make_pair(vals_1d):
            good = np.isfinite(vals_1d)
            lin = LinearNDInterpolator(pts[good], vals_1d[good]) if np.sum(good) >= 3 else None
            near = NearestNDInterpolator(pts[good], vals_1d[good]) if np.sum(good) >= 1 else None
            return lin, near

        interp[param] = {
            "mean": make_pair(mean_ann),
            "annual": {y: make_pair(annual_m[:, y - 2001]) for y in range(2001, 2025)},
            "units_native_n_nodes": len(pts),
            "native_lon_spacing_approx": round(float(np.median(np.diff(sorted(set(pts[:, 0]))))), 4),
            "native_lat_spacing_approx": round(float(np.median(np.diff(sorted(set(pts[:, 1]))))), 4),
        }
    return interp


def apply_interp(pair, lons_q, lats_q):
    lin, near = pair
    q = np.column_stack([lons_q, lats_q])
    out = lin(q).astype(np.float64) if lin is not None else np.full(len(q), np.nan)
    bad = ~np.isfinite(out)
    if np.any(bad) and near is not None:
        out[bad] = near(q[bad])
    return out


def compute_climate():
    t0 = time.time()
    recs = {p: load_nasa_points(p)[0] for p in NASA_PARAMS}
    interp = build_scipy_interpolators(recs)

    trend_years = [2001, 2005, 2010, 2015, 2020, 2023, 2024]
    for tag in ["L25", "L12", "L6"]:
        gdf = pd.read_parquet(PROCESSED_DIR / f"hex_grid_{tag}.parquet", columns=["hex_idx", "lon", "lat"])
        lons_q = gdf["lon"].values.astype(float)
        lats_q = gdf["lat"].values.astype(float)
        df = pd.DataFrame({"hex_idx": gdf["hex_idx"].values})
        df["temp_annual"] = apply_interp(interp["T2M"]["mean"], lons_q, lats_q)
        df["precip_annual"] = apply_interp(interp["PRECTOTCORR"]["mean"], lons_q, lats_q)
        df["solar_radiation"] = apply_interp(interp["ALLSKY_SFC_SW_DWN"]["mean"], lons_q, lats_q)
        df["wind_speed_10m"] = apply_interp(interp["WS10M"]["mean"], lons_q, lats_q)
        df.to_parquet(PROCESSED_DIR / f"hex_climate_{tag}.parquet", index=False)

        ds_df = pd.DataFrame({"hex_idx": gdf["hex_idx"].values})
        for y in trend_years:
            ds_df[f"temp_{y}"] = apply_interp(interp["T2M"]["annual"][y], lons_q, lats_q)
            ds_df[f"precip_{y}"] = apply_interp(interp["PRECTOTCORR"]["annual"][y], lons_q, lats_q)
        ds_df.to_parquet(PROCESSED_DIR / f"hex_climate_series_{tag}.parquet", index=False)
        LOG.info("[%s] climate nonnull temp/precip/solar/wind: %s", tag, [int(np.isfinite(df[c]).sum()) for c in ["temp_annual", "precip_annual", "solar_radiation", "wind_speed_10m"]])

    write_json(PROCESSED_DIR / "nasa_climate_report.json", {
        "built_at": utc_now_iso(),
        "period": "2001–2024 (24 years, monthly values aggregated to annual then multi-year mean)",
        "elapsed_s": round(time.time() - t0, 1),
        "unit_conversions": {p: NASA_TARGET_UNIT[p] for p in NASA_PARAMS},
        "fill_value_policy": "header.fill_value (-999.0) and values < -900 removed as NaN before interpolation; >=11 valid months required for annual mean temperature/solar/wind, 12/12 months required for annual precipitation total; multi-year mean requires >=18 valid years",
        "interpolation": "Per-parameter scipy LinearNDInterpolator on native observation grid nodes (T2M/PRECTOTCORR/WS10M native 0.625°x0.5° MERRA-2 grid; ALLSKY_SFC_SW_DWN native 1.0°x1.0° radiation grid), NearestNDInterpolator fallback outside convex hull; hex centers (lon,lat)",
    })
    LOG.info("Climate processing completed in %.1fs", time.time() - t0)


def main():
    compute_worldpop()
    compute_climate()


if __name__ == "__main__":
    main()
