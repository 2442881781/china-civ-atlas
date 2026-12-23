"""Shared fast vectorized spatial aggregation helpers on Albers-projected hex grids."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Iterable

import geopandas as gpd
import numpy as np
import pandas as pd
import pyproj
import shapely
from shapely import wkb as shp_wkb
from shapely.geometry import Point
from shapely.strtree import STRtree

from .common import CRS_ALBERS, PROCESSED_DIR

TO_ALBERS = pyproj.Transformer.from_crs("EPSG:4326", CRS_ALBERS, always_xy=True)
TO_4326 = pyproj.Transformer.from_crs(CRS_ALBERS, "EPSG:4326", always_xy=True)


def geoms_to_albers(geoms) -> np.ndarray:
    arr = np.asarray(geoms, dtype=object)
    return shapely.transform(arr, TO_ALBERS.transform, interleaved=False)


def pts_to_albers(lons, lats) -> np.ndarray:
    lons_a = np.asarray(lons, dtype=np.float64)
    lats_a = np.asarray(lats, dtype=np.float64)
    x, y = TO_ALBERS.transform(lons_a, lats_a)
    return shapely.points(np.asarray(x), np.asarray(y))


def load_hex_level(tag: str) -> tuple[gpd.GeoDataFrame, np.ndarray, STRtree]:
    gdf = gpd.read_parquet(PROCESSED_DIR / f"hex_grid_{tag}.parquet")
    geoms = np.asarray(gdf.geometry.values, dtype=object)
    tree = STRtree(geoms)
    return gdf, geoms, tree


def map_points_to_hex(points_albers: np.ndarray, hex_tree: STRtree, n_hex: int) -> np.ndarray:
    """Return int32 array of length N_pts with hex index for each point (-1 if outside all hexes).
    If point matches multiple overlapping hex boundaries, choose smallest hex_idx deterministically.
    """
    out = np.full(len(points_albers), -1, dtype=np.int32)
    if len(points_albers) == 0:
        return out
    # STRtree.query(input_geoms) returns (input_geom_indices, tree_geom_indices).
    batch = 200000
    for s in range(0, len(points_albers), batch):
        e = min(len(points_albers), s + batch)
        pt_sub = points_albers[s:e]
        pairs_p, pairs_h = hex_tree.query(pt_sub, predicate="intersects")
        if len(pairs_p) == 0:
            continue
        df = pd.DataFrame({"p": pairs_p, "h": pairs_h}).drop_duplicates("p", keep="first")
        out[s + df["p"].values] = df["h"].values
    return out


def counts_per_hex(hex_of_point: np.ndarray, mask=None, weights=None, n_hex: int = 0) -> np.ndarray:
    valid = hex_of_point >= 0
    if mask is not None:
        valid = valid & mask
    hids = hex_of_point[valid]
    w = None if weights is None else np.asarray(weights, dtype=np.float64)[valid]
    return np.bincount(hids, weights=w, minlength=n_hex).astype(np.float64)


def max_per_hex(hex_of_point: np.ndarray, values: np.ndarray, n_hex: int) -> np.ndarray:
    """Maximum of values per hex; returns np.nan for hexes with no valid value (never 0 for missing)."""
    out = np.full(n_hex, -np.inf, dtype=np.float64)
    valid = (hex_of_point >= 0) & np.isfinite(values)
    if np.any(valid):
        np.maximum.at(out, hex_of_point[valid], np.asarray(values, dtype=np.float64)[valid])
    out[out == -np.inf] = np.nan
    return out


def line_intersect_lengths_km(lines_albers: np.ndarray, hex_geoms: np.ndarray, hex_tree: STRtree, n_hex: int) -> np.ndarray:
    """Exact geometric intersection length (km) between line geometries and hexagons in Albers metric CRS."""
    acc = np.zeros(n_hex, dtype=np.float64)
    if len(lines_albers) == 0:
        return acc
    # query candidate hex indices for each line (in batches of 50k lines)
    batch = 50000
    for s in range(0, len(lines_albers), batch):
        e = min(len(lines_albers), s + batch)
        sub_lines = lines_albers[s:e]
        l_idx, h_idx = hex_tree.query(sub_lines, predicate="intersects")
        if len(l_idx) == 0:
            continue
        # filter to exact non-empty geometric intersections (query intersects predicate is exact in GEOS)
        for i in range(0, len(l_idx), 30000):
            sl = slice(i, i + 30000)
            inter = shapely.intersection(sub_lines[l_idx[sl]], hex_geoms[h_idx[sl]])
            lens_m = shapely.length(inter)
            np.add.at(acc, h_idx[sl], lens_m / 1000.0)
    return acc


def polygon_intersect_areas_km2(polys_albers: np.ndarray, hex_geoms: np.ndarray, hex_tree: STRtree, n_hex: int) -> np.ndarray:
    """Sum of intersection areas (km²) per hex; caller should pass non-overlapping/dissolved polygons if unique area desired."""
    acc = np.zeros(n_hex, dtype=np.float64)
    if len(polys_albers) == 0:
        return acc
    batch = 10000
    for s in range(0, len(polys_albers), batch):
        e = min(len(polys_albers), s + batch)
        sub_p = polys_albers[s:e]
        p_idx, h_idx = hex_tree.query(sub_p, predicate="intersects")
        if len(p_idx) == 0:
            continue
        for i in range(0, len(p_idx), 30000):
            sl = slice(i, i + 30000)
            inter = shapely.intersection(sub_p[p_idx[sl]], hex_geoms[h_idx[sl]])
            areas = shapely.area(inter)
            np.add.at(acc, h_idx[sl], areas / 1e6)
    return acc


def decode_wkb_list(wkb_list) -> np.ndarray:
    arr = np.empty(len(wkb_list), dtype=object)
    for i, w in enumerate(wkb_list):
        try:
            arr[i] = shp_wkb.loads(w) if w is not None else None
        except Exception:
            arr[i] = None
    return arr
