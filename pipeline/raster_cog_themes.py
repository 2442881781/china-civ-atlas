"""Download Copernicus GLO-90 DEM and ESA WorldCover 2021 v200 via public HTTP COGs into local 3x3 degree
GeoTIFF tile caches (SHA-256 registered, resumable/incremental), then compute per-hexagon terrain and
land-cover indicators on L25/L12/L6 and render an Albers-aligned parchment hillshade base map.

All URLs are anonymous public S3 HTTP endpoints (no login/API key). On --offline, only local cached
GeoTIFF tiles are used. No value is imputed with 0 where observations are missing.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
from rasterio.crs import CRS
from rasterio.enums import Resampling
from rasterio.features import geometry_mask, rasterize
from rasterio.merge import merge
from rasterio.transform import from_bounds
from rasterio.warp import transform_geom
import shapely
from shapely.geometry import box

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.common import CRS_ALBERS, PROCESSED_DIR, RAW_DIR, WEB_DATA_DIR, sha256_file, setup_logger, utc_now_iso, write_json
from pipeline.spatial_core import TO_4326

LOG = setup_logger("raster_cog")

DEM_DIR = RAW_DIR / "cog_dem_3deg"
WC_DIR = RAW_DIR / "cog_wc_3deg"
COG_MANIFEST = RAW_DIR / "download_manifest_cog.json"

DEM_URL = (
    "https://copernicus-dem-90m.s3.amazonaws.com/Copernicus_DSM_COG_30_N{lat:02d}_00_E{lon:03d}_00_DEM/"
    "Copernicus_DSM_COG_30_N{lat:02d}_00_E{lon:03d}_00_DEM.tif"
)
WC_URL = (
    "https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/"
    "ESA_WorldCover_10m_2021_v200_N{lat:02d}E{lon:03d}_Map.tif"
)

ENV_KW = dict(
    GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
    GDAL_HTTP_TIMEOUT="30",
    GDAL_HTTP_MAX_RETRY="3",
    GDAL_HTTP_RETRY_DELAY="2",
    VSI_CACHE="TRUE",
    VSI_CACHE_SIZE="8388608",
)

DEM_RES = 1.0 / 600.0  # overview factor 2 of 1/1200 deg (~180m)
WC_N = 2250  # 36000 / 16 (overview factor 16, ~148m at equator)

# ESA WorldCover v200 class codes (official product user manual)
WC_CLASSES = {
    10: "Tree cover",
    20: "Shrubland",
    30: "Grassland",
    40: "Cropland",
    50: "Built-up",
    60: "Bare / sparse vegetation",
    70: "Snow and ice",
    80: "Permanent water bodies",
    90: "Herbaceous wetland",
    95: "Mangroves",
    100: "Moss and lichen",
}


def load_land_geom_4326():
    g = gpd.read_file(PROCESSED_DIR / "land_union_reference.geojson")
    g = g.to_crs("EPSG:4326")
    return shapely.union_all(np.asarray(g.geometry.values, dtype=object))


def candidate_blocks(land_geom, step: int = 3):
    blocks = []
    minx, miny, maxx, maxy = land_geom.bounds
    for lat0 in range(int(math.floor(miny / step)) * step, int(math.ceil(maxy / step)) * step, step):
        for lon0 in range(int(math.floor(minx / step)) * step, int(math.ceil(maxx / step)) * step, step):
            b = box(lon0, lat0, lon0 + step, lat0 + step)
            if b.intersects(land_geom):
                blocks.append((lat0, lon0))
    return sorted(blocks)


def _mkey(rec: dict) -> str:
    return rec["local_path"] + "::" + rec.get("url", "") + "::" + Path(rec["local_path"]).name


def load_manifest_records() -> dict:
    if COG_MANIFEST.exists():
        d = json.loads(COG_MANIFEST.read_text())
        return {k: v for k, v in d.items() if isinstance(v, dict)}
    return {}


def save_manifest_records(rec_map: dict):
    flat = {_mkey(v): v for v in rec_map.values()}
    tmp = COG_MANIFEST.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(flat, f, ensure_ascii=False, indent=2, allow_nan=False)
    os.replace(tmp, COG_MANIFEST)


def fetch_dem_block(lat0: int, lon0: int, force: bool = False) -> dict:
    DEM_DIR.mkdir(parents=True, exist_ok=True)
    out = DEM_DIR / f"dem_N{lat0:02d}_E{lon0:03d}.tif"
    rec_map = load_manifest_records()
    key = str(out.relative_to(ROOT))
    if not force and out.exists() and key in rec_map:
        if rec_map[key].get("sha256") == sha256_file(out):
            return rec_map[key]
    bounds = (lon0, lat0, lon0 + 3, lat0 + 3)
    t0 = time.time()
    with rasterio.Env(**ENV_KW):
        srcs = []
        urls_used = []
        for la in range(lat0, lat0 + 3):
            for lo in range(lon0, lon0 + 3):
                url = DEM_URL.format(lat=la, lon=lo)
                try:
                    ds = rasterio.open(url)
                    srcs.append(ds)
                    urls_used.append(url)
                except Exception as e:
                    LOG.info("Skip DEM 1deg tile %s (unavailable, likely ocean): %s", url.split("/")[-1], str(e)[:80])
        if not srcs:
            return {"local_path": key, "status": "all_tiles_missing", "bounds": list(bounds)}
        try:
            mosaic, tr = merge(
                srcs,
                bounds=bounds,
                res=(DEM_RES, DEM_RES),
                nodata=-9999.0,
                dtype="float32",
                resampling=Resampling.average,
            )
        finally:
            for ds in srcs:
                ds.close()
    arr = mosaic[0]
    # crop/pad to exact expected shape (1800, 1800) if float rounding produced 1px difference
    exp_n = 1800
    if arr.shape != (exp_n, exp_n):
        out_arr = np.full((exp_n, exp_n), -9999.0, dtype=np.float32)
        h = min(exp_n, arr.shape[0])
        w = min(exp_n, arr.shape[1])
        out_arr[:h, :w] = arr[:h, :w]
        arr = out_arr
    tmp = out.with_suffix(".tmp.tif")
    prof = dict(
        driver="GTiff", height=exp_n, width=exp_n, count=1, dtype="float32",
        crs="EPSG:4326", transform=from_bounds(*bounds, exp_n, exp_n), nodata=-9999.0,
        compress="deflate", predictor=3, tiled=True, blockxsize=256, blockysize=256,
    )
    with rasterio.open(tmp, "w", **prof) as dst:
        dst.write(arr, 1)
    os.replace(tmp, out)
    rec = {
        "local_path": key,
        "url": urls_used[0] if urls_used else None,
        "urls_used": urls_used,
        "source_id": "copernicus_dem_glo90",
        "status": "success",
        "retrieval_method": "cog_windowed_overview_average_merge",
        "overview_factor": 2,
        "effective_grid_deg": DEM_RES,
        "resampling": "average",
        "nodata": -9999.0,
        "bounds_wgs84": list(bounds),
        "data_year": "2021–2022 (COP-DEM_GLO-90 DTED release 2022_1)",
        "retrieved_at": utc_now_iso(),
        "size_bytes": out.stat().st_size,
        "sha256": sha256_file(out),
        "elapsed_s": round(time.time() - t0, 2),
    }
    rec_map[key] = rec
    return rec


def fetch_wc_block(lat0: int, lon0: int, force: bool = False) -> dict:
    WC_DIR.mkdir(parents=True, exist_ok=True)
    out = WC_DIR / f"wc_N{lat0:02d}_E{lon0:03d}.tif"
    rec_map = load_manifest_records()
    key = str(out.relative_to(ROOT))
    if not force and out.exists() and key in rec_map:
        if rec_map[key].get("sha256") == sha256_file(out):
            return rec_map[key]
    url = WC_URL.format(lat=lat0, lon=lon0)
    bounds = (lon0, lat0, lon0 + 3, lat0 + 3)
    t0 = time.time()
    with rasterio.Env(**ENV_KW):
        try:
            with rasterio.open(url) as ds:
                arr = ds.read(1, out_shape=(WC_N, WC_N), resampling=Resampling.mode)
        except Exception as e:
            LOG.info("Skip WC 3deg tile N%02dE%03d (unavailable): %s", lat0, lon0, str(e)[:80])
            return {"local_path": key, "status": "tile_missing", "url": url}
    tmp = out.with_suffix(".tmp.tif")
    prof = dict(
        driver="GTiff", height=WC_N, width=WC_N, count=1, dtype="uint8",
        crs="EPSG:4326", transform=from_bounds(*bounds, WC_N, WC_N), nodata=0,
        compress="deflate", tiled=True, blockxsize=256, blockysize=256,
    )
    with rasterio.open(tmp, "w", **prof) as dst:
        dst.write(arr, 1)
    os.replace(tmp, out)
    rec = {
        "local_path": key,
        "url": url,
        "source_id": "esa_worldcover_v200",
        "status": "success",
        "retrieval_method": "cog_overview_mode_read",
        "overview_factor": 16,
        "resampling": "mode",
        "nodata": 0,
        "bounds_wgs84": list(bounds),
        "data_year": "2021",
        "retrieved_at": utc_now_iso(),
        "size_bytes": out.stat().st_size,
        "sha256": sha256_file(out),
        "elapsed_s": round(time.time() - t0, 2),
    }
    rec_map[key] = rec
    return rec


def download_all(offline: bool = False, workers: int = 8) -> dict:
    land = load_land_geom_4326()
    blocks = candidate_blocks(land, step=3)
    LOG.info("Candidate 3x3 blocks intersecting China land reference: %d", len(blocks))

    def run_jobs_safe(kind: str, fn):
        if offline:
            return
        t0 = time.time()
        results = []
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = [ex.submit(fn, la, lo, False) for la, lo in blocks]
            for i, fut in enumerate(as_completed(futs), 1):
                try:
                    results.append(fut.result())
                except Exception as e:
                    LOG.warning("%s block job error: %s", kind, str(e)[:150])
                if i % 5 == 0 or i == len(blocks):
                    rec_map = load_manifest_records()
                    for r in results:
                        rec_map[r["local_path"]] = r
                    save_manifest_records(rec_map)
                    results.clear()
                    LOG.info("[%s] %d/%d blocks processed, elapsed %.1fs", kind, i, len(blocks), time.time() - t0)

    def dem_worker(la, lo, force=False):
        out = DEM_DIR / f"dem_N{la:02d}_E{lo:03d}.tif"
        if out.exists() and not force:
            return {
                "local_path": str(out.relative_to(ROOT)), "source_id": "copernicus_dem_glo90",
                "status": "success_cached", "sha256": sha256_file(out),
            }
        return fetch_dem_block(la, lo, force)

    def wc_worker(la, lo, force=False):
        out = WC_DIR / f"wc_N{la:02d}_E{lo:03d}.tif"
        if out.exists() and not force:
            return {
                "local_path": str(out.relative_to(ROOT)), "source_id": "esa_worldcover_v200",
                "status": "success_cached", "sha256": sha256_file(out),
            }
        return fetch_wc_block(la, lo, force)

    run_jobs_safe("DEM", dem_worker)
    run_jobs_safe("WC", wc_worker)

    # Rebuild clean manifest from actual complete local files
    rec_map = {}
    for la, lo in blocks:
        dp = DEM_DIR / f"dem_N{la:02d}_E{lo:03d}.tif"
        if dp.exists():
            k = str(dp.relative_to(ROOT))
            rec_map[k] = {
                "local_path": k, "source_id": "copernicus_dem_glo90", "status": "success",
                "url": DEM_URL.format(lat=la, lon=lo),
                "url_template": DEM_URL, "tiles_in_block": 9,
                "retrieval_method": "cog_overview_average_merge", "overview_factor": 2,
                "resampling": "average", "effective_grid_deg": DEM_RES, "nodata": -9999.0,
                "data_year": "2022_1 (COP-DEM GLO-90)", "license": "Copernicus DEM License (open, attribution)",
                "bounds_wgs84": [lo, la, lo + 3, la + 3], "retrieved_at": datetime.fromtimestamp(dp.stat().st_mtime, timezone.utc).isoformat(),
                "sha256": sha256_file(dp), "size_bytes": dp.stat().st_size,
            }
        wp = WC_DIR / f"wc_N{la:02d}_E{lo:03d}.tif"
        if wp.exists():
            k = str(wp.relative_to(ROOT))
            rec_map[k] = {
                "local_path": k, "source_id": "esa_worldcover_v200", "status": "success",
                "url": WC_URL.format(lat=la, lon=lo), "retrieval_method": "cog_overview_mode_read",
                "overview_factor": 16, "resampling": "mode", "nodata": 0,
                "data_year": "2021", "license": "CC-BY-4.0 (ESA WorldCover)",
                "bounds_wgs84": [lo, la, lo + 3, la + 3], "retrieved_at": datetime.fromtimestamp(wp.stat().st_mtime, timezone.utc).isoformat(),
                "sha256": sha256_file(wp), "size_bytes": wp.stat().st_size,
            }
    flat_map = {_mkey(v): v for v in rec_map.values()}
    save_manifest_records(flat_map)
    LOG.info("Local cached DEM blocks: %d, WC blocks: %d", sum(1 for k in flat_map if k.startswith("data/raw/cog_dem")), sum(1 for k in flat_map if k.startswith("data/raw/cog_wc")))
    return rec_map


def compute_hex_zonal():
    land_raw = load_land_geom_4326()
    land = land_raw.simplify(0.004, preserve_topology=True)
    dem_files = sorted(DEM_DIR.glob("dem_*.tif"))
    wc_files = sorted(WC_DIR.glob("wc_*.tif"))
    if not dem_files or not wc_files:
        raise RuntimeError(f"Missing local COG blocks: dem={len(dem_files)} wc={len(wc_files)}")

    report = {"dem_blocks": len(dem_files), "wc_blocks": len(wc_files), "levels": {}}

    for tag in ["L25", "L12", "L6"]:
        t0 = time.time()
        gdf = gpd.read_parquet(PROCESSED_DIR / f"hex_grid_{tag}.parquet")
        n_hex = len(gdf)
        land_area = gdf["land_area_km2"].values.astype(np.float64)
        g4326 = gdf.to_crs("EPSG:4326")
        hex_geoms_4326 = np.asarray(g4326.geometry.values, dtype=object)
        # precompute hex 4326 bounds for fast per-block prefilter
        hb = np.array([g.bounds for g in hex_geoms_4326], dtype=np.float64)

        def block_shapes(bounds, out_transform, out_shape):
            b = box(bounds.left - 0.05, bounds.bottom - 0.05, bounds.right + 0.05, bounds.top + 0.05)
            # use transform inverse bounds directly from ds.bounds passed in
            return None

        # ---- DEM stats ----
        zsum = np.zeros(n_hex, dtype=np.float64)
        zcnt = np.zeros(n_hex, dtype=np.int64)
        zmin = np.full(n_hex, np.inf, dtype=np.float64)
        zmax = np.full(n_hex, -np.inf, dtype=np.float64)
        ssum = np.zeros(n_hex, dtype=np.float64)
        s25cnt = np.zeros(n_hex, dtype=np.int64)
        scnt = np.zeros(n_hex, dtype=np.int64)

        for fi, f in enumerate(dem_files):
            if fi % 30 == 0:
                LOG.info("[%s] DEM zonal %d/%d, elapsed %.1fs", tag, fi, len(dem_files), time.time() - t0)
            with rasterio.open(f) as ds:
                z = ds.read(1).astype(np.float64)
                tr = ds.transform
            bad = (z <= -500.0) | (z >= 9000.0) | np.isnan(z)
            bx = (tr.c, tr.f + z.shape[0] * tr.e, tr.c + z.shape[1] * tr.a, tr.f)
            msel = (hb[:, 0] < bx[2]) & (hb[:, 2] > bx[0]) & (hb[:, 1] < bx[3]) & (hb[:, 3] > bx[1])
            sub_ids = np.where(msel)[0]
            idx = rasterize([(hex_geoms_4326[i], int(i)) for i in sub_ids], out_shape=z.shape, transform=tr, fill=-1, dtype="int32", all_touched=False)
            lm = geometry_mask([land], out_shape=z.shape, transform=tr, invert=True, all_touched=False)
            m = (~bad) & lm & (idx >= 0)
            # slope in degrees using latitude-corrected metric spacing per row
            h_px, w_px = z.shape
            res_x_deg = abs(tr.a)
            res_y_deg = abs(tr.e)
            lats_row = tr.f + (np.arange(h_px) + 0.5) * tr.e  # tr.e negative
            dx_m = res_x_deg * 111320.0 * np.cos(np.radians(lats_row))
            dy_m = res_y_deg * 110574.0
            zf = np.where(bad, np.nan, z)
            with np.errstate(all="ignore"):
                dzdx = np.empty_like(zf)
                dzdx[:, 1:-1] = (zf[:, 2:] - zf[:, :-2]) / (2.0 * dx_m[:, None])
                dzdx[:, 0] = (zf[:, 1] - zf[:, 0]) / dx_m[0]
                dzdx[:, -1] = (zf[:, -1] - zf[:, -2]) / dx_m[-1]
                dzdy = np.empty_like(zf)
                dzdy[1:-1, :] = (zf[:-2, :] - zf[2:, :]) / (2.0 * dy_m)
                dzdy[0, :] = (zf[0, :] - zf[1, :]) / dy_m
                dzdy[-1, :] = (zf[-2, :] - zf[-1, :]) / dy_m
            slope = np.degrees(np.arctan(np.sqrt(dzdx ** 2 + dzdy ** 2)))

            ii = idx[m]
            zz = z[m]
            zsum += np.bincount(ii, weights=zz, minlength=n_hex)
            zcnt += np.bincount(ii, minlength=n_hex)
            np.minimum.at(zmin, ii, zz)
            np.maximum.at(zmax, ii, zz)

            ms = m & np.isfinite(slope)
            iis = idx[ms]
            ss = slope[ms]
            ssum += np.bincount(iis, weights=ss, minlength=n_hex)
            scnt += np.bincount(iis, minlength=n_hex)
            s25cnt += np.bincount(iis[ss > 25.0], minlength=n_hex)

        elev_mean = np.where(zcnt > 0, zsum / np.maximum(zcnt, 1), np.nan)
        elev_min = np.where(zcnt > 0, zmin, np.nan)
        elev_max = np.where(zcnt > 0, zmax, np.nan)
        slope_mean = np.where(scnt > 0, ssum / np.maximum(scnt, 1), np.nan)
        slope_gt25 = np.where(scnt > 0, 100.0 * s25cnt / np.maximum(scnt, 1), np.nan)

        df_dem = pd.DataFrame(
            {
                "hex_idx": gdf["hex_idx"].values,
                "elevation_mean": elev_mean,
                "elevation_min": elev_min,
                "elevation_max": elev_max,
                "slope_mean": slope_mean,
                "slope_gt25_share": slope_gt25,
                "dem_valid_px": zcnt,
            }
        )
        df_dem.to_parquet(PROCESSED_DIR / f"hex_dem_{tag}.parquet", index=False)

        # ---- Land cover stats ----
        counts = np.zeros((n_hex, 128), dtype=np.int64)
        for fi, f in enumerate(wc_files):
            if fi % 30 == 0:
                LOG.info("[%s] WC zonal %d/%d, elapsed %.1fs", tag, fi, len(wc_files), time.time() - t0)
            with rasterio.open(f) as ds:
                a = ds.read(1)
                tr = ds.transform
            bx = (tr.c, tr.f + a.shape[0] * tr.e, tr.c + a.shape[1] * tr.a, tr.f)
            msel = (hb[:, 0] < bx[2]) & (hb[:, 2] > bx[0]) & (hb[:, 1] < bx[3]) & (hb[:, 3] > bx[1])
            sub_ids = np.where(msel)[0]
            idx = rasterize([(hex_geoms_4326[i], int(i)) for i in sub_ids], out_shape=a.shape, transform=tr, fill=-1, dtype="int32", all_touched=False)
            lm = geometry_mask([land], out_shape=a.shape, transform=tr, invert=True, all_touched=False)
            m = lm & (idx >= 0) & (a > 0)
            code = idx[m].astype(np.int64) * 128 + a[m].astype(np.int64)
            bc = np.bincount(code, minlength=n_hex * 128)
            counts += bc[: n_hex * 128].reshape(n_hex, 128)

        tot_px = counts[:, [10, 20, 30, 40, 50, 60, 70, 80, 90, 95, 100]].sum(axis=1)
        denom = np.where(tot_px > 0, tot_px, 1)

        def pct(codes):
            return np.where(tot_px > 0, 100.0 * counts[:, list(codes)].sum(axis=1) / denom, np.nan)

        cropland_share = pct([40])
        cropland_km2 = np.where(np.isfinite(cropland_share), cropland_share / 100.0 * land_area, np.nan)
        df_lc = pd.DataFrame(
            {
                "hex_idx": gdf["hex_idx"].values,
                "cropland_share": cropland_share,
                "cropland_area_km2": cropland_km2,
                "forest_share": pct([10]),
                "shrub_share": pct([20]),
                "grass_share": pct([30]),
                "wetland_share": pct([90, 95]),
                "water_cover_share": pct([80]),
                "builtup_share": pct([50]),
                "bare_snow_share": pct([60, 70, 100]),
                "lc_valid_px": tot_px,
            }
        )
        df_lc.to_parquet(PROCESSED_DIR / f"hex_lc_{tag}.parquet", index=False)
        report["levels"][tag] = {
            "n_hex": n_hex,
            "elev_nonnull": int(np.sum(np.isfinite(elev_mean))),
            "cropland_nonnull": int(np.sum(np.isfinite(cropland_share))),
            "mean_landcover_share_sum": float(np.nanmean(
                np.nansum(np.column_stack([
                    df_lc["cropland_share"].values, df_lc["forest_share"].values, df_lc["shrub_share"].values,
                    df_lc["grass_share"].values, df_lc["wetland_share"].values, df_lc["water_cover_share"].values,
                    df_lc["builtup_share"].values, df_lc["bare_snow_share"].values,
                ]), axis=1)
            )),
        }
        LOG.info("[%s] zonal stats done in %.1fs: %s", tag, time.time() - t0, report["levels"][tag])

    # ---- Render Albers-aligned parchment hillshade + hypsometric tint base map ----
    render_base_map(dem_files, land)
    write_json(PROCESSED_DIR / "raster_cog_report.json", report)
    LOG.info("Raster COG report written.")


def render_base_map(dem_files, land):
    from pipeline.spatial_core import TO_ALBERS
    land = land.simplify(0.004, preserve_topology=True)
    land_alb = shapely.transform(np.array([land], dtype=object), TO_ALBERS.transform, interleaved=False)[0]
    t0 = time.time()
    h25 = gpd.read_parquet(PROCESSED_DIR / "hex_grid_L25.parquet")
    minx, miny, maxx, maxy = h25.total_bounds
    pad = 40000.0
    res = 2000.0
    xmin, ymin = math.floor((minx - pad) / res) * res, math.floor((miny - pad) / res) * res
    xmax, ymax = math.ceil((maxx + pad) / res) * res, math.ceil((maxy + pad) / res) * res
    W = int(round((xmax - xmin) / res))
    H = int(round((ymax - ymin) / res))
    z_full = np.full((H, W), np.nan, dtype=np.float32)
    dst_tr = rasterio.transform.from_origin(xmin, ymax, res, res)
    dst_crs = CRS.from_wkt(CRS_ALBERS.to_wkt())

    from rasterio.warp import reproject

    for f in dem_files:
        with rasterio.open(f) as ds:
            src = ds.read(1)
            src_tr = ds.transform
            src_crs = ds.crs
            src_nodata = ds.nodata
            b = ds.bounds
        from rasterio.warp import transform_bounds
        ab = transform_bounds(src_crs, dst_crs, b.left - 0.05, b.bottom - 0.05, b.right + 0.05, b.top + 0.05)
        win = rasterio.windows.from_bounds(*ab, transform=dst_tr)
        r0 = max(0, int(math.floor(win.row_off)) - 1)
        c0 = max(0, int(math.floor(win.col_off)) - 1)
        r1 = min(H, int(math.ceil(win.row_off + win.height)) + 1)
        c1 = min(W, int(math.ceil(win.col_off + win.width)) + 1)
        if r1 <= r0 or c1 <= c0:
            continue
        w_tr = dst_tr * rasterio.Affine.translation(c0, r0)
        dst_sub = np.full((r1 - r0, c1 - c0), np.nan, dtype=np.float32)
        reproject(
            source=src, destination=dst_sub,
            src_transform=src_tr, src_crs=src_crs, src_nodata=src_nodata if src_nodata is not None else -9999.0,
            dst_transform=w_tr, dst_crs=dst_crs, dst_nodata=np.nan,
            resampling=Resampling.bilinear,
        )
        sub_existing = z_full[r0:r1, c0:c1]
        take = np.isnan(sub_existing) & np.isfinite(dst_sub)
        sub_existing[take] = dst_sub[take]

    lm = geometry_mask([land_alb], out_shape=(H, W), transform=dst_tr, invert=True, all_touched=False).astype(bool)
    z_valid = np.where(lm & np.isfinite(z_full) & (z_full > -500) & (z_full < 9000), z_full, np.nan)
    LOG.info("Base map valid land pixels: %d / %d (z_full finite: %d)", int(np.sum(np.isfinite(z_valid))), H * W, int(np.sum(np.isfinite(z_full))))
    assert np.sum(np.isfinite(z_valid)) > 50000, "Base map z_valid too small; reprojection or mask mismatch!"

    # Slope & hillshade in Albers metric grid (dx=dy=2000m)
    zf = np.where(np.isnan(z_valid), np.nanmedian(z_valid), z_valid)
    dzdy_north = np.empty_like(zf)
    dzdx = np.empty_like(zf)
    dzdy_north[1:-1, :] = (zf[:-2, :] - zf[2:, :]) / (2.0 * res)
    dzdy_north[0, :] = (zf[0, :] - zf[1, :]) / res
    dzdy_north[-1, :] = (zf[-2, :] - zf[-1, :]) / res
    dzdx[:, 1:-1] = (zf[:, 2:] - zf[:, :-2]) / (2.0 * res)
    dzdx[:, 0] = (zf[:, 1] - zf[:, 0]) / res
    dzdx[:, -1] = (zf[:, -1] - zf[:, -2]) / res
    az = math.radians(315.0)
    alt = math.radians(45.0)
    lx = math.sin(az) * math.cos(alt)
    ly = math.cos(az) * math.cos(alt)
    lz = math.sin(alt)
    norm = np.sqrt(dzdx ** 2 + dzdy_north ** 2 + 1.0)
    hs = np.clip((-dzdx * lx - dzdy_north * ly + lz) / norm, 0.0, 1.0)
    shade = np.clip(0.45 + 0.85 * hs, 0.35, 1.2)

    # Hypsometric parchment-friendly tint (RGB 0..1)
    stops = np.array([-150, 0, 200, 500, 1000, 2000, 3500, 5000, 6500], dtype=np.float64)
    colors = np.array([
        [0.80, 0.87, 0.76],  # low plain sage
        [0.82, 0.88, 0.76],
        [0.86, 0.89, 0.75],  # light grass
        [0.89, 0.86, 0.72],  # warm loess
        [0.85, 0.78, 0.64],  # tan hills
        [0.77, 0.69, 0.58],  # brown mountains
        [0.68, 0.62, 0.57],  # high ridge
        [0.76, 0.75, 0.73],  # alpine grey
        [0.95, 0.95, 0.93],  # snow
    ], dtype=np.float64)
    zc = np.clip(np.nan_to_num(z_valid, nan=0.0), stops[0], stops[-1])
    r = np.interp(zc, stops, colors[:, 0])
    g = np.interp(zc, stops, colors[:, 1])
    b = np.interp(zc, stops, colors[:, 2])
    rgb = np.stack([r, g, b], axis=-1) * shade[..., None]
    rgb = np.clip(rgb, 0.0, 1.0)
    alpha = np.where(lm, 0.88, 0.0)
    rgba = np.dstack([rgb, alpha]).astype(np.float32)
    # flip so top row is north (ymax), which matches origin(y) = ymax
    out_dir = WEB_DATA_DIR / "layers"
    out_dir.mkdir(parents=True, exist_ok=True)
    png_path = out_dir / "terrain_hillshade.png"
    import matplotlib.image as mpimg
    mpimg.imsave(png_path, rgba, format="png")
    meta = {
        "file": "layers/terrain_hillshade.png",
        "projection": "CGCS2000 Albers equal-area (same as hex centers cx, cy in meters)",
        "xmin": xmin, "xmax": xmax, "ymin": ymin, "ymax": ymax,
        "width": W, "height": H, "res_m": res,
        "source": "Copernicus DEM GLO-90 (overview ~180m average, reprojected to 2km Albers for base-map rendering only)",
        "display_note": "山体阴影与高程分层设色仅作视觉底图；精确数值请查看格网高程/坡度指标。非中国陆域范围透明。",
        "elapsed_s": round(time.time() - t0, 1),
    }
    write_json(out_dir / "terrain_hillshade.json", meta)
    LOG.info("Base map rendered: %s (%dx%d) in %.1fs", png_path, W, H, time.time() - t0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--skip-download", action="store_true")
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()
    if not args.skip_download:
        download_all(offline=args.offline, workers=args.workers)
    compute_hex_zonal()


if __name__ == "__main__":
    main()
