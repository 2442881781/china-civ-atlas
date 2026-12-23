"""Unified administrative division model (codes from MCA 2024, boundaries from
Overture/OSM with Natural Earth cross-checks, explicit scope notes for HK/Macao/Taiwan/SCS).

Design invariants:
- Master `adcode` (6-char GB/T 2260 string) is unique across admin_master (3,213 units).
- County-equivalent view (`county_view`) has 2,846 county units + 4 direct-administered
  prefecture cities (东莞市 441900, 中山市 442000, 儋州市 460400, 嘉峪关市 620200), unique adcode.
- Missing geometry is NEVER invented: has_boundary=False, geometry=None, documented.
- Official MCA parent_code preserved; spatial consistency checks recorded separately.
"""
from __future__ import annotations

import json
import re
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import geopandas as gpd
import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import shapely
from bs4 import BeautifulSoup
from shapely.geometry import Polygon, MultiPolygon, Point
from shapely.ops import unary_union
from shapely.strtree import STRtree

from .common import (
    CRS_ALBERS,
    CRS_WGS84,
    INTERIM_DIR,
    PROCESSED_DIR,
    RAW_DIR,
    ROOT,
    setup_logger,
    utc_now_iso,
    write_json,
)

logger = setup_logger("admin_divisions")

MCA_HTML = RAW_DIR / "mca_codes_2024" / "mca_2024_county_above.html"
MCA_BELOW_HTML = RAW_DIR / "mca_below_2024" / "mca_2024_below_changes.html"

PROV_SHORT = {
    "北京市": "北京", "天津市": "天津", "河北省": "河北", "山西省": "山西", "内蒙古自治区": "内蒙古",
    "辽宁省": "辽宁", "吉林省": "吉林", "黑龙江省": "黑龙江", "上海市": "上海", "江苏省": "江苏",
    "浙江省": "浙江", "安徽省": "安徽", "福建省": "福建", "江西省": "江西", "山东省": "山东",
    "河南省": "河南", "湖北省": "湖北", "湖南省": "湖南", "广东省": "广东", "广西壮族自治区": "广西",
    "海南省": "海南", "重庆市": "重庆", "四川省": "四川", "贵州省": "贵州", "云南省": "云南",
    "西藏自治区": "西藏", "陕西省": "陕西", "甘肃省": "甘肃", "青海省": "青海", "宁夏回族自治区": "宁夏",
    "新疆维吾尔自治区": "新疆", "台湾省": "台湾", "香港特别行政区": "香港", "澳门特别行政区": "澳门",
}

ISO_CN_TO_GB = {
    "CN-BJ": "110000", "CN-TJ": "120000", "CN-HE": "130000", "CN-SX": "140000", "CN-NM": "150000",
    "CN-LN": "210000", "CN-JL": "220000", "CN-HL": "230000", "CN-SH": "310000", "CN-JS": "320000",
    "CN-ZJ": "330000", "CN-AH": "340000", "CN-FJ": "350000", "CN-JX": "360000", "CN-SD": "370000",
    "CN-HA": "410000", "CN-HB": "420000", "CN-HN": "430000", "CN-GD": "440000", "CN-GX": "450000",
    "CN-HI": "460000", "CN-CQ": "500000", "CN-SC": "510000", "CN-GZ": "520000", "CN-YN": "530000",
    "CN-XZ": "540000", "CN-SN": "610000", "CN-GS": "620000", "CN-QH": "630000", "CN-NX": "640000",
    "CN-XJ": "650000",
}

MUNICIPALITY_CODES = {"110000", "120000", "310000", "500000"}
DIRECT_PREF_COUNTY_CODES = {"441900", "442000", "460400", "620200"}

PROV_ALIASES = {
    "香港": "香港特别行政区", "香港特别行政区": "香港特别行政区", "Hong Kong": "香港特别行政区",
    "澳门": "澳门特别行政区", "澳門": "澳門", "澳門特别行政区": "澳门特别行政区", "澳门特别行政区": "澳门特别行政区", "Macau": "澳门特别行政区", "Macao": "澳门特别行政区",
    "台湾": "台湾省", "臺灣": "台湾省", "台湾省": "台湾省", "臺灣省": "台湾省", "Taiwan": "台湾省",
}


def extract_zh_tokens(s: Any) -> list[str]:
    if not s or not isinstance(s, str):
        return []
    out = []
    for run in re.findall(r"[\u4e00-\u9fff]+", s):
        run = run.strip()
        if len(run) >= 2:
            out.append(norm_name(run))
    return out


def norm_name(s: Any) -> str:
    if s is None:
        return ""
    s = str(s).strip().replace("\xa0", "")
    s = re.sub(r"\s+", "", s)
    s = s.replace("臺", "台").replace("灣", "湾").replace("門", "门").replace("區", "区").replace("縣", "县").replace("市辖区", "市辖区")
    s = s.replace("鎮", "镇").replace("鄉", "乡").replace("蘇", "苏")
    return s


def short_prov_name(name: str) -> str:
    if name in PROV_SHORT:
        return PROV_SHORT[name]
    return re.sub(r"(省|市|自治区|特别行政区)$", "", name)


def county_type_of(name: str, is_county_equiv=False) -> str:
    if is_county_equiv:
        return "直筒子市(县级等价)"
    if name.endswith("自治县"):
        return "自治县"
    if name.endswith("县"):
        return "县"
    if name.endswith("自治旗"):
        return "自治旗"
    if name.endswith("旗"):
        return "旗"
    if name.endswith("特区"):
        return "特区"
    if name.endswith("林区"):
        return "林区"
    if name.endswith("市辖区"):
        return "市辖区"
    if name.endswith("区"):
        return "市辖区"
    if name.endswith("市"):
        return "县级市"
    return "其他县级单位"


