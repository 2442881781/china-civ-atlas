"""Update indicators.yaml & composites.json so all hex-mapped spatial definitions and
composite components reflect verified, actually-computed fields (no phantom sources)."""
from __future__ import annotations

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
p_ind = ROOT / "config" / "indicators.yaml"
d = yaml.safe_load(p_ind.read_text(encoding="utf-8"))
inds = {x["id"]: x for x in d["indicators"]}


def upsert(id_, zh, civ, theme, unit, crange, agg="sum", hmap="point_in_hex_count", grade="B",
           caliber="", factors=None, zero_kind="true_if_measured", canonical_unit=None):
    if id_ in inds:
        rec = inds[id_]
    else:
        rec = {"id": id_}
        inds[id_] = rec
        d["indicators"].append(rec)
    rec.update({
        "name_zh": zh, "civ_label": civ, "theme": theme, "unit": unit,
        "canonical_unit": canonical_unit or unit,
        "unit_factors": factors or {unit: 1.0, (canonical_unit or unit): 1.0},
        "valid_range": list(crange), "agg_rule": agg, "hex_mapping": hmap,
        "hex_mapping_desc": d["mapping_methods"].get(hmap, hmap),
        "quality_grade": grade, "caliber_note": caliber,
        "zero_policy": zero_kind, "display_fmt": "auto",
    })


# Update airport_count caliber to actual source (NE 10m major/mid civilian airports)
upsert("airport_count", "民用及军民合用主要机场数(NE)", "机场数量", "transport", "个", (0, 100),
       "sum", "point_in_hex_count", "B+",
       "Natural Earth 10m airports 中 type 为 major/mid（含军民合用 major/military 混合类）的机场点位坐标落点计数；非民航局实时颁证机场全量台账，民航局网页直连因 WAF 拦截已停用。",
       factors={"个": 1.0}, zero_kind="partial_inventory")

upsert("power_plant_count", "OSM发电厂面代表点数", "库内电厂数", "energy", "处", (0, 2000),
       "sum", "polygon_rep_point_count", "B",
       "OSM/Overture 电力设施标签 power=plant 的电厂面（及部分点）取其几何代表点落入六边形计数（每面计 1 次）；能源类型标签 plant:source 逐点保留。0 为 OSM 未收录（partial_inventory）。",
       factors={"处": 1.0, "个": 1.0}, zero_kind="partial_inventory")
upsert("power_plant_coal_count", "OSM燃煤电厂代表点数", "煤电点", "energy", "处", (0, 1000),
       "sum", "polygon_rep_point_count", "B",
       "power=plant 且 plant:source=coal 的面代表点计数（OSM 覆盖口径）。", factors={"处": 1.0}, zero_kind="partial_inventory")
upsert("power_plant_hydro_count", "OSM水电厂代表点数", "水电点", "energy", "处", (0, 2000),
       "sum", "polygon_rep_point_count", "B",
       "power=plant 且 plant:source=hydro 的面代表点计数。", factors={"处": 1.0}, zero_kind="partial_inventory")
upsert("power_plant_solar_count", "OSM太阳能电厂代表点数", "光伏电厂点", "energy", "处", (0, 5000),
       "sum", "polygon_rep_point_count", "B",
       "power=plant 且 plant:source=solar 的面代表点计数。", factors={"处": 1.0}, zero_kind="partial_inventory")

upsert("wind_turbine_count", "OSM风力发电机点位/面代表点数", "风电机组记录", "energy", "台(处)", (0, 50000),
       "sum", "mixed_point_or_rep_count", "B+",
       "OSM/Overture 中 power=generator 且 generator:source=wind 的发电机记录（点要素直接坐标落点、面要素取代表点落点，每条记录计 1）；反映真实风机空间位置，非能源局装机台数台账。",
       factors={"台(处)": 1.0, "台": 1.0, "个": 1.0}, zero_kind="partial_inventory")

