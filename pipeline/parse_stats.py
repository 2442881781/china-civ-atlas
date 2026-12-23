"""Deterministic statistical parser for official HTML / DOC / vector PDF communiqués.

Hard rules:
- Missing/unparseable values are NEVER set to 0 (absent records -> NaN/null on pivot).
- Every emitted value keeps: canonical unit, raw value, raw unit, unit factor, data year,
  source URL, source file, SHA-256, evidence snippet, method, quality grade and caliber note.
- Text-layer detection for PDFs: scanned/image PDFs are skipped and logged, never OCR'd.
- Self-checking table rules (e.g. age shares sum≈100%, sex shares sum≈100%, reserve core+general≈total).
"""
from __future__ import annotations

import glob
import hashlib
import json
import math
import os
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml
from bs4 import BeautifulSoup

from .common import (
    INTERIM_DIR,
    PROCESSED_DIR,
    RAW_DIR,
    ROOT,
    setup_logger,
    sha256_file,
    utc_now_iso,
    write_json,
)

logger = setup_logger("parse_stats")

IND_DOC = yaml.safe_load((ROOT / "config" / "indicators.yaml").read_text(encoding="utf-8"))
IND_MAP = {x["id"]: x for x in IND_DOC["indicators"]}

PROV_FULL = {
    "110000": "北京市", "120000": "天津市", "130000": "河北省", "140000": "山西省", "150000": "内蒙古自治区",
    "210000": "辽宁省", "220000": "吉林省", "230000": "黑龙江省", "310000": "上海市", "320000": "江苏省",
    "330000": "浙江省", "340000": "安徽省", "350000": "福建省", "360000": "江西省", "370000": "山东省",
    "410000": "河南省", "420000": "湖北省", "430000": "湖南省", "440000": "广东省", "450000": "广西壮族自治区",
    "460000": "海南省", "500000": "重庆市", "510000": "四川省", "520000": "贵州省", "530000": "云南省",
    "540000": "西藏自治区", "610000": "陕西省", "620000": "甘肃省", "630000": "青海省", "640000": "宁夏回族自治区",
    "650000": "新疆维吾尔自治区",
}
PROV_SHORT = {
    "北京市": "北京", "天津市": "天津", "河北省": "河北", "山西省": "山西", "内蒙古自治区": "内蒙古",
    "辽宁省": "辽宁", "吉林省": "吉林", "黑龙江省": "黑龙江", "上海市": "上海", "江苏省": "江苏",
    "浙江省": "浙江", "安徽省": "安徽", "福建省": "福建", "江西省": "江西", "山东省": "山东",
    "河南省": "河南", "湖北省": "湖北", "湖南省": "湖南", "广东省": "广东", "广西壮族自治区": "广西",
    "海南省": "海南", "重庆市": "重庆", "四川省": "四川", "贵州省": "贵州", "云南省": "云南",
    "西藏自治区": "西藏", "陕西省": "陕西", "甘肃省": "甘肃", "青海省": "青海", "宁夏回族自治区": "宁夏",
    "新疆维吾尔自治区": "新疆",
}
PROV_NAME_TO_CODE = {}
for k, v in PROV_FULL.items():
    PROV_NAME_TO_CODE[k] = v  # not used below
for code, full in PROV_FULL.items():
    PROV_NAME_TO_CODE[full] = code
    PROV_NAME_TO_CODE[PROV_SHORT[full]] = code

# Build admin name lookup for county/prefecture matching in reserve lists & commune titles
ADMIN_MASTER = pd.read_parquet(PROCESSED_DIR / "admin_master.parquet", columns=["adcode", "name", "level", "province_code", "prefecture_code"])


# ---------------------------------------------------------------------------
# Provenance lookup across all manifests
# ---------------------------------------------------------------------------
def build_provenance_lookup() -> dict[str, dict]:
    lut: dict[str, dict] = {}
    for mf in sorted(glob.glob(str(RAW_DIR / "download_manifest*.json"))):
        try:
            d = json.loads(Path(mf).read_text(encoding="utf-8"))
        except Exception:
            continue
        for entry in d.values():
            if not isinstance(entry, dict):
                continue
            lp = entry.get("local_path")
            if lp and entry.get("status") != "failed":
                lut[str(Path(lp))] = entry
    return lut


PROV_LUT = build_provenance_lookup()


def get_prov(rel_path: str | Path) -> dict:
    rel = str(Path(rel_path))
    e = PROV_LUT.get(rel)
    if e:
        return e
    p = RAW_DIR.parent / rel if rel.startswith("data/") else Path(rel)
    if not p.is_absolute():
        p = ROOT / p
    return {
        "url": None, "sha256": sha256_file(p) if p.exists() else None, "source_id": "unknown",
        "publisher": "", "license": "", "retrieved_at": None, "published_date": None,
    }


# ---------------------------------------------------------------------------
# Unit conversion & range check
# ---------------------------------------------------------------------------
def decode_html_bytes(raw: bytes) -> str:
    try:
        return raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        return raw.decode("gb18030", errors="replace")


def normalize_unit_str(u: str) -> str:
    m_unit_in_paren = re.search(r"[（(]\s*(万吨|亿吨|千吨|吨|万辆|亿千瓦时|亿千瓦小时|万千瓦时|亿立方米|亿m³)\s*[）)]", u)
    if m_unit_in_paren:
        u = m_unit_in_paren.group(1)
    u = u.strip().replace("／", "/").replace(" ", "").replace("（", "(").replace("）", ")")
    mapping = {
        "％": "%",
        "亿千瓦小时": "亿千瓦时",
        "万千瓦小时": "万千瓦时",
        "平方公里": "km²",
        "平方千米": "km²",
        "万立方米": "万立方米",
        "亿立方米": "亿立方米",
        "元/人": "元",
        "元/人·年": "元",
        "元/年": "元",
        "亿元/": "亿元",
        "兆瓦": "MW",
        "千瓦": "千瓦",
        "人/平方公里": "人/km²",
    }
    return mapping.get(u, u)


def convert_value(indicator: str, raw_val: float, raw_unit: str) -> tuple[float | None, float | None, str | None]:
    meta = IND_MAP.get(indicator)
    if meta is None:
        return None, None, None
    u = normalize_unit_str(raw_unit)
    factors = meta.get("unit_factors") or {meta["unit"]: 1.0}
    if u not in factors:
        # try fallback base unit variants
        for alt in (u.replace("/人", "").replace("·年", ""), raw_unit.strip()):
            if alt in factors:
                u = alt
                break
    if u not in factors:
        return None, None, f"单位 {raw_unit}->{u} 不在 {indicator}.unit_factors 中"
    factor = factors[u]
    val = float(raw_val) * float(factor)
    if not math.isfinite(val):
        return None, None, "非有限数值"
    lo, hi = meta.get("valid_range", [None, None])
    if lo is not None and val < lo - 1e-9:
        return None, factor, f"低于合理下限 {val:.4g} < {lo}"
    if hi is not None and val > hi + 1e-9:
        return None, factor, f"高于合理上限 {val:.4g} > {hi}"
    return round(val, 6), factor, None


def clean_html_text(s: str) -> str:
    s = s.replace("\xa0", " ").replace("　", " ")
    return re.sub(r"[ \t\r\f\v]+", " ", s).strip()


CN_DIGITS_TR = str.maketrans("〇零一二三四五六七八九", "00123456789")


def cn_year_to_arabic(s: str) -> str:
    return re.sub(r"二[〇零一二三四五六七八九]{3}", lambda m: m.group(0).translate(CN_DIGITS_TR), s)


def strip_footnotes(s: str) -> str:
    # remove [1], [23], ［2］ footnote markers (not Chinese parenthetical notes which carry meaning)
    s = re.sub(r"\[\s*\d+\s*\]", "", s)
    s = re.sub(r"［\s*\d+\s*］", "", s)
    return s


def parse_float_token(tok: str) -> float | None:
    if tok is None:
        return None
    t = str(tok).strip().replace(",", "").replace(" ", "").replace("，", "").replace("−", "-").replace("－", "-")
    if t in ("", "…", "...", "–", "—", "-", "—", "NA", "nan", "None"):
        return None
    try:
        return float(t)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Narrative indicator rules (each pattern uses named groups (?P<num>...) and (?P<unit>...))
# ---------------------------------------------------------------------------
NUM = r"(?P<num>-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d{1,3}(?: \d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)"
CONN = r"(?:\s*[（(][^）)]{0,12}[）)]\s*)?\s*(?:约为|达到约|为|达到|实现了|实现|完成|达到了|达|突破|共计|合计|分别是|分别为)?\s*"

RULES: list[dict[str, Any]] = []


def rule(ind: str, pattern: str, caliber: str = "", default_unit: str | None = None, require_word_not_in_prefix: tuple = ()):  # noqa: D401
    RULES.append({
        "indicator": ind, "pattern": pattern, "caliber": caliber,
        "default_unit": default_unit, "forbid_prefix": require_word_not_in_prefix,
    })


# GDP (exclude 人均)
rule("gdp", r"(?<!人均)(?:地区生产总值|全省生产总值|全市生产总值|本省生产总值|全区生产总值|国内生产总值)(?:[（(]\s*GDP\s*[）)])?\s*(?:为|达到|达|实现|约为|完成)?\s*" + NUM.replace('num', 'num')[:-0] + r"", "") if False else None
# Define cleanly via helper fmt_pat to avoid messy concatenation mistakes:
def mk(kw_pattern: str, units_pattern: str, allow_paren=True) -> str:
    paren = r"(?:\s*[（(][A-Za-z0-9%（）()\s]{0,14}[）)])?" if allow_paren else ""
    return "(?:" + kw_pattern + ")" + paren + r"\s*(?:约为|达到约|为|达到|实现了|实现|完成|达|突破|约为)?\s*" + NUM + r"\s*(?P<unit>" + units_pattern + r")"

MONEY_U = r"万亿元|亿元|百亿元|万元|元(?!/)"
MONEY_PURE_U = r"万亿元|亿元|万元|元"
POP_U = r"亿人|万人(?!次)|人(?!次)"
WT_U = r"亿吨|万吨|千吨|吨"
AREA_SOWN_U = r"千公顷|万公顷|万亩|公顷|亩"
CAP_U = r"亿千瓦|万千瓦|千瓦|兆瓦|MW"
ELEC_U = r"亿千瓦时|亿千瓦小时|万千瓦时|万千瓦小时"
PCT_U = r"%|％"
PERM_U = r"‰|％"
COUNT_U = r"万张|万张|个|家|张|所|处|件|万件"
BEDS_U = r"万张|张"

# Note: avoid optional parenthetical skipping past numbers! The paren group only allows non-digit letters like (GDP) or (含...)? Keep paren strictly non-digit to never swallow numbers:
def mk_safe(kw_pattern: str, units_pattern: str) -> str:
    paren = r"(?:\s*[（(][^0-9（）()]{0,16}[）)])?"
    return "(?:" + kw_pattern + ")" + paren + r"\s*(?:约为|达到约|为|达到|实现了|实现|完成|达|突破|约为)?\s*" + NUM + r"\s*(?P<unit>" + units_pattern + r")"

RULES.clear()
rule("gdp", mk_safe(r"(?<!人均)(?:地区生产总值|全省生产总值|全市生产总值|全区生产总值|生产总值|GDP)(?!\s*增长)", r"万亿元|亿元"), "现价总量（公报初步核算或核算口径，单位亿元/万亿元）")
rule("gdp_growth", r"(?<!人均)(?:地区生产总值|国内生产总值|全省生产总值|生产总值)[^。；;]{0,28}?(?:比上年|同比增长|比上年增长)\s*" + NUM.replace('num', 'num_g') + r"\s*(?P<unit>%|％)", "可比价增速")
# Above replace hack messy -> write growth rules directly:
RULES.pop()
rule("gdp_growth", r"(?<!人均)(?:地区生产总值|国内生产总值|全省生产总值)[^。；;]{0,24}?增长\s*" + r"(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>%|％)", "按可比/不变价格计算增速")

rule("gdp", mk_safe(r"(?<!人均)(?:实现地区生产总值|实现生产总值|完成生产总值|完成地区生产总值)", r"万亿元|亿元"), "现价生产总值（公报口径，亿元/万亿元）")
rule("gdp_primary", mk_safe(r"第一产业增加值", MONEY_PURE_U))
rule("gdp_secondary", mk_safe(r"第二产业增加值", MONEY_PURE_U))
rule("gdp_tertiary", mk_safe(r"第三产业增加值", MONEY_PURE_U))

rule("gdp_per_capita", mk_safe(r"人均(?:地区生产总值|地区 GDP|GDP|生产总值)", r"万元/人|元/人|万元|元(?!/)") )
# fix 万元/人 unit factor: map 万元/人 -> 万元 in convert or strip /人: add unit_factors in converter fallback (strip /人 -> 万元 factor exists? gdp_per_capita factors has 万元:1e4 -> yes strip '/人' fallback works!)
rule("income_per_capita", mk_safe(r"(?:全体居民人均可支配收入|居民人均可支配收入|全省居民人均可支配收入|全市居民人均可支配收入|常住居民人均可支配收入)", r"万元|元"), "全体居民人均可支配收入")
rule("income_per_capita", mk_safe(r"(?<!城镇)(?<!农村)(?<!低收入农户)人均可支配收入", r"万元|元"), "全体居民人均可支配收入（通用后缀匹配，排除城乡分项）")
rule("income_urban", mk_safe(r"城镇(?:常住)?居民人均可支配收入", r"万元|元"))
rule("income_rural", mk_safe(r"农村(?:常住)?居民人均可支配收入", r"万元|元"))
rule("avg_wage_urban", mk_safe(r"城镇(?:非私营)?单位就业人员年平均工资|城镇单位在岗职工年平均工资", r"万元|元"))

rule("pop_total", r"年末(?:全省|全市|全自治区|全区|本省|本市)?(?:常住)?人口(?:[（(][^）)]{0,8}[）)])?\s*(?:为|达到|达|共有|有)?\s*" + NUM + r"\s*(?P<unit>万人|亿人|人)(?!次)", "年末常住人口/年末人口（公报原文）")
# strict resident population dedicated pattern for quality priority
rule("pop_total", r"年末(?:全省|全市|全自治区|全区)?常住人口(?:总数|总量)?\s*(?:为|达到|达)?\s*" + NUM + r"\s*(?P<unit>万人|亿人|人)(?!次)", "年末常住人口（严格口径）")
rule("urbanization_rate", r"常住人口城镇化率(?:达到|为|达|提高到)?\s*" + NUM + r"\s*(?P<unit>%|％)")
rule("urbanization_rate", r"(?<!户籍)城镇化率(?:达到|为|达|提高到)?\s*" + NUM + r"\s*(?P<unit>%|％)")
rule("urbanization_rate", r"城镇(?:常住)?人口[^。；;]{0,28}?占常住人口(?:的)?比重(?:为|达)?\s*" + NUM + r"\s*(?P<unit>%|％)", "城镇人口占常住人口比重（城镇化率官方表述）")
rule("urbanization_rate", r"占常住人口比重（常住人口城镇化率）为" + NUM + r"\s*(?P<unit>%|％)")
rule("birth_rate", r"(?:人口)?出生率(?:为|达)?\s*" + NUM + r"\s*(?P<unit>‰)")
rule("death_rate", r"(?:人口)?死亡率(?:为|达)?\s*" + NUM + r"\s*(?P<unit>‰)")
rule("pop_total", r"(?:至年末|年末|年底)(?:[，,]\s*)?(?:全省|全市|全自治区|全区|本省|本市)?常住人口(?:总量|总数)?\s*(?:为|达到|达)?\s*" + NUM + r"\s*(?P<unit>万人|亿人|人)(?!次)", "年末常住人口（严格口径）")
rule("pop_total", r"(?:至年末|年末|年底)(?:[，,]\s*)?(?:全省|全市|全自治区|全区|本省|本市)?常住总人口(?:总量|总数)?\s*(?:为|达到|达)?\s*" + NUM + r"\s*(?P<unit>万人|亿人|人)(?!次)", "年末常住总人口（公报口径）")
rule("pop_total", r"(?:至年末|年末|年底)(?:[，,]\s*)?(?:全省|全市|全自治区|全区)?总人口\s*(?:为|达到|达)\s*" + NUM + r"\s*(?P<unit>万人|亿人|人)(?!次)", "年末总人口（公报口径）")
rule("urbanization_rate", r"（常住人口城镇化率）\s*(?:为|达到)?\s*" + NUM + r"\s*(?P<unit>%|％)")
rule("urbanization_rate", r"\(常住人口城镇化率\)\s*(?:为|达到)?\s*" + NUM + r"\s*(?P<unit>%|％)")
rule("natural_growth_rate", r"(?:人口)?自然增长率(?:为|达)?\s*" + NUM + r"\s*(?P<unit>‰)")