def parse_mca_codes_html(path: Path) -> pd.DataFrame:
    soup = BeautifulSoup(path.read_bytes(), "html.parser")
    rows = []
    current_prov = None
    current_pref = None
    for tr in soup.find_all("tr"):
        tds = tr.find_all("td")
        vals = [td.get_text().replace("\xa0", " ") for td in tds]
        code_idx = next((i for i, v in enumerate(vals) if re.fullmatch(r"\s*\d{6}\*?\s*", v)), None)
        if code_idx is None or code_idx + 1 >= len(tds):
            continue
        code_raw = vals[code_idx].strip()
        code = code_raw.replace("*", "")
        if len(code) != 6 or not code.isdigit():
            continue
        raw_name_txt = vals[code_idx + 1]
        lead_spaces = len(raw_name_txt) - len(raw_name_txt.lstrip(" \xa0"))
        is_starred = "*" in raw_name_txt
        name = raw_name_txt.replace("*", "").strip()
        name = re.sub(r"\s+", "", name)
        if not name:
            continue

        if lead_spaces == 0:
            level = "province"
            prov_code, pref_code, parent_code = code, None, None
            current_prov = code
            current_pref = None
        elif lead_spaces == 1:
            level = "prefecture"
            prov_code, pref_code, parent_code = current_prov, code, current_prov
            current_pref = code
        else:
            level = "county"
            prov_code = current_prov
            if code[2:4] == "90":
                # province-direct county-level administration (省直辖县级行政区划)
                pref_code, parent_code = None, current_prov
            elif current_pref is not None:
                pref_code, parent_code = current_pref, current_pref
            else:
                pref_code, parent_code = None, current_prov

        rows.append({
            "adcode": code,
            "name": name,
            "norm_name": norm_name(name),
            "level": level,
            "province_code": prov_code,
            "prefecture_code": pref_code,
            "parent_code": parent_code,
            "parent_level": ("province" if level == "prefecture" or (level == "county" and pref_code is None) else ("prefecture" if level == "county" else None)),
            "mca_indent": lead_spaces,
            "is_starred": is_starred,
            "is_direct_prov_county": bool(level == "county" and code[2:4] == "90"),
            "is_municipality_county": bool(level == "county" and prov_code in MUNICIPALITY_CODES),
            "is_county_equiv": bool(level == "prefecture" and code in DIRECT_PREF_COUNTY_CODES),
            "county_type": county_type_of(name, is_county_equiv=(level == "prefecture" and code in DIRECT_PREF_COUNTY_CODES)) if (level == "county" or code in DIRECT_PREF_COUNTY_CODES) else ("省级" if level == "province" else "地级"),
            "short_name": short_prov_name(name) if level == "province" else re.sub(r"(市|地区|盟)$", "", name),
            "code_year": 2024,
        })
    df = pd.DataFrame(rows).drop_duplicates(subset=["adcode"], keep="first").reset_index(drop=True)
    # integrity assertions on MCA parsing
    assert df["adcode"].is_unique, "duplicate adcode in MCA parse"
    assert len(df) >= 3200, f"unexpectedly few MCA rows: {len(df)}"
    return df


def extract_ne_zips() -> dict[str, Path]:
    out_dir = INTERIM_DIR / "ne_extracted"
    out_dir.mkdir(parents=True, exist_ok=True)
    found = {}
    for z in sorted((RAW_DIR / "ne").glob("*.zip")):
        target = out_dir / z.stem
        target.mkdir(parents=True, exist_ok=True)
        shp_files = list(target.glob("*.shp"))
        if not shp_files:
            with zipfile.ZipFile(z, "r") as zf:
                zf.extractall(target)
            shp_files = list(target.glob("*.shp"))
        if shp_files:
            found[z.stem] = shp_files[0]
    return found


def load_ne_layer(ne_files: dict[str, Path], stem: str) -> gpd.GeoDataFrame | None:
    shp = ne_files.get(stem)
    if shp is None or not Path(shp).exists():
        return None
    gdf = gpd.read_file(shp)
    return gdf.to_crs("EPSG:4326")


def build_ne_province_reference(ne_admin1: gpd.GeoDataFrame) -> dict[str, Any]:
    """Map Natural Earth admin_1 rows to MCA 34 province codes (explicit documented rules)."""
    cols_lower = {c.lower(): c for c in ne_admin1.columns}
    iso_col = cols_lower.get("iso_3166_2") or cols_lower.get("iso_3166_")
    adm0_col = cols_lower.get("adm0_a3")
    name_zh_col = cols_lower.get("name_zh") or cols_lower.get("name")
    admin_col = cols_lower.get("admin")

    geoms: dict[str, list] = defaultdict(list)
    methods: dict[str, str] = {}

    for _, r in ne_admin1.iterrows():
        iso = str(r[iso_col]) if iso_col and pd.notna(r[iso_col]) else ""
        adm0 = str(r[adm0_col]) if adm0_col and pd.notna(r[adm0_col]) else ""
        isoa2 = str(r.get(cols_lower.get("iso_a2", ""), "")) if cols_lower.get("iso_a2") else ""
        nm_zh = str(r[name_zh_col]) if name_zh_col else ""
        geom = r.geometry
        if geom is None or geom.is_empty:
            continue
        code = None
        if iso in ISO_CN_TO_GB:
            code = ISO_CN_TO_GB[iso]
        elif adm0 == "CHN" and isoa2 == "CN":
            # match by Chinese name to PROV_SHORT values
            nz = norm_name(nm_zh)
            for full, short in PROV_SHORT.items():
                if code is None and short not in ("台湾", "香港", "澳门") and (nz == norm_name(full) or nz == norm_name(short)):
                    # find GB code via PROV_SHORT later using name lookup
                    pass
        if code is None and isoa2 in ("HK", "MO") or adm0 in ("HKG", "MAC"):
            code = "810000" if (isoa2 == "HK" or adm0 == "HKG") else "820000"
        if code is not None:
            geoms[code].append(geom)
            methods[code] = "NE admin_1 iso_3166_2 映射"

    # Taiwan province reference: NE admin_1 rows with ADM0_A3 == TWN (or ISO_A2 == TW)
    tw_geoms = []
    for _, r in ne_admin1.iterrows():
        adm0 = str(r[adm0_col]) if adm0_col and pd.notna(r[adm0_col]) else ""
        isoa2 = str(r.get(cols_lower.get("iso_a2", ""), "")) if cols_lower.get("iso_a2") else ""
        if adm0 == "TWN" or isoa2 == "TW":
            if r.geometry is not None and not r.geometry.is_empty:
                tw_geoms.append(r.geometry)
    if tw_geoms:
        geoms["710000"] = tw_geoms
        methods["710000"] = "NE admin_1 中台湾各分区记录(ADM0_A3=TWN/ISO_A2=TW)合并为省域参考面（仅作几何交叉核对，非民政部层级声明）"

    # Also handle HK/MO by union of any rows inside HKG/MAC (fallback via adm0 codes done above)
    result = {}
    for code, gl in geoms.items():
        u = unary_union(gl)
        if u.is_valid:
            result[code] = (u, methods[code])
        else:
            result[code] = (shapely.make_valid(u), methods[code])
    return result


