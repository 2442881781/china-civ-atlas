"""Generate config/indicators.yaml and config/composites.json deterministically."""
from __future__ import annotations

import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent

# Mapping method registry (recorded on every indicator and exposed in UI)
MAPPING_METHODS = {
    "raster_zonal_sum": "栅格分区求和（像元值直接求和到六边形，归属按像元中心或面积权重）",
    "raster_zonal_mean": "栅格分区均值/分类面积占比（六边形内有效像元平均或类别像元数占比）",
    "point_in_hex_sum": "坐标落点求和（真实经纬度点位落在六边形内，数值字段累加）",
    "point_in_hex_count": "坐标落点计数（真实经纬度点位落在六边形内计数；完整名录内 0 为真零，部分覆盖库需结合口径说明）",
    "point_admin_rep": "行政区代表点落点（原数据仅给城市/行政区名称，取其行政区几何代表点坐标，同城多单位聚合于该代表点所在格）",
    "line_intersect_length": "线面几何相交长度（线要素与六边形投影相交长度求和）",
    "polygon_intersect_area": "面要素几何相交面积（面要素与六边形相交面积求和/占陆域面积比）",
    "track_buffer_intersect": "轨迹缓冲相交（轨迹点或轨迹线按给定半径缓冲，与六边形相交独立事件去重计数/极值）",
    "grid_bilinear_interp": "源网格双线性插值（NASA POWER 0.625°×0.5°网格双线性插值到六边形中心；值为源格网估算插值）",
    "formula_derived": "由同层级基础字段按公开公式计算（分子分母均非空且分母≠0时计算，否则为 null）",
    "admin_mean_inherit": "行政区统计均值空间继承（非格网实测：该格取其所属行政区统计均值/比率；格内空间差异未知，质量等级 C）",
    "admin_pop_alloc": "行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，为估算分配而非官方格网统计）",
    "admin_area_alloc": "行政区总量按六边形陆域面积加权下推（公式 V_h = V_admin × land_h / Σland_admin；质量等级 C，估算分配）",
    "admin_cropland_alloc": "行政区农业总量按 ESA 耕地像元面积加权下推（公式 V_h = V_admin × cropland_h / Σcropland_admin；质量等级 C，估算分配）",
}

# tuple fields: id, zh, civ, theme, unit, canonical_unit, factors(dict src_unit->factor),
# valid_range [min,max] (None means unbounded), agg_rule (for admin table rollup: sum/mean/pop_weighted),
# hex_mapping, quality_grade, caliber_note
INDICATORS = []


def add(id_, zh, civ, theme, unit, crange, agg="mean", hmap="admin_mean_inherit", grade="A",
        caliber="", factors=None, canonical_unit=None, display_fmt=None, zero_kind="true_if_measured"):
    INDICATORS.append(
        {
            "id": id_,
            "name_zh": zh,
            "civ_label": civ,
            "theme": theme,
            "unit": unit,
            "canonical_unit": canonical_unit or unit,
            "unit_factors": factors or {unit: 1.0, (canonical_unit or unit): 1.0},
            "valid_range": list(crange),
            "agg_rule": agg,
            "hex_mapping": hmap,
            "hex_mapping_desc": MAPPING_METHODS[hmap],
            "quality_grade": grade,
            "caliber_note": caliber,
            "zero_policy": zero_kind,
            "display_fmt": display_fmt or "auto",
        }
    )


# ---------------- 1. 人口、密度、城镇化 ----------------
add("pop_total", "人口总量", "人口规模", "population", "万人", (0, 2e5), "sum", "raster_zonal_sum", "A-",
    "格网层默认 WorldPop 1km 栅格人口（单位换算：人→万人 ×1e-4）；行政区表优先官方公报常住人口（万人），口径逐条记录。",
    factors={"人": 1e-4, "万人": 1.0, "亿人": 1e4, "person": 1e-4, "persons": 1e-4},
    canonical_unit="万人")
add("pop_raster_persons", "WorldPop格网人口(原始人)", "格网人口(人)", "population", "人", (0, 1e8), "sum", "raster_zonal_sum", "A-",
    "WorldPop 1km 栅格人口像元求和（人）；非普查分县表原值。", factors={"人": 1.0}, canonical_unit="人")
add("pop_density", "人口密度", "人口密度", "population", "人/km²", (0, 150000), "pop_weighted", "formula_derived", "B+",
    "公式：人口总量(人) ÷ 六边形陆域面积(km²)；陆域面积含海岛陆域，不含开阔海域。",
    factors={"人/km²": 1.0, "人/平方公里": 1.0}, canonical_unit="人/km²")
add("urbanization_rate", "城镇化率", "城镇化水平", "population", "%", (0, 100), "mean", "admin_mean_inherit", "A",
    "常住人口城镇化率（%）；港澳台无大陆同口径数据时为 null。空间分布为所属行政区均值继承。",
    factors={"%": 1.0, "百分比": 1.0, "比例": 0.01})
add("birth_rate", "人口出生率", "出生率", "population", "‰", (0, 50), "mean", "admin_mean_inherit", "A", "户籍/常住口径按公报原注。")
add("death_rate", "人口死亡率", "死亡率", "population", "‰", (0, 50), "mean", "admin_mean_inherit", "A")
add("natural_growth_rate", "人口自然增长率", "自然增长率", "population", "‰", (-20, 50), "mean", "admin_mean_inherit", "A")
add("sex_ratio", "性别比", "性别比", "population", "女=100", (70, 130), "mean", "admin_mean_inherit", "A", "七普公报或年度人口抽样口径。")
add("aging_rate_65", "65岁及以上人口占比", "老龄人口占比", "population", "%", (0, 45), "mean", "admin_mean_inherit", "A", "七普公报分地区年龄构成或省公报 65 岁及以上占比。")
add("aging_rate_60", "60岁及以上人口占比", "老年人口占比", "population", "%", (0, 50), "mean", "admin_mean_inherit", "A")

# ---------------- 2. GDP、收入、财政、消费、外贸 ----------------
add("gdp", "地区生产总值(GDP)", "经济产出", "economy", "亿元", (0, 30e4), "sum", "admin_pop_alloc", "A-",
    "现价 GDP（亿元）。行政区表为公报原值；格网无县级官方 GDP 处按所属行政区人口权重下推并标质量 C。",
    factors={"亿元": 1.0, "万亿元": 1e4, "百亿元": 100.0, "万元": 1e-4, "元": 1e-8}, canonical_unit="亿元")
add("gdp_per_capita", "人均GDP", "人均经济产出", "economy", "元/人", (0, 1000000), "mean", "admin_mean_inherit", "A-",
    "公报人均地区生产总值（元/人，按常住人口平均）；港澳台无同口径值时为 null。",
    factors={"元": 1.0, "元/人": 1.0, "万元": 1e4, "万元/人": 1e4, "元/人·年": 1.0}, canonical_unit="元/人")
add("gdp_growth", "GDP增速", "经济增速", "economy", "%", (-30, 40), "mean", "admin_mean_inherit", "A",
    "按不变价格计算同比增长 %（非现价名义增速）。", factors={"%": 1.0})
add("income_per_capita", "居民人均可支配收入", "人均收入", "income", "元/人·年", (0, 300000), "mean", "admin_mean_inherit", "A-",
    "全体居民人均可支配收入（元/人·年）；空间视图用行政区均值继承。",
    factors={"元": 1.0, "元/人": 1.0, "元/人·年": 1.0, "万元": 1e4}, canonical_unit="元/人·年")
add("income_urban", "城镇居民人均可支配收入", "城镇人均收入", "income", "元/人·年", (0, 300000), "mean", "admin_mean_inherit", "A")
add("income_rural", "农村居民人均可支配收入", "农村人均收入", "income", "元/人·年", (0, 300000), "mean", "admin_mean_inherit", "A")
add("fiscal_revenue", "一般公共预算收入", "财政收入", "economy", "亿元", (0, 3e4), "sum", "admin_pop_alloc", "A-",
    "地方一般公共预算收入（亿元），部分省称地方财政一般公共预算收入；不含政府性基金。",
    factors={"亿元": 1.0, "万元": 1e-4, "元": 1e-8, "万亿元": 1e4}, canonical_unit="亿元")
add("fiscal_expenditure", "一般公共预算支出", "财政支出", "economy", "亿元", (0, 5e4), "sum", "admin_pop_alloc", "A",
    factors={"亿元": 1.0, "万元": 1e-4, "元": 1e-8, "万亿元": 1e4}, canonical_unit="亿元")