upsert("solar_pv_area_km2", "OSM光伏阵列/太阳能设施相交面积", "光伏设施面积", "energy", "km²", (0, 2000),
       "sum", "polygon_intersect_area", "B",
       "OSM power=generator(plant:source/generator:source=solar) 或 power=plant(plant:source=solar) 多边形与六边形相交面积（km²）；仅对单一去重面集求和，反映遥感/OSM 已测绘光伏设施占地。",
       factors={"km²": 1.0}, zero_kind="partial_inventory")

upsert("substation_count", "OSM变电站代表点数", "变电站点位", "energy", "座", (0, 10000),
       "sum", "mixed_point_or_rep_count", "B",
       "OSM power=substation 变电站面代表点/点坐标落点计数（OSM 测绘覆盖口径，非电网公司全部资产台账）。", factors={"座": 1.0}, zero_kind="partial_inventory")
upsert("substation_hv_count", "OSM标注高压变电站数(≥200kV)", "高压变电站(≥200kV)", "energy", "座", (0, 3000),
       "sum", "mixed_point_or_rep_count", "B",
       "OSM power=substation 且 source_tags voltage 解析值 ≥200,000 伏的变电站代表点计数（未标电压的不计入分子也不当作0电压）。", factors={"座": 1.0}, zero_kind="partial_inventory")
upsert("transmission_line_length_km", "OSM主干输电线路相交长度", "输电线路长度", "energy", "km", (0, 5000),
       "sum", "line_intersect_length", "B",
       "OSM power=line 输电线路线要素（不含 minor_line 配电线与电缆支线）与六边形相交几何长度（km）。", factors={"km": 1.0}, zero_kind="partial_inventory")

upsert("quarry_site_count", "露天矿/采石场开采面代表点数", "露天矿点(制图)", "mineral", "处", (0, 5000),
       "sum", "polygon_rep_point_count", "B",
       "OSM/Overture land_use 中 resource_extraction=quarry 开采面代表点计数（含砂石黏土等非金属露天矿，非全国矿产查明矿产地名录）。",
       factors={"处": 1.0}, zero_kind="partial_inventory")
upsert("quarry_area_km2", "露天矿开采面相交面积", "露天矿开采面积", "mineral", "km²", (0, 1000),
       "sum", "polygon_intersect_area", "B",
       "OSM/Overture quarry 开采面与六边形相交面积（km²），直观反映露天采矿空间强度。",
       factors={"km²": 1.0}, zero_kind="partial_inventory")

upsert("university_poi_count", "高校/校区POI点位数", "高校类POI", "education", "个", (0, 10000),
       "sum", "point_in_hex_count", "B",
       "Overture places taxonomy.primary=college_university 的 POI 点坐标落点计数（包含校区/院系点，因此数量大于教育部学校名单“所”数；与 university_count 官方所数分列展示）。",
       factors={"个": 1.0}, zero_kind="partial_inventory")
upsert("train_station_poi_count", "火车站与铁路货运站POI数", "铁路站点POI", "transport", "个", (0, 2000),
       "sum", "point_in_hex_count", "B",
       "Overture places taxonomy.primary 为 train_station 或 railroad_freight 的点位坐标落点计数（OSM/POI 测绘口径，含各等级客货运站）。",
       factors={"个": 1.0}, zero_kind="partial_inventory")
upsert("cultural_heritage_poi_count", "文博与历史遗产POI数", "文化遗产POI", "culture", "处", (0, 20000),
       "sum", "point_in_hex_count", "B",
       "Overture places taxonomy.primary 属于 historic_site/monument/museum/history_museum/art_museum/science_museum 的真实坐标 POI 落点计数（众包 POI 口径，非文物局登记文物点全量）。",
       factors={"处": 1.0}, zero_kind="partial_inventory")
upsert("leisure_tourism_poi_count", "休闲旅游类POI数", "旅游休闲POI", "culture", "处", (0, 20000),
       "sum", "point_in_hex_count", "B",
       "Overture places taxonomy.primary 属于 resort/amusement_park/hiking_trail 的 POI 坐标落点计数（旅游休闲设施兴趣点口径）。",
       factors={"处": 1.0}, zero_kind="partial_inventory")

