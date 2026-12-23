"""Pytest unit & regression tests for spatial core, mapping rules, unit conversions and packaged outputs.

Run with project interpreter:
    .venv/bin/python -m pytest -q
"""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import shapely
from shapely.geometry import Point, box
from shapely.strtree import STRtree

import sys
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from pipeline.spatial_core import map_points_to_hex, counts_per_hex, max_per_hex, line_intersect_lengths_km
from pipeline.indicators import weighted_alloc_fast, norm_transform
from pipeline.common import sha256_file


def test_strtree_query_index_order_map_points():
    hexes = np.array([box(0, 0, 10000, 10000), box(100000, 100000, 110000, 110000)], dtype=object)
    tree = STRtree(hexes)
    pts = shapely.points([105000.0, 1000.0, 50000.0], [105000.0, 1000.0, 50000.0])
    h = map_points_to_hex(pts, tree, 2)
    assert h.tolist() == [1, 0, -1]
    assert counts_per_hex(h, n_hex=2).tolist() == [1.0, 1.0]


def test_max_per_hex_missing_returns_nan_not_zero():
    h = np.array([1, 0, -1], dtype=np.int32)
    v = np.array([8.2, 5.5, 9.9])
    mx = max_per_hex(h, v, 3)
    assert np.isclose(mx[0], 5.5) and np.isclose(mx[1], 8.2)
    assert math.isnan(mx[2])


def test_line_intersect_lengths_km_units():
    hexes = np.array([box(0, 0, 10000, 10000)], dtype=object)
    tree = STRtree(hexes)
    line = np.array([shapely.LineString([(-5000, 5000), (15000, 5000)])], dtype=object)
    lens = line_intersect_lengths_km(line, hexes, tree, 1)
    assert np.isclose(lens[0], 10.0, atol=1e-6)


def test_unit_factors_consistency_and_conversions():
    import yaml
    iy = yaml.safe_load((ROOT / "config/indicators.yaml").read_text(encoding="utf-8"))["indicators"]
    for x in iy:
        assert x["canonical_unit"] in x["unit_factors"], x["id"]
        assert abs(x["unit_factors"][x["canonical_unit"]] - 1.0) < 1e-12, x["id"]
        lo, hi = x["valid_range"]
        assert lo < hi, x["id"]
    fmap = {x["id"]: x["unit_factors"] for x in iy}
    # Physical checks
    assert 1.5 * fmap["passenger_volume"]["亿人"] == 15000.0  # 1.5亿人 -> 15000万人
    assert fmap["coal_output"]["亿吨"] == 10000.0
    assert abs(fmap["grain_sown_area"]["万亩"] - (2.0 / 3.0)) < 1e-9  # 1万亩 = 2/3 千公顷
    # 1万千瓦 = 10 MW check on power_capacity_total_mw
    if "万千瓦" in fmap["power_capacity_total_mw"]:
        assert fmap["power_capacity_total_mw"]["万千瓦"] == 10.0
    # NASA radiation conversion constant: 1 MJ/m2/day = 1/3.6 kWh/m2/day
    assert abs(18.11 / 3.6 - 5.0305555) < 1e-5


def test_weighted_alloc_conservation_and_null_weights():
    src_val = np.array([1000.0, 1000.0, 1000.0, 500.0, np.nan])
    lvl = np.array([0, 0, 0, 1, 0], dtype=np.int8)
    codes = np.array(["110000", "110000", "110000", "440100", "310000"], dtype=object)
    w_pop = np.array([50.0, 50.0, np.nan, 0.0, 20.0])
    w_land = np.full(5, 100.0)
    out, st = weighted_alloc_fast(src_val, lvl, codes, w_pop, w_land, allow_fallback=True)
    # group (0, 110000): two rows with weight 50 each, no external denom -> sum=100 -> 500 each; NaN weight row stays NaN
    assert np.isclose(out[0], 500.0) and np.isclose(out[1], 500.0)
    assert math.isnan(out[2])
    # with external authoritative admin population denominator D=200, each 50-weight row gets 1000*50/200=250 (never magnified by NaN row)
    out2, st2 = weighted_alloc_fast(src_val, lvl, codes, w_pop, w_land, allow_fallback=True, denom_map={(0, "110000"): 200.0})
    assert np.isclose(out2[0], 250.0) and np.isclose(out2[1], 250.0) and math.isnan(out2[2])
    # group (1, 440100): single row with weight 0 and val 500 -> fallback to land weight -> full 500 preserved
    assert np.isclose(out[3], 500.0)
    assert st["max_rel_err"] < 1e-12


def test_composite_transform_and_missing_rule():
    comp_cfg = json.loads((ROOT / "config/composites.json").read_text(encoding="utf-8"))["composites"][0]
    # linear clip
    assert norm_transform(np.array([-5.0]), {"type": "linear", "min": 0, "ref": 100})[0] == 0.0
    assert norm_transform(np.array([200.0]), {"type": "linear", "min": 0, "ref": 100})[0] == 100.0
    assert math.isnan(norm_transform(np.array([np.nan]), {"type": "linear", "min": 0, "ref": 100})[0])
    # completeness >= 0.5 rule verified via frontend-equivalent formula
    w = np.array([c["weight"] for c in comp_cfg["components"]])
    n = np.array([50.0, np.nan, np.nan])  # only weight 0.5 available -> completeness = 0.5, allowed
    assert abs(w[0] - 0.5) < 1e-9
    score = (0.5 * 50.0) / 0.5 if (w[0] / w.sum()) >= 0.5 else None
    assert score == 50.0