add("retail_sales", "社会消费品零售总额", "消费规模", "economy", "亿元", (0, 10e4), "sum", "admin_pop_alloc", "A-",
    factors={"亿元": 1.0, "万亿元": 1e4, "万元": 1e-4}, canonical_unit="亿元")
add("fai_growth", "固定资产投资增速", "投资增速", "industry", "%", (-50, 100), "mean", "admin_mean_inherit", "A-",
    "不含农户固定资产投资增速（%）；多数省份不公布绝对额，故用增速。")
add("foreign_trade_usd", "进出口总额(美元)", "外贸总额", "economy", "亿美元", (0, 2e4), "sum", "admin_pop_alloc", "A-",
    "仅收录明确以美元计价的进出口总额（亿美元），不与人民币口径混加。",
    factors={"亿美元": 1.0, "万美元": 1e-4, "万亿美元": 1e4}, canonical_unit="亿美元")
add("foreign_trade_rmb", "进出口总额(人民币)", "外贸总额(人民币)", "economy", "亿元", (0, 2e5), "sum", "admin_pop_alloc", "A-",
    factors={"亿元": 1.0, "万亿元": 1e4, "万元": 1e-4}, canonical_unit="亿元")

# ---------------- 3. 产业、工业、就业 ----------------
add("gdp_primary", "第一产业增加值", "第一产业", "industry", "亿元", (0, 2e4), "sum", "admin_pop_alloc", "A-",
    factors={"亿元": 1.0, "万亿元": 1e4, "万元": 1e-4}, canonical_unit="亿元")
add("gdp_secondary", "第二产业增加值", "第二产业", "industry", "亿元", (0, 10e4), "sum", "admin_pop_alloc", "A-",
    factors={"亿元": 1.0, "万亿元": 1e4, "万元": 1e-4}, canonical_unit="亿元")
add("gdp_tertiary", "第三产业增加值", "第三产业", "industry", "亿元", (0, 15e4), "sum", "admin_pop_alloc", "A-",
    factors={"亿元": 1.0, "万亿元": 1e4, "万元": 1e-4}, canonical_unit="亿元")
add("share_primary", "第一产业占比", "一产占比", "industry", "%", (0, 100), "mean", "formula_derived", "A-",
    "公式：第一产业增加值 ÷ GDP × 100%（优先公报直接公布的三次产业结构，若直接给出则存公报值并标来源）。")
add("share_secondary", "第二产业占比", "二产占比", "industry", "%", (0, 100), "mean", "formula_derived", "A-",
    "公式：第二产业增加值 ÷ GDP × 100%（或公报直接公布值）。")
add("share_tertiary", "第三产业占比", "三产占比", "industry", "%", (0, 100), "mean", "formula_derived", "A-",
    "公式：第三产业增加值 ÷ GDP × 100%（或公报直接公布值）。")
add("industrial_growth", "规模以上工业增加值增速", "工业增速", "industry", "%", (-40, 60), "mean", "admin_mean_inherit", "A-")
add("industrial_employees", "规模以上工业企业从业人数", "规上工业就业", "industry", "万人", (0, 1e4), "sum", "admin_pop_alloc", "B+",
    factors={"万人": 1.0, "万人·人": 1.0, "人": 1e-4}, canonical_unit="万人")
add("employment_total", "就业人员总数", "就业人口", "industry", "万人", (0, 1.5e4), "sum", "admin_pop_alloc", "A-",
    factors={"万人": 1.0, "人": 1e-4}, canonical_unit="万人")
add("employment_primary", "第一产业就业人员", "一产就业", "industry", "万人", (0, 5e3), "sum", "admin_pop_alloc", "B+",
    factors={"万人": 1.0, "人": 1e-4}, canonical_unit="万人")
add("employment_secondary", "第二产业就业人员", "二产就业", "industry", "万人", (0, 5e3), "sum", "admin_pop_alloc", "B+",
    factors={"万人": 1.0, "人": 1e-4}, canonical_unit="万人")
add("employment_tertiary", "第三产业就业人员", "三产就业", "industry", "万人", (0, 1e4), "sum", "admin_pop_alloc", "B+",
    factors={"万人": 1.0, "人": 1e-4}, canonical_unit="万人")
add("avg_wage_urban", "城镇单位就业人员平均工资", "平均工资", "income", "元/人·年", (0, 1e6), "mean", "admin_mean_inherit", "A",
    "非私营/全部城镇单位口径按公报原文记录。")
add("unemployment_rate", "城镇调查失业率", "调查失业率", "income", "%", (0, 25), "mean", "admin_mean_inherit", "A")
add("industry_specialization_index", "产业特色指数(二产区位商)", "特色产业方向", "industry", "指数", (0, 10), "mean", "formula_derived", "B",
    "公式：LQ = (地区第二产业增加值/地区GDP) ÷ (全国第二产业增加值/全国GDP)；LQ>1.2 表示工业制造相对集聚，结合三产占比判定功能特色。",
    factors={"指数": 1.0})

# ---------------- 4. 教育、高校、科研、医疗 ----------------
add("edu_college_per_100k", "每10万人大学文化程度人口", "高等教育普及度", "education", "人/10万人", (0, 100000), "mean", "admin_mean_inherit", "A",
    "七普受教育情况口径：大专及以上文化程度人口 ÷ 总人口 × 100000。")
add("edu_highschool_per_100k", "每10万人高中文化程度人口", "高中普及度", "education", "人/10万人", (0, 100000), "mean", "admin_mean_inherit", "A")
add("edu_illiteracy_rate", "文盲率(15岁及以上)", "文盲率", "education", "%", (0, 60), "mean", "admin_mean_inherit", "A",
    "七普口径：文盲人口（15岁及以上不识字人口）占15岁及以上人口比重，部分省公报为占总人口比重，原注标明。")
add("university_count", "普通高等学校数量", "高校数量", "education", "所", (0, 5000), "sum", "point_admin_rep", "A-",
    "教育部官方普通高等学校名单计数（本科+专科）。点位按原表“所在地”行政区代表点落点聚合；非精确校园门牌坐标。",
    factors={"所": 1.0}, canonical_unit="所", zero_kind="true_inventory_zero")
add("undergrad_schools", "本科院校数量", "本科高校", "education", "所", (0, 2000), "sum", "point_admin_rep", "A-",
    factors={"所": 1.0}, canonical_unit="所", zero_kind="true_inventory_zero")
add("vocational_schools", "高职(专科)院校数量", "高职专科高校", "education", "所", (0, 2000), "sum", "point_admin_rep", "A-",
    factors={"所": 1.0}, canonical_unit="所", zero_kind="true_inventory_zero")
add("higher_ed_students", "普通高校在校学生数", "在校大学生", "education", "万人", (0, 5000), "sum", "admin_pop_alloc", "A-",
    factors={"万人": 1.0, "人": 1e-4}, canonical_unit="万人")
add("edu_budget_exp", "财政教育经费支出", "教育支出", "education", "亿元", (0, 1e4), "sum", "admin_pop_alloc", "A-",
    "一般公共预算教育支出或教育经费投入（口径按公报原注）。", factors={"亿元": 1.0, "万元": 1e-4}, canonical_unit="亿元")
add("rd_expenditure", "R&D研究与试验发展经费", "科研经费", "education", "亿元", (0, 1e5), "sum", "admin_pop_alloc", "A-",
    factors={"亿元": 1.0, "万元": 1e-4, "万亿元": 1e4}, canonical_unit="亿元")
add("rd_intensity", "R&D经费投入强度", "科研强度", "education", "%", (0, 15), "mean", "admin_mean_inherit", "A-",
    "公式：R&D 经费支出 ÷ GDP × 100%。")
add("patent_invention_grants", "发明专利授权量", "发明专利", "education", "件", (0, 1e7), "sum", "admin_pop_alloc", "A-",
    factors={"件": 1.0, "万件": 1e4}, canonical_unit="件")
add("health_institutions", "医疗卫生机构数", "医疗机构(统计)", "health", "个", (0, 2e6), "sum", "admin_pop_alloc", "A-",
    "卫生统计口径医疗卫生机构数（含医院、基层医疗卫生机构、专业公共卫生机构等，按公报原注）。",
    factors={"个": 1.0, "家": 1.0}, canonical_unit="个")
add("hospital_beds", "卫生机构床位数", "医疗床位", "health", "张", (0, 2e7), "sum", "admin_pop_alloc", "A-",
    factors={"张": 1.0, "万张": 1e4}, canonical_unit="张")
add("beds_per_1000", "每千人卫生床位数", "千人床位", "health", "张/千人", (0, 50), "mean", "formula_derived", "A-",
    "公式：卫生机构床位数(张) ÷ 人口总数(人) × 1000（人口与床位同年或最近年并标注年份）。")