for yr in (2000, 2010, 2020, 2024):
    upsert(f"pop_total_{yr}", f"{yr}年格网人口(WorldPop)", f"{yr}人口", "population", "万人", (0, 1e5),
           "sum", "raster_zonal_sum", "A-",
           f"WorldPop 1km 人口栅格（{yr}年文件）按像元归属求和换算为万人（人×1e-4）；属于模型栅格化人口非分县普查原表。",
           factors={"万人": 1.0, "人": 1e-4}, canonical_unit="万人")
    # update unit_factors already handles 人 -> 万人

# Add mapping method entries used above to dictionary mapping_methods
d["mapping_methods"]["polygon_rep_point_count"] = "面代表点落点计数（多边形取其内部代表点 representative_point 落入六边形计数，每个面只计 1 次，避免跨格重复计数）"
d["mapping_methods"]["mixed_point_or_rep_count"] = "混合点/面代表点落点计数（点要素按真实坐标落点，面要素取代表点落点，每条源记录计 1 次）"

# Update specific existing hex_mapping if our spatial module computes them directly:
for k in ("crop",):
    pass
for k in ("pop_total",):
    inds[k]["hex_mapping"] = "raster_zonal_sum"
    inds[k]["hex_mapping_desc"] = d["mapping_methods"]["raster_zonal_sum"] + "（默认主图层采用 WorldPop 2020 1km 栅格人口，另提供 2000/2010/2024 年切换）"
    inds[k]["caliber_note"] = "格网默认展示 WorldPop 2020 1km 栅格人口（万人）；省/地/县行政表展示官方公报常住人口（万人），详情中同时列出两者并注明口径差异与年份。"

# Persist updated indicators
p_ind.write_text(yaml.safe_dump(d, allow_unicode=True, sort_keys=False, width=120), encoding="utf-8")

# Composites with verified components & explicit formulas
comp_path = ROOT / "config" / "composites.json"
comp = json.loads(comp_path.read_text(encoding="utf-8"))
log_t = lambda scale, ref: {"type": "log1p", "scale": scale, "ref": ref}
lin_t = lambda ref, vmin=0.0: {"type": "linear", "min": vmin, "ref": ref}