rule("fiscal_revenue", mk_safe(r"(?:(?:地方)?一般公共预算收入|地方财政收入|一般预算收入)", MONEY_PURE_U))
rule("fiscal_expenditure", mk_safe(r"(?:(?:地方)?一般公共预算支出|财政支出|一般预算支出)", MONEY_PURE_U))
rule("retail_sales", mk_safe(r"(?:实现)?社会消费品零售总额", MONEY_PURE_U))

rule("grain_output", mk_safe(r"(?:全年)?粮食(?:总产量|产量)(?:达到|创历史)?", r"亿吨|万吨|千吨|吨"))
rule("grain_sown_area", mk_safe(r"粮食(?:作物)?播种面积", r"千公顷|万公顷|万亩|公顷|亩"))
rule("meat_output", mk_safe(r"(?:猪牛羊禽肉|肉类|猪牛羊禽)产量|肉类总产量|猪牛羊禽肉总产量", r"万吨|吨"))
rule("aquatic_output", mk_safe(r"水产品(?:总产量|产量)", r"万吨|吨"))

rule("electricity_generation", mk_safe(r"(?:规模以上工业)?(?:全部)?发电量", r"亿千瓦时|亿千瓦小时|万千瓦时|万千瓦小时"), "发电量（公报口径，是否规上见原句）")
rule("electricity_consumption", mk_safe(r"(?:全社会|全省全社会)?用电量|全社会用电量", r"亿千瓦时|亿千瓦小时|万千瓦时|万千瓦小时"))
rule("power_capacity_total_mw", mk_safe(r"(?:发电)?装机容量|发电总装机容量|电力装机", r"亿千瓦|万千瓦|千瓦|兆瓦|MW"))
rule("power_capacity_wind_mw", mk_safe(r"风电(?:发电)?装机(?:容量)?", r"万千瓦|万千瓦时|亿千瓦|千瓦") )
rule("power_capacity_solar_mw", mk_safe(r"(?:光伏|太阳能发电)(?:发电)?装机(?:容量)?", r"万千瓦|亿千瓦|千瓦"))
rule("power_capacity_hydro_mw", mk_safe(r"水电(?:装机|装机容量)", r"万千瓦|亿千瓦|千瓦"))
# fix wind/solar unit pattern (万千瓦时 is electricity not capacity!) -> rebuild clean below by replacing last three:
for bad_ind in ("power_capacity_wind_mw", "power_capacity_solar_mw"):
    RULES[:] = [r for r in RULES if r["indicator"] != bad_ind]
CAP_CLEAN_U = r"万千瓦|亿千瓦|千瓦"
rule("power_capacity_wind_mw", mk_safe(r"风电(?:发电)?装机(?:容量)?", CAP_CLEAN_U))
rule("power_capacity_solar_mw", mk_safe(r"(?:光伏|太阳能发电)(?:发电)?装机(?:容量)?", CAP_CLEAN_U))

rule("coal_output", mk_safe(r"(?:原煤产量|规模以上工业原煤产量)", r"万吨|亿吨|吨"))
rule("crude_oil_output", mk_safe(r"原油产量", r"万吨|吨|亿吨"))
rule("natural_gas_output", mk_safe(r"天然气(?:产量|生产量)", r"亿立方米|亿m³|万立方米"))
rule("energy_consumption_sce", mk_safe(r"能源消费总量", r"万吨标准煤|万吨标煤"), "万吨标准煤口径")
rule("energy_intensity_drop", r"(?:单位(?:GDP|地区生产总值)能耗|万元(?:GDP|地区生产总值)能耗|万元地区生产总值能耗)(?:比上年)?(?:下降|降低)\s*" + NUM + r"\s*(?P<unit>%|％)", "能耗强度降幅（%）")

rule("rail_mileage_official", mk_safe(r"(?:铁路营业里程|铁路运营里程|铁路营运里程|铁路线路里程)", r"万公里|公里|千米"))
rule("hsr_mileage_official", mk_safe(r"(?:高速铁路营业里程|高铁营业里程|高速铁路运营里程)", r"万公里|公里|千米"))
rule("hsr_mileage_official", mk_safe(r"高速铁路里程|高铁通车里程|高速铁路通车里程", r"万公里|公里|千米"))
rule("hsr_mileage_official", r"其中[，,]?\s*高速铁路\s*(?:达到|为|达)?\s*" + NUM + r"\s*(?P<unit>万公里|公里)", "其中高速铁路营业里程（排除投产新线句）", require_word_not_in_prefix=("投产新线", "投产", "新开工", "固定资产投资"))
rule("hsr_mileage_official", r"其中[，,]?\s*高铁(?:营业里程)?\s*(?:达到|为|达)?\s*" + NUM + r"\s*(?P<unit>万公里|公里)", "其中高铁营业里程（排除投产新线句）", require_word_not_in_prefix=("投产新线", "投产", "新开工", "固定资产投资"))
rule("road_mileage_official", mk_safe(r"(?:公路通车里程|公路线路(?:年末)?里程|公路总里程)", r"万公里|公里|千米"))
rule("expressway_mileage_official", mk_safe(r"高速公路(?:通车里程|里程)", r"万公里|公里|千米"))
rule("freight_volume", mk_safe(r"(?:货物运输总量|全年货运量|货运总量|货运量)", r"亿吨|万吨|吨"), "货运量（公报口径）")
rule("freight_turnover", mk_safe(r"(?:货物运输周转量|货物周转量)", r"亿吨公里|万吨公里"))
rule("passenger_volume", mk_safe(r"(?:旅客运输总量|客运总量|客运量)", r"亿人次|万人|亿人"), "客运量（公报口径）")
rule("vehicle_ownership", mk_safe(r"(?:民用汽车保有量|民用汽车拥有量|汽车保有量)", r"万辆|辆"))
rule("civil_air_pax", mk_safe(r"(?:民航|航空)(?:旅客)?吞吐量|机场旅客吞吐量|旅客吞吐量", r"万人次|人次") )

rule("higher_ed_students", mk_safe(r"(?:普通高等学校|普通高校|普通高等教育|普通本专科|普通高等学校本专科)在校(?:学生|生)(?:人数)?", r"万人|人"))
rule("edu_budget_exp", mk_safe(r"(?:教育经费|财政教育支出|一般公共预算教育支出|教育支出)", r"亿元|万元"))
rule("rd_expenditure", mk_safe(r"(?:R&D经费(?:投入|支出)?|研究与试验发展(?:R&D)?经费(?:支出|投入)?|研发经费投入)", r"亿元|万亿元|万元"))
rule("rd_intensity", r"(?:R&D经费投入强度|研究与试验发展（?R&D）?经费投入强度|R&D投入强度)[^。；;]{0,12}?" + NUM + r"\s*(?P<unit>%|％)")
rule("patent_invention_grants", mk_safe(r"发明专利授权(?:量|数|专利)", r"万件|件"))

rule("health_institutions", mk_safe(r"(?:医疗卫生机构(?:总数|数)?|卫生机构(?:总数|数)?)(?:共有|有|达)?", r"万个|个") )
# convert 万个 for health_institutions: unit_factors doesn't have 万个 -> handle in normalize_unit -> skip if unsupported cleanly
rule("hospital_beds", mk_safe(r"(?:医疗卫生机构床位(?:数)?|卫生机构床位(?:数)?|床位(?:总数|数)?)", r"万张|张") )
rule("physicians", mk_safe(r"(?:执业(?:助理)?医师(?:数|人数)?|执业医师和执业助理医师(?:数)?)", r"万人|人"))

rule("tourism_visitors", mk_safe(r"(?:接待(?:国内外|国内)?游客(?:总)?(?:人次|人数)|旅游接待(?:总)?人次|接待游客总人次|接待旅游总人数)", r"万人次|亿人次|人次"))
rule("tourism_revenue", mk_safe(r"(?:旅游总收入|旅游总花费|实现旅游总收入|国内旅游收入|旅游综合收入)", r"亿元|万亿元"))
rule("forest_coverage_official", r"森林覆盖率(?:达到|为|达)?\s*" + NUM + r"\s*(?P<unit>%|％)")
rule("water_resources_total", mk_safe(r"(?:水资源总量)", r"亿立方米|亿m³"))
rule("water_use_total", mk_safe(r"(?:用水总量|总用水量)", r"亿立方米|亿m³"))
rule("surface_water_good_pct", r"(?:地表水[^。；;]{0,30}?(?:优良|Ⅰ[—－~-]Ⅲ类)[^。；;]{0,15}?比例(?:为|达到)?)\s*" + NUM + r"\s*(?P<unit>%|％)")
rule("pm25_annual", r"(?:PM\s*2\.5|细颗粒物)\s*(?:平均浓度|浓度)(?:为|达到)?\s*" + NUM + r"\s*(?P<unit>微克/立方米|μg/m³)")
rule("air_quality_good_days_pct", r"(?:空气质量优良天数比例|空气质量达标天数比例|优良天数比例|环境空气质量优良率)[^。；;]{0,10}?" + NUM + r"\s*(?P<unit>%|％)")
rule("unemployment_rate", mk_safe(r"城镇调查失业率(?:平均值|为)?", r"%|％"))

# Fix health_institutions 万个 -> handle via post conversion: keep only 个 matches by removing 万个 alternative (county/province counts are in 个 except national 109.2万个 -> national handled separately with factor)
for idx_r, r in enumerate(RULES):
    if r["indicator"] in ("health_institutions",):
        RULES[idx_r] = dict(r, pattern=mk_safe(r"(?:医疗卫生机构(?:总数|数)?|卫生机构(?:总数|数)?)(?:共有|有|达)?", r"万个|个"))
# add 万个 factors to health_institutions & hospital beds where missing via clean update below

UNIT_FACTOR_EXTRA = {
    "health_institutions": {"万个": 1e4, "个": 1.0},
    "hospital_beds": {"万张": 1e4, "张": 1.0},
    "gdp_per_capita": {"万元/人": 1e4, "元/人": 1.0, "万元": 1e4, "元": 1.0},
    "income_per_capita": {"万元": 1e4, "元": 1.0, "元/人": 1.0},
    "income_urban": {"万元": 1e4, "元": 1.0},
    "income_rural": {"万元": 1e4, "元": 1.0},
    "avg_wage_urban": {"万元": 1e4, "元": 1.0},
    "rd_expenditure": {"亿元": 1.0, "万亿元": 1e4, "万元": 1e-4},
    "civil_air_pax": {"万人次": 1.0, "人次": 1e-4, "万人": 1.0},
}
for k, mp in UNIT_FACTOR_EXTRA.items():
    if k in IND_MAP:
        IND_MAP[k].setdefault("unit_factors", {}).update(mp)

UNIT_FACTOR_EXTRA_2 = {
    "passenger_volume": {"亿人": 1e4, "万人次": 1.0, "人次": 1e-4},
    "cement_output": {"亿吨": 1e4, "千吨": 0.001},
    "steel_output": {"亿吨": 1e4, "千吨": 0.001},
    "coal_output": {"亿吨": 1e4, "千吨": 0.001},
    "avg_wage_urban": {"元": 1.0, "万元": 1e4},
    "income_per_capita": {"元/人": 1.0, "元/人·年": 1.0, "万元/人": 1e4},
    "flood_direct_loss": {"万亿元": 1e4},
    "disaster_total_loss": {"万元": 1e-4, "万亿元": 1e4},
    "health_institutions": {"万个": 1e4, "家": 1.0},
    "physicians": {"人": 1.0, "万人": 1e4},
    "flood_affected_area": {"万亩": 0.6666666667},
    "drought_affected_area": {"万亩": 0.6666666667},
}
for k, mp in UNIT_FACTOR_EXTRA_2.items():
    if k in IND_MAP:
        IND_MAP[k].setdefault("unit_factors", {}).update(mp)

NUM_CORE = r"(?:-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?)"
_new_rules_start = len(RULES)
rule("foreign_trade_rmb", mk_safe(r"(?<!出口)(?<!进口)(?:货物进出口总额|进出口总额|外贸进出口总额)", r"万亿元|亿元"), "货物/外贸进出口总额（人民币亿元口径）")
rule("foreign_trade_usd", mk_safe(r"(?<!出口)(?<!进口)(?:货物进出口总额|进出口总额|外贸进出口总额)", r"万亿美元|亿美元"), "货物/外贸进出口总额（美元口径）")
rule("fai_growth", r"(?<!房地产)(?<!民间)(?<!工业)(?<!制造业)(?<!基础设施)固定资产投资(?:[（(]\s*不含农户\s*[）)])?[^0-9。；;]{0,12}?增长\s*" + NUM + r"\s*(?P<unit>%|％)", "固定资产投资正增长增速（仅匹配明确增长句式；下降年份不填正值）", require_word_not_in_prefix=("房地产", "民间投资", "制造业投资", "基础设施", "工业投资", "第三产业投资"))
rule("industrial_growth", r"规模以上工业增加值[^0-9。；;]{0,10}?增长\s*" + NUM + r"\s*(?P<unit>%|％)", "规模以上工业增加值增速（仅明确增长句式）")
rule("employment_total", mk_safe(r"年末(?:全省|全市|全自治区)?(?:全社会)?(?:就业人员|从业人员)(?:总数|总量)?", r"万人"), "全社会年末就业人员（严格年末开头，排除城镇新增/保险从业等）")
rule("employment_primary", mk_safe(r"第一产业(?:就业人员|从业人员)", r"万人"), "第一产业就业人员")
rule("employment_secondary", mk_safe(r"第二产业(?:就业人员|从业人员)", r"万人"), "第二产业就业人员")
rule("employment_tertiary", mk_safe(r"第三产业(?:就业人员|从业人员)", r"万人"), "第三产业就业人员")
rule("industrial_employees", mk_safe(r"规模以上工业企业(?:从业人数|就业人员|平均用工人数)", r"万人"), "规上工业企业从业人员/用工人数")
rule("avg_wage_urban", mk_safe(r"城镇非私营单位就业人员年平均工资|城镇非私营单位在岗职工年平均工资", r"万元|元"), "城镇非私营单位就业人员平均工资")
rule("flood_direct_loss", mk_safe(r"洪涝灾害直接经济损失", r"亿元|万元"), "纯洪涝灾害直接经济损失（严格纯口径，未单列保留空）")
rule("disaster_loss_flood_drought_geo", r"(?:因)?洪涝和地质灾害造成直接经济损失\s*" + NUM + r"\s*(?P<unit>亿元|万元)", "公报合并口径：洪涝和地质灾害直接经济损失")
rule("disaster_loss_flood_drought_geo", r"(?:因)?洪涝干旱和地质灾害造成直接经济损失\s*" + NUM + r"\s*(?P<unit>亿元|万元)", "公报合并口径：洪涝干旱和地质灾害直接经济损失")
rule("disaster_loss_flood_drought_geo", r"(?:因)?洪涝、干旱和地质灾害造成直接经济损失\s*" + NUM + r"\s*(?P<unit>亿元|万元)", "公报合并口径：洪涝、干旱和地质灾害直接经济损失")
rule("drought_direct_loss", mk_safe(r"因干旱(?:灾害)?造成直接经济损失", r"亿元|万元"), "干旱灾害直接经济损失")
rule("disaster_total_loss", mk_safe(r"(?:各类)?自然灾害(?:造成)?直接经济损失", r"亿元|万元"), "自然灾害直接经济损失")
rule("flood_affected_area", mk_safe(r"洪涝(?:灾害)?(?:农作物)?受灾面积", r"千公顷|万公顷|万亩"), "洪涝受灾面积（千公顷）")
rule("drought_affected_area", mk_safe(r"干旱(?:灾害)?(?:农作物)?受灾面积", r"千公顷|万公顷|万亩"), "干旱受灾面积（千公顷）")
rule("forest_fire_count", mk_safe(r"(?:发生|共发生)森林火灾", r"起"), "森林火灾发生起数")
rule("geohazard_events", mk_safe(r"(?:发生|共发生)(?:各类)?地质灾害(?:灾情)?", r"起"), "地质灾害发生起数")
rule("grain_output", mk_safe(r"粮食(?:播种面积|种植面积)[^。；;]{0,50}?产量", r"万吨|千吨|吨"), "粮食产量（公报省略主语紧跟播种面积句式）")
rule("gdp_primary", r"第一[、，,]\s*二[、，,]\s*三产业增加值分别(?:为|是)?\s*" + NUM + r"\s*(?P<unit>亿元|万亿元)", "三次产业增加值并列首项（浙江等句式）")
rule("gdp_secondary", r"第一[、，,]\s*二[、，,]\s*三产业增加值分别(?:为|是)?\s*" + NUM_CORE + r"\s*(?:亿元|万亿元)\s*[、，,]\s*" + NUM + r"\s*(?P<unit>亿元|万亿元)", "三次产业增加值并列次项（浙江等句式）")
rule("gdp_tertiary", r"第一[、，,]\s*二[、，,]\s*三产业增加值分别(?:为|是)?\s*" + NUM_CORE + r"\s*(?:亿元|万亿元)\s*[、，,]\s*" + NUM_CORE + r"\s*(?:亿元|万亿元)\s*(?:和|及|，|,)?\s*" + NUM + r"\s*(?P<unit>亿元|万亿元)", "三次产业增加值并列第三项（浙江等句式）")
_new_chunk = RULES[_new_rules_start:]
del RULES[_new_rules_start:]
RULES[:0] = _new_chunk