add("physicians", "执业(助理)医师数", "医师人数", "health", "人", (0, 1e7), "sum", "admin_pop_alloc", "A-",
    factors={"人": 1.0, "万人": 1e4}, canonical_unit="人")
add("physicians_per_1000", "每千人医师数", "千人医师", "health", "人/千人", (0, 30), "mean", "formula_derived", "A-",
    "公式：执业(助理)医师数 ÷ 人口总数 × 1000。")
add("health_poi_count", "医疗机构POI点位数", "医疗机构POI", "health", "个", (0, 1e5), "sum", "point_in_hex_count", "B",
    "Overture places 中 categories.primary 为 hospital/clinic 等类别坐标点数；非卫健委机构全量登记数，0 表示库内未收录点。",
    factors={"个": 1.0}, canonical_unit="个", zero_kind="partial_inventory")

# ---------------- 5. 农业、土地覆盖、水资源、地形、气候 ----------------
add("grain_output", "粮食产量", "粮食产出", "agriculture", "万吨", (0, 1e4), "sum", "admin_cropland_alloc", "A-",
    "全年粮食总产量（万吨，夏粮+秋粮等全口径）；格网按 ESA 耕地像元面积权重从行政区下推，标质量 C。",
    factors={"万吨": 1.0, "吨": 1e-4, "公斤": 1e-7, "千克": 1e-7, "千吨": 0.001}, canonical_unit="万吨")
add("grain_sown_area", "粮食播种面积", "粮食播种面积", "agriculture", "千公顷", (0, 3e4), "sum", "admin_cropland_alloc", "A-",
    factors={"千公顷": 1.0, "万公顷": 10.0, "公顷": 0.001, "亩": 1 / 15000, "万亩": 10000.0 / 15000.0}, canonical_unit="千公顷")
add("grain_yield_per_ha", "粮食单位面积产量", "粮食单产", "agriculture", "公斤/公顷", (0, 20000), "mean", "formula_derived", "A-",
    "公式：(粮食产量万吨 × 10^7 公斤/万吨) ÷ (粮食播种面积千公顷 × 10^3 公顷/千公顷)，或公报直接公布的公斤/公顷值。")
add("meat_output", "肉类总产量", "肉类产出", "agriculture", "万吨", (0, 3000), "sum", "admin_cropland_alloc", "B+",
    "公报猪牛羊禽肉或肉类总产量（口径原注）。", factors={"万吨": 1.0, "吨": 1e-4}, canonical_unit="万吨")
add("aquatic_output", "水产品产量", "水产产出", "agriculture", "万吨", (0, 3000), "sum", "admin_cropland_alloc", "B+",
    factors={"万吨": 1.0, "吨": 1e-4}, canonical_unit="万吨")

add("cropland_share", "耕地占比(ESA 10m)", "耕地比例", "agriculture", "%", (0, 100), "mean", "raster_zonal_mean", "A-",
    "ESA WorldCover 2021 v200 class 40（Cropland）在六边形有效像元中的占比（%），非三调耕地保有量口径。")
add("cropland_area_km2", "耕地面积(ESA格网)", "格网耕地面积", "agriculture", "km²", (0, 1e5), "sum", "raster_zonal_mean", "A-",
    "公式：cropland_share(%) ÷ 100 × 六边形陆域面积(km²)。", factors={"km²": 1.0, "平方公里": 1.0, "万公顷": 100.0}, canonical_unit="km²")
add("forest_share", "树覆盖/林地遥感占比", "林地遥感占比", "ecology", "%", (0, 100), "mean", "raster_zonal_mean", "A-",
    "ESA WorldCover 2021 class 10（Tree cover）占有效像元比例；与林草部门“森林覆盖率（郁闭度≥0.2等标准）”口径不同，分列展示。")
add("shrub_share", "灌丛覆盖占比", "灌丛占比", "ecology", "%", (0, 100), "mean", "raster_zonal_mean", "A-",
    "ESA WorldCover class 20 (Shrubland) 占比 %。")
add("grass_share", "草地面积占比", "草地占比", "ecology", "%", (0, 100), "mean", "raster_zonal_mean", "A-",
    "ESA WorldCover class 30 (Grassland) 占比 %。")
add("wetland_share", "草本湿地面积占比", "湿地占比", "ecology", "%", (0, 100), "mean", "raster_zonal_mean", "A-",
    "ESA WorldCover class 90 (Herbaceous wetland) 占比 %；不含开阔水体与人工水田，湿地全口径需参考自然资源部湿地调查公报。")
add("water_cover_share", "水体面积占比(遥感)", "水面遥感占比", "ecology", "%", (0, 100), "mean", "raster_zonal_mean", "A-",
    "ESA WorldCover class 80 (Permanent water bodies) 在格网有效像元中占比 %。")
add("builtup_share", "建成区地表覆盖占比", "建设强度(遥感)", "ecology", "%", (0, 100), "mean", "raster_zonal_mean", "A-",
    "ESA WorldCover class 50 (Built-up) 占比 %。")
add("bare_snow_share", "裸地与冰雪占比", "裸地冰雪占比", "ecology", "%", (0, 100), "mean", "raster_zonal_mean", "A-",
    "ESA WorldCover classes 60+70 合计占比 %。")
add("forest_coverage_official", "森林覆盖率(官方口径)", "森林覆盖率", "ecology", "%", (0, 100), "mean", "admin_mean_inherit", "A",
    "国家林草局/省公报公布的森林覆盖率（清查口径）。")

add("water_resources_total", "水资源总量", "水资源总量", "water", "亿m³", (0, 1e5), "sum", "admin_area_alloc", "A-",
    "水利部《中国水资源公报》分省水资源总量（亿m³）；格网按陆域面积下推仅为背景参考，降水与产流非线性，质量标 C。",
    factors={"亿m³": 1.0, "亿立方米": 1.0, "m³": 1e-8, "万m³": 1e-4}, canonical_unit="亿m³")
add("water_surface_total", "地表水资源量", "地表水资源", "water", "亿m³", (0, 1e5), "sum", "admin_area_alloc", "A",
    factors={"亿m³": 1.0, "亿立方米": 1.0}, canonical_unit="亿m³")
add("water_use_total", "用水总量", "用水总量", "water", "亿m³", (0, 2e4), "sum", "admin_pop_alloc", "A-",
    factors={"亿m³": 1.0, "亿立方米": 1.0}, canonical_unit="亿m³")
add("river_length_km", "主要河流中心线长度", "河流长度(制图)", "water", "km", (0, 1e5), "sum", "line_intersect_length", "B",
    "Natural Earth 10m rivers_lake_centerlines 与六边形相交长度（1:10m 制图河流口径，非全部沟渠水系）。")
add("lake_area_km2", "湖泊水面面积(NE)", "湖泊面积", "water", "km²", (0, 1e5), "sum", "polygon_intersect_area", "B+",
    "Natural Earth 10m 湖泊面与六边形相交面积（km²）。")

add("elevation_mean", "平均海拔", "平均海拔", "terrain", "m", (-500, 9000), "mean", "raster_zonal_mean", "A-",
    "Copernicus DEM GLO-90 六边形内像元平均高程（DSM，单位 m）。")
add("elevation_min", "最低海拔", "最低海拔", "terrain", "m", (-500, 9000), "mean", "raster_zonal_mean", "A-",
    "六边形陆域内 DEM 最低高程（m）。")
add("elevation_max", "最高海拔", "最高海拔", "terrain", "m", (-500, 9000), "mean", "raster_zonal_mean", "A-",
    "六边形陆域内 DEM 最高高程（m，点极值随网格大小变化）。")
add("elevation_relief", "地形高差", "地形起伏高差", "terrain", "m", (0, 9000), "mean", "formula_derived", "A-",
    "公式：elevation_max − elevation_min（六边形内相对高差，米）。")
add("slope_mean", "平均坡度", "平均坡度", "terrain", "度", (0, 90), "mean", "raster_zonal_mean", "A-",
    "由 DEM 水平/垂直梯度计算坡度（度）后在六边形内平均；源高程格网分辨率在详情面板注明。")
add("slope_gt25_share", "坡度大于25°面积占比", "陡坡比例", "terrain", "%", (0, 100), "mean", "raster_zonal_mean", "A-",
    "六边形内坡度>25°像元数占有效陆域像元数的比例（%），反映山地陡峭程度与土地开垦限制。")