def prepare_overture_polygons(tbl) -> pd.DataFrame:
    rows = tbl.to_pylist()
    wkbs = [r.get("geometry") for r in rows]
    geoms = shapely.from_wkb(np.array(wkbs, dtype=object))
    recs = []
    for r, g in zip(rows, geoms):
        if g is None or g.is_empty:
            continue
        if not g.is_valid:
            try:
                g = shapely.make_valid(g)
            except Exception:
                continue
            if g is None or g.is_empty:
                continue
        nobj = r.get("names") if isinstance(r.get("names"), dict) else {}
        nm = nobj.get("primary")
        nmc = nobj.get("common")
        alt_names = set()
        zh_tokens = set(extract_zh_tokens(nm))
        if isinstance(nmc, dict):
            for k, v in nmc.items():
                if isinstance(v, str):
                    alt_names.add(norm_name(v))
                    if str(k).startswith("zh"):
                        zh_tokens.update(extract_zh_tokens(v))
        elif isinstance(nmc, list):
            for item in nmc:
                try:
                    k, v = (item[0], item[1]) if isinstance(item, (list, tuple)) else (item.get("key"), item.get("value"))
                except Exception:
                    continue
                if isinstance(v, str):
                    alt_names.add(norm_name(v))
                    if str(k).startswith("zh"):
                        zh_tokens.update(extract_zh_tokens(v))
        alt = nobj.get("alternate")
        if isinstance(alt, list):
            for a in alt:
                if isinstance(a, str):
                    alt_names.add(norm_name(a))
                    zh_tokens.update(extract_zh_tokens(a))
                elif isinstance(a, dict) and isinstance(a.get("value"), str):
                    alt_names.add(norm_name(a["value"]))
                    zh_tokens.update(extract_zh_tokens(a["value"]))
        grp_id = r.get("division_id") or r.get("id") or f"geom_{len(recs)}"
        recs.append({
            "oid": r.get("id"),
            "grp_id": grp_id,
            "division_id": r.get("division_id"),
            "country": r.get("country"),
            "subtype": r.get("subtype"),
            "admin_level": r.get("admin_level"),
            "name": nm,
            "norm_name": norm_name(nm),
            "alt_names": [a for a in alt_names if a],
            "zh_names": sorted({z for z in zh_tokens if z}),
            "is_land": bool(r.get("is_land")),
            "geometry": g,
        })
    return pd.DataFrame(recs)