# ---------------------------------------------------------------------------
# Record builder & dedupe
# ---------------------------------------------------------------------------
class Collector:
    def __init__(self):
        self.records: list[dict] = []
        self.rejected: list[dict] = []
        self.skipped_pdfs: list[dict] = []

    def add(
        self, *, geo_level: str, adcode: str, name: str, year: int | None, indicator: str,
        raw_value: float | None, raw_unit: str, source_file: str | Path, method: str,
        snippet: str, caliber: str = "", quality_grade: str = "A-", province_code: str | None = None,
        prefecture_code: str | None = None, page_no: int | None = None, source_url: str | None = None,
        base_priority: int | None = None, candidate_count: int = 1,
    ):
        if raw_value is None or year is None:
            return False
        val, factor, err = convert_value(indicator, raw_value, raw_unit)
        if err is not None:
            self.rejected.append({
                "indicator": indicator, "raw_value": raw_value, "raw_unit": raw_unit, "error": err,
                "adcode": adcode, "year": year, "snippet": snippet[:160], "source_file": str(source_file),
            })
            return False
        prov = get_prov(str(source_file)) if source_file else {}
        rel_lp = str(source_file)
        meta_ind = IND_MAP[indicator]
        grade = quality_grade if not (base_priority and base_priority > 0) else quality_grade
        rec = {
            "geo_level": geo_level,
            "adcode": str(adcode),
            "name": name,
            "province_code": province_code if province_code is not None else (adcode if geo_level == "province" else None),
            "prefecture_code": prefecture_code,
            "year": int(year),
            "indicator": indicator,
            "value": val,
            "unit": meta_ind["canonical_unit"],
            "raw_value": float(raw_value),
            "raw_unit": raw_unit,
            "unit_factor": factor,
            "method": method,
            "quality_grade": grade,
            "caliber_note": (caliber + "；" if caliber else "") + (meta_ind.get("caliber_note") or ""),
            "snippet": re.sub(r"\s+", " ", str(snippet))[:240],
            "page_no": page_no,
            "source_file": rel_lp,
            "source_url": source_url or prov.get("url"),
            "source_id": prov.get("source_id"),
            "sha256": prov.get("sha256"),
            "retrieved_at": prov.get("retrieved_at"),
            "mapping_method_admin": meta_ind.get("hex_mapping"),
            "candidate_count": candidate_count,
            "year_source": getattr(self, "current_year_source", "explicit_source_year"),
        }
        # priority for selecting best representative record later (smaller = more authoritative)
        prio_map = {
            "census_html_table": 10, "rd_html_table": 15, "mca_html_table": 15,
            "moe_official_list": 20, "prov_html_table": 30, "mot_pdf_table": 30, "nfga_pdf_table": 30,
            "nbs_national_html_table": 32, "nbs_national_text": 38, "mee_html_text": 40, "nra_html_text": 40, "mem_html_text": 40,
            "prov_text_strict": 50, "prov_text": 55, "mca_doc_text": 55, "nbs_pdf_text": 60, "pdf_text": 62, "prov_gov_official_page": 45,
        }
        rec["priority_rank"] = prio_map.get(method, 70) + (0 if geo_level != "national" else 5)
        if prov.get("url") and "cnr.cn" in str(prov.get("url")):
            rec["priority_rank"] += 50
            rec["quality_grade"] = "B+"
            rec["caliber_note"] = (rec["caliber_note"] + "；载体：央广网浙江频道刊发浙江日报全文公报").strip("；")
        self.records.append(rec)
        return True


def extract_html_blocks_and_tables(path: Path):
    raw = path.read_bytes()
    bs = BeautifulSoup(decode_html_bytes(raw), "html.parser")
    for tag in bs(["script", "style", "noscript"]):
        tag.decompose()
    title = clean_html_text(bs.title.get_text()) if bs.title else ""
    # paragraphs: prefer <p> blocks, plus headings
    paras = []
    for p in bs.find_all("p"):
        t = clean_html_text(p.get_text(" "))
        if t and len(t) >= 6:
            paras.append(t)
    joined_p = sum(len(x) for x in paras)
    if joined_p < 1500:
        # fallback: full text split on Chinese periods
        full = clean_html_text(bs.get_text(" "))
        full_nolf = re.sub(r"([^\n])\s*\n\s*([^\n])", r"\1\2", full)
        chunks = re.split(r"(?<=。)\s*|\n+", full_nolf)
        paras = [c.strip() for c in chunks if len(c.strip()) >= 10]
    # table extraction
    tables = []
    for tb in bs.find_all("table"):
        rows = []
        for tr in tb.find_all("tr"):
            cells = [clean_html_text(td.get_text(" ", strip=True)) for td in tr.find_all(["td", "th"])]
            if cells:
                rows.append(cells)
        if rows:
            tables.append(rows)
    page_text_norm = strip_footnotes(re.sub(r"\s+", "", bs.get_text(" ")))
    return title, paras, tables, page_text_norm


def get_data_year(title: str, text_sample: str, filename: str, fallback: int | None = None) -> int | None:
    m = re.search(r"(20\d{2})\s*年(?:国民经济和社会发展|经济社会发展)", title) or re.search(r"(20\d{2})\s*年.*统计公报", title)
    if m:
        return int(m.group(1))
    m2 = re.search(r"(20\d{2})\s*年", filename)
    if m2 and 2000 <= int(m2.group(1)) <= 2026:
        # filenames exp_... don't carry year so only trust patterns with explicit year delimiters
        pass
    m3 = re.search(r"(20\d{2})\s*年\s*(?:全省|全市|全年|我区|我省|我盟)", text_sample[:600])
    if m3:
        return int(m3.group(1))
    return fallback


def extract_narrative_from_texts(
    col: Collector, text_blocks: list[str], *, geo_level: str, adcode: str, name: str, year: int,
    province_code: str | None, prefecture_code: str | None, source_file: str, method_base: str,
    default_grade: str = "A-", page_no: int | None = None, skip_indicators: set | None = None,
):
    skip_indicators = skip_indicators or set()
    # combine adjacent blocks? Keep block-local matching to avoid cross-topic leakage
    found_by_ind: dict[str, list[tuple[float, str, str, str, str]]] = defaultdict(list)

    for block in text_blocks:
        clean_b = clean_html_text(strip_footnotes(block))
        if not clean_b or len(clean_b) < 6:
            continue
        import re as _re
        cjk_tokens = _re.findall(r"[\u4e00-\u9fff]+", clean_b)
        avg_tok = (sum(len(t) for t in cjk_tokens) / len(cjk_tokens)) if cjk_tokens else 10
        clean_b_m = clean_b.replace(" ", "") if (avg_tok < 2.3 and " " in clean_b) else clean_b
        # Three-industry structure ratio X:Y:Z
        for m in re.finditer(r"(?:三次产业构成|三次产业结构|产业结构)[^0-9]{0,12}(\d{1,2}(?:\.\d+)?)\s*[︰:：]\s*(\d{1,2}(?:\.\d+)?)\s*[︰:：]\s*(\d{1,2}(?:\.\d+)?)", clean_b_m):
            a, b, c = float(m.group(1)), float(m.group(2)), float(m.group(3))
            if abs((a + b + c) - 100.0) <= 1.5 and 0 <= a <= 100 and 0 <= b <= 100 and 0 <= c <= 100:
                for ind_k, val in (("share_primary", a), ("share_secondary", b), ("share_tertiary", c)):
                    found_by_ind[ind_k].append((val, "%", m.group(0) + " (三次产业比重，总和校验≈100%)", "prov_text_strict", caliber_share_note(a, b, c)))
                break

        for r in RULES:
            ind = r["indicator"]
            if ind in skip_indicators:
                continue
            for m in re.finditer(r["pattern"], clean_b_m):
                num_raw = m.group("num")
                if not num_raw:
                    continue
                num_s = num_raw.replace(",", "").replace(" ", "")
                try:
                    raw_val = float(num_s)
                except ValueError:
                    continue
                unit = m.groupdict().get("unit") or r.get("default_unit")
                if not unit:
                    continue
                unit = unit.replace("％", "%")
                # extra sanity on ratio bounds already in convert_value; also block 增长 in tight connector window
                prefix_win = clean_b_m[max(0, m.start("num") - 8):m.start("num")]
                if unit not in ("%", "‰") and ("增长" in prefix_win or "下降" in prefix_win):
                    continue
                # guard against '其中：城镇人口' for pop_total matching later after urban pop -> still valid city pop? avoid: skip pop_total if prefix immediately has 城镇人口/户籍人口/乡村人口
                if ind == "pop_total" and ("城镇人口" in prefix_win or "乡村人口" in prefix_win or "户籍人口" in prefix_win):
                    continue
                if ind == "gdp":
                    pre_gdp = clean_b_m[max(0, m.start() - 5):m.start()]
                    if "人均" in pre_gdp:
                        continue
                if ind.startswith("employment"):
                    ctx_emp = clean_b_m[max(0, m.start() - 30):min(len(clean_b_m), m.end() + 12)]
                    if any(bad in ctx_emp for bad in ("新增", "保险公司", "保险机构", "10万人", "十万", "死亡率", "参保", "预计", "转移就业", "再就业", "个体经营")):
                        continue
                fw = r.get("forbid_prefix") or ()
                if fw:
                    pre_full = clean_b_m[max(0, m.start() - 24):m.start()]
                    if any(w in pre_full for w in fw):
                        continue
                # snippet ±70 chars around match
                s0 = max(0, m.start() - 40)
                s1 = min(len(clean_b), m.end() + 40)
                snip = clean_b_m[s0:s1]
                found_by_ind[ind].append((raw_val, unit, snip, method_base, r["caliber"]))

    for ind, cands in found_by_ind.items():
        # dedupe identical values, count distinct candidates
        distinct_vals = []
        for c in cands:
            if not any(abs(c[0] - d[0]) < 1e-9 and c[1] == d[1] for d in distinct_vals):
                distinct_vals.append(c)
        # prefer stricter method (strict patterns appended with method_base or specific order) -> take first distinct
        raw_v, unit, snip, meth, cal = distinct_vals[0]
        grade = default_grade if len(distinct_vals) == 1 else ("B+" if len(distinct_vals) <= 2 else "B")
        method_name = meth + ("_strict" if "_strict" in meth else "") if False else meth
        # use strict priority when first candidate came from strict pattern
        if ind in ("pop_total", "urbanization_rate") and meth == "prov_text_strict":
            method_name = "prov_text_strict"
        col.add(
            geo_level=geo_level, adcode=adcode, name=name, year=year, indicator=ind,
            raw_value=raw_v, raw_unit=unit, source_file=source_file, method=method_name,
            snippet=snip,
            caliber=cal, quality_grade=grade, province_code=province_code, prefecture_code=prefecture_code,
            page_no=page_no, candidate_count=len(distinct_vals),
        )


def caliber_share_note(a, b, c):
    return "三次产业比重直接摘自公报结构描述并通过总和≈100%校验"