add("temp_annual", "年平均气温(再分析)", "年平均气温", "climate", "°C", (-35, 35), "mean", "grid_bilinear_interp", "B+",
    "NASA POWER MERRA-2/GEOS T2M 0.625°×0.5°格网双线性插值；源格网均值非气象站观测。")
add("precip_annual", "年降水量(再分析)", "年降水量", "climate", "mm", (0, 6000), "mean", "grid_bilinear_interp", "B+",
    "公式：Σ_m (PRECTOTCORR 月平均 mm/day × 当月天数) 得年降水 mm，再做格网双线性插值；非地面雨量站实测。")
add("solar_radiation", "太阳短波辐射日均值", "太阳能资源", "climate", "kWh/m²/day", (0, 12), "mean", "grid_bilinear_interp", "B+",
    "NASA POWER ALLSKY_SFC_SW_DWN（地表全天空短波辐射，kWh/m²/day）。")
add("wind_speed_10m", "10m平均风速", "10m风速", "climate", "m/s", (0, 40), "mean", "grid_bilinear_interp", "B+",
    "NASA POWER WS10M 10 米高度风速（m/s）。")
add("wind_flux_10m", "10m风功率通量(0.5ρv³)", "风能资源密度(理论)", "climate", "W/m²", (0, 10000), "mean", "formula_derived", "B",
    "物理公式：0.5 × ρ × v³（取标准空气密度 ρ=1.225 kg/m³，v 为 10m 风速 m/s）；仅表示理论风动能通量，不等于风场可发电功率。")

# ---------------- 6. 能源、电力、矿产 ----------------
add("power_capacity_total_mw", "发电总装机容量", "发电装机规模", "energy", "MW", (0, 1e7), "sum", "admin_pop_alloc", "A-",
    "省公报发电装机容量（万千瓦×10 换算为 MW）。格网下推为人口加权估算（质量 C），点位电厂容量另列 GPPD 记录口径。",
    factors={"万千瓦": 10.0, "亿千瓦": 100000.0, "兆瓦": 1.0, "MW": 1.0, "千瓦": 0.001, "kW": 0.001}, canonical_unit="MW")
add("power_capacity_wind_mw", "风电装机容量", "风电装机", "energy", "MW", (0, 5e6), "sum", "admin_area_alloc", "A-",
    factors={"万千瓦": 10.0, "亿千瓦": 100000.0, "MW": 1.0}, canonical_unit="MW")
add("power_capacity_solar_mw", "太阳能/光伏发电装机容量", "光伏装机", "energy", "MW", (0, 1e7), "sum", "admin_area_alloc", "A-",
    factors={"万千瓦": 10.0, "亿千瓦": 100000.0, "MW": 1.0}, canonical_unit="MW")
add("power_capacity_hydro_mw", "水电装机容量", "水电装机", "energy", "MW", (0, 5e6), "sum", "admin_area_alloc", "A-",
    factors={"万千瓦": 10.0, "亿千瓦": 100000.0, "MW": 1.0}, canonical_unit="MW")
add("electricity_generation", "发电量", "发电产出", "energy", "亿千瓦时", (0, 2e4), "sum", "admin_pop_alloc", "A-",
    "公报发电量（亿千瓦时）；注意“全部发电量”与“规模以上工业发电量”口径差异，逐条记录原词。",
    factors={"亿千瓦时": 1.0, "亿千瓦小时": 1.0, "万千瓦时": 1e-4, "万千瓦小时": 1e-4, "TWh": 10.0}, canonical_unit="亿千瓦时")
add("electricity_consumption", "全社会用电量", "全社会用电", "energy", "亿千瓦时", (0, 2e4), "sum", "admin_pop_alloc", "A-",
    factors={"亿千瓦时": 1.0, "万千瓦时": 1e-4}, canonical_unit="亿千瓦时")
add("coal_output", "原煤产量", "煤炭产出", "energy", "万吨", (0, 1e6), "sum", "admin_area_alloc", "A-",
    factors={"万吨": 1.0, "吨": 1e-4, "亿吨": 1e4}, canonical_unit="万吨")
add("crude_oil_output", "原油产量", "石油产出", "energy", "万吨", (0, 1e5), "sum", "admin_area_alloc", "A-",
    factors={"万吨": 1.0, "吨": 1e-4, "亿吨": 1e4}, canonical_unit="万吨")
add("natural_gas_output", "天然气产量", "天然气产出", "energy", "亿立方米", (0, 2e4), "sum", "admin_area_alloc", "A-",
    factors={"亿立方米": 1.0, "亿m³": 1.0, "万立方米": 1e-4}, canonical_unit="亿立方米")
add("energy_consumption_sce", "能源消费总量", "能源消费", "energy", "万吨标准煤", (0, 2e5), "sum", "admin_pop_alloc", "A",
    factors={"万吨标准煤": 1.0, "万吨标准煤tce": 1.0, "万吨标煤": 1.0}, canonical_unit="万吨标准煤")
add("energy_intensity_drop", "万元GDP能耗降幅", "能耗强度降幅", "energy", "%", (-20, 30), "mean", "admin_mean_inherit", "A-",
    "公报单位 GDP 能耗比上年降低百分比（%）；非能耗绝对强度，不与其他指标混算。")

add("gppd_plant_count", "收录电厂数(GPPD v1.3)", "库内电厂数", "energy", "座", (0, 5000), "sum", "point_in_hex_count", "B",
    "WRI GPPD v1.3.0（汇编主要截至 ~2019-2020）坐标落点计数。0 表示库内未收录（partial_inventory），不代表当地无新电厂。",
    factors={"座": 1.0, "个": 1.0}, canonical_unit="座", zero_kind="partial_inventory")
add("gppd_capacity_mw", "库内收录电厂装机容量", "库内电厂装机", "energy", "MW", (0, 5e6), "sum", "point_in_hex_sum", "B",
    "GPPD v1.3.0 收录电厂 capacity_mw 按坐标落点求和；未收录新建机组，非全口径实时装机。",
    factors={"MW": 1.0}, canonical_unit="MW", zero_kind="partial_inventory")
add("gppd_coal_mw", "库内燃煤电厂装机", "库内煤电装机", "energy", "MW", (0, 2e6), "sum", "point_in_hex_sum", "B",
    factors={"MW": 1.0}, canonical_unit="MW", zero_kind="partial_inventory")
add("gppd_hydro_mw", "库内水电厂装机", "库内水电装机", "energy", "MW", (0, 2e6), "sum", "point_in_hex_sum", "B",
    factors={"MW": 1.0}, canonical_unit="MW", zero_kind="partial_inventory")
add("gppd_wind_mw", "库内风电场装机", "库内风电装机", "energy", "MW", (0, 2e6), "sum", "point_in_hex_sum", "B",
    factors={"MW": 1.0}, canonical_unit="MW", zero_kind="partial_inventory")
add("gppd_solar_mw", "库内光伏电厂装机", "库内光伏装机", "energy", "MW", (0, 2e6), "sum", "point_in_hex_sum", "B",
    factors={"MW": 1.0}, canonical_unit="MW", zero_kind="partial_inventory")
add("gppd_nuclear_mw", "库内核电厂装机", "库内核电机组装机", "energy", "MW", (0, 5e5), "sum", "point_in_hex_sum", "B",
    factors={"MW": 1.0}, canonical_unit="MW", zero_kind="partial_inventory")
add("gppd_gas_mw", "库内天然气电厂装机", "库内气电装机", "energy", "MW", (0, 5e5), "sum", "point_in_hex_sum", "B",
    factors={"MW": 1.0}, canonical_unit="MW", zero_kind="partial_inventory")

add("mineral_coal_reserve", "煤炭查明/保有资源储量", "煤炭资源储量", "mineral", "亿吨", (0, 1e4), "sum", "admin_area_alloc", "A-",
    "自然资源部《中国矿产资源报告》储量表原值（查明/保有资源量口径按报告原词注明），不可与年产量相加。",
    factors={"亿吨": 1.0, "万吨": 1e-4}, canonical_unit="亿吨", zero_kind="null_if_missing")
add("mineral_iron_reserve", "铁矿资源储量(矿石量)", "铁矿资源储量", "mineral", "亿吨", (0, 1e4), "sum", "admin_area_alloc", "A-",
    factors={"亿吨": 1.0, "万吨": 1e-4}, canonical_unit="亿吨", zero_kind="null_if_missing")
add("mineral_copper_reserve", "铜矿资源储量(金属量)", "铜矿资源储量", "mineral", "万吨", (0, 1e5), "sum", "admin_area_alloc", "A-",
    factors={"万吨": 1.0, "金属万吨": 1.0, "吨": 1e-4}, canonical_unit="万吨", zero_kind="null_if_missing")