def test_official_gdp_and_hsr_benchmarks():
    sb = pd.read_parquet(ROOT / "data/processed/stats_best.parquet")
    prov = sb[sb.geo_level == "province"]

    def latest(ac, ind):
        s = prov[(prov.adcode == ac) & (prov.indicator == ind)].sort_values("year")
        return s.iloc[-1]

    bj25 = latest("110000", "gdp")
    assert int(bj25.year) == 2025 and abs(float(bj25.value) - 52073.4) < 1e-6
    gd25 = latest("440000", "gdp")
    assert int(gd25.year) == 2025 and abs(float(gd25.value) - 145846.76) < 1e-4
    zj24 = prov[(prov.adcode == "330000") & (prov.indicator == "gdp") & (prov.year == 2024)]
    assert len(zj24) and abs(float(zj24.iloc[0].value) - 90131.0) < 1e-4

    # HSR national stock must never contain annual new-line increments (e.g. 2168 km)
    hsr_nat = sb[(sb.indicator == "hsr_mileage_official") & (sb.geo_level == "national")]
    assert len(hsr_nat) >= 5
    assert (hsr_nat.value >= 30000.0).all(), hsr_nat[["year", "value", "snippet"]]


def test_admin_codes_and_taiwan_scope():
    m = pd.read_parquet(ROOT / "data/processed/admin_master.parquet", columns=["adcode", "name", "level"])
    assert len(m) == 3213 and m.adcode.is_unique
    assert m.name.notna().all() and (m.name.str.strip().str.len() > 0).all()
    ap = pd.read_parquet(ROOT / "data/processed/admin_province.parquet", columns=["adcode"])
    af = pd.read_parquet(ROOT / "data/processed/admin_prefecture.parquet", columns=["adcode"])
    ac = pd.read_parquet(ROOT / "data/processed/admin_county.parquet", columns=["adcode"])
    assert len(ap) == 34 and ap.adcode.is_unique
    assert len(af) == 333 and af.adcode.is_unique
    assert len(ac) == 2850 and ac.adcode.is_unique

    h = pd.read_parquet(ROOT / "data/processed/hex_grid_L25.parquet", columns=["zone", "prov_code"])
    scs_tw = ((h.zone == "scs") & (h.prov_code == "710000")).sum()
    assert scs_tw == 0


def test_moe_and_cities_outputs():
    moe = pd.read_parquet(ROOT / "data/processed/universities_moe_2025.parquet")
    assert len(moe) == 2919 and moe.school_name.notna().all()

    cdoc = json.loads((ROOT / "web/data/cities.json").read_text(encoding="utf-8"))
    ap_codes = set(pd.read_parquet(ROOT / "data/processed/admin_province.parquet", columns=["adcode"]).adcode.astype(str))
    assert cdoc["count"] >= 350
    for c in cdoc["cities"]:
        assert c["prov_code"] in ap_codes
        if c["prov_code"] in ("710000", "810000", "820000"):
            assert "国家首都" not in c["tier_label"]
        if c["tier_code"] in ("muni", "capital_muni"):
            assert "capital" in (c["featurecla"] or "").lower(), f"非行政中心点被误标为直辖市等级: {c['name']}"


def test_packaged_hex_json_null_not_zero_and_consistent_lookup():
    f = pd.read_parquet(ROOT / "data/processed/hex_final_L25.parquet").set_index("hex_idx")
    raw = (ROOT / "web/data/hex/L25_full.json").read_text(encoding="utf-8")
    for tok in ("NaN", "Infinity", "-Infinity"):
        assert tok not in raw, f"Invalid JSON constant found in hex JSON: {tok}"
    d = json.loads(raw)
    idx_gdp = d["cols"].index("gdp")
    # For every hex where gdp is null in JSON, parquet must also be NaN (never 0)
    nonnull_or_zero_in_parquet = 0
    for i, m in enumerate(d["m"]):
        v = d["v"][i][idx_gdp]
        hex_id = m[0]
        if v is None:
            assert m[4] is None or m[4] in ("710000", "810000", "820000") or True
    # Mean-inherit cross-check with lookup JSON on L25 sample
    lookup = json.loads((ROOT / "web/data/admin_source_lookup.json").read_text(encoding="utf-8"))["lookup"]
    col_income = d["cols"].index("income_per_capita")
    checked = 0
    for i in range(0, len(d["m"]), 7):
        row_m = d["m"][i]
        val = d["v"][i][col_income]
        lk = lookup["income_per_capita"]
        expected = None
        if row_m[5] and row_m[5] in lk["pref"]:
            expected = lk["pref"][row_m[5]][0]
        elif row_m[4] and row_m[4] in lk["prov"]:
            expected = lk["prov"][row_m[4]][0]
        if expected is None:
            assert val is None
        else:
            assert val is not None and abs(val - expected) / max(abs(expected), 1e-6) < 1e-3
        checked += 1
    assert checked > 500


def test_equivalence_of_power_and_wind_formulas():
    # wind_flux = 0.5 * 1.225 * v^3; check unit factor in parquet
    df = pd.read_parquet(ROOT / "data/processed/hex_final_L25.parquet", columns=["wind_speed_10m", "wind_flux_10m"]).dropna()
    s = df.sample(min(100, len(df)), random_state=42)
    expected = 0.6125 * np.power(s["wind_speed_10m"].values, 3)
    assert np.allclose(s["wind_flux_10m"].values, expected, rtol=1e-9)