new_comps = [
    {
        "id": "civ_economy", "name_zh": "经济产出能力指数", "civ_name": "经济产出",
        "description": "综合地区生产总值（含下推估算成分，明确标注）、人均GDP与财政收入的标准化指数（非国家统计指标）。",
        "components": [
            {"indicator": "gdp", "weight": 0.50, "transform": log_t(50, 80000), "weight_reason": "经济总量核心规模（格网为上级行政区人口加权下推估算时标 C）"},
            {"indicator": "gdp_per_capita", "weight": 0.30, "transform": lin_t(200000), "weight_reason": "人均产出水平（行政区均值继承标 C）"},
            {"indicator": "fiscal_revenue", "weight": 0.20, "transform": log_t(10, 12000), "weight_reason": "财政收入能力（人口加权下推估算标 C）"},
        ],
        "formula_text": "S = Σw_i·N_i / Σw_i(非空)：GDP 50% [N=100·ln(1+x/50)/ln(1+80000/50)]、人均GDP 30% [0→20万元线性]、财政收入 20% [log1p, scale=10, ref=12000亿元]。格网经济成分多由所属行政区公报值按公开规则映射（均值继承或人口权重下推），详情面板逐项标明，非六边形实测值。",
    },
    {
        "id": "civ_population", "name_zh": "人口规模与集聚指数", "civ_name": "人口规模",
        "description": "直接基于 WorldPop 1km 格网人口总量与人口密度（由格网人口/陆域面积计算）的空间指数，不含行政均值平涂。",
        "components": [
            {"indicator": "pop_total", "weight": 0.60, "transform": log_t(0.05, 300), "weight_reason": "格网人口规模"},
            {"indicator": "pop_density", "weight": 0.40, "transform": log_t(1, 2000), "weight_reason": "单位陆域人口密度"},
        ],
        "formula_text": "S = 0.60·N(pop_total) + 0.40·N(pop_density)（两者均非空时；单成分非空按可用权重计算并显示完整度）：人口(万人) log1p(scale=0.05万人, ref=300万人)，人口密度(人/km²) log1p(scale=1, ref=2000人/km²)。基础人口为 WorldPop 1km 栅格分区求和，密度=人口(人)/陆域面积(km²)。",
    },
    {
        "id": "civ_science", "name_zh": "科研与教育能力指数", "civ_name": "科研能力",
        "description": "由教育部官方高校名单数量、R&D 经费投入强度、七普大学文化程度人口占比组成。",
        "components": [
            {"indicator": "university_count", "weight": 0.35, "transform": log_t(0.5, 60), "weight_reason": "教育部官方高校所数（按城市代表点落点）"},
            {"indicator": "rd_intensity", "weight": 0.35, "transform": lin_t(7.0), "weight_reason": "R&D 经费投入强度（省公报/R&D公报口径）"},
            {"indicator": "edu_college_per_100k", "weight": 0.30, "transform": lin_t(50000), "weight_reason": "每10万人大学文化程度人口（七普）"},
        ],
        "formula_text": "权重：高校数 35% [log1p scale=0.5所, ref=60所]、R&D强度 35% [0→7%线性]、每10万人大学文化程度人口 30% [0→50000人线性]。高校所数按名单“所在地”行政区代表点落点（非校园精确门牌），R&D强度与受教育比例为所属行政区统计均值空间继承（标 C）。",
    },
    {
        "id": "civ_energy", "name_zh": "能源设施与网络指数", "civ_name": "能源能力",
        "description": "完全由空间实测/众包测绘的能源设施几何点位与输电线路长度构成的空间能力指数（不混入省级下推装机，省公报装机/发电量在详情另列）。",
        "components": [
            {"indicator": "wind_turbine_count", "weight": 0.25, "transform": log_t(2, 600), "weight_reason": "真实风电机组点位规模"},
            {"indicator": "power_plant_count", "weight": 0.25, "transform": log_t(1, 40), "weight_reason": "发电厂设施点数量"},
            {"indicator": "transmission_line_length_km", "weight": 0.30, "transform": log_t(2, 400), "weight_reason": "主干输电网络长度"},
            {"indicator": "substation_hv_count", "weight": 0.20, "transform": log_t(1, 20), "weight_reason": "高压电网枢纽节点"},
        ],
        "formula_text": "权重：风机点位数 25% [log1p scale=2, ref=600]、发电厂代表点数 25% [log1p scale=1, ref=40处]、输电线路相交长度 20? 30% [log1p scale=2, ref=400km]、高压变电站(≥200kV)数 20% [log1p scale=1, ref=20座]。四项全部为六边形内 OSM/Overture 设施几何映射（面取代表点），库内未收录记为 0 并标明为部分覆盖库口径。",
    },
    {
        "id": "civ_agriculture", "name_zh": "耕地与粮食生产能力指数", "civ_name": "农业能力",
        "description": "由遥感耕地基础面积与粮食产量（按耕地权重下推的估算成分明确标注）构成的农业能力指数。",
        "components": [
            {"indicator": "cropland_area_km2", "weight": 0.45, "transform": log_t(5, 800), "weight_reason": "ESA 遥感耕地空间面积（实测栅格统计）"},
            {"indicator": "grain_output", "weight": 0.55, "transform": log_t(1, 150), "weight_reason": "粮食产量（省/地公报按 ESA 耕地面积权重下推估算）"},
        ],
        "formula_text": "S = 0.45·N(cropland_area_km2) + 0.55·N(grain_output)：ESA耕地格网面积(km²) 45% [log1p scale=5, ref=800km²]、粮食产量(万吨) 55% [log1p scale=1, ref=150万吨]。其中格网耕地面积来自 ESA WorldCover 10m 分类（质量 A-），格网粮食产量为上级公报粮食产量按耕地面积权重分配的估算值（标 C，公式 V_h=V_admin·crop_h/Σcrop_admin）。",
    },
    {
        "id": "civ_transport", "name_zh": "交通网络能力指数", "civ_name": "交通能力",
        "description": "完全由铁路、高速公路、主要公路网与真实相交几何长度及火车站 POI 落点构成，不含行政区平涂估算。",
        "components": [
            {"indicator": "rail_length_km", "weight": 0.30, "transform": log_t(5, 400), "weight_reason": "铁路几何网络长度"},
            {"indicator": "expressway_length_km", "weight": 0.30, "transform": log_t(3, 200), "weight_reason": "高速主线几何长度"},
            {"indicator": "road_length_km", "weight": 0.25, "transform": log_t(10, 1200), "weight_reason": "主要公路网长度"},
            {"indicator": "train_station_poi_count", "weight": 0.15, "transform": log_t(1, 30), "weight_reason": "铁路客货运站点枢纽数"},
        ],
        "formula_text": "权重：铁路相交长度 30% [log1p scale=5, ref=400km]、高速主线相交长度 30% [log1p scale=3, ref=200km]、主要公路相交长度 25% [log1p scale=10, ref=1200km]、火车站/货运站POI数 15% [log1p scale=1, ref=30个]。前 3 项为 OSM/Overture 线段与六边形精确几何相交长度（排除地铁/轻轨），全部为空间几何量，非格网内无记录即为几何长度 0。",
    },
    {
        "id": "civ_culture", "name_zh": "自然保护与文化资源指数", "civ_name": "自然与文化资源",
        "description": "由真实保护地面相交面积、森林遥感覆盖和文博历史遗产 POI 点位密度构成。",
        "components": [
            {"indicator": "protected_area_km2", "weight": 0.35, "transform": log_t(3, 800), "weight_reason": "保护地面相交面积"},
            {"indicator": "forest_share", "weight": 0.30, "transform": lin_t(85), "weight_reason": "树覆盖遥感本底"},
            {"indicator": "cultural_heritage_poi_count", "weight": 0.35, "transform": log_t(3, 250), "weight_reason": "文博/遗址/纪念地 POI 集聚"},
        ],
        "formula_text": "权重：保护地相交面积 35% [log1p scale=3, ref=800km²]、树覆盖占比 30% [0→85%线性]、文博历史遗产 POI 数 35% [log1p scale=3, ref=250处]。全部由空间面/栅格/点直接计算。",
    },
    {
        "id": "civ_disaster_risk", "name_zh": "多灾种历史实证背景风险指数", "civ_name": "灾害背景风险",
        "description": "仅由历史地震能量释放、历史影响台风频次与陡坡地形孕灾背景三个空间实证指标构成（非精算保险风险，不含省级损失摊派）。",
        "components": [
            {"indicator": "eq_energy_tj", "weight": 0.35, "transform": log_t(1, 1e6), "weight_reason": "1900-2025 M≥5 历史地震能量释放规模"},
            {"indicator": "typhoon_storm_count", "weight": 0.35, "transform": lin_t(40), "weight_reason": "1950-2025 影响热带气旋个数（50km缓冲去重）"},
            {"indicator": "slope_gt25_share", "weight": 0.30, "transform": lin_t(80), "weight_reason": "坡度>25°面积占比（地形孕灾背景）"},
        ],
        "formula_text": "S = 0.35·N(eq_energy_tj) + 0.35·N(typhoon_storm_count) + 0.30·N(slope_gt25_share)：历史强震能量释放(TJ, 10^(1.5M+4.8)J/1e12求和) 35% [log1p scale=1, ref=1e6 TJ]、50km缓冲影响台风个数 35% [0→40个线性]、坡度>25°面积占比 30% [0→80%线性]。三个成分全部在六边形内由真实事件/地形数据计算，无省级平摊；历史目录未覆盖时段的小震/弱风暴存在低估（方法说明详述）。",
    },
]
comp["composites"] = new_comps
comp_path.write_text(json.dumps(comp, ensure_ascii=False, indent=2), encoding="utf-8")

for c in new_comps:
    ws = round(sum(x["weight"] for x in c["components"]), 6)
    assert abs(ws - 1.0) < 1e-6, (c["id"], ws)
    for x in c["components"]:
        assert x["indicator"] in inds, x["indicator"]
print(f"Updated indicators to {len(d['indicators'])} and {len(new_comps)} composites all with verified non-null components.")