add("mineral_gold_reserve", "金矿资源储量(金属量)", "金矿资源储量", "mineral", "吨", (0, 1e5), "sum", "admin_area_alloc", "A-",
    factors={"吨": 1.0, "金属吨": 1.0}, canonical_unit="吨", zero_kind="null_if_missing")

# ---------------- 7. 交通、物流、港口、机场 ----------------
add("rail_length_km", "铁路线相交几何长度", "铁路网长度", "transport", "km", (0, 5000), "sum", "line_intersect_length", "B",
    "Overture/OSM 铁路线（subtype/class 为 rail/railway 段）与六边形相交几何长度；非国家铁路局营业里程统计口径。")
add("hsr_length_km", "高铁走廊铁路线长度", "高铁走廊长度", "transport", "km", (0, 2000), "sum", "line_intersect_length", "B-",
    "OSM/Overture 中 routes 关系名称含“高速铁路/高铁/客运专线”的铁路段与六边形相交长度；未命名走廊可能漏计，口径见方法说明。")
add("road_length_km", "公路网相交几何长度", "公路网长度", "transport", "km", (0, 20000), "sum", "line_intersect_length", "B",
    "Overture/OSM 机动车道路（motorway/trunk/primary/secondary/tertiary/unclassified/residential）与六边形相交几何长度。")
add("expressway_length_km", "高速公路主线几何长度", "高速主线长度", "transport", "km", (0, 3000), "sum", "line_intersect_length", "B",
    "Overture/OSM class=motorway（不含匝道 motorway_link）与六边形相交几何长度；非省交通厅收费里程口径。")
add("expressway_mileage_official", "高速公路通车里程(公报)", "高速营业里程", "transport", "公里", (0, 20000), "sum", "admin_area_alloc", "A",
    "省统计公报高速公路里程（公里/万公里），行政区官方统计口径。",
    factors={"公里": 1.0, "km": 1.0, "万公里": 1e4, "万千米": 1e4}, canonical_unit="公里")
add("road_density", "路网几何密度", "路网密度", "transport", "km/100km²", (0, 300), "mean", "formula_derived", "B",
    "公式：road_length_km ÷ 六边形陆域面积(km²) × 100。")
add("port_count", "主要港口点位数", "港口数量", "transport", "个", (0, 200), "sum", "point_in_hex_count", "B+",
    "Natural Earth 10m 主要港口点位坐标落点计数（主要制图港口口径）。",
    factors={"个": 1.0, "处": 1.0}, canonical_unit="个", zero_kind="partial_inventory")
add("port_cargo_tons", "港口货物吞吐量", "港口货运吞吐", "transport", "万吨", (0, 2e5), "sum", "point_in_hex_sum", "A-",
    "交通运输部全国港口货物、集装箱吞吐量表分港数值（万吨），按港口名称匹配 NE/OSM 港口坐标后坐标落点求和；未匹配港口列入省级统计表但不上图伪造点位。",
    factors={"万吨": 1.0, "吨": 1e-4, "亿吨": 1e4}, canonical_unit="万吨", zero_kind="true_if_matched")
add("port_container_teu", "港口集装箱吞吐量", "港口集装箱吞吐", "transport", "万TEU", (0, 1e4), "sum", "point_in_hex_sum", "A-",
    factors={"万TEU": 1.0, "万标准箱": 1.0, "万标箱": 1.0, "TEU": 1e-4}, canonical_unit="万TEU", zero_kind="true_if_matched")
add("airport_count", "通航运输机场数(公报匹配点)", "机场数量", "transport", "个", (0, 200), "sum", "point_in_hex_count", "A-",
    "民航局公报中列名的运输机场，匹配到 NE 机场(IATA/中文名)或 Overture 机场坐标后按坐标落点计数；匹配失败不画图。",
    factors={"个": 1.0}, canonical_unit="个", zero_kind="partial_inventory")
add("airport_passengers", "机场旅客吞吐量", "机场客流", "transport", "万人次", (0, 3e4), "sum", "point_in_hex_sum", "A",
    factors={"万人次": 1.0, "人次": 1e-4, "万人": 1.0}, canonical_unit="万人次")
add("airport_cargo_tons", "机场货邮吞吐量", "机场货邮", "transport", "万吨", (0, 1e4), "sum", "point_in_hex_sum", "A",
    factors={"万吨": 1.0, "吨": 1e-4}, canonical_unit="万吨")
add("freight_volume", "货运量", "货运规模", "transport", "万吨", (0, 5e6), "sum", "admin_pop_alloc", "A-",
    factors={"万吨": 1.0, "亿吨": 1e4, "吨": 1e-4}, canonical_unit="万吨")
add("freight_turnover", "货物周转量", "货物周转", "transport", "亿吨公里", (0, 1e5), "sum", "admin_pop_alloc", "A-",
    factors={"亿吨公里": 1.0, "亿吨·公里": 1.0, "万吨公里": 1e-4}, canonical_unit="亿吨公里")
add("passenger_volume", "客运量", "客运规模", "transport", "万人", (0, 5e5), "sum", "admin_pop_alloc", "A-",
    factors={"万人": 1.0, "亿人次": 1e4, "人": 1e-4, "亿人次": 1e4}, canonical_unit="万人")
add("vehicle_ownership", "民用汽车拥有量", "汽车保有量", "transport", "万辆", (0, 5000), "sum", "admin_pop_alloc", "A-",
    factors={"万辆": 1.0, "辆": 1e-4}, canonical_unit="万辆")

# ---------------- 8. 国家公园、保护地、旅游资源 ----------------
add("national_park_count", "国家公园相关记录数", "国家公园", "ecology", "个", (0, 50), "sum", "point_in_hex_count", "A-",
    "国家林草局首批 5 个国家公园名单记录；其格网值仅来自可核验保护地面/代表点位映射，面积按官方公布值展示。",
    factors={"个": 1.0}, canonical_unit="个", zero_kind="partial_inventory")
add("protected_area_count", "保护地图斑/点位记录数", "保护地记录", "ecology", "处", (0, 1000), "sum", "point_in_hex_count", "B",
    "Natural Earth parks_and_protected_lands 及 Overture/OSM 保护地要素计数（制图/众包保护地口径，非林草局保护区名录全量）。",
    factors={"处": 1.0, "个": 1.0}, canonical_unit="处", zero_kind="partial_inventory")
add("protected_area_km2", "保护地面相交面积", "保护地面积", "ecology", "km²", (0, 1e5), "sum", "polygon_intersect_area", "B",
    "保护地/国家公园面要素与六边形相交面积（km²）；不同数据源边界可能重叠，面积求和仅对单一来源图层计算。")
add("scenic_5a_count", "国家5A级景区数量", "5A级景区", "culture", "处", (0, 200), "sum", "admin_mean_inherit", "A-",
    "文旅部公布国家 5A 级景区名录计数（处）；省级为官方名录总数，格网层显示所在行政区名录计数空间继承（质量 C，非格网内景区精确位置），已坐标匹配景区点位另作图层展示。")
add("tourism_visitors", "接待游客总人次", "旅游人气", "culture", "万人次", (0, 3e5), "sum", "admin_pop_alloc", "B+",
    "省公报国内/国内外旅游接待总人次（口径按公报原注）", factors={"万人次": 1.0, "人次": 1e-4, "亿人次": 1e4}, canonical_unit="万人次")
add("tourism_revenue", "旅游总收入/总花费", "旅游产出", "culture", "亿元", (0, 3e4), "sum", "admin_pop_alloc", "B+",
    "省公报旅游总收入或旅游总花费（口径原词记录于 caliber_note，跨省比较需注意个别省份统计口径调整）。",
    factors={"亿元": 1.0, "万亿元": 1e4, "万元": 1e-4}, canonical_unit="亿元")

# ---------------- 9. 空气质量、生态、水土保持 ----------------
add("pm25_annual", "PM2.5年均浓度", "PM2.5浓度", "air_quality", "μg/m³", (0, 300), "mean", "point_in_hex_sum", "A-",
    "生态环境部公开空气质量报告中的 PM2.5 年均浓度（μg/m³）；城市监测值映射到代表监测城市点所在格或按监测城市点插值，图例注明覆盖城市口径（339城/168城）。",
    factors={"μg/m³": 1.0, "微克/立方米": 1.0}, canonical_unit="μg/m³")
add("air_quality_good_days_pct", "空气质量优良天数比例", "空气优良率", "air_quality", "%", (0, 100), "mean", "admin_mean_inherit", "A",
    "生态环境部空气质量状况中优良天数比例（%），统计城市范围按原文注明。")