# ---------------------------------------------------------------------------
# 1. Census bulletins (HTML tables with math self-checks)
# ---------------------------------------------------------------------------
def parse_census_bulletins(col: Collector):
    files = sorted(glob.glob(str(RAW_DIR / "census_bulletins" / "*.html"))) + sorted(glob.glob(str(RAW_DIR / "nbs_census" / "*.html")))
    seen_key = set()
    n_files_parsed = 0
    for f in files:
        f = str(Path(f))
        rel = str(Path(f).relative_to(ROOT))
        bs = BeautifulSoup(Path(f).read_bytes(), "html.parser")
        title = clean_html_text(bs.title.get_text()) if bs.title else ""
        if "人口普查公报" not in title:
            continue
        is_7 = "第七次" in title
        year_default = 2020 if is_7 else (2010 if "第六次" in title else None)
        if year_default is None:
            continue
        tables = bs.find_all("table")
        if not tables:
            continue
        n_files_parsed += 1
        for ti, tb in enumerate(tables):
            trs = tb.find_all("tr")
            grid = []
            for tr in trs:
                cells = [strip_footnotes(clean_html_text(td.get_text(" ", strip=True))) for td in tr.find_all(["td", "th"])]
                if any(cells):
                    grid.append(cells)
            tnorm_all = re.sub(r"\s+", "", tb.get_text())

            # (A) Population by province: structure [2020人口数, 2020比重, 2010比重] (3 numbers per row after name)
            if "人口数" in tnorm_all and "比重" in tnorm_all and "北京" in tnorm_all:
                for r in grid:
                    if not r:
                        continue
                    c0_raw = r[0]
                    short_c = re.sub(r"[\[\（\(]?[0-9０-９]+[\]\）\)]?", "", re.sub(r"\s+", "", c0_raw)).strip()
                    nums = [parse_float_token(cell) for cell in r[1:]]
                    clean_nums = [v for v in nums if v is not None]
                    if "全国" in short_c and len(clean_nums) >= 3 and clean_nums[0] > 1e9 and 50 < clean_nums[1] <= 100.5:
                        kcn = ("CN", 2020, "pop_census_official")
                        if kcn not in seen_key:
                            seen_key.add(kcn)
                            col.add(geo_level="national", adcode="CN", name="全国", year=2020,
                                    indicator="pop_census_official", raw_value=clean_nums[0], raw_unit="人",
                                    source_file=rel, method="census_html_table",
                                    snippet=f"七普分地区人口表全国行：{short_c} 人口数={int(clean_nums[0])}人",
                                    caliber="2020年11月1日零时全国普查人口（含现役军人，大陆口径）", quality_grade="A")
                        continue
                    if short_c not in PROV_NAME_TO_CODE or "全国" in short_c:
                        continue
                    pcode = PROV_NAME_TO_CODE[short_c]
                    if len(clean_nums) >= 3 and clean_nums[0] > 1e6 and 0.05 < clean_nums[1] < 40 and 0.05 < clean_nums[2] < 40:
                        k20 = (pcode, 2020, "pop_census_official")
                        if k20 not in seen_key:
                            seen_key.add(k20)
                            col.add(geo_level="province", adcode=pcode, name=PROV_FULL[pcode], year=2020,
                                    indicator="pop_census_official", raw_value=clean_nums[0], raw_unit="人",
                                    source_file=rel, method="census_html_table",
                                    snippet=f"七普分地区人口表：{short_c} 人口数={int(clean_nums[0])}人（2020比重{clean_nums[1]}%，2010比重{clean_nums[2]}%）",
                                    caliber="2020年11月1日零时普查常住人口（七普公报表）", province_code=pcode, quality_grade="A")

            # (B) Education per 100k: table header has 大学（大专及以上） and values <100000, page unit contains 10万 or 人/10万人
            if "大学" in tnorm_all and "高中" in tnorm_all and "初中" in tnorm_all:
                # verify unit is per 100k by checking row values scale (<100000 for 大学) or page text
                for r in grid:
                    if not r:
                        continue
                    short_c = re.sub(r"\s+", "", r[0])
                    if short_c not in PROV_NAME_TO_CODE or "全国" in short_c:
                        continue
                    clean_nums = [parse_float_token(c) for c in r[1:]]
                    clean_nums = [v for v in clean_nums if v is not None]
                    if len(clean_nums) >= 4 and 1000 <= clean_nums[0] <= 70000 and 5000 <= clean_nums[1] <= 60000:
                        pcode = PROV_NAME_TO_CODE[short_c]
                        for ind, v in (("edu_college_per_100k", clean_nums[0]), ("edu_highschool_per_100k", clean_nums[1])):
                            k = (pcode, 2020, ind)
                            if k in seen_key:
                                continue
                            seen_key.add(k)
                            col.add(geo_level="province", adcode=pcode, name=PROV_FULL[pcode], year=2020,
                                    indicator=ind, raw_value=v, raw_unit="人/10万人",
                                    source_file=rel, method="census_html_table", snippet="七普受教育表（人/10万人）：" + r[0] + " " + "/".join(str(x) for x in clean_nums[:4]),
                                    caliber="每10万人拥有的各类受教育程度人数（七普公报）", province_code=pcode, quality_grade="A")

            # (C) Average years of education: header contains 2020年 and 2010年, values in 5..16
            if "2010" in tnorm_all and "2020" in tnorm_all and not ("人口数" in tnorm_all or "比重" in tnorm_all):
                for r in grid:
                    if not r:
                        continue
                    short_c = re.sub(r"\s+", "", r[0])
                    if short_c not in PROV_NAME_TO_CODE or "全国" in short_c:
                        continue
                    clean_nums = [parse_float_token(c) for c in r[1:]]
                    clean_nums = [v for v in clean_nums if v is not None]
                    if len(clean_nums) >= 2 and all(5 <= v <= 16 for v in clean_nums[:2]):
                        pcode = PROV_NAME_TO_CODE[short_c]
                        for yr_k, v in ((2020, clean_nums[0]), (2010, clean_nums[1])):
                            k = (pcode, yr_k, "edu_avg_years")
                            if k in seen_key:
                                continue
                            seen_key.add(k)
                            col.add(geo_level="province", adcode=pcode, name=PROV_FULL[pcode], year=yr_k,
                                    indicator="edu_avg_years", raw_value=v, raw_unit="年",
                                    source_file=rel, method="census_html_table", snippet=f"15岁及以上平均受教育年限表({yr_k})：" + r[0] + " " + str(v),
                                    caliber=f"{yr_k}年15岁及以上人口平均受教育年限", province_code=pcode, quality_grade="A")

            # (D) Sex ratio: 3 numbers where a+b≈100 and 80<c<130
            if "性别比" in tnorm_all and ("男" in tnorm_all and "女" in tnorm_all):
                for r in grid:
                    if not r:
                        continue
                    short_c = re.sub(r"\s+", "", r[0])
                    if short_c not in PROV_NAME_TO_CODE or "全国" in short_c:
                        continue
                    clean_nums = [parse_float_token(c) for c in r[1:]]
                    clean_nums = [v for v in clean_nums if v is not None]
                    if len(clean_nums) >= 3:
                        a, b, c = clean_nums[-3], clean_nums[-2], clean_nums[-1]
                        if abs(a + b - 100.0) < 1.0 and 80 < c < 130:
                            pcode = PROV_NAME_TO_CODE[short_c]
                            k = (pcode, 2020, "sex_ratio")
                            if k not in seen_key:
                                seen_key.add(k)
                                col.add(geo_level="province", adcode=pcode, name=PROV_FULL[pcode], year=2020,
                                        indicator="sex_ratio", raw_value=c, raw_unit="女=100",
                                        source_file=rel, method="census_html_table", snippet=f"性别比表(男{a}%,女{b}%)：" + r[0] + " 性别比" + str(c),
                                        caliber="七普总人口性别比（女=100）", province_code=pcode, quality_grade="A")

            # (E) Age structure: 4 values with v0+v1+v2≈100 and v3<=v2 -> aging 60 & 65
            if ("65岁及以上" in tnorm_all or "65" in tnorm_all) and ("60岁" in tnorm_all or "60" in tnorm_all) and "比重" in tnorm_all:
                for r in grid:
                    if not r:
                        continue
                    short_c = re.sub(r"\s+", "", r[0])
                    if short_c not in PROV_NAME_TO_CODE or "全国" in short_c:
                        continue
                    clean_nums = [parse_float_token(c) for c in r[1:]]
                    clean_nums = [v for v in clean_nums if v is not None]
                    if len(clean_nums) >= 4:
                        v0, v1, v2, v3 = clean_nums[0], clean_nums[1], clean_nums[2], clean_nums[3]
                        if abs((v0 + v1 + v2) - 100.0) < 2.0 and 0 < v3 <= v2 and 30 < v1 < 90:
                            pcode = PROV_NAME_TO_CODE[short_c]
                            for ind, v in (("aging_rate_60", v2), ("aging_rate_65", v3)):
                                k = (pcode, 2020, ind)
                                if k in seen_key:
                                    continue
                                seen_key.add(k)
                                col.add(geo_level="province", adcode=pcode, name=PROV_FULL[pcode], year=2020,
                                        indicator=ind, raw_value=v, raw_unit="%",
                                        source_file=rel, method="census_html_table", snippet=f"年龄构成比重表(0-14:{v0},15-59:{v1},60+:{v2},65+:{v3})：" + r[0],
                                        caliber="七普人口年龄构成比重（%）", province_code=pcode, quality_grade="A")
    logger.info("Census bulletins parsed from %d files, keys=%d", n_files_parsed, len(seen_key))


# ---------------------------------------------------------------------------
# 2. R&D provincial funding tables
# ---------------------------------------------------------------------------
def parse_rd_bulletins(col: Collector):
    files = sorted(set(glob.glob(str(RAW_DIR / "nbs_rd" / "*.html"))))
    done_files_hash = set()
    n_tab = 0
    for f in files:
        raw = Path(f).read_bytes()
        hsha = hashlib.sha256(raw).hexdigest()
        if hsha in done_files_hash:
            continue
        done_files_hash.add(hsha)
        rel = str(Path(f).relative_to(ROOT))
        bs = BeautifulSoup(raw, "html.parser")
        full_t = clean_html_text(bs.get_text(" ", strip=True))
        m = re.search(r"(20\d{2})\s*年(?:全国科技经费投入统计公报|研究与试验发展（R&D）经费投入统计公报)", re.sub(r"\s+", "", full_t[:400]))
        if not m:
            m = re.search(r"(20\d{2})年", clean_html_text(bs.title.get_text() if bs.title else ""))
        if not m:
            continue
        yr = int(m.group(1))
        for ti, tb in enumerate(bs.find_all("table")):
            rows = []
            for tr in tb.find_all("tr"):
                cells = [re.sub(r"\s+", "", strip_footnotes(td.get_text(" ", strip=True))) for td in tr.find_all(["td", "th"])]
                if any(cells):
                    rows.append(cells)
            if len(rows) < 25:
                continue
            hdr = rows[0]
            hdr_txt = "".join(hdr)
            if "地区" not in hdr_txt or "经费" not in hdr_txt or "强度" not in hdr_txt:
                continue
            # find column positions by header indices (handle colspan via simple search across first 2 rows)
            # rows like ['地区','R&D经费（亿元）','R&D经费投入强度（%）'] -> col1经费 col2强度; or 4-col versions
            # collect per row matching province short name in col0
            prov_rows_found = 0
            local_seen = set()
            for r in rows[1:]:
                c0 = re.sub(r"\s+", "", r[0]).replace("（一）", "")
                c0 = re.sub(r"\d+$", "", c0)
                if c0 == "全国":
                    # national row: R&D expenditure and intensity national series
                    nums = [parse_float_token(x) for x in r[1:]]
                    nums = [v for v in nums if v is not None]
                    if len(nums) >= 2 and nums[0] > 1000:
                        for ind, val, unit in (("rd_expenditure", nums[0], "亿元"), ("rd_intensity", nums[1], "%")):
                            k = ("CN", yr, ind, "rd_nat")
                            if k not in local_seen:
                                local_seen.add(k)
                                col.add(geo_level="national", adcode="CN", name="全国", year=yr, indicator=ind,
                                        raw_value=val, raw_unit=unit, source_file=rel, method="nbs_national_html_table",
                                        snippet=f"{yr}年全国科技经费投入统计公报全国行：{r[0]} {r[1]} {r[2] if len(r)>2 else ''}",
                                        caliber="全国 R&D 经费投入公报", quality_grade="A")
                if c0 not in PROV_NAME_TO_CODE or "全国" in c0:
                    continue
                pcode = PROV_NAME_TO_CODE[c0]
                nums = [parse_float_token(x) for x in r[1:]]
                nums = [v for v in nums if v is not None]
                # expected pattern: [rd_exp (亿元), rd_intensity (%)] -> nums[0] in 10..10000, nums[1] in 0.3..10
                # some tables have 4 columns (经费, 增长, 强度, 增长?) -> identify intensity value in 0.3..10.5 and expenditure large (>10)
                exp_val = None
                int_val = None
                if len(nums) == 2:
                    exp_val, int_val = nums[0], nums[1]
                elif len(nums) >= 3:
                    # choose intensity as value between 0.4 and 10 (not integer-ish share) and exp_val as largest or first large value
                    exp_candidates = [v for v in nums if v > 15]
                    int_candidates = [v for v in nums if 0.3 <= v <= 10.5]
                    if exp_candidates and int_candidates:
                        exp_val = exp_candidates[0]
                        int_val = int_candidates[-1]
                if exp_val is not None and 5 <= exp_val <= 20000:
                    col.add(geo_level="province", adcode=pcode, name=PROV_FULL[pcode], year=yr,
                            indicator="rd_expenditure", raw_value=exp_val, raw_unit="亿元",
                            source_file=rel, method="rd_html_table", snippet=f"{yr}年R&D公报分省表：" + r[0] + " 经费=" + str(exp_val),
                            caliber="R&D 经费支出（亿元，R&D 公报分地区附表）", province_code=pcode, quality_grade="A")
                    prov_rows_found += 1
                if int_val is not None and 0.2 <= int_val <= 12.0:
                    col.add(geo_level="province", adcode=pcode, name=PROV_FULL[pcode], year=yr,
                            indicator="rd_intensity", raw_value=int_val, raw_unit="%",
                            source_file=rel, method="rd_html_table", snippet=f"{yr}年R&D公报分省表：" + r[0] + " 强度=" + str(int_val),
                            caliber="R&D 经费投入强度（%，R&D 公报分地区附表）", province_code=pcode, quality_grade="A")
            if prov_rows_found >= 20:
                n_tab += 1
                break  # one region table per document sufficient (duplicates in page skipped)
    logger.info("R&D bulletins parsed region tables: %d", n_tab)


# ---------------------------------------------------------------------------
# 3. Provincial & prefecture communiqués (HTML, DOC via textutil, vector PDF via pdfplumber)
# ---------------------------------------------------------------------------
def pdf_text_pages(path: Path, max_pages=80) -> list[str] | None:
    """Return list of page texts for vector PDFs; None if image-only/scanned (do NOT OCR)."""
    import pdfplumber
    try:
        with pdfplumber.open(str(path)) as pdf:
            n = min(len(pdf.pages), max_pages)
            if n == 0:
                return None
            texts = []
            text_chars_total = 0
            probe_n = min(n, 8)
            probe_chars = 0
            for i in range(n):
                t = pdf.pages[i].extract_text() or ""
                t = re.sub(r"[ \t]+", " ", t).strip()
                # join lines within page to reconstruct wrapped sentences (keep line breaks for table-like PDFs handled separately)
                joined = re.sub(r"\n\s*", "", t)
                texts.append((t, joined))
                if i < probe_n:
                    probe_chars += len(re.sub(r"\s+", "", t))
            if probe_chars / probe_n < 30:
                return None
            return texts  # list of (raw_lines_text, joined_no_newline_text)
    except Exception as e:
        logger.warning("pdfplumber failed %s: %s", path.name, e)
        return None


def doc_to_text(path: Path) -> str | None:
    out_dir = INTERIM_DIR / "doc_txt"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_txt = out_dir / (path.stem + "_" + hashlib.sha256(str(path).encode()).hexdigest()[:8] + ".txt")
    if out_txt.exists() and out_txt.stat().st_size > 100:
        return out_txt.read_text(encoding="utf-8", errors="ignore")
    try:
        res = subprocess.run(["/usr/bin/textutil", "-convert", "txt", str(path), "-output", str(out_txt)],
                             capture_output=True, timeout=30)
        if res.returncode == 0 and out_txt.exists():
            return out_txt.read_text(encoding="utf-8", errors="ignore")
    except Exception as e:
        logger.warning("textutil failed %s: %s", path.name, e)
    return None


def match_prov_pref_from_title(title: str, prov_hint: str | None = None) -> tuple[str | None, str | None, str | None, int | None]:
    """Return (geo_level, adcode, province_code, year) from communiqué title."""
    t = re.sub(r"\s+", "", title).replace("*", "")
    yr_m = re.search(r"(20\d{2})\s*年", t)
    yr = int(yr_m.group(1)) if yr_m else None
    # prefecture exact name + year or 市+year
    m_p = re.match(r"^([\u4e00-\u9fff]{2,12}(?:自治州|地区|盟|市))\s*20\d{2}\s*年", t)
    if m_p:
        pname = m_p.group(1)
        # exclude province names like 广东省, 海南省, 北京市 (北京市 is municipality handled below)
        if pname not in ("北京市", "天津市", "上海市", "重庆市"):
            sub = ADMIN_MASTER[(ADMIN_MASTER["level"] == "prefecture") & (ADMIN_MASTER["name"] == pname)]
            if prov_hint:
                sub_h = sub[sub["province_code"] == prov_hint]
                if not sub_h.empty:
                    sub = sub_h
            if not sub.empty:
                r = sub.iloc[0]
                return ("prefecture", r["adcode"], r["province_code"], yr)
    # province title
    for pc, full in PROV_FULL.items():
        if full in t[:14] or PROV_SHORT[full] in t[:6]:
            return ("province", pc, pc, yr)
    if prov_hint:
        return ("province", prov_hint, prov_hint, yr)
    return (None, None, None, yr)