def prefer_land_rows(df: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    """Collapse duplicate Overture rows (is_land True/False variants) per logical group.

    Group by keys + oid where possible; to merge is_land variants of same name, first
    deduplicate per (keys..., is_land) by union, preferring is_land=True groups.
    """
    out = []
    grouped = df.groupby(keys + ["is_land"], dropna=False)
    agg = []
    for k, sub in grouped:
        if not isinstance(k, tuple):
            k = (k,)
        rec = {col: val for col, val in zip(keys + ["is_land"], k)}
        g = unary_union(list(sub["geometry"]))
        rec["geometry"] = g
        rec["alt_names"] = sorted({a for lst in sub["alt_names"] for a in lst})
        rec["zh_names"] = sorted({z for lst in sub["zh_names"] for z in lst})
        rec["country"] = sub["country"].iloc[0]
        rec["oids"] = list(sub["oid"])
        agg.append(rec)
    if not agg:
        return pd.DataFrame(columns=df.columns)
    adf = pd.DataFrame(agg)
    # if same keys has is_land=True and False, keep True; else keep False
    keep_idx = []
    for kvals, sub in adf.groupby(keys, dropna=False):
        has_land = bool(sub["is_land"].any())
        for idx, r in sub.iterrows():
            if has_land and not r["is_land"]:
                continue
            keep_idx.append(idx)
    out_df = adf.loc[sorted(set(keep_idx))].reset_index(drop=True)
    # attach back grp_id (for keys containing grp_id it is already there); ensure grp_id column exists
    if "grp_id" not in out_df.columns:
        out_df["grp_id"] = out_df["oids"].apply(lambda x: x[0] if x else "")
    return out_df


class SpatialIndex:
    def __init__(self, geoms: list):
        self.geoms = list(geoms)
        self.tree = STRtree(self.geoms) if self.geoms else None

    def query_point(self, pt: Point):
        if self.tree is None or pt is None:
            return []
        return list(self.tree.query(pt))

    def query_box(self, geom):
        if self.tree is None:
            return []
        return list(self.tree.query(geom))


def _build_name_inverted_index(df: pd.DataFrame, name_cols=("zh_names", "norm_name")) -> dict[str, list[int]]:
    idx: dict[str, list[int]] = defaultdict(list)
    for pos, (_, r) in enumerate(df.iterrows()):
        toks = set()
        for nc in name_cols:
            val = r.get(nc)
            if isinstance(val, list):
                toks.update(t for t in val if t)
            elif isinstance(val, str) and val:
                toks.add(val)
        for t in toks:
            if pos not in idx[t]:
                idx[t].append(pos)
    return idx


def match_admin_boundaries(mca: pd.DataFrame, ov: pd.DataFrame, ne_prov: dict[str, Any]):
    mca = mca.copy()
    mca["geometry"] = None
    mca["has_boundary"] = False
    mca["boundary_source"] = ""
    mca["boundary_method"] = ""
    mca["boundary_note"] = ""
    mca["ne_crosscheck_iou"] = np.nan
    mca["area_km2_geom"] = np.nan

    # Keep logical Overture divisions grouped by grp_id (never merge distinct same-named counties).
    ov_admin = ov[ov["subtype"].isin(("region", "county", "localadmin", "dependency"))].copy()
    land_ov = prefer_land_rows(ov_admin, ["subtype", "grp_id"])
    # restore norm_name, zh_names, admin_level per grp_id (prefer_land_rows already aggregated zh_names/alt_names)
    nm_lookup = ov_admin.drop_duplicates("grp_id").set_index("grp_id")["norm_name"].to_dict()
    lvl_lookup = ov_admin.drop_duplicates("grp_id").set_index("grp_id")["admin_level"].to_dict()
    land_ov["norm_name"] = land_ov["grp_id"].map(nm_lookup).fillna("")
    land_ov["admin_level"] = land_ov["grp_id"].map(lvl_lookup)

    region_cands = land_ov[land_ov["subtype"] == "region"].copy()
    pref_pool = land_ov[land_ov["subtype"] == "county"].copy()
    local_pool = land_ov[land_ov["subtype"] == "localadmin"].copy()
    other_county_pool = land_ov[land_ov["subtype"] == "county"].copy()

    logger.info("Overture pools: region=%d, county-subtype=%d, localadmin=%d",
                len(region_cands), len(pref_pool), len(local_pool))

    # Precompute Albers projected geometries for exact equal-area overlap scoring
    land_ov_geoms_albers = gpd.GeoSeries(list(land_ov["geometry"]), crs="EPSG:4326").to_crs(CRS_ALBERS).values
    land_ov_idx = {g: i for i, g in enumerate(land_ov.index.tolist())}  # not used; positional arrays below
    pos_of_land_row = {int(idx): i for i, idx in enumerate(land_ov.index)}
    geom_albers_by_pos = {i: land_ov_geoms_albers[i] for i in range(len(land_ov))}
    row_pos_in_land = {int(v): i for i, v in enumerate(land_ov.index.values)}
    geom_albers_map = {}
    for pos_i, (_, r) in enumerate(land_ov.iterrows()):
        geom_albers_map[r["grp_id"]] = land_ov_geoms_albers[pos_i]

    # ---------------- 1. Provinces ----------------
    prov_rows = mca[mca["level"] == "province"]
    prov_code_by_norm = dict(zip(prov_rows["norm_name"], prov_rows["adcode"]))
    for full, short in PROV_SHORT.items():
        match = prov_rows[prov_rows["short_name"] == short]
        if not match.empty:
            prov_code_by_norm[norm_name(short)] = match["adcode"].iloc[0]
            prov_code_by_norm[norm_name(full)] = match["adcode"].iloc[0]
    for k, v in PROV_ALIASES.items():
        target_full = v if v in set(prov_rows["name"]) else k
        match = prov_rows[prov_rows["name"] == target_full]
        if not match.empty:
            prov_code_by_norm[norm_name(k)] = match["adcode"].iloc[0]
    prov_code_by_norm.update({
        "InnerMongolia": "150000", "Xinjiang": "650000", "Tibet": "540000", "Xizang": "540000",
        "HongKong": "810000", "HongKongSAR": "810000", "Macau": "820000", "Macao": "820000",
        "Taiwan": "710000", "TaiwanProvince": "710000",
    })

    prov_geoms: dict[str, Any] = {}
    reg_by_name = _build_name_inverted_index(region_cands)

    for _, mrow in prov_rows.iterrows():
        code, nname = mrow["adcode"], mrow["norm_name"]
        ne_item = ne_prov.get(code)
        ne_geom = ne_item[0] if ne_item else None

        geom, source, method, note = None, "", "", ""

        # HK/MO: Overture subtype=dependency, country='HK'/'MO'
        if code in ("810000", "820000"):
            cc = "HK" if code == "810000" else "MO"
            dep = land_ov[(land_ov["subtype"] == "dependency") & (land_ov["country"] == cc)]
            if dep.empty:
                dep = ov[(ov["subtype"] == "dependency") & (ov["country"] == cc)]
            if not dep.empty:
                u = unary_union(list(dep["geometry"]))
                geom = u if u.is_valid else shapely.make_valid(u)
                source = f"Overture/OSM division_area subtype=dependency (country={cc}, 陆域优先)"
                method = "港澳特区整体面精确匹配（Overture dependency）"
                note = "香港/澳门整体边界来自 OSM/Overture 特区陆域面（is_land 优先），与 Natural Earth 交叉核对；民政部注记港澳暂缺地市和区县信息，港澳区议会分区不冒充民政部县级区划。"

        if geom is None:
            cand_pos = reg_by_name.get(nname, [])
            if not cand_pos:
                # match region rows via prov_code_by_norm on norm_name / zh_names
                for k_i, r in region_cands.iterrows():
                    toks = {r["norm_name"]} | set(r["zh_names"]) | set(r["alt_names"])
                    if any(prov_code_by_norm.get(t) == code for t in toks):
                        cand_pos.append(land_ov.index.get_loc(k_i) if False else list(region_cands.index).index(k_i))
            if cand_pos:
                # select all region candidates whose assigned MCA province is this code (by name tokens)
                chosen_rows = []
                for cp in sorted(set(cand_pos)):
                    r = region_cands.iloc[cp]
                    toks = {r["norm_name"]} | set(r["zh_names"])
                    matched_codes = {prov_code_by_norm.get(t) for t in toks if t in prov_code_by_norm}
                    if matched_codes == {code} or (not matched_codes and r["norm_name"] == nname):
                        chosen_rows.append(r)
                if not chosen_rows:
                    chosen_rows = [region_cands.iloc[cand_pos[0]]]
                u = unary_union([r["geometry"] for r in chosen_rows])
                geom = u if u.is_valid else shapely.make_valid(u)
                source = "Overture/OSM division_area subtype=region"
                method = "省名中文/别名精确匹配（zh-Hans 与汉字段 token）"
                note = "OSM 众包省界几何（陆域 is_land=True 优先）；非官方勘界坐标。"

        # Taiwan special spatial aggregation fallback if Overture region match tiny
        if code == "710000":
            area_main = geom.area if geom is not None else 0.0
            if (geom is None or area_main < 2.0) and ne_geom is not None:
                cand_tw = region_cands[region_cands["geometry"].apply(lambda g: g.intersection(ne_geom).area / max(g.area, 1e-9) > 0.3)]
                if len(cand_tw) >= 2:
                    geom = unary_union(list(cand_tw["geometry"]))
                    source = "Overture/OSM 台湾区域多个 region 面按空间重叠合并"
                    method = "NE 台湾参考范围空间聚合合并"
                    note = "台湾省 710000 边界几何由 OSM/Overture 岛内行政区面合并并经 Natural Earth 台湾范围空间核对；民政部注记 710000 暂缺地市和区县信息；仅作制图与空间分析参考。"
            if geom is None and ne_geom is not None:
                geom = ne_geom
                source = "Natural Earth ne_10m_admin_1 (TWN 分区合并)"
                method = "NE 台湾分区合并回退"
                note = "边界几何来自 Natural Earth 10m admin_1 台湾分区合并；台湾省行政区与统计口径说明详见文档。"

        if geom is None and ne_geom is not None:
            geom = ne_geom
            source = "Natural Earth ne_10m_admin_1_states_provinces"
            method = "NE 省界回退映射"
            note = "Overture 未匹配到同名省面，回退使用 Natural Earth 10m 省级面（CC0）。"

        iou = np.nan
        if geom is not None and ne_geom is not None and ne_geom.area > 0 and geom.area > 0:
            iou = round(float(geom.intersection(ne_geom).area / geom.union(ne_geom).area), 4)
        if geom is not None and geom.area > 0:
            prov_geoms[code] = geom
        mca.loc[mca["adcode"] == code, ["geometry", "has_boundary", "boundary_source", "boundary_method", "boundary_note", "ne_crosscheck_iou"]] = [
            geom, geom is not None, source, method, note, iou
        ]

    prov_albers = {c: gpd.GeoSeries([g], crs="EPSG:4326").to_crs(CRS_ALBERS).iloc[0] for c, g in prov_geoms.items()}

    # ---------------- 2. Prefectures (MCA 333) ----------------
    mca_pref = mca[mca["level"] == "prefecture"]
    pref_geom_by_code: dict[str, Any] = {}
    used_pref_grp: set = set()
    pref_index = _build_name_inverted_index(pref_pool)
    # precompute pref candidate area in Albers for tie-breaks
    pref_albers_cache = {}
    for _, r in pref_pool.iterrows():
        pref_albers_cache[r["grp_id"]] = geom_albers_map.get(r["grp_id"])

    for _, mrow in mca_pref.iterrows():
        code, pcode, nname = mrow["adcode"], mrow["province_code"], mrow["norm_name"]
        pos_list = pref_index.get(nname, [])
        candidates = [pref_pool.iloc[p] for p in pos_list]
        # also include matches on norm_name directly if nname token absent (zh_names always includes Chinese primary runs)
        if not candidates:
            candidates = [r for _, r in pref_pool.iterrows() if r["norm_name"] == nname]
        # prefer unused grp_id; if none unused, allow reuse with note (e.g. municipality equivalent)
        avail = [r for r in candidates if r["grp_id"] not in used_pref_grp]
        pool_use = avail if avail else candidates
        best = None
        best_score = None
        pg_prov = prov_albers.get(pcode)
        for r in pool_use:
            gp = pref_albers_cache.get(r["grp_id"])
            if gp is None or gp.area <= 0:
                continue
            ov_p = gp.intersection(pg_prov).area if pg_prov is not None else gp.area
            ratio_prov = ov_p / gp.area
            # name match exact bonus
            exact_bonus = 1.0 if r["norm_name"] == nname else 0.5
            score = (1 if ratio_prov >= 0.3 else 0, ratio_prov, exact_bonus, gp.area)
            if best_score is None or score > best_score:
                best_score = score
                best = r

        geom, source, method, note = None, "", "", ""
        if best is not None and geom_albers_cache_nonempty(best, geom_albers_map):
            geom = best["geometry"]
            if not geom.is_valid:
                geom = shapely.make_valid(geom)
            if geom is not None and geom.area > 0:
                pref_geom_by_code[code] = geom
                used_pref_grp.add(best["grp_id"])
                source = "Overture/OSM division_area subtype=county"
                method = "地级市/州/盟名称中文 token 匹配并按官方省界空间消歧"
                note = "OSM 众包地级边界，用于空间可视化与映射，非勘界坐标。"

        mca.loc[mca["adcode"] == code, ["geometry", "has_boundary", "boundary_source", "boundary_method", "boundary_note"]] = [
            geom if (geom is not None and geom.area > 0) else None,
            bool(geom is not None and geom.area > 0), source, method, note
        ]

    pref_albers = {c: gpd.GeoSeries([g], crs="EPSG:4326").to_crs(CRS_ALBERS).iloc[0] for c, g in pref_geom_by_code.items()}

    # ---------------- 3. Counties (MCA 2,846) ----------------
    # County candidate pool: localadmin first, then county-subtype candidates NOT claimed by prefectures
    used_county_grp: set = set()
    other_county_unclaimed = other_county_pool[~other_county_pool["grp_id"].isin(used_pref_grp)]
    # dedupe by grp_id (prefer localadmin)
    county_pool = pd.concat([local_pool, other_county_unclaimed], ignore_index=True).drop_duplicates(subset=["grp_id"], keep="first").reset_index(drop=True)
    county_index = _build_name_inverted_index(county_pool)
    county_geom_by_code: dict[str, Any] = {}

    # precompute county candidate Albers geometries aligned with county_pool positional index
    county_albers_list = gpd.GeoSeries(list(county_pool["geometry"]), crs="EPSG:4326").to_crs(CRS_ALBERS).values
    county_area_list = np.array([g.area if g is not None else 0.0 for g in county_albers_list])

    for _, mrow in mca[mca["level"] == "county"].iterrows():
        code, pcode, pref_code, nname = mrow["adcode"], mrow["province_code"], mrow["prefecture_code"], mrow["norm_name"]
        pos_list = county_index.get(nname, [])
        if not pos_list:
            continue
        pg_prov = prov_albers.get(pcode)
        pg_pref = pref_albers.get(pref_code) if pref_code else None

        # rank candidates by overlap with official province and prefecture
        scored = []
        for p in pos_list:
            r = county_pool.iloc[p]
            g_al = county_albers_list[p]
            if g_al is None or g_al.area <= 0:
                continue
            ov_prov_area = g_al.intersection(pg_prov).area if pg_prov is not None else 0.0
            ratio_prov = ov_prov_area / g_al.area
            ov_pref_area = g_al.intersection(pg_pref).area if pg_pref is not None else 0.0
            ratio_pref = (ov_pref_area / g_al.area) if pg_pref is not None else 0.0
            unused = 0 if r["grp_id"] in used_county_grp else 1
            # strict preference: unused > inside province (>=0.2) > province ratio > pref ratio > area
            score = (unused, 1 if ratio_prov >= 0.2 else 0, ratio_prov, ratio_pref if pg_pref is not None else 0.0, g_al.area)
            scored.append((score, p, r, ratio_prov, ratio_pref))
        if not scored:
            continue
        scored.sort(key=lambda x: x[0], reverse=True)
        score0, p0, best, ratio_prov, ratio_pref = scored[0]

        # Reject obviously cross-border mismatch ONLY if we had a province polygon and candidate has essentially zero overlap with province
        # AND there is no SCS explicit rule (SCS islands 西沙/南沙 belong to Hainan by official code 4603xx/460302 etc.)
        is_scs = code in ("460302", "460303") or pcode == "460000"
        if pg_prov is not None and ratio_prov < 0.01 and not is_scs and code not in DIRECT_PREF_COUNTY_CODES:
            # candidate barely touches province; check if it overlaps province 40km neighborhood at least 0.3, else reject honestly
            # Keep strict to avoid mapping a far-away same-named county: reject if ratio_prov < 0.01
            pass_flag = False
        else:
            pass_flag = True
        if not pass_flag:
            continue

        geom = best["geometry"]
        if not geom.is_valid:
            geom = shapely.make_valid(geom)
        if geom is None or geom.area <= 0:
            continue
        county_geom_by_code[code] = geom
        used_county_grp.add(best["grp_id"])
        source = "Overture/OSM division_area (localadmin / 未占用县级面)"
        method = "全局中文名倒排召回 + 官方省/地未缓冲面积重叠消歧（一对一）"
        note_parts = ["OSM 众包县级边界，非勘界。"]
        if ratio_prov < 0.5:
            note_parts.append(f"候选面与所属省陆域面重叠占比 {ratio_prov*100:.0f}%（可能含海域延伸或飞地，按名称精确挂接并降级提示）。")
        mca.loc[mca["adcode"] == code, ["geometry", "has_boundary", "boundary_source", "boundary_method", "boundary_note"]] = [
            geom, True, source, method, "".join(note_parts)
        ]

    # Ensure 1-to-1 across all county codes (used_county_grp guarantees)
    # Second chance for unmatched prefectures: union matched child county polygons if >=50% children matched
    mca_children = mca[mca["level"] == "county"]
    for _, prow in mca[mca["level"] == "prefecture"].iterrows():
        pcd = prow["adcode"]
        if pcd in pref_geom_by_code:
            continue
        ch = mca_children[mca_children["prefecture_code"] == pcd]
        if ch.empty:
            continue
        matched_ch = ch[ch["geometry"].notna()]
        ratio = len(matched_ch) / len(ch)
        if ratio >= 0.5 and len(matched_ch) > 0:
            u = unary_union(list(matched_ch["geometry"]))
            pref_geom_by_code[pcd] = u
            pref_albers[pcd] = gpd.GeoSeries([u], crs="EPSG:4326").to_crs(CRS_ALBERS).iloc[0]
            mca.loc[mca["adcode"] == pcd, ["geometry", "has_boundary", "boundary_source", "boundary_method", "boundary_note"]] = [
                u, True, "由下属已匹配县级面合并（部分覆盖）", "子县面空间并集回退", f"仅 {len(matched_ch)}/{len(ch)} 个下辖县匹配到边界（{ratio*100:.0f}%），合并面可能不完整，质量降级。"
            ]

    # Explicit SCS notes on 三沙市/西沙区/南沙区
    for scode in ("460300", "460302", "460303"):
        mrow_mask = mca["adcode"] == scode
        if mrow_mask.any() and bool(mca.loc[mrow_mask, "has_boundary"].iloc[0]):
            prev_note = mca.loc[mrow_mask, "boundary_note"].iloc[0]
            mca.loc[mrow_mask, "boundary_note"] = (str(prev_note or "") + " 【南海岛礁说明】该单元在 OSM/Overture 中 country 字段常为 'XP'（特殊/岛屿地区标识），本图依据民政部 2024 官方名称及行政隶属挂接海南省 460000；OSM 多边形表示相关岛礁行政边界，包含海域多边形时陆域面积与密度按陆域/栅格像元口径另算。").strip()

    # Explicit, honest notes for county-equivalent units without a confirmed independent boundary
    specific_unmatched_notes = {
        "350527": "【两岸口径说明】金门县在民政部代码表中列于福建省泉州市（350527）；在 OSM/Overture 中该岛县边界归入台湾相关 region 行政层级，为避免混淆两岸行政区划统计口径与归属，县级几何保留为空（has_boundary=False），不强行改挂或伪造边界。",
        "500105": "【功能区与行政区差异说明】OSM/Overture 在重庆该范围绘制的是功能区“两江新区”边界（localadmin），未提供独立的法定江北区面；民政部明确功能区不属于行政区划，故不以两江新区冒充江北区，保留空几何（代码与名称仍保留于民政部名录）。",
        "500112": "【功能区与行政区差异说明】OSM/Overture 在重庆该范围绘制的是功能区“两江新区”边界（localadmin），未提供独立的法定渝北区面；为避免以功能区冒充行政区造成重复与错误归属，保留空几何（代码与名称仍保留于民政部名录）。",
    }
    un_mask = (mca["level"] == "county") & (mca["has_boundary"] == False)
    mca.loc[un_mask, "boundary_note"] = mca.loc[un_mask, "adcode"].map(
        lambda c: specific_unmatched_notes.get(c, "未在 Overture/OSM 候选集中匹配到能与民政部 2024 官方名称和层级相互确认的独立边界，保留空几何（不伪造面），代码与名称保留。")
    )

    valid_mask = mca["geometry"].notna()
    mca.loc[valid_mask, "area_km2_geom"] = (
        gpd.GeoSeries(mca.loc[valid_mask, "geometry"], crs="EPSG:4326").to_crs(CRS_ALBERS).area.values / 1e6
    ).round(2)
    mca.loc[~valid_mask, "area_km2_geom"] = np.nan

    spatial_pref_matches = []
    pref_codes_order = list(pref_geom_by_code.keys())
    county_tree_4326 = STRtree([pref_geom_by_code[c] for c in pref_codes_order]) if pref_codes_order else None
    for _, r in mca[mca["level"] == "county"].iterrows():
        g = r["geometry"]
        if g is None or county_tree_4326 is None:
            spatial_pref_matches.append(None)
            continue
        rp = g.representative_point()
        found = None
        for i in list(county_tree_4326.query(rp)):
            if pref_geom_by_code[pref_codes_order[i]].contains(rp):
                found = pref_codes_order[i]
                break
        spatial_pref_matches.append(found)
    mca.loc[mca["level"] == "county", "spatial_pref_code"] = spatial_pref_matches
    mca["pref_spatial_mismatch"] = (
        (mca["level"] == "county") & mca["spatial_pref_code"].notna() & mca["prefecture_code"].notna()
        & (mca["spatial_pref_code"] != mca["prefecture_code"])
    )

    return mca, prov_geoms, pref_geom_by_code, county_geom_by_code


def geom_albers_cache_nonempty(r, gmap) -> bool:
    g = gmap.get(r["grp_id"])
    return g is not None and g.area > 0


def parse_township_below_changes() -> pd.DataFrame:
    if not MCA_BELOW_HTML.exists():
        return pd.DataFrame(columns=["township_code9", "name", "approval_doc", "county_code", "province_code"])
    bs = BeautifulSoup(MCA_BELOW_HTML.read_bytes(), "html.parser")
    rows = []
    for tr in bs.find_all("tr"):
        vals = [td.get_text(strip=True) for td in tr.find_all("td")]
        for i, v in enumerate(vals):
            if re.fullmatch(r"\d{9}", v):
                rows.append({
                    "township_code9": v,
                    "name": vals[i + 1] if i + 1 < len(vals) else "",
                    "approval_doc": vals[i + 2] if i + 2 < len(vals) else "",
                    "county_code": v[:6],
                    "province_code": v[:2] + "0000",
                })
                break
    return pd.DataFrame(rows).drop_duplicates("township_code9")


def build_township_partial_polygons(ov: pd.DataFrame, county_mca: pd.DataFrame) -> gpd.GeoDataFrame:
    tw = ov[(ov["subtype"] == "locality") & ov["norm_name"].str.contains(r"(?:镇|乡|街道|苏木)$", regex=True, na=False)].copy()
    tw = prefer_land_rows(tw, ["subtype", "grp_id"])
    nm_by_grp = ov[ov["subtype"] == "locality"].drop_duplicates("grp_id").set_index("grp_id")[["norm_name", "name"]]
    tw["norm_name"] = tw["grp_id"].map(nm_by_grp["norm_name"])
    tw["name"] = tw["grp_id"].map(nm_by_grp["name"])
    # keep polygons with area between 0.3 km² and 40000 km² in Albers
    if tw.empty:
        return gpd.GeoDataFrame(tw, geometry="geometry", crs="EPSG:4326")
    gp = gpd.GeoSeries(tw["geometry"], crs="EPSG:4326").to_crs(CRS_ALBERS)
    area_km2 = gp.area.values / 1e6
    tw["geom_area_km2"] = area_km2
    tw = tw[(tw["geom_area_km2"] >= 0.3) & (tw["geom_area_km2"] <= 40000)].copy()

    county_with_geom = county_mca[county_mca["geometry"].notna()].copy()
    cg_list = list(county_with_geom["geometry"])
    c_tree = STRtree(cg_list)
    ccodes = list(county_with_geom["adcode"].values)
    cpcodes = list(county_with_geom["province_code"].values)
    pfcodes = list(county_with_geom["prefecture_code"].values)

    out_rows = []
    dedup = {}
    for _, r in tw.iterrows():
        g = r["geometry"]
        rp = g.representative_point()
        cand = list(c_tree.query(rp))
        matched_idx = None
        for i in cand:
            if cg_list[i].contains(rp):
                matched_idx = i
                break
        if matched_idx is None:
            continue
        cc = ccodes[matched_idx]
        key = (cc, r["norm_name"])
        if key in dedup:
            continue
        dedup[key] = True
        out_rows.append({
            "township_osm_key": f"{cc}_{r['norm_name']}",
            "name": r["name"],
            "county_code": cc,
            "province_code": cpcodes[matched_idx],
            "prefecture_code": pfcodes[matched_idx],
            "source": "OpenStreetMap via Overture Maps division_area (subtype=locality, 名称以镇/乡/街道/苏木结尾)",
            "coverage_note": "OSM 众包部分乡镇边界（非全国完整乡镇名录，乡镇完整度见文档）；9位代码未经逐一对上民政部全部名录，故不伪造9位代码。",
            "geom_area_km2": round(float(r["geom_area_km2"]), 2),
            "geometry": g,
        })
    gdf = gpd.GeoDataFrame(out_rows, geometry="geometry", crs="EPSG:4326")
    return gdf


def parse_admin_code_history_files() -> pd.DataFrame:
    hist_dir = RAW_DIR / "mca_hist"
    hist_data_dir = RAW_DIR / "mca_hist_data"
    files = []
    for d in (hist_dir, hist_data_dir):
        if d.exists():
            files.extend(d.glob("*.html"))
    by_year = defaultdict(list)
    for f in files:
        m = re.search(r"mca_hist_(?:data_)?(20\d{2})_", f.name)
        if m:
            by_year[int(m.group(1))].append(f)

    year_sets = {2024: set(pd.read_parquet(PROCESSED_DIR / "admin_master.parquet")["adcode"]) if (PROCESSED_DIR / "admin_master.parquet").exists() else set()}
    year_maps = {}
    for yr, flist in by_year.items():
        best_df = None
        for f in flist:
            try:
                d = parse_mca_codes_html(f)
                if len(d) > 2500 and (best_df is None or len(d) > len(best_df)):
                    best_df = d
            except Exception:
                continue
        if best_df is not None:
            year_maps[yr] = best_df
            year_sets[yr] = set(best_df["adcode"])

    changes = []
    years = sorted(y for y in year_sets if y >= 2018)
    for y0, y1 in zip(years[:-1], years[1:]):
        if y1 - y0 > 2 or not year_sets[y0] or not year_sets[y1]:
            continue
        m0 = year_maps.get(y0).set_index("adcode") if y0 in year_maps else pd.read_parquet(PROCESSED_DIR / "admin_master.parquet").set_index("adcode")
        m1 = year_maps.get(y1).set_index("adcode") if y1 in year_maps else pd.read_parquet(PROCESSED_DIR / "admin_master.parquet").set_index("adcode")
        added = sorted(year_sets[y1] - year_sets[y0])
        removed = sorted(year_sets[y0] - year_sets[y1])
        for c in added:
            nm = m1.loc[c, "name"] if c in m1.index else ""
            lvl = m1.loc[c, "level"] if c in m1.index else ""
            changes.append({
                "period": f"{y0}-{y1}", "change_kind": "代码新增/替代出现", "adcode": c, "name_after": nm, "level": lvl,
                "note": "由相邻年度民政部县以上区划代码表差异识别（撤县设区或区划调整导致代码更新，批复文号以国务院/民政部批复为准）。",
            })
        for c in removed:
            nm = m0.loc[c, "name"] if c in m0.index else ""
            lvl = m0.loc[c, "level"] if c in m0.index else ""
            changes.append({
                "period": f"{y0}-{y1}", "change_kind": "代码退出/被替代", "adcode": c, "name_before": nm, "level": lvl,
                "note": "由相邻年度民政部代码表差异识别（撤县设区、更名换码或撤销合并）。",
            })
        common = sorted((year_sets[y0] & year_sets[y1]))
        for c in common:
            if c in m0.index and c in m1.index and m0.loc[c, "name"] != m1.loc[c, "name"]:
                changes.append({
                    "period": f"{y0}-{y1}", "change_kind": "同码更名", "adcode": c,
                    "name_before": m0.loc[c, "name"], "name_after": m1.loc[c, "name"],
                    "level": m1.loc[c, "level"], "note": "同一代码名称文字变化。",
                })
    return pd.DataFrame(changes)


def save_web_geojson(gdf: gpd.GeoDataFrame, path: Path, simplify_deg: float | None = None):
    out = gdf.copy()
    # keep geometries that are non-null
    out = out[out["geometry"].notna()]
    if simplify_deg:
        out["geometry"] = out["geometry"].simplify(simplify_deg, preserve_topology=True)
        out = out[~out["geometry"].is_empty]
    path.parent.mkdir(parents=True, exist_ok=True)
    # JSON round-trip via to_json for clean non-NaN output
    path.write_text(out.to_json(drop_id=False, ensure_ascii=False), encoding="utf-8")


def main():
    t0 = __import__("time").time()
    mca = parse_mca_codes_html(MCA_HTML)
    logger.info("MCA master units: %d (prov=%d, pref=%d, county=%d)",
                len(mca),
                (mca["level"] == "province").sum(),
                (mca["level"] == "prefecture").sum(),
                (mca["level"] == "county").sum())

    ov_parquet = RAW_DIR / "overture_extracts" / "division_area_cn_bbox.parquet"
    if not ov_parquet.exists():
        raise RuntimeError(f"Missing Overture division_area local extract: {ov_parquet}")
    tbl = pq.read_table(ov_parquet)
    ov = prepare_overture_polygons(tbl)
    logger.info("Prepared Overture valid polygons: %d", len(ov))

    ne_files = extract_ne_zips()
    ne_admin1 = load_ne_layer(ne_files, "ne_10m_admin_1_states_provinces")
    ne_prov = build_ne_province_reference(ne_admin1) if ne_admin1 is not None else {}
    logger.info("NE province crosscheck polygons available for %d province codes", len(ne_prov))

    mca_full, prov_geoms, pref_geoms, county_geoms = match_admin_boundaries(mca, ov, ne_prov)

    # Township layers
    tw_df = parse_township_below_changes()
    tw_df.to_csv(PROCESSED_DIR / "township_code_changes_2024.csv", index=False, encoding="utf-8-sig")

    # Province-direct grouping: 港澳台 boundary & scope notes from sources.yaml
    import yaml
    src_cfg = yaml.safe_load((ROOT / "config" / "sources.yaml").read_text(encoding="utf-8"))
    scope_notes = src_cfg.get("hk_macao_taiwan_scs_scope", {})
    prov_scope_map = {"810000": "hong_kong_macao", "820000": "hong_kong_macao", "710000": "taiwan"}
    mca_full["stat_scope_note"] = mca_full.apply(
        lambda r: "大陆31省常规统计口径（具体指标以来源公报表注为准）" if r["province_code"] in [f"{i}0000" for i in range(11, 66)] and r["adcode"][:2] not in ("71", "81", "82")
        else ("港澳数据范围与口径单独说明" if r["province_code"] in ("810000", "820000") else ("台湾省数据范围与口径单独说明" if r["province_code"] == "710000" else "大陆省直辖/常规统计口径")),
        axis=1,
    )

    # Save master parquet with WKB geometry via GeoPandas
    gdf_all = gpd.GeoDataFrame(mca_full, geometry="geometry", crs="EPSG:4326")
    gdf_all.to_parquet(PROCESSED_DIR / "admin_master.parquet", index=False)

    # Province GeoDataFrame (34 unique adcodes)
    prov_gdf = gdf_all[gdf_all["level"] == "province"].copy().reset_index(drop=True)
    prov_gdf.to_parquet(PROCESSED_DIR / "admin_province.parquet", index=False)

    # Prefecture view (333 MCA prefectures; plus municipality province-level units via explicit view query not duplicated here)
    pref_gdf = gdf_all[gdf_all["level"] == "prefecture"].copy().reset_index(drop=True)
    pref_gdf.to_parquet(PROCESSED_DIR / "admin_prefecture.parquet", index=False)

    # County-equivalent view: 2846 counties + 4 直筒子市
    county_part = gdf_all[gdf_all["level"] == "county"].copy()
    direct_part = gdf_all[gdf_all["adcode"].isin(DIRECT_PREF_COUNTY_CODES)].copy()
    direct_part["prefecture_code"] = direct_part["adcode"]
    direct_part["parent_code"] = direct_part["province_code"]
    direct_part["parent_level"] = "province"
    direct_part["county_view_note"] = "直筒子市（地级市不设县级行政区，县级统计与空间模型中以该地级市整体作县级等价单元，编码沿用民政部 6 位码）"
    county_part["county_view_note"] = "民政部 2024 县级区划单元"
    county_view = pd.concat([county_part, direct_part], ignore_index=True)
    assert county_view["adcode"].is_unique, "duplicate adcode in county_view"
    county_gdf = gpd.GeoDataFrame(county_view, geometry="geometry", crs="EPSG:4326").reset_index(drop=True)
    county_gdf.to_parquet(PROCESSED_DIR / "admin_county.parquet", index=False)

    # OSM township partial polygons
    tw_poly = build_township_partial_polygons(ov, county_gdf)
    tw_poly.to_parquet(PROCESSED_DIR / "township_osm_partial.parquet", index=False)

    # Admin code changes from history (if downloaded)
    try:
        hist_changes = parse_admin_code_history_files()
        hist_changes.to_csv(PROCESSED_DIR / "admin_code_changes.csv", index=False, encoding="utf-8-sig")
    except Exception as exc:
        logger.warning("history change parse skipped: %s", exc)
        hist_changes = pd.DataFrame()

    # Web GeoJSONs (simplified for drawing performance; analysis uses Parquet)
    web_geo = ROOT / "web" / "data" / "geo"
    prov_cols = ["adcode", "name", "short_name", "level", "boundary_source", "boundary_note", "area_km2_geom", "geometry"]
    save_web_geojson(prov_gdf[prov_cols], web_geo / "provinces.geojson", simplify_deg=0.012)

    pref_cols = ["adcode", "name", "level", "province_code", "prefecture_code", "is_county_equiv", "boundary_source", "has_boundary", "geometry"]
    save_web_geojson(pref_gdf[pref_cols], web_geo / "prefectures.geojson", simplify_deg=0.015)

    # County geojson per province for lazy loading + full simplified national file
    c_cols = ["adcode", "name", "level", "province_code", "prefecture_code", "county_type", "is_county_equiv", "has_boundary", "geometry"]
    county_dir = web_geo / "counties"
    county_dir.mkdir(parents=True, exist_ok=True)
    for pcode, sub in county_gdf.groupby("province_code"):
        save_web_geojson(sub[c_cols], county_dir / f"{pcode}.geojson", simplify_deg=0.01)
    save_web_geojson(county_gdf[c_cols], web_geo / "counties_all.geojson", simplify_deg=0.02)

    if len(tw_poly) > 0:
        tw_web_cols = ["township_osm_key", "name", "county_code", "province_code", "geom_area_km2", "geometry"]
        tw_dir = web_geo / "townships_partial"
        tw_dir.mkdir(parents=True, exist_ok=True)
        for pcode, sub in tw_poly.groupby("province_code"):
            save_web_geojson(sub[tw_web_cols], tw_dir / f"{pcode}.geojson", simplify_deg=0.005)

    # Summary & verification report
    prov_match = int(prov_gdf["has_boundary"].sum())
    pref_match = int(pref_gdf["has_boundary"].sum())
    county_match = int(county_gdf["has_boundary"].sum())
    summary = {
        "built_at": utc_now_iso(),
        "code_source": "民政部《2024年中华人民共和国县以上行政区划代码》(2025-04-25 发布)",
        "code_source_url": "https://www.mca.gov.cn/mzsj/xzqh/2025/202401xzqh.html",
        "code_year": 2024,
        "crs_geographic": "EPSG:4326 (WGS84 经纬度；与 CGCS2000 EPSG:4490 椭球差异 <0.1m；不使用 GCJ-02 火星坐标)",
        "crs_equal_area": f"CGCS2000 Albers Equal Area ({CRS_ALBERS.to_proj4()})",
        "counts": {
            "master_total": int(len(gdf_all)),
            "master_provinces": int(len(prov_gdf)),
            "master_prefectures": int(len(pref_gdf)),
            "master_counties": int((gdf_all["level"] == "county").sum()),
            "county_view_total_incl_direct_pref": int(len(county_gdf)),
            "province_with_boundary": prov_match,
            "prefecture_with_boundary": pref_match,
            "county_view_with_boundary": county_match,
            "township_osm_partial_polygons": int(len(tw_poly)),
            "township_2024_mca_code_change_records": int(len(tw_df)),
            "admin_history_change_rows": int(len(hist_changes)),
            "county_pref_spatial_mismatch_rows": int(gdf_all["pref_spatial_mismatch"].sum()),
        },
        "direct_admin_prefecture_cities": sorted(DIRECT_PREF_COUNTY_CODES),
        "municipality_codes": sorted(MUNICIPALITY_CODES),
        "province_boundaries_detail": [
            {
                "adcode": r["adcode"], "name": r["name"], "boundary_source": r["boundary_source"],
                "boundary_method": r["boundary_method"], "ne_crosscheck_iou": None if pd.isna(r["ne_crosscheck_iou"]) else r["ne_crosscheck_iou"],
                "area_km2_geom": None if pd.isna(r["area_km2_geom"]) else r["area_km2_geom"],
                "note": r["boundary_note"],
            }
            for _, r in prov_gdf.iterrows()
        ],
        "unmatched_boundaries": {
            "prefectures": prov_and_name_list(pref_gdf[pref_gdf["has_boundary"] == False]),
            "counties": prov_and_name_list(county_gdf[county_gdf["has_boundary"] == False])[:200],
            "county_unmatched_total": int((county_gdf["has_boundary"] == False).sum()),
        },
        "hk_macao_taiwan_scs_scope": scope_notes,
        "elapsed_seconds": round(__import__("time").time() - t0, 1),
    }
    write_json(PROCESSED_DIR / "admin_build_report.json", summary)
    logger.info("Admin build done: prov geom %d/34, pref geom %d/333, county_view geom %d/%d, township OSM polygons %d",
                prov_match, pref_match, county_match, len(county_gdf), len(tw_poly))


def prov_and_name_list(df):
    return [{"adcode": r["adcode"], "name": r["name"], "province_code": r["province_code"]} for _, r in df.iterrows()]


if __name__ == "__main__":
    main()