add("pm10_annual", "PM10年均浓度", "PM10浓度", "air_quality", "μg/m³", (0, 500), "mean", "admin_mean_inherit", "A-")
add("surface_water_good_pct", "地表水Ⅰ-Ⅲ类断面比例", "地表水优良率", "water", "%", (0, 100), "mean", "admin_mean_inherit", "A",
    "国家地表水考核断面中Ⅰ-Ⅲ类水质断面比例（%）。")
add("soil_erosion_area_km2", "水土流失面积", "水土流失面积", "ecology", "km²", (0, 5e5), "sum", "admin_area_alloc", "A",
    "水利部《中国水土保持公报》水土流失面积（km² 或 万km² 换算），省域统计下推标 C。",
    factors={"km²": 1.0, "万km²": 1e4, "平方公里": 1.0}, canonical_unit="km²")
add("geohazard_events", "地质灾害发生次数", "地质灾害次数", "disaster", "起", (0, 1e5), "sum", "admin_pop_alloc", "A-",
    "自然资源部公报统计年度地质灾害发生起数（滑坡、崩塌、泥石流、地面塌陷等，按原文口径）。",
    factors={"起": 1.0, "处": 1.0, "次": 1.0}, canonical_unit="起")
add("geohazard_hazard_points", "地质灾害隐患点", "地灾隐患点", "disaster", "处", (0, 1e6), "sum", "admin_area_alloc", "A-",
    "自然灾害风险普查公报公布的地质灾害隐患点数量（处）。", factors={"处": 1.0, "个": 1.0}, canonical_unit="处")

# ---------------- 10. 灾害风险（地震、台风、洪涝、干旱、火灾） ----------------
add("eq_count_m5", "M≥5.0历史地震次数(1900-2025)", "历史强震次数", "disaster", "次", (0, 500), "sum", "point_in_hex_count", "A-",
    "USGS ComCat 1900–2025 M≥5.0 震中落格计数；格内无事件为真零（该目录时段阈值内无记录）。",
    factors={"次": 1.0}, canonical_unit="次", zero_kind="catalog_threshold_true_zero")
add("eq_max_mag", "目录内最大震级(M≥5样本)", "历史最大震级", "disaster", "级", (5.0, 10.5), "mean", "point_in_hex_count", "A-",
    "格内 M≥5.0 历史目录事件的最大震级（按原 magType 比较，注明非纯矩震级统一换算）；格内无事件时为 null（绝不用 0 表示无震！）",
    factors={"级": 1.0}, canonical_unit="级", zero_kind="null_if_no_event")
add("eq_energy_tj", "历史地震释放能量合计", "地震能量释放", "disaster", "TJ", (0, 1e11), "sum", "point_in_hex_sum", "A-",
    "公式：每次事件能量 E(J) = 10^(1.5×M + 4.8)（Gutenberg–Richter 经典经验关系），逐事件求和后换算为太焦耳 TJ（1 TJ = 10^12 J）。",
    factors={"TJ": 1.0}, canonical_unit="TJ", zero_kind="catalog_threshold_true_zero")
add("eq_count_m4_2000", "2000年以来M≥4.0地震次数", "中强震活动次数", "disaster", "次", (0, 5000), "sum", "point_in_hex_count", "B+",
    "USGS ComCat 2000–2025 M≥4.0 事件落格计数（震级下限降低带来目录完备性局限，在方法说明中列出）。",
    factors={"次": 1.0}, canonical_unit="次", zero_kind="catalog_threshold_true_zero")

add("typhoon_point_count", "台风路径轨迹点记录数", "台风轨迹点密度", "disaster", "点", (0, 1e4), "sum", "point_in_hex_count", "A",
    "IBTrACS 西北太平洋最佳路径观测点落在格内的数量（最佳路径通常每 6 小时一点，反映路径经过频度而非独立台风个数）。")
add("typhoon_storm_count", "影响热带气旋个数(50km缓冲去重)", "影响台风个数", "disaster", "个", (0, 500), "sum", "track_buffer_intersect", "A-",
    "对每场独立台风（SID 去重）路径线做 50 km 缓冲，凡与六边形相交者计 1 次；时间范围与风速机构字段在元数据注明。",
    factors={"个": 1.0, "次": 1.0}, canonical_unit="个", zero_kind="catalog_threshold_true_zero")
add("typhoon_max_wind_ms", "影响格内最大记录风速", "历史台风最大风速", "disaster", "m/s", (10, 120), "mean", "track_buffer_intersect", "A-",
    "相交于格（50km 缓冲）的台风路径点最大风速（采用 USA 风场字段优先，缺则用 CMA/JMA/原版风字段，字段来源逐点记录）×0.514444 m/s/knot；无记录为 null（不填 0）。",
    factors={"m/s": 1.0, "kt": 0.514444, "knot": 0.514444}, canonical_unit="m/s", zero_kind="null_if_no_event")

add("flood_direct_loss", "洪涝灾害直接经济损失", "洪涝经济损失", "disaster", "亿元", (0, 5000), "mean", "admin_mean_inherit", "A",
    "水利部水旱灾害防御公报分省洪涝灾害直接经济损失（亿元）；格网层为省域均值继承（质量 C，洪涝实际沿河分布）。",
    factors={"亿元": 1.0, "亿元": 1.0, "万元": 1e-4}, canonical_unit="亿元")
add("flood_affected_area", "洪涝灾害农作物受灾面积", "洪涝受灾面积", "disaster", "千公顷", (0, 1e4), "mean", "admin_mean_inherit", "A",
    factors={"千公顷": 1.0, "千公顷·次": 1.0, "万公顷": 10.0}, canonical_unit="千公顷")
add("drought_affected_area", "干旱灾害农作物受灾面积", "干旱受灾面积", "disaster", "千公顷", (0, 1e4), "mean", "admin_mean_inherit", "A",
    "水利部水旱灾害防御公报分省干旱农作物受灾面积（千公顷），省域继承标 C。",
    factors={"千公顷": 1.0, "万公顷": 10.0}, canonical_unit="千公顷")
add("forest_fire_count", "森林草原火灾次数", "森林火灾次数", "disaster", "起", (0, 5000), "mean", "admin_area_alloc", "A-",
    "林草部门/应急管理部公报森林火灾或森林草原火灾次数（口径原注）；省级统计下推标 C。",
    factors={"起": 1.0, "次": 1.0}, canonical_unit="起")
add("disaster_total_loss", "各类自然灾害直接经济损失(全国)", "自然灾害总损失", "disaster", "亿元", (0, 1e4), "sum", "admin_mean_inherit", "A",
    "应急管理部年度全国自然灾害基本情况直接经济损失（亿元），用于全国趋势曲线，不按省随意分摊。")
add("disaster_affected_pop", "各类自然灾害受灾人次(全国)", "自然灾害受灾人次", "disaster", "万人次", (0, 5e4), "sum", "admin_mean_inherit", "A",
    "应急管理部年度公报受灾人次（万人次）。")


# ---------------- 补充明确口径的官方指标（与既有指标分列，绝不混口径） ----------------
add("pop_census_official", "普查常住人口(公报)", "普查常住人口", "population", "万人", (0, 2e5), "sum", "admin_pop_alloc", "A",
    "人口普查公报分地区常住人口（人/万人换算），普查时点口径（如2020-11-01零时），区别于年度抽样推算常住人口与WorldPop栅格人口。",
    factors={"人": 1e-4, "万人": 1.0, "亿人": 1e4}, canonical_unit="万人")
add("edu_avg_years", "15岁及以上平均受教育年限", "平均受教育年限", "education", "年", (3, 20), "mean", "admin_mean_inherit", "A",
    "人口普查公报受教育情况表中的15岁及以上人口平均受教育年限（年）。", factors={"年": 1.0}, canonical_unit="年")
add("rail_mileage_official", "铁路营业里程(公报)", "铁路营业里程", "transport", "公里", (0, 1e5), "sum", "admin_area_alloc", "A",
    "省/国家铁路局公报铁路营业里程（公里/万公里换算），官方运营里程口径，区别于OSM几何相交长度。",
    factors={"公里": 1.0, "千米": 1.0, "km": 1.0, "万公里": 1e4, "万千米": 1e4}, canonical_unit="公里")
add("hsr_mileage_official", "高铁营业里程(公报)", "高铁营业里程", "transport", "公里", (0, 1e5), "sum", "admin_area_alloc", "A",
    "公报高速铁路营业里程（公里/万公里换算），官方运营口径。",
    factors={"公里": 1.0, "千米": 1.0, "km": 1.0, "万公里": 1e4}, canonical_unit="公里")