def parse_prov_and_pref_communiques(col: Collector):
    # Gather HTML / DOC / PDF files under prov_comm_* and pref_comm_* directories
    files = []
    for d in sorted((RAW_DIR).glob("prov_comm_*")) + sorted((RAW_DIR).glob("pref_comm_*")):
        if d.is_dir():
            prov_hint = d.name.split("_")[-1] if d.name.startswith("prov_comm_") else None
            for p in sorted(d.iterdir()):
                if p.suffix.lower() in (".html", ".htm", ".shtml", ".doc", ".docx", ".pdf") and not p.name.startswith("dir_"):
                    files.append((p, prov_hint, d.name.startswith("pref_comm_")))

    n_ok = Counter()
    for p, prov_hint_from_dir, is_pref_dir in files:
        rel = str(p.relative_to(ROOT))
        ext = p.suffix.lower()
        title = ""
        paras = []
        raw_text_full = ""
        tables_norm = []
        pdf_first_join = ""

        if ext in (".html", ".htm", ".shtml"):
            body = p.read_bytes()
            if b"wzwschallenge" in body[:15000] or len(body) < 1500:
                continue
            b_early = body[:25000].decode("utf-8", errors="ignore")
            if ("您访问的页面已撤稿或删除" in b_early) or ("页面已撤稿或删除" in b_early):
                n_ok["soft404_skipped"] += 1
                continue
            title, paras, tables, _ = extract_html_blocks_and_tables(p)
            # title may contain site name suffix -> cut at '_'
            title_main = title.split("_")[0].split("|")[0]
            raw_text_full = " ".join(paras[:20])
        elif ext == ".doc":
            txt = doc_to_text(p)
            if not txt or len(txt) < 800:
                continue
            clean_lines = [clean_html_text(x) for x in txt.splitlines() if len(clean_html_text(x)) > 3]
            title_main = clean_lines[0][:60] if clean_lines else p.stem
            # find first line with 统计公报 as title
            for ln in clean_lines[:10]:
                if "统计公报" in ln:
                    title_main = ln[:80]
                    break
            paras = clean_lines
            raw_text_full = txt[:1000]
        elif ext == ".pdf":
            pages = pdf_text_pages(p, max_pages=60)
            if pages is None:
                col.skipped_pdfs.append({"file": rel, "reason": "image_or_scanned_pdf_no_text_layer", "category": "prov_comm"})
                continue
            plines = [clean_html_text(x) for x in pages[0][0].splitlines() if clean_html_text(x)]
            title_main = plines[0][:60] if plines else p.stem
            found_ln = False
            for ln_i, lnv in enumerate(plines[:25]):
                if "统计公报" in lnv:
                    # merge preceding line if it holds 年份 or 地名 and title doesn't already
                    prev_ln = plines[ln_i - 1] if ln_i > 0 else ""
                    cand_t = (prev_ln + lnv) if (len(lnv) < 35 and prev_ln) else lnv
                    title_main = cand_t[:80]
                    found_ln = True
                    break
            if not found_ln and "统计公报" in pages[0][1][:300]:
                i0 = pages[0][1].find("统计公报")
                title_main = pages[0][1][max(0, i0 - 35):i0 + 4]
            paras = []
            for raw_t, joined in pages:
                # keep each joined page paragraph split by '。' groups or original lines
                paras.extend([clean_html_text(x) for x in raw_t.splitlines() if len(clean_html_text(x)) > 8])
                paras.append(joined)
            raw_text_full = pages[0][1][:1200]
            pdf_first_join = pages[0][1][:600]
        else:
            continue

        if "PDF.js viewer" in title_main:
            n_ok["pdfjs_shell_skipped"] += 1
            continue
        # Convert Chinese numeral years in titles & initial text
        title_main = cn_year_to_arabic(title_main)
        paras = [cn_year_to_arabic(x) for x in paras]
        pdf_first_join = cn_year_to_arabic(pdf_first_join)
        joined_head_chk = re.sub(r"\s+", "", (title_main + " " + " ".join(paras[:15])[:1800]))
        if ("普查公报" in title_main) or ("科技经费投入统计公报" in joined_head_chk[:120]) or ("R&D" in title_main and "科技经费" in title_main):
            n_ok["special_topic_bulletin_skipped"] += 1
            continue
        prov_hint = prov_hint_from_dir
        # Find true bulletin title line from HTML headings / short early paragraphs containing 统计公报 and a year
        true_title = title_main
        candidate_titles = []
        if ext in (".html", ".htm", ".shtml"):
            bs0 = BeautifulSoup(decode_html_bytes(Path(p).read_bytes()), "html.parser")
            for htag in bs0.find_all(["h1", "h2", "h3"]):
                ht = clean_html_text(htag.get_text(" ", strip=True))
                if "公报" in ht and len(ht) < 100:
                    candidate_titles.append(ht)
        for tb0 in paras[:35]:
            t0 = clean_html_text(tb0)
            if "统计公报" in t0 and len(t0) < 110:
                candidate_titles.append(t0)
        # Prefer candidate titles containing a year; pick shortest clean title line with 年 and 公报
        with_year_titles = [ct for ct in candidate_titles if re.search(r"20\d{2}\s*年", ct) and "统计公报" in ct]
        if with_year_titles:
            with_year_titles.sort(key=len)
            true_title = with_year_titles[0].split("_")[0].strip()

        geo_level, adcode, pc, yr_t = match_prov_pref_from_title(true_title, prov_hint)
        # Title-based province/level re-check to prevent reposted national communiqués on provincial sites from being misassigned to province
        ts_compact = re.sub(r"\s+", "", true_title)
        is_nat_title = bool(re.match(r"^(中华人民共和国|全国)20\d{2}年.*统计公报", ts_compact)) or ts_compact.startswith("全国")
        if is_nat_title:
            geo_level, adcode, pc = "national", "CN", None
        else:
            # if true_title explicitly mentions another province's full name in first 20 chars, use that province
            explicit_pc = None
            for pc_k, full_n in PROV_FULL.items():
                if full_n in ts_compact[:20] and ts_compact[:6] != "全国":
                    # ensure this province name appears before '20XX年统计公报' as subject
                    p_idx = ts_compact.find(full_n)
                    y_idx = ts_compact.find("统计公报")
                    if p_idx != -1 and (y_idx == -1 or p_idx < y_idx):
                        explicit_pc = pc_k
                        break
            if explicit_pc is not None and geo_level == "province":
                adcode = explicit_pc
                pc = explicit_pc

        # Extract year ONLY from title or title-zone (paragraphs containing 统计公报 within first 50 chars) or structured filename
        yr = None
        m_ty = re.search(r"(20\d{2})\s*年[^。]{0,30}统计公报", true_title) or re.search(r"(20\d{2})\s*年", true_title)
        if m_ty:
            cand_y = int(m_ty.group(1))
            if 2010 <= cand_y <= 2025:
                yr = cand_y
        year_source = None
        if yr is not None:
            year_source = "title"
        if yr is None:
            # 1) title-zone paragraphs containing 统计公报
            for tb0 in paras[:22]:
                t0c = re.sub(r"\s+", "", tb0)
                if "统计公报" not in t0c:
                    continue
                pos = t0c.find("统计公报")
                zone = t0c[max(0, pos - 60):pos + 3]
                mz = re.search(r"(20\d{2})\s*年", zone)
                if mz:
                    cand_y = int(mz.group(1))
                    if 2010 <= cand_y <= 2025:
                        yr, year_source = cand_y, "title_zone"
                        break
            # 2) sliding window of 3 adjacent blocks to merge split titles (e.g. 'XX 2019 年国民经济' + '和社会发展统计公报')
            if yr is None:
                for i in range(min(len(paras) - 1, 22)):
                    win3 = re.sub(r"\s+", "", paras[i] + " " + paras[i + 1] + (" " + paras[i + 2] if i + 2 < len(paras) else ""))
                    if "统计公报" not in win3:
                        continue
                    pos = win3.find("统计公报")
                    zone = win3[max(0, pos - 70):pos + 4]
                    mz = re.search(r"(20\d{2})\s*年[^。]{0,25}统计公报", zone) or re.search(r"(20\d{2})\s*年", zone)
                    if mz:
                        cand_y = int(mz.group(1))
                        if 2010 <= cand_y <= 2025:
                            yr, year_source = cand_y, "title_zone_adjacent_blocks"
                            sub_ts = zone[:zone.find("统计公报") + 4]
                            gl2, ac2, pc2, _ = match_prov_pref_from_title(sub_ts, prov_hint)
                            if gl2 == "national":
                                geo_level, adcode, pc = "national", "CN", None
                            elif gl2 in ("province", "prefecture") and ac2:
                                geo_level, adcode, pc = gl2, ac2, pc2
                            break
        if yr is None:
            m_fn = re.search(r"(?:prov_\d{6}|c2_province_\d{6}|exp_\d{6})_(20\d{2})_", p.name)
            if m_fn:
                cand_y = int(m_fn.group(1))
                if 2010 <= cand_y <= 2025:
                    yr, year_source = cand_y, "filename_year"
        if yr is None and ext == ".pdf" and pdf_first_join:
            j0 = re.sub(r"\s+", "", pdf_first_join)
            mp0 = re.search(r"(20\d{2})\s*年[^。]{0,25}统计公报", j0)
            if mp0:
                yr, year_source = int(mp0.group(1)), "pdf_title_zone"
        # Fallback: official publish date in URL (e.g. /202603/ or t20260323_) or 发布日期 line, Jan-Apr => data year = pub_year - 1
        if yr is None and ("国民经济" in " ".join(paras[:15]) or "生产总值" in " ".join(paras[:20])):
            url_p = get_prov(rel).get("url") or ""
            mp_pub = re.search(r"/(20\d{2})(\d{2})/", url_p) or re.search(r"t(20\d{2})(\d{2})\d{2}", url_p)
            pub_y, pub_m = None, None
            if mp_pub:
                pub_y, pub_m = int(mp_pub.group(1)), int(mp_pub.group(2))
            else:
                m_pd = re.search(r"(20\d{2})\s*年\s*(\d{1,2})\s*月\s*\d{1,2}\s*日", " ".join(paras[:20]))
                if m_pd:
                    pub_y, pub_m = int(m_pd.group(1)), int(m_pd.group(2))
            if pub_y and pub_m:
                if pub_m <= 4:
                    yr, year_source = pub_y - 1, "publish_date_inferred_prev_year"
                elif 2000 < pub_y <= 2025 and pub_m >= 7:
                    yr, year_source = pub_y, "publish_year_fallback_low_conf"
        if geo_level == "national":
            adcode, pc = "CN", None

        if geo_level is None or adcode is None:
            n_ok["unclassified_file"] += 1
            continue
        if yr is None or not (2010 <= yr <= 2025):
            n_ok["no_year"] += 1
            continue
        # re-verify province/pref mapping from MCA name for prefecture (province_code & name)
        if geo_level == "national":
            name, pc_use, pref_use = "全国", None, None
        elif geo_level == "province":
            name = PROV_FULL.get(adcode, adcode)
            pc_use = adcode
            pref_use = None
        else:
            sub = ADMIN_MASTER[ADMIN_MASTER["adcode"] == adcode]
            name = sub["name"].iloc[0] if not sub.empty else adcode
            pc_use = sub["province_code"].iloc[0] if not sub.empty else pc
            pref_use = adcode

        col.current_year_source = year_source or "explicit_source_year"
        method_base = "prov_text" if geo_level == "province" else "prov_text_strict"
        if year_source == "publish_date_inferred_prev_year":
            method_base = "prov_text_pdfyear" if ext == ".pdf" else "prov_text"
        if ext == ".pdf":
            method_base = "pdf_text"
        elif ext == ".doc":
            method_base = "mca_doc_text"
        extract_narrative_from_texts(
            col, paras, geo_level=geo_level, adcode=adcode, name=name, year=yr,
            province_code=pc_use, prefecture_code=pref_use, source_file=rel,
            method_base=method_base, default_grade="A-" if geo_level == "province" else "B+",
        )
        # Also parse inline HTML <table> indicator rows where product name + unit + value columns exist
        if ext in (".html", ".htm", ".shtml"):
            parse_industry_product_tables(col, p, tables, geo_level, adcode, name, pc_use, pref_use, yr, rel)

        n_ok[f"{geo_level}_parsed"] += 1
    logger.info("Prov & pref communiqués parsed summary: %s", dict(n_ok))


PRODUCT_TABLE_MAP = {
    "原煤": ("coal_output", "规上工业原煤产量（公报产品表）"),
    "原油": ("crude_oil_output", "原油产量（公报产品表）"),
    "天然气": ("natural_gas_output", "天然气产量（公报产品表）"),
    "发电量": ("electricity_generation", "发电量（公报产品表）"),
    "钢材": ("steel_output", "钢材产量（公报产品表）"),
    "水泥": ("cement_output", "水泥产量（公报产品表）"),
    "汽车": ("auto_output", "汽车产量（公报产品表）"),
    "粮食": ("grain_output", "粮食产量（公报产品表）"),
}


def parse_industry_product_tables(col: Collector, p: Path, tables: list, geo_level, adcode, name, pc_use, pref_use, yr, rel):
    for rows in tables:
        # product tables have a row with 单位 and 产量 or 比上年增长
        hdr_idx = None
        for i, r in enumerate(rows[:5]):
            joined = "".join(r)
            if "单位" in joined and ("产量" in joined or "绝对" in joined) and len(r) >= 3:
                hdr_idx = i
                break
        if hdr_idx is None:
            continue
        hdr = rows[hdr_idx]
        try:
            u_col = next(i for i, c in enumerate(hdr) if "单位" in c)
            v_col = next(i for i, c in enumerate(hdr) if "产量" in c or "绝对数" in c)
        except StopIteration:
            continue
        for r in rows[hdr_idx + 1:]:
            if len(r) <= max(u_col, v_col):
                continue
            pname = re.sub(r"[\[\]\s\*（(].*$", "", r[0]).strip()
            unit = r[u_col].strip()
            val = parse_float_token(r[v_col])
            if val is None:
                continue
            for key, (ind, cal) in PRODUCT_TABLE_MAP.items():
                if pname == key or (key == "原油" and pname == "原油产量") or (key == "原煤" and "原煤" in pname and "其中" not in pname):
                    if key == "粮食" and pname != "粮食":
                        continue
                    col.add(geo_level=geo_level, adcode=adcode, name=name, year=yr, indicator=ind,
                            raw_value=val, raw_unit=unit, source_file=rel, method="prov_html_table",
                            snippet=f"产品产量表：{pname} 单位={unit} 产量={val}", caliber=cal,
                            province_code=pc_use, prefecture_code=pref_use, quality_grade="A")
                    break


# ---------------------------------------------------------------------------
# 4. National NBS annual communiqués 2018-2025 (HTML tables + text)
# ---------------------------------------------------------------------------
def parse_nbs_national(col: Collector):
    files = sorted(glob.glob(str(RAW_DIR / "nbs_annual" / "nbs_annual_*.html")))
    for f in files:
        m = re.search(r"nbs_annual_(\d{4})", f)
        if not m:
            continue
        yr = int(m.group(1))
        rel = str(Path(f).relative_to(ROOT))
        title, paras, tables, page_text_norm = extract_html_blocks_and_tables(Path(f))
        # national text extraction (skipping indicators that conflict with national wording like gdp -> handled by custom patterns too)
        extract_narrative_from_texts(
            col, paras, geo_level="national", adcode="CN", name="全国", year=yr,
            province_code=None, prefecture_code=None, source_file=rel,
            method_base="nbs_national_text", default_grade="A",
        )
        # National GDP specific: 国内生产总值...亿元 (NBS national uses 国内生产总值 not 地区生产总值)
        for ptext in paras:
            mt = re.search(r"全年国内生产总值\s*" + NUM + r"\s*(?P<unit>万亿元|亿元)", ptext)
            if mt:
                col.add(geo_level="national", adcode="CN", name="全国", year=yr, indicator="gdp",
                        raw_value=float(mt.group("num").replace(",", "")), raw_unit=mt.group("unit"),
                        source_file=rel, method="nbs_national_text", snippet=ptext[:200], caliber="全国国内生产总值（现价）", quality_grade="A")
                break
        # National tables: Table 1 population, Table of 主要农产品/工业产品产量 (product, unit, 产量, 增速)
        parse_industry_product_tables(col, Path(f), tables, "national", "CN", "全国", None, None, yr, rel)
        # population table specific: 全国人口 + 城镇 + 乡村 -> 城镇人口/全国人口 -> urbanization_rate (全国口径!)
        for tb in tables:
            for r in tb:
                if not r:
                    continue
                c0 = re.sub(r"\s+", "", strip_footnotes(r[0]))
                if c0 in ("全国人口", "年末全国人口"):
                    vals = [parse_float_token(x) for x in r[1:]]
                    nums = [v for v in vals if v is not None]
                    if nums and 1e5 < nums[0] < 1e6:
                        # unit from header: 万人
                        col.add(geo_level="national", adcode="CN", name="全国", year=yr, indicator="pop_total",
                                raw_value=nums[0], raw_unit="万人", source_file=rel, method="nbs_national_html_table",
                                snippet=f"{yr}年全国公报人口表：全国人口={nums[0]}万人", caliber="年末全国人口（公报口径）", quality_grade="A")
                if c0 in ("城镇", "其中：城镇"):
                    # find corresponding 全国人口 row in same table
                    for r2 in tb:
                        if r2 and re.sub(r"\s+", "", strip_footnotes(r2[0])) in ("全国人口", "年末全国人口"):
                            vp = [parse_float_token(x) for x in r2[1:]]
                            vp = [v for v in vp if v is not None]
                            vc = [parse_float_token(x) for x in r[1:]]
                            vc = [v for v in vc if v is not None]
                            if vp and vc and vp[0] > 0:
                                ur = round(vc[0] / vp[0] * 100.0, 4)
                                if 30 < ur < 90:
                                    col.add(geo_level="national", adcode="CN", name="全国", year=yr, indicator="urbanization_rate",
                                            raw_value=round(ur, 3), raw_unit="%", source_file=rel, method="formula_derived",
                                            snippet=f"城镇人口 {vc[0]} ÷ 全国人口 {vp[0]} ×100% = {ur:.2f}%（{yr}全国公报人口表）",
                                            caliber="按公报表1城镇人口/全国人口计算", quality_grade="A")
    logger.info("NBS national annual communiqués parsed: %d files", len(files))


# ---------------------------------------------------------------------------
# 5. MOT port throughput PDFs (annual December issues + province aggregates)
# ---------------------------------------------------------------------------
PROV_SHORT_LIST = sorted(PROV_SHORT.values(), key=len, reverse=True) + ["内蒙古", "广西", "西藏", "宁夏", "新疆"]


def parse_num_cell(c):
    if c is None:
        return None
    t = str(c).strip().replace(" ", "").replace(",", "")
    if t in ("", "…", "...", "–", "—", "-", "—"):
        return None
    return parse_float_token(t)