add("road_mileage_official", "公路通车里程(公报)", "公路通车里程", "transport", "公里", (0, 5e6), "sum", "admin_area_alloc", "A",
    "公报公路通车里程/公路线路里程（官方统计口径，区别于OSM道路几何长度）。",
    factors={"公里": 1.0, "千米": 1.0, "km": 1.0, "万公里": 1e4}, canonical_unit="公里")
add("civil_air_pax", "机场旅客吞吐量(公报口径)", "航空客流规模", "transport", "万人次", (0, 1e5), "sum", "admin_pop_alloc", "A",
    "公报/民航月度统计中的机场旅客吞吐量（万人次），行政区或全国/大区域口径，非单一机场。",
    factors={"万人次": 1.0, "人次": 1e-4, "万人": 1.0}, canonical_unit="万人次")
add("civil_air_cargo", "机场货邮吞吐量(公报口径)", "航空货邮规模", "transport", "万吨", (0, 2e4), "sum", "admin_area_alloc", "A",
    "公报/民航统计中的货邮吞吐量（万吨），非航空承运货邮运输量。",
    factors={"万吨": 1.0, "吨": 1e-4}, canonical_unit="万吨")
add("aviation_pax_transport", "民航旅客运输量(承运)", "民航承运客流", "transport", "万人", (0, 2e5), "sum", "admin_pop_alloc", "A",
    "民航承运人旅客运输量（万人），与机场旅客吞吐量口径不同，分列展示。",
    factors={"万人": 1.0, "亿人": 1e4, "万人次": 1.0}, canonical_unit="万人")
add("port_cargo_prov_sum", "分省港口货物吞吐量合计", "省域港口吞吐", "transport", "万吨", (0, 3e5), "sum", "admin_area_alloc", "A",
    "交通运输部港口吞吐量表分省“XX合计”行货物吞吐量自年初累计（万吨），含沿海/内河按原表口径。",
    factors={"万吨": 1.0, "吨": 1e-4, "亿吨": 1e4}, canonical_unit="万吨")
add("port_teu_prov_sum", "分省港口集装箱吞吐量合计", "省域集装箱吞吐", "transport", "万TEU", (0, 1e4), "sum", "admin_area_alloc", "A",
    "交通运输部港口吞吐量表分省“XX合计”行集装箱吞吐量自年初累计（万TEU）。",
    factors={"万TEU": 1.0, "万标箱": 1.0}, canonical_unit="万TEU")
add("steel_output", "钢材产量", "钢材产出", "industry", "万吨", (0, 2e5), "sum", "admin_area_alloc", "A-",
    "公报钢材产量（规模以上工业口径按原文）。", factors={"万吨": 1.0, "吨": 1e-4}, canonical_unit="万吨")
add("cement_output", "水泥产量", "水泥产出", "industry", "万吨", (0, 5e5), "sum", "admin_area_alloc", "A-",
    factors={"万吨": 1.0, "吨": 1e-4}, canonical_unit="万吨")
add("auto_output", "汽车产量", "汽车产出", "industry", "万辆", (0, 1e4), "sum", "admin_area_alloc", "A-",
    factors={"万辆": 1.0, "辆": 1e-4}, canonical_unit="万辆")
add("township_count_official", "乡镇街道区划单位数", "乡级区划数", "population", "个", (0, 1e5), "sum", "admin_area_alloc", "A",
    "民政部民政统计数据中乡级行政区划单位数（镇、乡、街道合计或分项口径按原表），用于说明乡镇层级官方基数。",
    factors={"个": 1.0}, canonical_unit="个")
add("nature_reserve_area_official", "国家级自然保护区名录面积", "国家级保护区面积", "ecology", "km²", (0, 1e5), "sum", "admin_area_alloc", "A",
    "国家林草局分省国家级自然保护区名录“总面积”合计（公顷×0.01换算为km²）；与遥感相交面积口径分列。",
    factors={"公顷": 0.01, "km²": 1.0}, canonical_unit="km²")
add("nature_reserve_official_count", "国家级自然保护区名录个数", "国家级保护区个数", "ecology", "处", (0, 1000), "sum", "admin_area_alloc", "A",
    "国家林草局公布名录中列示的国家级自然保护区个数（已下载名录省份口径）。",
    factors={"处": 1.0, "个": 1.0}, canonical_unit="处")


def gen_composites():
    log_t = lambda scale, ref: {"type": "log1p", "scale": scale, "ref": ref}
    lin_t = lambda ref, vmin=0.0: {"type": "linear", "min": vmin, "ref": ref}
    return {
        "version": "1.0.0",
        "scale_normalization": {
            "linear_formula": "N(x) = clip(100 * (x - min) / (ref - min), 0, 100)",
            "log1p_formula": "N(x) = clip(100 * ln(1 + x/scale) / ln(1 + ref/scale), 0, 100)",
            "description": "固定锚点归一化到 0–100（scale/ref 为公开常数，不随缩放或当前视图重算，保证同一数值在不同时间/视图下得分一致）",
        },
        "missing_policy": {
            "rule": "成分值为 null（缺失/不可比/无记录极值）时绝不按 0 代入公式；仅使用非 null 成分按 Σ(w_i*N_i)/Σ(w_i_非空) 重归一化。若可用权重占初始总权重比例 completeness < 0.5，则综合指标值输出为 null。",
            "quality_note": "综合指标质量等级取组成成分最低等级与映射方式等级的综合；包含省域均值继承成分时综合指标额外标注 'contains_admin_inherited'。",
        },
        "composites": [
            {
                "id": "civ_economy",
                "name_zh": "经济产出能力指数",
                "civ_name": "经济产出",
                "description": "综合地区生产总值、人均GDP、消费与财政收入的标准化指数（仅作空间相对参考，非国家统计指标）。",
                "components": [
                    {"indicator": "gdp", "weight": 0.45, "transform": log_t(500, 100000), "weight_reason": "经济总量核心规模"},
                    {"indicator": "gdp_per_capita", "weight": 0.20, "transform": lin_t(200000), "weight_reason": "人均产出效率"},
                    {"indicator": "retail_sales", "weight": 0.20, "transform": log_t(100, 80000), "weight_reason": "消费市场规模"},
                    {"indicator": "fiscal_revenue", "weight": 0.15, "transform": log_t(50, 20000), "weight_reason": "财政汲取能力"},
                ],
                "formula_text": "S = Σw_i·N_i / Σw_i(非空)，权重：GDP 45% (log1p, scale=500亿元, ref=10万亿元)、人均GDP 20% (0→20万元线性)、社零 20% (log1p, scale=100, ref=80000亿元)、财政收入 15% (log1p, scale=50, ref=20000亿元)；可用权重不足50%时结果为空。",
            },
            {
                "id": "civ_population",
                "name_zh": "人口规模与城镇化指数",
                "civ_name": "人口活力",
                "description": "衡量人口与就业规模及城镇化水平（非官方指数）。",
                "components": [
                    {"indicator": "pop_total", "weight": 0.55, "transform": log_t(1, 1500), "weight_reason": "人口规模"},
                    {"indicator": "employment_total", "weight": 0.20, "transform": log_t(1, 800), "weight_reason": "劳动就业体量（缺则不计权重）"},
                    {"indicator": "urbanization_rate", "weight": 0.25, "transform": lin_t(95), "weight_reason": "城镇化水平"},
                ],
                "formula_text": "S = Σw_i·N_i / Σw_i(非空)：格网人口(万人) 55% [N=100·ln(1+pop/1)/ln(1+1500)]、就业(万人) 20% [scale=1, ref=800]、城镇化率(%) 25% [0→95%线性]。",
            },
            {
                "id": "civ_science",
                "name_zh": "科研与教育能力指数",
                "civ_name": "科研能力",
                "description": "由高校数量、在校大学生规模、R&D 经费/强度与受大学教育人口占比构成（仅科技教育维度，非虚构“文化值”）。",
                "components": [
                    {"indicator": "university_count", "weight": 0.25, "transform": log_t(1, 300), "weight_reason": "高校机构集聚"},
                    {"indicator": "higher_ed_students", "weight": 0.25, "transform": log_t(1, 250), "weight_reason": "高等教育人才规模"},
                    {"indicator": "rd_expenditure", "weight": 0.20, "transform": log_t(5, 5000), "weight_reason": "科研经费投入"},
                    {"indicator": "rd_intensity", "weight": 0.15, "transform": lin_t(7.0), "weight_reason": "科研投入强度"},
                    {"indicator": "edu_college_per_100k", "weight": 0.15, "transform": lin_t(50000), "weight_reason": "人口大学文化程度比例"},
                ],
                "formula_text": "权重：高校数 25% (log1p, scale=1所, ref=300所)、高校在校生 25% (log1p, scale=1万人, ref=250万人)、R&D经费 20% (log1p, scale=5, ref=5000亿元)、R&D强度 15% (0→7%线性)、每10万人大学文化程度人口 15% (0→50000人线性)；缺失成分不填0。",
            },
            {
                "id": "civ_energy",
                "name_zh": "能源生产能力指数",
                "civ_name": "能源能力",
                "description": "综合发电装机、发电产出、库内记录电厂容量及化石能源基础产出（不包含未公开电厂资产）。",
                "components": [
                    {"indicator": "power_capacity_total_mw", "weight": 0.25, "transform": log_t(500, 300000), "weight_reason": "总发电装机规模"},
                    {"indicator": "electricity_generation", "weight": 0.25, "transform": log_t(20, 8000), "weight_reason": "发电量产出"},
                    {"indicator": "gppd_capacity_mw", "weight": 0.20, "transform": log_t(100, 200000), "weight_reason": "真实坐标电厂装机点聚合"},
                    {"indicator": "power_capacity_wind_mw", "weight": 0.10, "transform": log_t(50, 100000), "weight_reason": "风电装机"},
                    {"indicator": "power_capacity_solar_mw", "weight": 0.10, "transform": log_t(50, 100000), "weight_reason": "光伏装机"},
                    {"indicator": "coal_output", "weight": 0.10, "transform": log_t(100, 150000), "weight_reason": "原煤基础能源产出"},
                ],
                "formula_text": "权重：总装机 25% (log1p, scale=500MW, ref=30万MW)、发电量 25% (log1p, scale=20, ref=8000亿千瓦时)、库内电厂装机点聚合 20% (log1p, scale=100MW, ref=20万MW)、风电装机 10%、光伏装机 10%、原煤产量 10%。部分省份新能源装机缺失时不填0而重归一化。",
            },
            {
                "id": "civ_agriculture",
                "name_zh": "农业粮食生产能力指数",
                "civ_name": "农业能力",
                "description": "由粮食产量、耕地面积（遥感口径）、粮食单产与肉类产量构成。",
                "components": [
                    {"indicator": "grain_output", "weight": 0.40, "transform": log_t(10, 8000), "weight_reason": "粮食总产量"},
                    {"indicator": "cropland_area_km2", "weight": 0.30, "transform": log_t(10, 50000), "weight_reason": "遥感耕地基础"},
                    {"indicator": "grain_yield_per_ha", "weight": 0.15, "transform": lin_t(9000), "weight_reason": "单位面积产出效率"},
                    {"indicator": "meat_output", "weight": 0.15, "transform": log_t(5, 500), "weight_reason": "畜牧产出"},
                ],
                "formula_text": "权重：粮食产量 40% (log1p, scale=10, ref=8000万吨)、ESA耕地面积 30% (log1p, scale=10, ref=50000km²)、粮食单产 15% (0→9000公斤/公顷线性)、肉类产量 15% (log1p, scale=5, ref=500万吨)。",
            },
            {
                "id": "civ_transport",
                "name_zh": "综合交通能力指数",
                "civ_name": "交通能力",
                "description": "由铁路与高铁走廊几何长度、高速/公路网长度、机场与港口真实吞吐记录聚合计算。",
                "components": [
                    {"indicator": "rail_length_km", "weight": 0.25, "transform": log_t(10, 1500), "weight_reason": "铁路网络密度"},
                    {"indicator": "expressway_length_km", "weight": 0.25, "transform": log_t(5, 800), "weight_reason": "高速公路网络"},
                    {"indicator": "road_length_km", "weight": 0.20, "transform": log_t(20, 6000), "weight_reason": "整体公路可达性"},
                    {"indicator": "airport_passengers", "weight": 0.15, "transform": log_t(10, 5000), "weight_reason": "航空枢纽客流"},
                    {"indicator": "port_cargo_tons", "weight": 0.15, "transform": log_t(50, 50000), "weight_reason": "港口货运吞吐"},
                ],
                "formula_text": "权重：铁路几何长度 25% (log1p, scale=10, ref=1500km)、高速主线几何长度 25% (log1p, scale=5, ref=800km)、公路网几何长度 20% (log1p, scale=20, ref=6000km)、格内机场旅客吞吐 15% (log1p, scale=10, ref=5000万人次)、格内港口货物吞吐 15% (log1p, scale=50, ref=50000万吨)。",
            },
            {
                "id": "civ_culture",
                "name_zh": "自然保护与文化资源指数",
                "civ_name": "自然与文化资源",
                "description": "结合保护地面积、林草覆盖、5A 景区名录与旅游接待（旅游收入/人次为公报口径）。",
                "components": [
                    {"indicator": "protected_area_km2", "weight": 0.30, "transform": log_t(5, 10000), "weight_reason": "保护地空间规模"},
                    {"indicator": "forest_share", "weight": 0.20, "transform": lin_t(85), "weight_reason": "森林景观本底"},
                    {"indicator": "scenic_5a_count", "weight": 0.25, "transform": log_t(1, 40), "weight_reason": "顶级旅游景区名录"},
                    {"indicator": "tourism_visitors", "weight": 0.25, "transform": log_t(100, 120000), "weight_reason": "旅游接待规模"},
                ],
                "formula_text": "权重：保护地相交面积 30% (log1p, scale=5, ref=10000km²)、树覆盖占比 20% (0→85%线性)、5A级景区名录数 25% (log1p, scale=1, ref=40处)、旅游接待人次 25% (log1p, scale=100, ref=120000万人次)。",
            },
            {
                "id": "civ_disaster_risk",
                "name_zh": "多灾种背景风险参考指数",
                "civ_name": "灾害背景风险",
                "description": "基于历史强震能量释放、影响台风个数、陡坡面积占比及省域洪涝/干旱灾情指标的综合背景参考（非精算保险风险或未来预测概率）。",
                "components": [
                    {"indicator": "eq_energy_tj", "weight": 0.25, "transform": log_t(1, 1e7), "weight_reason": "历史强震能量释放规模"},
                    {"indicator": "typhoon_storm_count", "weight": 0.25, "transform": lin_t(40), "weight_reason": "历史影响台风频次（50km缓冲去重）"},
                    {"indicator": "slope_gt25_share", "weight": 0.20, "transform": lin_t(80), "weight_reason": "陡坡地形孕灾背景"},
                    {"indicator": "flood_direct_loss", "weight": 0.15, "transform": log_t(5, 1500), "weight_reason": "省域洪涝损失参考"},
                    {"indicator": "drought_affected_area", "weight": 0.15, "transform": log_t(10, 3000), "weight_reason": "省域干旱受灾参考"},
                ],
                "formula_text": "权重：强震能量释放 25% (log1p, scale=1, ref=1e7 TJ)、影响台风个数 25% (0→40个线性)、坡度>25°占比 20% (0→80%线性)、省洪涝直接损失 15% (log1p, scale=5, ref=1500亿元)、省干旱受灾面积 15% (log1p, scale=10, ref=3000千公顷)。",
            },
        ],
    }


def main():
    indicators_doc = {
        "version": "1.0.0",
        "missing_policy": "缺失、不可比或未收录且无证据的数值一律存为 null；严禁用 0 填充缺失。仅当指标在完整名录或明确阈值目录下具有'真零'语义时（zero_policy=true_inventory_zero 或 catalog_threshold_true_zero）才可为真实 0。",
        "mapping_methods": MAPPING_METHODS,
        "indicators": INDICATORS,
    }
    ids = [x["id"] for x in INDICATORS]
    assert len(ids) == len(set(ids)), "duplicate indicator ids"
    comp = gen_composites()
    for c in comp["composites"]:
        wsum = round(sum(x["weight"] for x in c["components"]), 6)
        assert abs(wsum - 1.0) < 1e-6, f"{c['id']} weights sum to {wsum}"
        for x in c["components"]:
            assert x["indicator"] in ids, f"unknown indicator {x['indicator']}"

    (ROOT / "config" / "indicators.yaml").write_text(
        yaml.safe_dump(indicators_doc, allow_unicode=True, sort_keys=False, width=120), encoding="utf-8"
    )
    (ROOT / "config" / "composites.json").write_text(
        json.dumps(comp, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Generated {len(INDICATORS)} indicators and {len(comp['composites'])} composites.")


if __name__ == "__main__":
    main()