def parse_mot_ports(col: Collector):
    import pdfplumber
    port_records = []
    seen_pdf_sha = set()

    # 1) Explicit annual December files (mot_ports_annual) - year from filename
    pdf_files = sorted(glob.glob(str(RAW_DIR / "mot_ports_annual" / "*.pdf")))
    # 2) Also include older mot_ports PDFs ONLY IF we can verify they are December issues via parent article directory in manifest
    # Map directory URL -> html files URLs from manifests to find December articles for existing pdfs
    dir_to_dec_html = {}
    for mf in glob.glob(str(RAW_DIR / "download_manifest*.json")):
        d = json.loads(Path(mf).read_text())
        for v in d.values():
            u = v.get("url") or ""
            if "mot.gov.cn" not in u or v.get("status") == "failed":
                continue
            if u.endswith((".html", ".shtml")):
                lp = v.get("local_path")
                if lp and (ROOT / lp).exists():
                    try:
                        bs = BeautifulSoup((ROOT / lp).read_bytes(), "html.parser")
                        tt = clean_html_text(bs.title.get_text() if bs.title else "")
                        if "12月" in tt and "1-12" in tt or ("12月" in tt and "港口" in tt and "吞吐量" in tt):
                            dir_to_dec_html.setdefault(u.rsplit("/", 1)[0], []).append((tt, u))
                    except Exception:
                        pass
    for durl, lst in dir_to_dec_html.items():
        # find pdf URLs under same directory in manifests
        for mf in glob.glob(str(RAW_DIR / "download_manifest*.json")):
            d = json.loads(Path(mf).read_text())
            for v in d.values():
                u = v.get("url") or ""
                lp = v.get("local_path")
                if u.startswith(durl + "/") and ".pdf" in u.lower() and lp and (ROOT / lp).exists():
                    pdf_files.append(str((ROOT / lp).resolve()))

    for pf_path in sorted(set(pdf_files)):
        p = Path(pf_path)
        if not p.exists():
            continue
        rel = str(p.relative_to(ROOT))
        # determine year & whether Dec issue:
        # - filename dec_YYYY_hash.pdf -> yr known from directory HTML filename dec_art_YYYY...
        # - verify inside PDF header text contains '计量单位' and table has 港口 & 货物吞吐量, and read year from companion article filename if needed
        m_yr = re.search(r"dec_(\d{4})_", p.name)
        yr = int(m_yr.group(1)) if m_yr else None
        # verify via manifest url: find html in same dir url from manifest
        prov_e = PROV_LUT.get(rel, {})
        url = prov_e.get("url") or ""
        dir_url = url.rsplit("/", 1)[0] if url else ""
        is_dec = yr is not None
        if yr is None and dir_url:
            # look up html in same dir via PROV_LUT urls
            for k_lp, e2 in PROV_LUT.items():
                u2 = e2.get("url") or ""
                if u2.startswith(dir_url + "/") and u2.endswith((".html", ".shtml")) and (ROOT / k_lp).exists():
                    bs = BeautifulSoup((ROOT / k_lp).read_bytes(), "html.parser")
                    tt = clean_html_text(bs.title.get_text() if bs.title else "")
                    if re.search(r"(12月|1-12月|1—12月)", tt) and "港口" in tt:
                        is_dec = True
                        my = re.search(r"(20\d{2})年", tt)
                        if my:
                            yr = int(my.group(1))
                        break
        # Fallback also allow mot_ports PDFs whose parent html in raw folder has 12月 title
        if not is_dec or yr is None:
            continue
        try:
            hsha = sha256_file(p)
            if hsha in seen_pdf_sha:
                continue
            seen_pdf_sha.add(hsha)
        except Exception:
            continue

        try:
            with pdfplumber.open(str(p)) as pdf:
                # check page count reasonable (1-12 pages) & text layer present
                for page in pdf.pages[:12]:
                    tabs = page.extract_tables()
                    for tb in tabs:
                        if not tb or len(tb) < 5:
                            continue
                        flat_hdr = "".join((c or "") for r in tb[:5] for c in r)
                        if "货物吞吐量" not in flat_hdr and "港口" not in flat_hdr:
                            continue
                        for r in tb:
                            if not r or r[0] is None:
                                continue
                            c0 = str(r[0]).replace(" ", "").replace("　", "").strip()
                            # skip header rows
                            if c0 in ("港口", "") or "吞吐量" in c0 or "计量单位" in c0 or c0 in ("累计", "本月", "自年初"):
                                continue
                            if len(r) < 8:
                                continue
                            cargo = parse_num_cell(r[1]) if len(r) > 1 else None
                            foreign = parse_num_cell(r[4]) if len(r) > 4 else None
                            teu = parse_num_cell(r[7]) if len(r) > 7 else None
                            if cargo is None and teu is None:
                                continue
                            # skip summary/aggregate rows for port-level list (keep province合计 rows for province indicators)
                            if c0 == "全国总计":
                                if cargo is not None:
                                    col.add(geo_level="national", adcode="CN", name="全国", year=yr, indicator="port_cargo_prov_sum",
                                            raw_value=cargo, raw_unit="万吨", source_file=rel, method="mot_pdf_table",
                                            snippet=f"{yr}年全国港口货物吞吐量全国总计自年初累计={cargo}万吨", caliber="全国港口吞吐量合计（交通运输部表）", quality_grade="A")
                                if teu is not None:
                                    col.add(geo_level="national", adcode="CN", name="全国", year=yr, indicator="port_teu_prov_sum",
                                            raw_value=teu, raw_unit="万TEU", source_file=rel, method="mot_pdf_table",
                                            snippet=f"{yr}年全国港口集装箱吞吐量全国总计={teu}万TEU", caliber="全国港口集装箱吞吐量合计", quality_grade="A")
                                continue
                            if c0.endswith("合计") and any(c0.startswith(ps) for ps in PROV_SHORT_LIST):
                                # match province by prefix PROV_SHORT
                                for ps in PROV_SHORT_LIST:
                                    if c0.startswith(ps):
                                        pcode = PROV_NAME_TO_CODE[ps]
                                        if cargo is not None:
                                            col.add(geo_level="province", adcode=pcode, name=PROV_FULL[pcode], year=yr,
                                                    indicator="port_cargo_prov_sum", raw_value=cargo, raw_unit="万吨",
                                                    source_file=rel, method="mot_pdf_table",
                                                    snippet=f"交通运输部{yr}港口表：{c0} 货物自年初累计={cargo}万吨",
                                                    caliber=f"{yr}年分省港口货物吞吐量（交通运输部分省合计行）", province_code=pcode, quality_grade="A")
                                        if teu is not None:
                                            col.add(geo_level="province", adcode=pcode, name=PROV_FULL[pcode], year=yr,
                                                    indicator="port_teu_prov_sum", raw_value=teu, raw_unit="万TEU",
                                                    source_file=rel, method="mot_pdf_table",
                                                    snippet=f"交通运输部{yr}港口表：{c0} 集装箱自年初累计={teu}万TEU",
                                                    caliber=f"{yr}年分省港口集装箱吞吐量（交通运输部分省合计行）", province_code=pcode, quality_grade="A")
                                        break
                                continue
                            if any(k in c0 for k in ("合计", "其他", "小计")):
                                continue
                            # individual port row: record in port_records
                            if cargo is not None and cargo > 0:
                                port_records.append({
                                    "year": yr, "raw_label": c0, "port_name": c0.replace("内河", "") if c0.endswith("内河") else c0,
                                    "port_kind": "内河" if c0.endswith("内河") else ("沿海" if not c0.endswith("内河") else "其他"),
                                    "cargo_wan_ton": cargo, "foreign_cargo_wan_ton": foreign, "teu_wan": teu,
                                    "source_file": rel, "source_url": url, "sha256": prov_e.get("sha256"),
                                })
        except Exception as e:
            logger.warning("MOT port PDF parse error %s: %s", p.name, e)

    # dedupe port records by (year, raw_label) keeping first (or non-null max distinct? keep first authoritative)
    ded = {}
    for r in port_records:
        k = (r["year"], r["raw_label"])
        if k not in ded:
            ded[k] = r
    df_ports = pd.DataFrame(list(ded.values()))
    df_ports.to_parquet(PROCESSED_DIR / "ports_annual.parquet", index=False)
    df_ports.to_csv(PROCESSED_DIR / "ports_annual.csv", index=False, encoding="utf-8-sig")
    logger.info("MOT ports annual parsed: %d port-year records across years %s",
                len(df_ports), sorted(df_ports["year"].unique().tolist()) if len(df_ports) else [])


# ---------------------------------------------------------------------------
# 6. MOT civil aviation 12-month PDFs (airport throughput + national air transport)
# ---------------------------------------------------------------------------
def parse_mot_civil_aviation(col: Collector):
    files = sorted(set(glob.glob(str(RAW_DIR / "mot_civil_annual" / "*.pdf")) + glob.glob(str(RAW_DIR / "mot_civil_air" / "*.pdf"))))
    n_dec = 0
    for f in files:
        rel = str(Path(f).relative_to(ROOT))
        pages = pdf_text_pages(Path(f), max_pages=5)
        if not pages:
            continue
        txt0 = pages[0][0]
        # First line check: must be 12月份 statistics for full-year 当年累计 to be annual!
        m_head = re.search(r"中国民航(20\d{2})年(\d{1,2})月份主要生产指标统计", re.sub(r"\s+", "", txt0))
        if not m_head:
            continue
        yr, mo = int(m_head.group(1)), int(m_head.group(2))
        # only December issues for annual totals (keep non-December skipped from annual series to avoid partial-year confusion)
        if mo != 12:
            continue
        n_dec += 1
        in_airport_section = False
        for raw_t, joined in pages:
            for line in raw_t.splitlines():
                ln = line.strip()
                if "机场完成情况" in ln:
                    in_airport_section = True
                    continue
                if "四、" in ln or "二、航班" in ln:
                    if in_airport_section:
                        in_airport_section = False
                # parse row tokens: label unit v1 g1 v2 g2 (or fewer)
                m = re.match(r"^(.+?)\s+(万吨|万人次|万架次|亿人公里|亿吨公里|万人|万吨|亿件|亿件|小时/日|%)\s+(.+)$", ln)
                if not m:
                    continue
                label = m.group(1).strip()
                unit = m.group(2)
                nums = [parse_num_cell(x) for x in m.group(3).split()]
                nums = [v for v in nums if v is not None]
                # numbers order: [本月完成, 本月同比, 当年累计完成, 当年累计同比] or with negative sign attached separately
                if len(nums) < 3:
                    continue
                cum_val = nums[2]
                if in_airport_section:
                    if label.startswith("旅客吞吐量") and "东部" not in label and "中部" not in label and "西部" not in label and "东北" not in label:
                        col.add(geo_level="national", adcode="CN", name="全国", year=yr, indicator="civil_air_pax",
                                raw_value=cum_val, raw_unit="万人次", source_file=rel, method="mot_pdf_table",
                                snippet=f"MOT民航{yr}年12月份统计（当年累计）：{ln}", caliber="境内机场全年旅客吞吐量（当年累计）", quality_grade="A")
                    elif label.startswith("货邮吞吐量") and all(r not in label for r in ("东部", "中部", "西部", "东北")):
                        col.add(geo_level="national", adcode="CN", name="全国", year=yr, indicator="civil_air_cargo",
                                raw_value=cum_val, raw_unit="万吨", source_file=rel, method="mot_pdf_table",
                                snippet=f"MOT民航{yr}年12月份统计（当年累计）：{ln}", caliber="境内机场全年货邮吞吐量（当年累计）", quality_grade="A")
                else:
                    # transport volume (承运口径)
                    if label == "旅客运输量":
                        col.add(geo_level="national", adcode="CN", name="全国", year=yr, indicator="aviation_pax_transport",
                                raw_value=cum_val, raw_unit=unit, source_file=rel, method="mot_pdf_table",
                                snippet=f"MOT民航{yr}年12月承运量（当年累计）：{ln}", caliber="民航承运人旅客运输量（非机场吞吐量）", quality_grade="A")
    logger.info("MOT civil aviation December PDFs parsed: %d", n_dec)


# ---------------------------------------------------------------------------
# 7. NRA railway communiqués & MEM disaster annual HTML & MEE air HTML
# ---------------------------------------------------------------------------
def parse_ministry_texts(col: Collector):
    # NRA
    for f in sorted(glob.glob(str(RAW_DIR / "nra_bulletin" / "*.html"))):
        p = Path(f)
        rel = str(p.relative_to(ROOT))
        title, paras, tables, _ = extract_html_blocks_and_tables(p)
        yr_m = re.search(r"(20\d{2})年铁道统计公报", re.sub(r"\s+", "", title + " " + " ".join(paras[:5])))
        if not yr_m:
            continue
        yr = int(yr_m.group(1))
        blocks = paras + [r for row in tables for r in row]
        extract_narrative_from_texts(col, paras, geo_level="national", adcode="CN", name="全国", year=yr,
                                     province_code=None, prefecture_code=None, source_file=rel,
                                     method_base="nra_html_text", default_grade="A")
        # Strict stock-only HSR mileage: sentence-level match containing 营业里程/运营里程/通车里程 and NOT 投产新线 (increment)
        found_hsr = False
        for ptxt in paras:
            if found_hsr:
                break
            clean_p = strip_footnotes(ptxt)
            for sent in re.split(r"[。；;]", clean_p):
                if not any(w in sent for w in ("营业里程", "运营里程", "营运里程", "通车里程")):
                    continue
                if "投产" in sent or "新线" in sent or "新增" in sent:
                    continue
                mt = re.search(r"(?:高速铁路|高铁)(?:营业里程|运营里程|通车里程)?[^0-9。；;]{0,10}?" + NUM + r"\s*(?P<unit>万公里|公里|千米)", sent)
                if mt:
                    rv = float(mt.group("num").replace(",", ""))
                    conv = rv * (1e4 if mt.group("unit") in ("万公里", "万千米") else 1.0)
                    if 10000 <= conv <= 100000 and rv * (1e4 if mt.group("unit") in ("万公里", "万千米") else 1.0) == conv:
                        col.add(geo_level="national", adcode="CN", name="全国", year=yr, indicator="hsr_mileage_official",
                                raw_value=rv, raw_unit=mt.group("unit"), source_file=rel, method="nra_html_text",
                                snippet=sent[:200], caliber="国家铁路局高速铁路营业里程（存量口径，严格排除投产新线增量句）", quality_grade="A")
                        found_hsr = True
                        break

    # MEM annual disaster bulletins
    for f in sorted(glob.glob(str(RAW_DIR / "mem_annual" / "*.html"))):
        p = Path(f)
        rel = str(p.relative_to(ROOT))
        title, paras, tables, _ = extract_html_blocks_and_tables(p)
        if "自然灾害" not in (title + "".join(paras[:3])):
            continue
        if any(w in title for w in ("上半年", "季度", "月全国")) and not re.search(r"20\d{2}年全国自然灾害基本情况", re.sub(r"\s+", "", title)):
            continue
        joined_head = re.sub(r"\s+", "", title + " " + "".join(paras[:2]))
        # exclude '前三季度'/'一季度'
        if "季度" in joined_head[:40] or "上半年" in joined_head[:40]:
            continue
        yr_m = re.search(r"(20\d{2})年", joined_head[:80]) or re.search(r"(20\d{2})年", title)
        if not yr_m:
            continue
        yr = int(yr_m.group(1))
        for ptxt in paras:
            if "受灾" in ptxt or "直接经济损失" in ptxt:
                clean_p = strip_footnotes(ptxt)
                # total affected population (万人次 / 万人 / 亿人次)
                m1 = re.search(r"共造成(?:全国)?(?:[^。；;]{0,20}?)(\d+(?:\.\d+)?)\s*(亿人次|万人次|万人)", clean_p)
                if m1 and 10 <= float(m1.group(1)) * (10000 if m1.group(1).endswith("亿") else 1) <= 500000:
                    unit = "万人次" if "万人次" in m1.group(2) else ("亿人次" if "亿人次" in m1.group(2) else "万人")
                    val_conv = float(m1.group(1)) * (1e4 if unit == "亿人次" else 1.0)
                    col.add(geo_level="national", adcode="CN", name="全国", year=yr, indicator="disaster_affected_pop",
                            raw_value=round(val_conv, 4), raw_unit="万人次", source_file=rel, method="mem_html_text",
                            snippet=clean_p[:220], caliber="MEM 年度自然灾害受灾人次（总口径）", quality_grade="A")
                m2 = re.search(r"直接经济损失(?:\s*[\d,.]+\s*(?:万亿元|亿元))?", clean_p)
                m3 = re.search(r"直接经济损失\s*(?:达)?\s*" + NUM + r"\s*(?P<unit>万亿元|亿元)", clean_p)
                if m3:
                    col.add(geo_level="national", adcode="CN", name="全国", year=yr, indicator="disaster_total_loss",
                            raw_value=float(m3.group("num").replace(",", "")), raw_unit=m3.group("unit"),
                            source_file=rel, method="mem_html_text", snippet=clean_p[:220], caliber="MEM 年度自然灾害直接经济损失", quality_grade="A")
                break

    # MEE air quality HTML (annual national 339-city PM2.5 & good days)
    mee_dirs = ("mee_air_monthly", "mee_air_city", "mee_verified", "mee_air")
    seen_pm_yr = set()
    for md in mee_dirs:
        for f in sorted(glob.glob(str(RAW_DIR / md / "*"))):
            p = Path(f)
            if p.suffix.lower() not in (".html", ".shtml"):
                continue
            body = p.read_bytes()
            bs = BeautifulSoup(body, "html.parser")
            txt = re.sub(r"\s+", "", strip_footnotes(bs.get_text(" ")))
            # look for 1—12月 national 339 city summary:
            m1 = re.search(r"1[—\-－]12月，全国\d+个地级及以上城市[^。]{0,200}?PM2\.5平均浓度为(\d+(?:\.\d+)?)微克/立方米", txt)
            if not m1:
                # variant: 全年/2024年 PM2.5平均浓度为29.3微克/立方米 from 生态环境状况公报新闻稿
                m1b = re.search(r"地级及以上城市细颗粒物（PM2\.5）平均浓度达到(\d+(?:\.\d+)?)微克/立方米", txt)
                if m1b:
                    my = re.search(r"发布《(20\d{2})中国生态环境状况公报》", txt) or re.search(r"(20\d{2})中国生态环境状况公报", txt)
                    if my:
                        yr = int(my.group(1))
                        k = ("pm", yr)
                        if k not in seen_pm_yr:
                            seen_pm_yr.add(k)
                            rel = str(p.relative_to(ROOT))
                            col.add(geo_level="national", adcode="CN", name="全国", year=yr, indicator="pm25_annual",
                                    raw_value=float(m1b.group(1)), raw_unit="μg/m³", source_file=rel, method="mee_html_text",
                                    snippet=txt[max(0, m1b.start()-30):m1b.end()+50], caliber="全国地级及以上城市PM2.5平均浓度（MEE公报发布稿）", quality_grade="A")
                continue
            my = re.search(r"(20\d{2})年12月和1[—\-－]12月", txt)
            if not my:
                # from article date/title or URL t20230128 -> published in Jan of next year -> year = publish_year - 1
                my_pub = re.search(r"t(20\d{2})(\d{2})(\d{2})_", str(p)) or re.search(r"/(20\d{2})(\d{2})/", str(PROV_LUT.get(str(p.relative_to(ROOT)), {}).get("url") or ""))
                if my_pub:
                    pub_y = int(my_pub.group(1))
                    pub_m = int(my_pub.group(2))
                    yr = pub_y - 1 if pub_m <= 3 else pub_y
                else:
                    continue
            else:
                yr = int(my.group(1))
            k = ("pm", yr)
            rel = str(p.relative_to(ROOT))
            if k not in seen_pm_yr:
                seen_pm_yr.add(k)
                col.add(geo_level="national", adcode="CN", name="全国", year=yr, indicator="pm25_annual",
                        raw_value=float(m1.group(1)), raw_unit="μg/m³", source_file=rel, method="mee_html_text",
                        snippet=txt[max(0, m1.start()-10):m1.end()+60], caliber="全国339个地级及以上城市PM2.5平均浓度（1-12月全年）", quality_grade="A")
            # good days pct
            m2 = re.search(r"1[—\-－]12月，全国\d+个地级及以上城市平均空气质量优良天数比例为(\d+(?:\.\d+)?)%", txt)
            if m2 and ("air", yr) not in seen_pm_yr:
                seen_pm_yr.add(("air", yr))
                col.add(geo_level="national", adcode="CN", name="全国", year=yr, indicator="air_quality_good_days_pct",
                        raw_value=float(m2.group(1)), raw_unit="%", source_file=rel, method="mee_html_text",
                        snippet=txt[max(0, m2.start()-10):m2.end()+50], caliber="全国339城空气质量优良天数比例（1-12月）", quality_grade="A")
    logger.info("MEE national air quality years extracted: %s", sorted({k[1] for k in seen_pm_yr}))


# ---------------------------------------------------------------------------
# 8. NFGA nature reserves official PDF tables (vector text, self-verified)
# ---------------------------------------------------------------------------
def parse_nfga_reserves(col: Collector):
    """Parse both 国家级自然保护区 (7 cols) and 国家级风景名胜区 (5 cols) PDF tables."""
    files = sorted(set(glob.glob(str(RAW_DIR / "nfga_reserves" / "*.pdf"))))
    reserves = []
    seen_file_sha = set()
    county_master = ADMIN_MASTER[ADMIN_MASTER["level"] == "county"]
    pref_master = ADMIN_MASTER[ADMIN_MASTER["level"] == "prefecture"]

    for f in files:
        p = Path(f)
        rel = str(p.relative_to(ROOT))
        try:
            h = sha256_file(p)
            if h in seen_file_sha:
                continue
            seen_file_sha.add(h)
        except Exception:
            pass
        import pdfplumber
        try:
            with pdfplumber.open(str(p)) as pdf:
                if len(pdf.pages) == 0:
                    continue
                page0_txt = pdf.pages[0].extract_text() or ""
                if len(page0_txt.strip()) < 20:
                    col.skipped_pdfs.append({"file": rel, "reason": "image_or_scanned_pdf_no_text_layer", "category": "nfga_list"})
                    continue
                # Determine category from text (自然保护区 vs 风景名胜区)
                cat_type = None
                if "国家级自然保护区名录" in page0_txt or ("自然保护区" in page0_txt[:200] and "风景名胜区" not in page0_txt[:200]):
                    cat_type = "国家级自然保护区"
                elif "国家级风景名胜区名录" in page0_txt or "风景名胜区名录" in page0_txt:
                    cat_type = "国家级风景名胜区"
                if cat_type is None:
                    continue

                # Identify province from page text (search known province full/short names before 名录)
                pcode = None
                for pc, full in PROV_FULL.items():
                    if full + "国家级" in page0_txt or (PROV_SHORT[full] + ("省" if not full.endswith("自治区") else "") + "国家级") in page0_txt:
                        pcode = pc
                        break
                if pcode is None:
                    m_prov = re.search(r"([\u4e00-\u9fff]{2,10})国家级(?:自然保护|风景名胜)", page0_txt)
                    if m_prov:
                        nm_tok = m_prov.group(1)
                        for k, v in PROV_NAME_TO_CODE.items():
                            if isinstance(v, str) and len(v) == 6 and k in nm_tok:
                                pcode = v
                                break
                if pcode is None:
                    # try short name + 省 or 自治区 anywhere in first 200 chars
                    for pc, full in PROV_FULL.items():
                        if PROV_SHORT[full] in page0_txt[:120]:
                            pcode = pc
                            break
                if not pcode:
                    continue

                for page in pdf.pages:
                    ptxt = page.extract_text() or ""
                    if "名录" not in ptxt and "序号" not in ptxt and cat_type not in ptxt:
                        # continuation pages may lack header title; still parse tables with matching column layout
                        pass
                    tabs = page.extract_tables()
                    for tb in tabs:
                        if not tb or len(tb) < 2:
                            continue
                        hdr_join = "".join((c or "") for r in tb[:3] for c in r)
                        if "名称" not in hdr_join:
                            continue
                        last_rec = None
                        for r in tb:
                            if not r:
                                continue
                            cells = [(c or "").replace("\n", "").strip() for c in r]
                            # pad None-safe list
                            seq = (cells[0] or "").strip()
                            if (seq == "") and (len(cells) > 1 and not (cells[1] or "").strip()):
                                # merged continuation row: last two non-empty trailing text cells are city and county
                                non_empty_tail = [c for c in cells[2:] if c and c.strip()]
                                if last_rec is not None and non_empty_tail:
                                    if len(non_empty_tail) >= 2:
                                        last_rec["city_raw"] = (last_rec["city_raw"] + "、" + non_empty_tail[-2]).strip("、")
                                        last_rec["county_raw"] = (last_rec["county_raw"] + "、" + non_empty_tail[-1]).strip("、")
                                    else:
                                        last_rec["county_raw"] = (last_rec["county_raw"] + "、" + non_empty_tail[-1]).strip("、")
                                continue
                            if not re.match(r"^\d+$", seq):
                                continue
                            nm = (cells[1] or "").replace(" ", "") if len(cells) > 1 else ""
                            if not nm or "名称" in nm:
                                continue

                            if cat_type == "国家级风景名胜区":
                                # 5 cols: seq, name, area_ha, city, county
                                if len(cells) < 5:
                                    continue
                                total_ha = parse_float_token(cells[2])
                                city_s = (cells[3] or "").replace(" ", "")
                                county_s = (cells[4] or "").replace(" ", "") if len(cells) > 4 else ""
                                core_ha = None
                                gen_ha = None
                                if total_ha is None or total_ha <= 0:
                                    continue
                            else:
                                # 7 cols: seq, name, total, core, general, city, county (or merged cells fewer indices: find numeric cells)
                                # Extract numeric values in columns 2..4 and text columns at end:
                                if len(cells) >= 7:
                                    total_ha = parse_float_token(cells[2])
                                    core_ha = parse_float_token(cells[3])
                                    gen_ha = parse_float_token(cells[4])
                                    city_s = (cells[5] or "").replace(" ", "")
                                    county_s = (cells[6] or "").replace(" ", "")
                                else:
                                    # fallback: cells[2:] -> collect numbers vs text
                                    tail = cells[2:]
                                    nums_t = [parse_float_token(x) for x in tail]
                                    if len(nums_t) >= 3 and nums_t[0] is not None and nums_t[1] is not None and nums_t[2] is not None:
                                        total_ha, core_ha, gen_ha = nums_t[0], nums_t[1], nums_t[2]
                                        city_s = tail[3].replace(" ", "") if len(tail) > 3 and tail[3] else ""
                                        county_s = tail[4].replace(" ", "") if len(tail) > 4 and tail[4] else ""
                                    elif len(nums_t) >= 1 and nums_t[0] is not None and len(tail) >= 3:
                                        # single area col layout
                                        total_ha = nums_t[0]
                                        core_ha = gen_ha = None
                                        city_s = tail[1].replace(" ", "") if tail[1] else ""
                                        county_s = tail[2].replace(" ", "") if len(tail) > 2 and tail[2] else ""
                                    else:
                                        continue
                                if total_ha is None or total_ha <= 0:
                                    continue
                                if core_ha is not None and gen_ha is not None:
                                    if abs(core_ha + gen_ha - total_ha) / total_ha > 0.03:
                                        continue

                            last_rec = {
                                "name": nm, "category_type": cat_type, "province_code": pcode,
                                "area_ha": total_ha, "core_area_ha": core_ha, "general_area_ha": gen_ha,
                                "area_km2": round(total_ha * 0.01, 4),
                                "city_raw": city_s, "county_raw": county_s,
                                "source_file": rel,
                            }
                            reserves.append(last_rec)
        except Exception as e:
            logger.warning("NFGA list PDF parse err %s: %s", p.name, e)

    # dedupe by (province_code, category_type, name)
    ded = {}
    for r in reserves:
        k = (r["province_code"], r["category_type"], r["name"])
        if k not in ded:
            ded[k] = r

    out_rows = []
    for r in ded.values():
        pc = r["province_code"]
        cty_raw, city_raw = r["county_raw"], r["city_raw"]
        county_code, pref_code, prec = None, None, "province"
        tokens = [t for t in re.split(r"[、，,/\s]+", cty_raw) if len(t) >= 2]
        c_sub = county_master[county_master["province_code"] == pc]
        for tok in tokens:
            hit = c_sub[c_sub["name"] == tok]
            if not hit.empty:
                county_code = hit["adcode"].iloc[0]
                pref_code = hit["prefecture_code"].iloc[0]
                prec = "county"
                break
        if county_code is None and city_raw:
            p_tokens = [t for t in re.split(r"[、，,/\s]+", city_raw) if len(t) >= 2]
            p_sub = pref_master[pref_master["province_code"] == pc]
            for ptok in p_tokens:
                hit = p_sub[p_sub["name"] == ptok]
                if not hit.empty:
                    pref_code = hit["adcode"].iloc[0]
                    prec = "prefecture"
                    break
            if pref_code is None:
                for _, pr in p_sub.iterrows():
                    if pr["name"] in city_raw:
                        pref_code = pr["adcode"]
                        prec = "prefecture"
                        break
        prov = get_prov(r["source_file"])
        out = dict(r)
        out.update({
            "adcode": county_code or pref_code or pc, "county_code": county_code, "prefecture_code": pref_code,
            "location_precision": prec, "data_year": 2026,
            "list_note": "国家林草局2026年分省公布名录（已获取官方名录省份口径；跨区域要素面积求和时以省合计指标为准）",
            "source_url": prov.get("url"), "sha256": prov.get("sha256"),
        })
        out_rows.append(out)

    # Province aggregates from deduped lists per (province, category_type)
    from collections import Counter, defaultdict
    cnt_map = Counter((r["province_code"], r["category_type"]) for r in ded.values())
    area_map = defaultdict(float)
    for r in ded.values():
        area_map[(r["province_code"], r["category_type"])] += r["area_km2"]

    for (pc, ctype), cnt in sorted(cnt_map.items()):
        sample_src = next(r["source_file"] for r in out_rows if r["province_code"] == pc and r["category_type"] == ctype)
        if ctype == "国家级自然保护区":
            i_cnt, i_area, unit_area = "nature_reserve_official_count", "nature_reserve_area_official", "km²"
        else:
            i_cnt, i_area, unit_area = "national_scenic_spot_count", "national_scenic_area_km2", "km²"
        col.add(geo_level="province", adcode=pc, name=PROV_FULL[pc], year=2026, indicator=i_cnt,
                raw_value=cnt, raw_unit="处", source_file=sample_src, method="nfga_pdf_table",
                snippet=f"国家林草局{PROV_FULL[pc]}{ctype}名录合计 {cnt} 处", caliber=f"{ctype}官方名录（2026公布批次）",
                province_code=pc, quality_grade="A")
        col.add(geo_level="province", adcode=pc, name=PROV_FULL[pc], year=2026, indicator=i_area,
                raw_value=round(area_map[(pc, ctype)], 3), raw_unit=unit_area, source_file=sample_src, method="nfga_pdf_table",
                snippet=f"国家林草局{PROV_FULL[pc]}{ctype}名录总面积合计 {area_map[(pc, ctype)]:.2f} km²", caliber=f"{ctype}名录面积（公顷×0.01换算km²）",
                province_code=pc, quality_grade="A")

    df_res = pd.DataFrame(out_rows)
    df_res.to_parquet(PROCESSED_DIR / "protected_areas_official.parquet", index=False)
    df_res.to_csv(PROCESSED_DIR / "protected_areas_official.csv", index=False, encoding="utf-8-sig")
    cty_summary = df_res["category_type"].value_counts().to_dict() if len(df_res) else {}
    prov_nat = df_res[df_res["category_type"] == "国家级自然保护区"]["province_code"].nunique() if len(df_res) else 0
    logger.info("NFGA official lists parsed: %d total records by category=%s, nature reserve provinces=%d",
                len(df_res), cty_summary, prov_nat)


def parse_national_parks():
    """Extract official single-park total areas strictly from NFGA/gov.cn official texts with evidence snippets."""
    files = sorted(set(glob.glob(str(RAW_DIR / "nfga_parks" / "*.html"))))
    texts = []
    for f in files:
        p = Path(f)
        raw = p.read_bytes()
        bs = BeautifulSoup(raw, "html.parser")
        txt = re.sub(r"[\s\xa0　]+", "", strip_footnotes(bs.get_text(" ")))
        prov = get_prov(str(p.relative_to(ROOT)))
        texts.append((txt, prov.get("url"), str(p.relative_to(ROOT))))

    all_park_names = ["三江源国家公园", "大熊猫国家公园", "东北虎豹国家公园", "海南热带雨林国家公园", "武夷山国家公园"]
    all_shorts = {p: p.replace("国家公园", "") for p in all_park_names}
    parks_out = []

    for pname in all_park_names:
        other_shorts = [all_shorts[q] for q in all_park_names if q != pname]
        found_km2 = None
        ev = None
        ev_url = None
        ev_file = None

        for txt, url, rel in texts:
            # iterate over candidate area mentions with patterns strictly anchored to pname
            patterns = [
                # pattern 1: '三江源国家公园，保护面积19.07万平方公里'
                re.escape(pname) + r"[，,]保护面积(\d+(?:\.\d+)?)(万平方公里|平方公里)",
                # pattern 2: '海南热带雨林国家公园位于海南岛中部山区，总面积4269平方公里'
                re.escape(pname) + r"位于[^。]{1,25}?，总面积(\d+(?:\.\d+)?)(万平方公里|平方公里)",
                # pattern 3: single-park sentence: '{pname}...，总面积1280平方公里，其中' (no other park names in window)
                re.escape(pname) + r"[^。]{0,55}?，总面积(\d+(?:\.\d+)?)(万平方公里|平方公里)，其中",
            ]
            for pat in patterns:
                for m in re.finditer(pat, txt):
                    raw_v = float(m.group(1))
                    unit_s = m.group(2)
                    km2 = raw_v * (10000.0 if unit_s == "万平方公里" else 1.0)
                    # sanity range for a single national park (200 to 300,000 km²)
                    if not (200 <= km2 <= 300000):
                        continue
                    match_seg = m.group(0)
                    s_start = max(0, m.start() - 4)
                    s_end = min(len(txt), m.end() + 25)
                    win = txt[s_start:s_end]
                    # guard against multi-park list: check only inside matched anchor segment itself (never previous sentence tail)
                    if any(sh in match_seg for sh in other_shorts):
                        continue
                    found_km2 = km2
                    ev = win
                    ev_url = url
                    ev_file = rel
                    break
                if found_km2 is not None:
                    break
            if found_km2 is not None:
                break

        parks_out.append({
            "name": pname, "official_total_area_km2": found_km2,
            "area_evidence_snippet": ev, "source_url": ev_url, "source_file": ev_file,
            "source_note": "国家林草局/政府网官方原文严格单园句式提取（窗口不含其它公园名防集合面积误配）；未匹配保留 null。",
            "establish_date": "2021-10-12（第一批国家公园正式设立，国家林草局官网公开信息）",
        })

    write_json(PROCESSED_DIR / "national_parks_official.json", parks_out)
    logger.info("National parks strict area extraction: %s", [(p["name"], p["official_total_area_km2"]) for p in parks_out])


# ---------------------------------------------------------------------------
# 10. MOE official university list -> POI-like admin-point records & province counts
# ---------------------------------------------------------------------------
def parse_moe_universities():
    path = RAW_DIR / "moe_universities_2025" / "moe_univ_2025.xls"
    if not path.exists():
        return pd.DataFrame()
    xl = pd.ExcelFile(str(path), engine="xlrd")
    df0 = xl.parse(xl.sheet_names[0], header=None)
    prov_by_short = {PROV_SHORT[full]: pc for pc, full in PROV_FULL.items()}

    rows_out = []
    current_pc = None
    for _, r in df0.iterrows():
        v0 = r[0]
        if pd.isna(v0):
            continue
        s0 = str(v0).strip()
        # Province group header like '北京市（92所）'
        m_hdr = re.match(r"^([\u4e00-\u9fff]+?)[（(]\s*\d+\s*所\s*[）)]", s0)
        if m_hdr and not s0[0].isdigit():
            hname = m_hdr.group(1)
            pc = PROV_NAME_TO_CODE.get(hname) or prov_by_short.get(hname.replace("省", "").replace("市", ""))
            if pc is None:
                for k, v in PROV_FULL.items():
                    if hname == v or hname in v:
                        pc = k
                        break
            current_pc = pc
            continue
        # school rows: 序号 numeric, 学校名称, 学校标识码(10位), 主管部门, 所在地, 办学层次, 备注
        seq_num = parse_float_token(s0)
        if seq_num is None or current_pc is None:
            continue
        school_name = clean_html_text(str(r[1]))
        if not school_name or school_name == "nan" or "学校名称" in school_name:
            continue
        raw_id = r[2]
        sid_str = str(int(raw_id)) if isinstance(raw_id, (int, float)) and not pd.isna(raw_id) else re.sub(r"\.0$", "", str(raw_id).strip())
        dept = str(r[3]).strip() if not pd.isna(r[3]) else ""
        city_loc = str(r[4]).strip() if not pd.isna(r[4]) else ""
        level_str = str(r[5]).strip() if not pd.isna(r[5]) else ""
        note = str(r[6]).strip() if not pd.isna(r[6]) and str(r[6]) != "nan" else ""

        # Map 所在地 city name to MCA prefecture or county within province
        county_code = None
        pref_code = None
        sub_p = ADMIN_MASTER[(ADMIN_MASTER["level"] == "prefecture") & (ADMIN_MASTER["province_code"] == current_pc)]
        sub_c = ADMIN_MASTER[(ADMIN_MASTER["level"] == "county") & (ADMIN_MASTER["province_code"] == current_pc)]
        city_norm = city_loc.replace(" ", "")
        # direct prefecture name match
        hit_p = sub_p[sub_p["name"] == city_norm]
        if not hit_p.empty:
            pref_code = hit_p["adcode"].iloc[0]
        else:
            # match without trailing 市 (e.g. 所在地 '济南' or '伊犁')
            hit_p2 = sub_p[sub_p["name"].apply(lambda x: x.replace("市", "") == city_norm.replace("市", "") or city_norm.startswith(x.replace("市", "")))]
            if len(hit_p2) >= 1:
                pref_code = hit_p2["adcode"].iloc[0]
        hit_c = sub_c[sub_c["name"] == city_norm]
        if not hit_c.empty:
            county_code = hit_c["adcode"].iloc[0]
            if pref_code is None:
                pref_code = hit_c["prefecture_code"].iloc[0]

        rows_out.append({
            "school_name": school_name, "school_id_10": sid_str, "authority": dept,
            "location_city_raw": city_loc, "edu_level": level_str, "note": note,
            "province_code": current_pc, "prefecture_code": pref_code, "county_code": county_code,
            "is_benke": level_str == "本科", "is_zhuanke": "专科" in level_str or "高职" in level_str,
            "data_year": 2025, "list_as_of": "2025-06-20",
            "location_precision": "县级行政区" if county_code else ("地级行政区" if pref_code else "省级"),
        })

    df_u = pd.DataFrame(rows_out)
    df_u.to_parquet(PROCESSED_DIR / "universities_moe_2025.parquet", index=False)
    prov_counts = df_u.groupby("province_code").agg(university_count=("school_name", "count"), undergrad_schools=("is_benke", "sum"), vocational_schools=("is_zhuanke", "sum")).reset_index()

    # Also compute province-university counts per school list for stats_best
    col_local = Collector()
    prov_e = get_prov(str(path.relative_to(ROOT)))
    for _, r in prov_counts.iterrows():
        pc = r["province_code"]
        rel = str(path.relative_to(ROOT))
        for ind, val, cal in (("university_count", r["university_count"], "教育部2025全国普通高等学校名单（省分组标题计数）"),
                              ("undergrad_schools", r["undergrad_schools"], "办学层次=本科学校数"),
                              ("vocational_schools", r["vocational_schools"], "办学层次=专科/高职学校数")):
            col_local.add(geo_level="province", adcode=pc, name=PROV_FULL[pc], year=2025, indicator=ind,
                          raw_value=float(val), raw_unit="所", source_file=rel, method="moe_official_list",
                          snippet=f"教育部名单按省汇总：{PROV_FULL[pc]} {ind}={val} 所（官方名单逐校计数）",
                          caliber=cal, province_code=pc, quality_grade="A")
    logger.info("MOE universities parsed: %d schools across %d provinces", len(df_u), df_u["province_code"].nunique() if len(df_u) else 0)
    return df_u, col_local.records


# ---------------------------------------------------------------------------
# Main entry & representative dedupe
# ---------------------------------------------------------------------------
def select_best_records(df_all: pd.DataFrame) -> pd.DataFrame:
    """For each (geo_level, adcode, year, indicator) pick representative record, preserving alternatives."""
    if df_all.empty:
        return df_all
    df = df_all.copy()
    # de-duplicate exact same value+source_file+indicator+adcode+year duplicates (same file downloaded under two folders)
    df = df.sort_values(["priority_rank", "quality_grade"], ascending=[True, True])
    dedup_exact = df.drop_duplicates(subset=["geo_level", "adcode", "year", "indicator", "value"], keep="first").copy()
    # group keys
    best_rows = []
    for (gl, ac, yr, ind), sub in dedup_exact.groupby(["geo_level", "adcode", "year", "indicator"], sort=False):
        # rank: lowest priority_rank; if multiple candidates with different values exist from same method rank, keep strictness
        sub_s = sub.sort_values("priority_rank", ascending=True)
        best = sub_s.iloc[0].to_dict()
        vals_all = sub_s["value"].tolist()
        # compute alternative distinct values not equal to best
        alts = []
        for _, r in sub_s.iterrows():
            if abs(r["value"] - best["value"]) > max(1e-6, abs(best["value"]) * 1e-6):
                alts.append({"value": r["value"], "unit": r["unit"], "caliber_note": r["caliber_note"][:80],
                             "source_url": r["source_url"], "method": r["method"], "year": r["year"]})
        best["n_alt_values"] = len(alts)
        best["alt_values_json"] = json.dumps(alts[:6], ensure_ascii=False)
        best["n_distinct_values_found"] = len({round(v, 6) for v in vals_all})
        # if alternatives exist and differ significantly, flag quality one notch lower / add warning note (never silent)
        if alts and best["geo_level"] in ("province", "prefecture"):
            best["quality_flag_note"] = f"另有 {len(alts)} 个不同来源/口径数值（已在详情中列出），主显示值按来源优先级与方法严格度选定。"
        else:
            best["quality_flag_note"] = ""
        best_rows.append(best)
    return pd.DataFrame(best_rows).sort_values(["geo_level", "adcode", "year", "indicator"]).reset_index(drop=True)


def parse_gd_2025_gov_official(col: Collector):
    files = sorted((RAW_DIR / "prov_comm_440000").glob("official_html_440000_2025_*.html"))
    for p in files:
        raw = p.read_bytes()
        s_html = decode_html_bytes(raw)
        bs = BeautifulSoup(s_html, "html.parser")
        for t in bs(["script", "style", "noscript"]):
            t.decompose()
        txt = strip_footnotes(clean_html_text(bs.get_text(" ", strip=True)))
        rel = str(p.relative_to(ROOT))
        mg = re.search(r"2025年[^。]{0,20}实现地区生产总值\s*([\d.]+)\s*亿元，按不变价格计算，比上年增长\s*([\d.]+)%", txt)
        if not mg:
            continue
        col.current_year_source = "explicit_source_year"
        col.add(geo_level="province", adcode="440000", name="广东省", year=2025, indicator="gdp",
                raw_value=float(mg.group(1)), raw_unit="亿元", source_file=rel, method="prov_gov_official_page",
                snippet=mg.group(0)[:120], caliber="广东省政府门户网站《经济发展》栏目（2026-04-01）发布（非完整公报全文）",
                province_code="440000", quality_grade="A-")
        col.add(geo_level="province", adcode="440000", name="广东省", year=2025, indicator="gdp_growth",
                raw_value=float(mg.group(2)), raw_unit="%", source_file=rel, method="prov_gov_official_page",
                snippet=mg.group(0)[:120], caliber="广东省政府门户网站《经济发展》栏目发布GDP增速",
                province_code="440000", quality_grade="A-")
        m_ind = re.search(r"第一产业增加值\s*([\d.]+)\s*亿元，增长\s*([\d.]+)%[^。]{0,30}?第二产业增加值\s*([\d.]+)\s*亿元，增长[^。]{0,20}?第三产业增加值\s*([\d.]+)\s*亿元", txt)
        if m_ind:
            for ind_k, val_s in (("gdp_primary", m_ind.group(1)), ("gdp_secondary", m_ind.group(3)), ("gdp_tertiary", m_ind.group(4))):
                col.add(geo_level="province", adcode="440000", name="广东省", year=2025, indicator=ind_k,
                        raw_value=float(val_s), raw_unit="亿元", source_file=rel, method="prov_gov_official_page",
                        snippet=m_ind.group(0)[:120], caliber="广东省政府门户网站《经济发展》栏目发布三次产业增加值",
                        province_code="440000", quality_grade="A-")
        logger.info("GD 2025 official gov economy page parsed from %s", rel)


def main():
    col = Collector()
    t0 = __import__("time").time()

    parse_census_bulletins(col)
    parse_rd_bulletins(col)
    parse_prov_and_pref_communiques(col)
    parse_gd_2025_gov_official(col)
    parse_nbs_national(col)
    parse_mot_ports(col)
    parse_mot_civil_aviation(col)
    parse_ministry_texts(col)
    parse_nfga_reserves(col)
    moe_res = parse_moe_universities()
    if isinstance(moe_res, tuple) and len(moe_res) == 2 and moe_res[1]:
        col.records.extend(moe_res[1])
    parse_national_parks()

    df_all = pd.DataFrame(col.records)
    if not df_all.empty:
        df_all = df_all.drop_duplicates(subset=["geo_level", "adcode", "year", "indicator", "source_file", "method", "value"], keep="first").reset_index(drop=True)
    df_all.to_parquet(PROCESSED_DIR / "stats_long_all.parquet", index=False)

    df_best = select_best_records(df_all)
    df_best.to_parquet(PROCESSED_DIR / "stats_best.parquet", index=False)
    df_best.to_csv(PROCESSED_DIR / "stats_best.csv", index=False, encoding="utf-8-sig")

    # write skipped & rejected diagnostics for QA & limitations
    write_json(PROCESSED_DIR / "parse_rejected_samples.json", col.rejected[:500])
    _old_sk = []
    _sk_path = PROCESSED_DIR / "skipped_image_pdfs.json"
    if _sk_path.exists():
        try:
            _old_sk = [r for r in json.loads(_sk_path.read_text()) if isinstance(r, dict) and r.get("category") != "prov_comm"]
        except Exception:
            _old_sk = []
    write_json(PROCESSED_DIR / "skipped_image_pdfs.json", col.skipped_pdfs + _old_sk)

    # Summary report
    prov_cov = {}
    for ind in ("gdp", "gdp_per_capita", "pop_total", "income_per_capita", "urbanization_rate", "fiscal_revenue", "grain_output", "rd_expenditure"):
        sub = df_best[(df_best["indicator"] == ind) & (df_best["geo_level"] == "province")]
        prov_cov[ind] = int(sub["adcode"].nunique())

    pref_cov = {}
    for ind in ("gdp", "pop_total", "income_per_capita", "fiscal_revenue", "urbanization_rate"):
        sub = df_best[(df_best["indicator"] == ind) & (df_best["geo_level"] == "prefecture")]
        pref_cov[ind] = int(sub["adcode"].nunique())

    summary = {
        "generated_at": utc_now_iso(),
        "elapsed_seconds": round(__import__("time").time() - t0, 1),
        "total_raw_records": int(len(df_all)),
        "total_best_records": int(len(df_best)),
        "national_series_records": int((df_best["geo_level"] == "national").sum()),
        "province_best_records": int((df_best["geo_level"] == "province").sum()),
        "prefecture_best_records": int((df_best["geo_level"] == "prefecture").sum()),
        "province_coverage_for_key_indicators": prov_cov,
        "prefecture_coverage_for_key_indicators": pref_cov,
        "rejected_out_of_range_or_unit_count": len(col.rejected),
        "skipped_image_pdf_count": len(col.skipped_pdfs),
        "records_by_indicator_top60": df_best["indicator"].value_counts().head(60).to_dict(),
        "years_distribution_top30": {str(k): int(v) for k, v in df_best["year"].value_counts().head(30).items()},
    }
    write_json(PROCESSED_DIR / "parse_stats_report.json", summary)
    logger.info("Parse stats complete in %.1fs: %s", summary["elapsed_seconds"], json.dumps(summary, ensure_ascii=False)[:1000])


if __name__ == "__main__":
    main()
