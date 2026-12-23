# 数据字典（自动生成自 `config/indicators.yaml` 与 `config/composites.json`）

本文件由 `scripts/generate_docs.py` 直接读取配置生成，与运行时界面“数据字典”同源。共 **190 个基础/派生/映射指标** 与 **8 个综合指标**，另有 8 个 `<综合指标>__completeness` 可用权重完整度字段。

## 1. 通用地理、编码与单位约定

- **空间参考**：数据库存储边界为 WGS84 经纬度（EPSG:4326，源 Overture/OSM/NE）或 CGCS2000；面积/长度计算与前端显示统一使用 **CGCS2000 Albers 等积圆锥投影**（`lon_0=105, lat_1=25, lat_2=47, lat_0=35, a=6378137, rf=298.257222101, units=m`）。前端所有 GeoJSON 矢量图层与六边形中心 `(cx, cy)` 及山体阴影 PNG 均为该 Albers 米坐标（带 `coord_crs` 字段声明），地理坐标经纬度另列于格属性 `lon, lat`。

- **统一区划编码**：采用民政部 6 位行政区划代码（字符串 `adcode`，如 `110000` 北京市、`440000` 广东省、`710000` 台湾省、`810000` 香港特别行政区、`820000` 澳门特别行政区）。`admin_master` 3,213 个唯一码（34 省、333 地、2,846 县）；`admin_county` 为 2,850 个县级等价视图（额外含 4 个直筒子市 `441900` 东莞、`442000` 中山、`460400` 儋州、`620200` 嘉峪关，标 `is_county_equiv=True`）。省直辖县级行政区划代码含 `90`（如湖北 `4290xx`、海南 `4690xx`），其 `prefecture_code` 为空。

- **缺失值铁律**：缺失、估算、不可比、未披露或无来源数据一律存为 `NaN`（Python/Parquet）或字面 `null`（JSON），界面显示 `—`，CSV 导出为空字符串（附独立数据年份列，绝不输出 0）。前端所有 JSON 以 `allow_nan=False` 序列化，QA 强制断言无 `NaN/Infinity`。

- **格网指标存储精度**：Parquet 保留完整双精度浮点原值；前端块 JSON 为紧凑体积对非整数浮点保留 4 位有效数字（整数原值保留整型），QA 已验证该舍入导致的综合分重算最大绝对误差 <0.02 分。

## 2. `zero_policy` 零值策略定义

| zero_policy | 含义 |
| --- | --- |
| catalog_threshold_true_zero | 目录阈值下真零（如 M≥5 地震能量在目录完备期无 M≥5 事件为 0；台风 50km 轨迹计数 0 表示无轨迹进入该缓冲） |
| null_if_missing | 缺失或未披露必须保留 null，严禁以 0 代替（QA 断言零值出现数为 0） |
| null_if_no_event | 无事件/极值指标（最大震级、台风最大风速）无记录时为 null，绝不填 0（QA 断言非空最小值≥阈值） |
| partial_inventory | 部分覆盖众包名录（OSM POI/电厂/保护地等）中的计数 0：表示已收录要素在该格未命中，不能解读为真实世界绝对没有该设施 |
| true_if_inventory_zero | 完整官方名录下真实计数为 0（例如教育部高校名单内无高校的地级行政区），区别于缺失 |
| true_if_matched | 仅对已匹配真实坐标的对象累加：未匹配对象不在格中累加（非该格真实为0，口径见说明） |
| true_if_measured | 空间测量或栅格/线面几何直接计算：无要素经过的真实几何长度为 0 即真 0；但无有效像元/陆域时仍为 null |
| true_inventory_zero | 同完整名录真零（有清单才为 0） |

## 3. 空间映射方法总表

| 映射方式标识 | 规则说明 |
| --- | --- |
| raster_zonal_sum | 栅格分区求和（像元值直接求和到六边形，归属按像元中心或面积权重） |
| raster_zonal_mean | 栅格分区均值/分类面积占比（六边形内有效像元平均或类别像元数占比） |
| point_in_hex_sum | 坐标落点求和（真实经纬度点位落在六边形内，数值字段累加） |
| point_in_hex_count | 坐标落点计数（真实经纬度点位落在六边形内计数；完整名录内 0 为真零，部分覆盖库需结合口径说明） |
| point_admin_rep | 行政区代表点落点（原数据仅给城市/行政区名称，取其行政区几何代表点坐标，同城多单位聚合于该代表点所在格） |
| line_intersect_length | 线面几何相交长度（线要素与六边形投影相交长度求和） |
| polygon_intersect_area | 面要素几何相交面积（面要素与六边形相交面积求和/占陆域面积比） |
| track_buffer_intersect | 轨迹缓冲相交（轨迹点或轨迹线按给定半径缓冲，与六边形相交独立事件去重计数/极值） |
| grid_bilinear_interp | 源网格双线性插值（NASA POWER 0.625°×0.5°网格双线性插值到六边形中心；值为源格网估算插值） |
| formula_derived | 由同层级基础字段按公开公式计算（分子分母均非空且分母≠0时计算，否则为 null） |
| admin_mean_inherit | 行政区统计均值空间继承（非格网实测：该格取其所属行政区统计均值/比率；格内空间差异未知，质量等级 C） |
| admin_pop_alloc | 行政区总量按人口权重分摊：先按格中心归属链（精确县面→精确省面→25km内近岸最近省）与“县官方值→地官方值→省官方值”选定来源行政区；分母优先采用该来源行政区多边形内 WorldPop 2020 人口分区求和总量 P_admin（同模型口径），格值 V_h = V_admin × (Pop_WP(h) / P_admin)。人口为 null 的格保留 null 不抢占他人份额；查不到行政区人口总量时回退用组内非空人口权重和作分母（组内守恒）。结果标 C 估算。 |
| admin_area_alloc | 行政区总量按六边形陆域面积加权下推（公式 V_h = V_admin × land_h / Σland_admin；质量等级 C，估算分配） |
| admin_cropland_alloc | 行政区农业总量按 ESA 耕地像元面积加权下推（公式 V_h = V_admin × cropland_h / Σcropland_admin；质量等级 C，估算分配） |
| polygon_rep_point_count | 面代表点落点计数（多边形取其内部代表点 representative_point 落入六边形计数，每个面只计 1 次，避免跨格重复计数） |
| mixed_point_or_rep_count | 混合点/面代表点落点计数（点要素按真实坐标落点，面要素取代表点落点，每条源记录计 1 次） |
| point_in_hex_max | 坐标点落格属性最大值聚合：格内有事件点时取最大属性值；格内无事件点保留 NaN（导出 null），绝不填 0 |
| cropland_share_x_land_area | 陆域内耕地像元占比 × 六边形陆域面积（km²）：crop_area = cropland_share% × land_area_km2 |
| native_grid_interp | NASA POWER 原生格点散点线性插值（scipy LinearNDInterpolator，辐射参数原生 1.0°、温风湿原生 0.625°×0.5°）+ 凸包外最近邻回退 |

## 4. 全部指标字典（按主题排序）


### 主题 `agriculture`（7 项）

| ID | 中文名 | 文明风标签 | 单位 | 有效范围 | 格网映射 | 零值策略 | 参考等级 | 统计口径与限制说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `grain_output` | 粮食产量 | 粮食产出 | 万吨 | 0 ~ 200000.0 | admin_cropland_alloc | true_if_measured | A- | 全年粮食总产量（万吨，夏粮+秋粮等全口径）；格网按 ESA 耕地像元面积权重从行政区下推，标质量 C。 |
| `grain_sown_area` | 粮食播种面积 | 粮食播种面积 | 千公顷 | 0 ~ 300000.0 | admin_cropland_alloc | true_if_measured | A- | 载体：央广网浙江频道刊发浙江日报全文公报；标准单位 千公顷（canonical_unit=千公顷），单位换算见 unit_factors；映射 admin_cropland_alloc（行政区农业总量按 ESA 耕地像元面积加权下推（公式 V_h = V_admin × cropland_h / Σcro），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `grain_yield_per_ha` | 粮食单位面积产量 | 粮食单产 | 公斤/公顷 | 0 ~ 20000 | formula_derived | true_if_measured | A- | 公式：(粮食产量万吨 × 10^7 公斤/万吨) ÷ (粮食播种面积千公顷 × 10^3 公顷/千公顷)，或公报直接公布的公斤/公顷值。 |
| `meat_output` | 肉类总产量 | 肉类产出 | 万吨 | 0 ~ 30000 | admin_cropland_alloc | true_if_measured | B+ | 公报猪牛羊禽肉或肉类总产量（口径原注）。 |
| `aquatic_output` | 水产品产量 | 水产产出 | 万吨 | 0 ~ 10000.0 | admin_cropland_alloc | true_if_measured | B+ | 载体：央广网浙江频道刊发浙江日报全文公报；标准单位 万吨（canonical_unit=万吨），单位换算见 unit_factors；映射 admin_cropland_alloc（行政区农业总量按 ESA 耕地像元面积加权下推（公式 V_h = V_admin × cropland_h / Σcro），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `cropland_share` | 耕地占比(ESA 10m) | 耕地比例 | % | 0 ~ 100 | raster_zonal_mean | true_if_measured | A- | ESA WorldCover 2021 v200 class 40（Cropland）在六边形有效像元中的占比（%），非三调耕地保有量口径。 |
| `cropland_area_km2` | 耕地面积(ESA格网) | 格网耕地面积 | km² | 0 ~ 100000.0 | cropland_share_x_land_area | true_if_measured | A- | 公式：cropland_share(%) ÷ 100 × 六边形陆域面积(km²)。 |

### 主题 `air_quality`（3 项）

| ID | 中文名 | 文明风标签 | 单位 | 有效范围 | 格网映射 | 零值策略 | 参考等级 | 统计口径与限制说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `pm25_annual` | PM2.5年均浓度 | PM2.5浓度 | μg/m³ | 0 ~ 300 | admin_mean_inherit | null_if_missing | C | 格网为省级统计公报 PM2.5 年均浓度均值继承（仅部分省份公报披露，未披露省份为 null）；生态环境部月报仅披露前/后20城市名单与重点区域均值，无全量城市机读年均浓度表，未拼凑填充。 |
| `air_quality_good_days_pct` | 空气质量优良天数比例 | 空气优良率 | % | 0 ~ 100 | admin_mean_inherit | true_if_measured | A | 生态环境部空气质量状况中优良天数比例（%），统计城市范围按原文注明。 |
| `pm10_annual` | PM10年均浓度 | PM10浓度 | μg/m³ | 0 ~ 500 | admin_mean_inherit | true_if_measured | A- | PM10年均浓度（官方公报/公开表机读覆盖不足）；当前未获取到可机读且无口径冲突的省级/地级原文值，格网与表中保留 null（空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0），单位 μg/m³，映射 admin_mean_inherit。 |

### 主题 `climate`（5 项）

| ID | 中文名 | 文明风标签 | 单位 | 有效范围 | 格网映射 | 零值策略 | 参考等级 | 统计口径与限制说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `temp_annual` | 年平均气温(再分析) | 年平均气温 | °C | -35 ~ 35 | native_grid_interp | true_if_measured | B+ | NASA POWER MERRA-2/GEOS T2M 0.625°×0.5°格网双线性插值；源格网均值非气象站观测。 |
| `precip_annual` | 年降水量(再分析) | 年降水量 | mm | 0 ~ 6000 | native_grid_interp | true_if_measured | B+ | 公式：Σ_m (PRECTOTCORR 月平均 mm/day × 当月天数) 得年降水 mm，再做格网双线性插值；非地面雨量站实测。 |
| `solar_radiation` | 太阳短波辐射日均值 | 太阳能资源 | kWh/m²/day | 0 ~ 12 | native_grid_interp | true_if_measured | B+ | NASA POWER ALLSKY_SFC_SW_DWN（地表全天空短波辐射，kWh/m²/day）。 |
| `wind_speed_10m` | 10m平均风速 | 10m风速 | m/s | 0 ~ 40 | native_grid_interp | true_if_measured | B+ | NASA POWER WS10M 10 米高度风速（m/s）。 |
| `wind_flux_10m` | 10m风功率通量(0.5ρv³) | 风能资源密度(理论) | W/m² | 0 ~ 10000 | formula_derived | true_if_measured | B | 基于 NASA POWER 2001–2024 年 10m 年均风速 v (m/s) 的风功率密度近似估算：P = 0.5 × 1.225 × v³ (W/m²)。未含风速分布形状（Weibull）湍流修正，仅用于空间相对比较。 |

### 主题 `culture`（7 项）

| ID | 中文名 | 文明风标签 | 单位 | 有效范围 | 格网映射 | 零值策略 | 参考等级 | 统计口径与限制说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `scenic_5a_count` | 国家5A级景区数量 | 5A级景区 | 处 | 0 ~ 200 | admin_mean_inherit | true_if_measured | A- | 文旅部公布国家 5A 级景区名录计数（处）；省级为官方名录总数，格网层显示所在行政区名录计数空间继承（质量 C，非格网内景区精确位置），已坐标匹配景区点位另作图层展示。 |
| `tourism_visitors` | 接待游客总人次 | 旅游人气 | 万人次 | 0 ~ 5000000 | admin_pop_alloc | true_if_measured | B+ | 省公报国内/国内外旅游接待总人次（口径按公报原注） |
| `tourism_revenue` | 旅游总收入/总花费 | 旅游产出 | 亿元 | 0 ~ 200000 | admin_pop_alloc | true_if_measured | B+ | 省公报旅游总收入或旅游总花费（口径原词记录于 caliber_note，跨省比较需注意个别省份统计口径调整）。 |
| `national_scenic_area_km2` | 国家级风景名胜区名录面积 | 国家级风景名胜区面积 | km² | 0 ~ 100000.0 | admin_area_alloc | null_if_missing | A | 国家林草局分省国家级风景名胜区名录总面积（公顷×0.01换算km²），按名录公布省份汇总。 |
| `national_scenic_spot_count` | 国家级风景名胜区名录个数 | 国家级风景名胜区个数 | 处 | 0 ~ 1000 | admin_area_alloc | null_if_missing | A | 国家林草局分省国家级风景名胜区名录个数（已获取官方名录省份口径）。 |
| `cultural_heritage_poi_count` | 文博与历史遗产POI数 | 文化遗产POI | 处 | 0 ~ 20000 | point_in_hex_count | partial_inventory | B | Overture places taxonomy.primary 属于 historic_site/monument/museum/history_museum/art_museum/science_museum 的真实坐标 POI 落点计数（众包 POI 口径，非文物局登记文物点全量）。 |
| `leisure_tourism_poi_count` | 休闲旅游类POI数 | 旅游休闲POI | 处 | 0 ~ 20000 | point_in_hex_count | partial_inventory | B | Overture places taxonomy.primary 属于 resort/amusement_park/hiking_trail 的 POI 坐标落点计数（旅游休闲设施兴趣点口径）。 |

### 主题 `disaster`（17 项）

| ID | 中文名 | 文明风标签 | 单位 | 有效范围 | 格网映射 | 零值策略 | 参考等级 | 统计口径与限制说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `geohazard_events` | 地质灾害发生次数 | 地质灾害次数 | 起 | 0 ~ 100000.0 | admin_pop_alloc | true_if_measured | A- | 自然资源部公报统计年度地质灾害发生起数（滑坡、崩塌、泥石流、地面塌陷等，按原文口径）。 |
| `geohazard_hazard_points` | 地质灾害隐患点 | 地灾隐患点 | 处 | 0 ~ 1000000.0 | admin_area_alloc | true_if_measured | A- | 自然灾害风险普查公报公布的地质灾害隐患点数量（处）。 |
| `eq_count_m5` | M≥5.0历史地震次数(1900-2025) | 历史强震次数 | 次 | 0 ~ 500 | point_in_hex_count | catalog_threshold_true_zero | A- | USGS ComCat 1900–2025 M≥5.0 震中落格计数；格内无事件为真零（该目录时段阈值内无记录）。 |
| `eq_max_mag` | 目录内最大震级(M≥5样本) | 历史最大震级 | 级 | 5.0 ~ 10.5 | point_in_hex_max | null_if_no_event | A- | 格内 M≥5.0 历史目录事件的最大震级（按原 magType 比较，注明非纯矩震级统一换算）；格内无事件时为 null（绝不用 0 表示无震！） |
| `eq_energy_tj` | 历史地震释放能量合计 | 地震能量释放 | TJ | 0 ~ 100000000000.0 | point_in_hex_sum | catalog_threshold_true_zero | A- | 公式：每次事件能量 E(J) = 10^(1.5×M + 4.8)（Gutenberg–Richter 经典经验关系），逐事件求和后换算为太焦耳 TJ（1 TJ = 10^12 J）。 |
| `eq_count_m4_2000` | 2000年以来M≥4.0地震次数 | 中强震活动次数 | 次 | 0 ~ 5000 | point_in_hex_count | catalog_threshold_true_zero | B+ | USGS ComCat 2000–2025 M≥4.0 事件落格计数（震级下限降低带来目录完备性局限，在方法说明中列出）。 |
| `typhoon_point_count` | 台风路径轨迹点记录数 | 台风轨迹点密度 | 点 | 0 ~ 10000.0 | point_in_hex_count | true_if_measured | A | IBTrACS 西北太平洋最佳路径观测点落在格内的数量（最佳路径通常每 6 小时一点，反映路径经过频度而非独立台风个数）。 |
| `typhoon_storm_count` | 影响热带气旋个数(50km缓冲去重) | 影响台风个数 | 个 | 0 ~ 500 | track_buffer_intersect | catalog_threshold_true_zero | A- | 对每场独立台风（SID 去重）路径线做 50 km 缓冲，凡与六边形相交者计 1 次；时间范围与风速机构字段在元数据注明。 |
| `typhoon_max_wind_ms` | 影响格内最大记录风速 | 历史台风最大风速 | m/s | 10 ~ 120 | track_buffer_intersect | null_if_no_event | A- | 相交于格（50km 缓冲）的台风路径点最大风速（采用 USA 风场字段优先，缺则用 CMA/JMA/原版风字段，字段来源逐点记录）×0.514444 m/s/knot；无记录为 null（不填 0）。 |
| `flood_direct_loss` | 洪涝灾害直接经济损失 | 洪涝经济损失 | 亿元 | 0 ~ 5000 | admin_mean_inherit | true_if_measured | A | 水利部水旱灾害防御公报分省洪涝灾害直接经济损失（亿元）；格网层为省域均值继承（质量 C，洪涝实际沿河分布）。 |
| `flood_affected_area` | 洪涝灾害农作物受灾面积 | 洪涝受灾面积 | 千公顷 | 0 ~ 10000.0 | admin_mean_inherit | true_if_measured | A | 洪涝灾害农作物受灾面积（官方公报/公开表机读覆盖不足）；当前未获取到可机读且无口径冲突的省级/地级原文值，格网与表中保留 null（空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0），单位 千公顷，映射 admin_mean_inherit。 |
| `drought_affected_area` | 干旱灾害农作物受灾面积 | 干旱受灾面积 | 千公顷 | 0 ~ 10000.0 | admin_mean_inherit | true_if_measured | A | 水利部水旱灾害防御公报分省干旱农作物受灾面积（千公顷），省域继承标 C。 |
| `forest_fire_count` | 森林草原火灾次数 | 森林火灾次数 | 起 | 0 ~ 5000 | admin_area_alloc | true_if_measured | A- | 林草部门/应急管理部公报森林火灾或森林草原火灾次数（口径原注）；省级统计下推标 C。 |
| `disaster_total_loss` | 各类自然灾害直接经济损失(全国) | 自然灾害总损失 | 亿元 | 0 ~ 10000.0 | admin_mean_inherit | true_if_measured | A | 应急管理部年度全国自然灾害基本情况直接经济损失（亿元），用于全国趋势曲线，不按省随意分摊。 |
| `disaster_affected_pop` | 各类自然灾害受灾人次(全国) | 自然灾害受灾人次 | 万人次 | 0 ~ 50000.0 | admin_mean_inherit | true_if_measured | A | 应急管理部年度公报受灾人次（万人次）。 |
| `disaster_loss_flood_drought_geo` | 洪涝/干旱/地质灾害合并直接经济损失（公报合并口径） | 自然灾害损失 | 亿元 | 0 ~ 20000.0 | admin_mean_inherit | null_if_missing | C | 各省/全国公报常将“洪涝和地质灾害”或“洪涝干旱和地质灾害”合并报告直接经济损失，本指标严格保留公报合并口径并在证据句中展示原文，不冒充纯洪涝损失；未披露保留null。 |
| `drought_direct_loss` | 干旱灾害直接经济损失 | 干旱灾害损失 | 亿元 | 0 ~ 10000.0 | admin_mean_inherit | null_if_missing | C | 公报“因干旱灾害造成直接经济损失”原口径；覆盖省份/年份较少，未披露保留null而非0。 |

### 主题 `ecology`（14 项）

| ID | 中文名 | 文明风标签 | 单位 | 有效范围 | 格网映射 | 零值策略 | 参考等级 | 统计口径与限制说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `forest_share` | 树覆盖/林地遥感占比 | 林地遥感占比 | % | 0 ~ 100 | raster_zonal_mean | true_if_measured | A- | ESA WorldCover 2021 class 10（Tree cover）占有效像元比例；与林草部门“森林覆盖率（郁闭度≥0.2等标准）”口径不同，分列展示。 |
| `shrub_share` | 灌丛覆盖占比 | 灌丛占比 | % | 0 ~ 100 | raster_zonal_mean | true_if_measured | A- | ESA WorldCover class 20 (Shrubland) 占比 %。 |
| `grass_share` | 草地面积占比 | 草地占比 | % | 0 ~ 100 | raster_zonal_mean | true_if_measured | A- | ESA WorldCover class 30 (Grassland) 占比 %。 |
| `wetland_share` | 草本湿地面积占比 | 湿地占比 | % | 0 ~ 100 | raster_zonal_mean | true_if_measured | A- | ESA WorldCover class 90 (Herbaceous wetland) 占比 %；不含开阔水体与人工水田，湿地全口径需参考自然资源部湿地调查公报。 |
| `water_cover_share` | 水体面积占比(遥感) | 水面遥感占比 | % | 0 ~ 100 | raster_zonal_mean | true_if_measured | A- | ESA WorldCover class 80 (Permanent water bodies) 在格网有效像元中占比 %。 |
| `builtup_share` | 建成区地表覆盖占比 | 建设强度(遥感) | % | 0 ~ 100 | raster_zonal_mean | true_if_measured | A- | ESA WorldCover class 50 (Built-up) 占比 %。 |
| `bare_snow_share` | 裸地与冰雪占比 | 裸地冰雪占比 | % | 0 ~ 100 | raster_zonal_mean | true_if_measured | A- | ESA WorldCover classes 60+70 合计占比 %。 |
| `forest_coverage_official` | 森林覆盖率(官方口径) | 森林覆盖率 | % | 0 ~ 100 | admin_mean_inherit | true_if_measured | A | 国家林草局/省公报公布的森林覆盖率（清查口径）。 |
| `national_park_count` | 国家公园相关记录数 | 国家公园 | 个 | 0 ~ 50 | point_in_hex_count | partial_inventory | A- | 首批 5 个国家公园官方总面积与出处单列于国家公园名录卡；格网计数仅统计已获取 OSM 同名范围面的公园与格相交（≥1km²），未获取边界的园不伪造坐标或边界。 |
| `protected_area_count` | 保护地图斑/点位记录数 | 保护地记录 | 处 | 0 ~ 1000 | point_in_hex_count | partial_inventory | B | Natural Earth parks_and_protected_lands 及 Overture/OSM 保护地要素计数（制图/众包保护地口径，非林草局保护区名录全量）。 |
| `protected_area_km2` | 保护地面相交面积 | 保护地面积 | km² | 0 ~ 100000.0 | polygon_intersect_area | true_if_measured | B | 保护地/国家公园面要素与六边形相交面积（km²）；不同数据源边界可能重叠，面积求和仅对单一来源图层计算。 |
| `soil_erosion_area_km2` | 水土流失面积 | 水土流失面积 | km² | 0 ~ 500000.0 | admin_area_alloc | true_if_measured | A | 水利部《中国水土保持公报》水土流失面积（km² 或 万km² 换算），省域统计下推标 C。 |
| `nature_reserve_area_official` | 国家级自然保护区名录面积 | 国家级保护区面积 | km² | 0 ~ 2000000 | admin_area_alloc | true_if_measured | A | 国家林草局分省国家级自然保护区名录“总面积”合计（公顷×0.01换算为km²）；与遥感相交面积口径分列。 |
| `nature_reserve_official_count` | 国家级自然保护区名录个数 | 国家级保护区个数 | 处 | 0 ~ 1000 | admin_area_alloc | true_if_measured | A | 国家林草局公布名录中列示的国家级自然保护区个数（已下载名录省份口径）。 |

### 主题 `economy`（8 项）

| ID | 中文名 | 文明风标签 | 单位 | 有效范围 | 格网映射 | 零值策略 | 参考等级 | 统计口径与限制说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `gdp` | 地区生产总值(GDP) | 经济产出 | 亿元 | 0 ~ 5000000.0 | admin_pop_alloc | true_if_measured | A- | 现价 GDP（亿元）。行政区表为公报原值；格网无县级官方 GDP 处按所属行政区人口权重下推并标质量 C。 |
| `gdp_per_capita` | 人均GDP | 人均经济产出 | 元/人 | 0 ~ 1000000 | admin_mean_inherit | true_if_measured | A- | 公报人均地区生产总值（元/人，按常住人口平均）；港澳台无同口径值时为 null。 |
| `gdp_growth` | GDP增速 | 经济增速 | % | -30 ~ 40 | admin_mean_inherit | true_if_measured | A | 按不变价格计算同比增长 %（非现价名义增速）。 |
| `fiscal_revenue` | 一般公共预算收入 | 财政收入 | 亿元 | 0 ~ 1000000.0 | admin_pop_alloc | true_if_measured | A- | 地方一般公共预算收入（亿元），部分省称地方财政一般公共预算收入；不含政府性基金。 |
| `fiscal_expenditure` | 一般公共预算支出 | 财政支出 | 亿元 | 0 ~ 2000000.0 | admin_pop_alloc | true_if_measured | A | 载体：央广网浙江频道刊发浙江日报全文公报；标准单位 亿元（canonical_unit=亿元），单位换算见 unit_factors；映射 admin_pop_alloc（行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `retail_sales` | 社会消费品零售总额 | 消费规模 | 亿元 | 0 ~ 2000000.0 | admin_pop_alloc | true_if_measured | A- | 载体：央广网浙江频道刊发浙江日报全文公报；标准单位 亿元（canonical_unit=亿元），单位换算见 unit_factors；映射 admin_pop_alloc（行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `foreign_trade_usd` | 进出口总额(美元) | 外贸总额 | 亿美元 | 0 ~ 100000.0 | admin_pop_alloc | true_if_measured | A- | 仅收录明确以美元计价的进出口总额（亿美元），不与人民币口径混加。 |
| `foreign_trade_rmb` | 进出口总额(人民币) | 外贸总额(人民币) | 亿元 | 0 ~ 500000.0 | admin_pop_alloc | true_if_measured | A- | 货物/外贸进出口总额（人民币亿元口径）；标准单位 亿元（canonical_unit=亿元），单位换算见 unit_factors；映射 admin_pop_alloc（行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |

### 主题 `education`（14 项）

| ID | 中文名 | 文明风标签 | 单位 | 有效范围 | 格网映射 | 零值策略 | 参考等级 | 统计口径与限制说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `edu_college_per_100k` | 每10万人大学文化程度人口 | 高等教育普及度 | 人/10万人 | 0 ~ 100000 | admin_mean_inherit | true_if_measured | A | 七普受教育情况口径：大专及以上文化程度人口 ÷ 总人口 × 100000。 |
| `edu_highschool_per_100k` | 每10万人高中文化程度人口 | 高中普及度 | 人/10万人 | 0 ~ 100000 | admin_mean_inherit | true_if_measured | A | 每10万人拥有的各类受教育程度人数（七普公报）；标准单位 人/10万人（canonical_unit=人/10万人），单位换算见 unit_factors；映射 admin_mean_inherit（行政区统计均值空间继承（非格网实测：该格取其所属行政区统计均值/比率；格内空间差异未知，质量等级 C）），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `edu_illiteracy_rate` | 文盲率(15岁及以上) | 文盲率 | % | 0 ~ 60 | admin_mean_inherit | true_if_measured | A | 七普口径：文盲人口（15岁及以上不识字人口）占15岁及以上人口比重，部分省公报为占总人口比重，原注标明。 |
| `university_count` | 普通高等学校数量 | 高校数量 | 所 | 0 ~ 5000 | admin_pop_alloc | true_inventory_zero | A- | 教育部2025年全国普通高校名单真实校数；格网值按学校所属地级行政区（无地级市码的直辖市等用省级行政区）人口权重分摊估算，非逐校实测坐标点计数；另提供 OSM 真实坐标高校POI数 university_poi_count 作点位参考。 |
| `undergrad_schools` | 本科院校数量 | 本科高校 | 所 | 0 ~ 2000 | admin_pop_alloc | true_inventory_zero | A- | 教育部2025年全国普通高校名单真实校数；格网值按学校所属地级行政区（无地级市码的直辖市等用省级行政区）人口权重分摊估算，非逐校实测坐标点计数；另提供 OSM 真实坐标高校POI数 university_poi_count 作点位参考。 |
| `vocational_schools` | 高职(专科)院校数量 | 高职专科高校 | 所 | 0 ~ 2000 | admin_pop_alloc | true_inventory_zero | A- | 教育部2025年全国普通高校名单真实校数；格网值按学校所属地级行政区（无地级市码的直辖市等用省级行政区）人口权重分摊估算，非逐校实测坐标点计数；另提供 OSM 真实坐标高校POI数 university_poi_count 作点位参考。 |
| `higher_ed_students` | 普通高校在校学生数 | 在校大学生 | 万人 | 0 ~ 5000 | admin_pop_alloc | true_if_measured | A- | 普通高校在校学生数（原始空间计算指标），标准单位 万人，映射 admin_pop_alloc（行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，为估算分配而非官方格网统计））；空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `edu_budget_exp` | 财政教育经费支出 | 教育支出 | 亿元 | 0 ~ 10000.0 | admin_pop_alloc | true_if_measured | A- | 一般公共预算教育支出或教育经费投入（口径按公报原注）。 |
| `rd_expenditure` | R&D研究与试验发展经费 | 科研经费 | 亿元 | 0 ~ 100000.0 | admin_pop_alloc | true_if_measured | A- | R&D 经费支出（亿元，R&D 公报分地区附表）；标准单位 亿元（canonical_unit=亿元），单位换算见 unit_factors；映射 admin_pop_alloc（行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `rd_intensity` | R&D经费投入强度 | 科研强度 | % | 0 ~ 15 | admin_mean_inherit | true_if_measured | A- | 公式：R&D 经费支出 ÷ GDP × 100%。 |
| `patent_invention_grants` | 发明专利授权量 | 发明专利 | 件 | 0 ~ 10000000.0 | admin_pop_alloc | true_if_measured | A- | 载体：央广网浙江频道刊发浙江日报全文公报；标准单位 件（canonical_unit=件），单位换算见 unit_factors；映射 admin_pop_alloc（行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `edu_avg_years` | 15岁及以上平均受教育年限 | 平均受教育年限 | 年 | 3 ~ 20 | admin_mean_inherit | true_if_measured | A | 人口普查公报受教育情况表中的15岁及以上人口平均受教育年限（年）。 |
| `university_poi_count` | 高校/校区POI点位数 | 高校类POI | 个 | 0 ~ 10000 | point_in_hex_count | partial_inventory | B | Overture places taxonomy.primary=college_university 的 POI 点坐标落点计数（包含校区/院系点，因此数量大于教育部学校名单“所”数；与 university_count 官方所数分列展示）。 |
| `research_institute_poi_count` | 科研机构POI数 | 科研机构点位 | 处 | 0 ~ 5000 | point_in_hex_count | partial_inventory | C | 众包OSM/Overture科研机构点位数（非全国科研机构法人普查，漏标可能存在），与教育部高校名单分开列示；0为已收录目录下格内未命中。 |

### 主题 `energy`（28 项）

| ID | 中文名 | 文明风标签 | 单位 | 有效范围 | 格网映射 | 零值策略 | 参考等级 | 统计口径与限制说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `power_capacity_total_mw` | 发电总装机容量 | 发电装机规模 | MW | 0 ~ 5000000 | admin_pop_alloc | true_if_measured | A- | 省公报发电装机容量（万千瓦×10 换算为 MW）。格网下推为人口加权估算（质量 C），点位电厂容量另列 GPPD 记录口径。 |
| `power_capacity_wind_mw` | 风电装机容量 | 风电装机 | MW | 0 ~ 1000000 | admin_area_alloc | true_if_measured | A- | 风电装机容量（原始空间计算指标），标准单位 MW，映射 admin_area_alloc（行政区总量按六边形陆域面积加权下推（公式 V_h = V_admin × land_h / Σland_admin；质量等级 C，估算分配））；空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `power_capacity_solar_mw` | 太阳能/光伏发电装机容量 | 光伏装机 | MW | 0 ~ 1500000 | admin_area_alloc | true_if_measured | A- | 太阳能/光伏发电装机容量（原始空间计算指标），标准单位 MW，映射 admin_area_alloc（行政区总量按六边形陆域面积加权下推（公式 V_h = V_admin × land_h / Σland_admin；质量等级 C，估算分配））；空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `power_capacity_hydro_mw` | 水电装机容量 | 水电装机 | MW | 0 ~ 1000000 | admin_area_alloc | true_if_measured | A- | 水电装机容量（原始空间计算指标），标准单位 MW，映射 admin_area_alloc（行政区总量按六边形陆域面积加权下推（公式 V_h = V_admin × land_h / Σland_admin；质量等级 C，估算分配））；空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `electricity_generation` | 发电量 | 发电产出 | 亿千瓦时 | 0 ~ 200000 | admin_pop_alloc | true_if_measured | A- | 公报发电量（亿千瓦时）；注意“全部发电量”与“规模以上工业发电量”口径差异，逐条记录原词。 |
| `electricity_consumption` | 全社会用电量 | 全社会用电 | 亿千瓦时 | 0 ~ 200000.0 | admin_pop_alloc | true_if_measured | A- | 全社会用电量（原始空间计算指标），标准单位 亿千瓦时，映射 admin_pop_alloc（行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，为估算分配而非官方格网统计））；空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `coal_output` | 原煤产量 | 煤炭产出 | 万吨 | 0 ~ 2000000.0 | admin_area_alloc | true_if_measured | A- | 规上工业原煤产量（公报产品表）；标准单位 万吨（canonical_unit=万吨），单位换算见 unit_factors；映射 admin_area_alloc（行政区总量按六边形陆域面积加权下推（公式 V_h = V_admin × land_h / Σland_admin；质量），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `crude_oil_output` | 原油产量 | 石油产出 | 万吨 | 0 ~ 200000.0 | admin_area_alloc | true_if_measured | A- | 原油产量（公报产品表）；标准单位 万吨（canonical_unit=万吨），单位换算见 unit_factors；映射 admin_area_alloc（行政区总量按六边形陆域面积加权下推（公式 V_h = V_admin × land_h / Σland_admin；质量），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `natural_gas_output` | 天然气产量 | 天然气产出 | 亿立方米 | 0 ~ 100000.0 | admin_area_alloc | true_if_measured | A- | 天然气产量（公报产品表）；标准单位 亿立方米（canonical_unit=亿立方米），单位换算见 unit_factors；映射 admin_area_alloc（行政区总量按六边形陆域面积加权下推（公式 V_h = V_admin × land_h / Σland_admin；质量），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `energy_consumption_sce` | 能源消费总量 | 能源消费 | 万吨标准煤 | 0 ~ 1000000.0 | admin_pop_alloc | true_if_measured | A | 万吨标准煤口径；标准单位 万吨标准煤（canonical_unit=万吨标准煤），单位换算见 unit_factors；映射 admin_pop_alloc（行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `energy_intensity_drop` | 万元GDP能耗降幅 | 能耗强度降幅 | % | -20 ~ 30 | admin_mean_inherit | true_if_measured | A- | 公报单位 GDP 能耗比上年降低百分比（%）；非能耗绝对强度，不与其他指标混算。 |
| `gppd_plant_count` | 收录电厂数(GPPD v1.3) | 库内电厂数 | 座 | 0 ~ 5000 | point_in_hex_count | partial_inventory | B | WRI GPPD v1.3.0（汇编主要截至 ~2019-2020）坐标落点计数。0 表示库内未收录（partial_inventory），不代表当地无新电厂。 |
| `gppd_capacity_mw` | 库内收录电厂装机容量 | 库内电厂装机 | MW | 0 ~ 5000000.0 | point_in_hex_sum | partial_inventory | B | GPPD v1.3.0 收录电厂 capacity_mw 按坐标落点求和；未收录新建机组，非全口径实时装机。 |
| `gppd_coal_mw` | 库内燃煤电厂装机 | 库内煤电装机 | MW | 0 ~ 2000000.0 | point_in_hex_sum | partial_inventory | B | 库内燃煤电厂装机（原始空间计算指标），标准单位 MW，映射 point_in_hex_sum（坐标落点求和（真实经纬度点位落在六边形内，数值字段累加））；部分覆盖众包名录口径，0 仅代表目录未命中，缺失保留 null。 |
| `gppd_hydro_mw` | 库内水电厂装机 | 库内水电装机 | MW | 0 ~ 2000000.0 | point_in_hex_sum | partial_inventory | B | 库内水电厂装机（原始空间计算指标），标准单位 MW，映射 point_in_hex_sum（坐标落点求和（真实经纬度点位落在六边形内，数值字段累加））；部分覆盖众包名录口径，0 仅代表目录未命中，缺失保留 null。 |
| `gppd_wind_mw` | 库内风电场装机 | 库内风电装机 | MW | 0 ~ 2000000.0 | point_in_hex_sum | partial_inventory | B | 库内风电场装机（原始空间计算指标），标准单位 MW，映射 point_in_hex_sum（坐标落点求和（真实经纬度点位落在六边形内，数值字段累加））；部分覆盖众包名录口径，0 仅代表目录未命中，缺失保留 null。 |
| `gppd_solar_mw` | 库内光伏电厂装机 | 库内光伏装机 | MW | 0 ~ 2000000.0 | point_in_hex_sum | partial_inventory | B | 库内光伏电厂装机（原始空间计算指标），标准单位 MW，映射 point_in_hex_sum（坐标落点求和（真实经纬度点位落在六边形内，数值字段累加））；部分覆盖众包名录口径，0 仅代表目录未命中，缺失保留 null。 |
| `gppd_nuclear_mw` | 库内核电厂装机 | 库内核电机组装机 | MW | 0 ~ 500000.0 | point_in_hex_sum | partial_inventory | B | 库内核电厂装机（原始空间计算指标），标准单位 MW，映射 point_in_hex_sum（坐标落点求和（真实经纬度点位落在六边形内，数值字段累加））；部分覆盖众包名录口径，0 仅代表目录未命中，缺失保留 null。 |
| `gppd_gas_mw` | 库内天然气电厂装机 | 库内气电装机 | MW | 0 ~ 500000.0 | point_in_hex_sum | partial_inventory | B | 库内天然气电厂装机（原始空间计算指标），标准单位 MW，映射 point_in_hex_sum（坐标落点求和（真实经纬度点位落在六边形内，数值字段累加））；部分覆盖众包名录口径，0 仅代表目录未命中，缺失保留 null。 |
| `power_plant_count` | OSM发电厂面代表点数 | 库内电厂数 | 处 | 0 ~ 2000 | polygon_rep_point_count | partial_inventory | B | OSM/Overture 电力设施标签 power=plant 的电厂面（及部分点）取其几何代表点落入六边形计数（每面计 1 次）；能源类型标签 plant:source 逐点保留。0 为 OSM 未收录（partial_inventory）。 |
| `power_plant_coal_count` | OSM燃煤电厂代表点数 | 煤电点 | 处 | 0 ~ 1000 | polygon_rep_point_count | partial_inventory | B | power=plant 且 plant:source=coal 的面代表点计数（OSM 覆盖口径）。 |
| `power_plant_hydro_count` | OSM水电厂代表点数 | 水电点 | 处 | 0 ~ 2000 | polygon_rep_point_count | partial_inventory | B | power=plant 且 plant:source=hydro 的面代表点计数。 |
| `power_plant_solar_count` | OSM太阳能电厂代表点数 | 光伏电厂点 | 处 | 0 ~ 5000 | polygon_rep_point_count | partial_inventory | B | power=plant 且 plant:source=solar 的面代表点计数。 |
| `wind_turbine_count` | OSM风力发电机点位/面代表点数 | 风电机组记录 | 台(处) | 0 ~ 50000 | mixed_point_or_rep_count | partial_inventory | B+ | OSM/Overture 中 power=generator 且 generator:source=wind 的发电机记录（点要素直接坐标落点、面要素取代表点落点，每条记录计 1）；反映真实风机空间位置，非能源局装机台数台账。 |
| `solar_pv_area_km2` | OSM光伏阵列/太阳能设施相交面积 | 光伏设施面积 | km² | 0 ~ 2000 | polygon_intersect_area | partial_inventory | B | OSM/Overture power=plant 且 source=solar 的光伏电站多边形与六边形相交面积（km²），不含屋顶分布式光伏组件面；众包来源非官方装机普查。 |
| `substation_count` | OSM变电站代表点数 | 变电站点位 | 座 | 0 ~ 10000 | mixed_point_or_rep_count | partial_inventory | B | OSM power=substation 变电站面代表点/点坐标落点计数（OSM 测绘覆盖口径，非电网公司全部资产台账）。 |
| `substation_hv_count` | OSM标注高压变电站数(≥200kV) | 高压变电站(≥200kV) | 座 | 0 ~ 3000 | mixed_point_or_rep_count | partial_inventory | B | OSM power=substation 且 source_tags voltage 解析值 ≥200,000 伏的变电站代表点计数（未标电压的不计入分子也不当作0电压）。 |
| `transmission_line_length_km` | OSM主干输电线路相交长度 | 输电线路长度 | km | 0 ~ 6000 | line_intersect_length | partial_inventory | B | OSM power=line 输电线路线要素（不含 minor_line 配电线与电缆支线）与六边形相交几何长度（km）。 |

### 主题 `health`（6 项）

| ID | 中文名 | 文明风标签 | 单位 | 有效范围 | 格网映射 | 零值策略 | 参考等级 | 统计口径与限制说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `health_institutions` | 医疗卫生机构数 | 医疗机构(统计) | 个 | 0 ~ 2000000.0 | admin_pop_alloc | true_if_measured | A- | 卫生统计口径医疗卫生机构数（含医院、基层医疗卫生机构、专业公共卫生机构等，按公报原注）。 |
| `hospital_beds` | 卫生机构床位数 | 医疗床位 | 张 | 0 ~ 20000000.0 | admin_pop_alloc | true_if_measured | A- | 载体：央广网浙江频道刊发浙江日报全文公报；标准单位 张（canonical_unit=张），单位换算见 unit_factors；映射 admin_pop_alloc（行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `beds_per_1000` | 每千人卫生床位数 | 千人床位 | 张/千人 | 0 ~ 50 | formula_derived | true_if_measured | A- | 公式：卫生机构床位数(张) ÷ 人口总数(人) × 1000（人口与床位同年或最近年并标注年份）。 |
| `physicians` | 执业(助理)医师数 | 医师人数 | 人 | 0 ~ 10000000.0 | admin_pop_alloc | true_if_measured | A- | 执业(助理)医师数（原始空间计算指标），标准单位 人，映射 admin_pop_alloc（行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，为估算分配而非官方格网统计））；空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `physicians_per_1000` | 每千人医师数 | 千人医师 | 人/千人 | 0 ~ 30 | formula_derived | true_if_measured | A- | 公式：执业(助理)医师数 ÷ 人口总数 × 1000。 |
| `health_poi_count` | 医疗机构POI点位数 | 医疗机构POI | 个 | 0 ~ 100000.0 | point_in_hex_count | partial_inventory | B | Overture places 中 categories.primary 为 hospital/clinic 等类别坐标点数；非卫健委机构全量登记数，0 表示库内未收录点。 |

### 主题 `income`（5 项）

| ID | 中文名 | 文明风标签 | 单位 | 有效范围 | 格网映射 | 零值策略 | 参考等级 | 统计口径与限制说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `income_per_capita` | 居民人均可支配收入 | 人均收入 | 元/人·年 | 0 ~ 300000 | admin_mean_inherit | true_if_measured | A- | 全体居民人均可支配收入（元/人·年）；空间视图用行政区均值继承。 |
| `income_urban` | 城镇居民人均可支配收入 | 城镇人均收入 | 元/人·年 | 0 ~ 300000 | admin_mean_inherit | true_if_measured | A | 城镇居民人均可支配收入（原始空间计算指标），标准单位 元/人·年，映射 admin_mean_inherit（行政区统计均值空间继承（非格网实测：该格取其所属行政区统计均值/比率；格内空间差异未知，质量等级 C））；空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `income_rural` | 农村居民人均可支配收入 | 农村人均收入 | 元/人·年 | 0 ~ 300000 | admin_mean_inherit | true_if_measured | A | 农村居民人均可支配收入（原始空间计算指标），标准单位 元/人·年，映射 admin_mean_inherit（行政区统计均值空间继承（非格网实测：该格取其所属行政区统计均值/比率；格内空间差异未知，质量等级 C））；空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `avg_wage_urban` | 城镇单位就业人员平均工资 | 平均工资 | 元/人·年 | 0 ~ 1000000.0 | admin_mean_inherit | true_if_measured | A | 非私营/全部城镇单位口径按公报原文记录。 |
| `unemployment_rate` | 城镇调查失业率 | 调查失业率 | % | 0 ~ 25 | admin_mean_inherit | true_if_measured | A | 载体：央广网浙江频道刊发浙江日报全文公报；标准单位 %（canonical_unit=%），单位换算见 unit_factors；映射 admin_mean_inherit（行政区统计均值空间继承（非格网实测：该格取其所属行政区统计均值/比率；格内空间差异未知，质量等级 C）），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |

### 主题 `industry`（17 项）

| ID | 中文名 | 文明风标签 | 单位 | 有效范围 | 格网映射 | 零值策略 | 参考等级 | 统计口径与限制说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `fai_growth` | 固定资产投资增速 | 投资增速 | % | -50 ~ 100 | admin_mean_inherit | true_if_measured | A- | 不含农户固定资产投资增速（%）；多数省份不公布绝对额，故用增速。 |
| `gdp_primary` | 第一产业增加值 | 第一产业 | 亿元 | 0 ~ 500000.0 | admin_pop_alloc | true_if_measured | A- | 三次产业增加值并列首项（浙江等句式）；标准单位 亿元（canonical_unit=亿元），单位换算见 unit_factors；映射 admin_pop_alloc（行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `gdp_secondary` | 第二产业增加值 | 第二产业 | 亿元 | 0 ~ 2000000.0 | admin_pop_alloc | true_if_measured | A- | 三次产业增加值并列次项（浙江等句式）；标准单位 亿元（canonical_unit=亿元），单位换算见 unit_factors；映射 admin_pop_alloc（行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `gdp_tertiary` | 第三产业增加值 | 第三产业 | 亿元 | 0 ~ 4000000.0 | admin_pop_alloc | true_if_measured | A- | 三次产业增加值并列第三项（浙江等句式）；标准单位 亿元（canonical_unit=亿元），单位换算见 unit_factors；映射 admin_pop_alloc（行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `share_primary` | 第一产业占比 | 一产占比 | % | 0 ~ 100 | formula_derived | true_if_measured | A- | 公式：第一产业增加值 ÷ GDP × 100%（优先公报直接公布的三次产业结构，若直接给出则存公报值并标来源）。 |
| `share_secondary` | 第二产业占比 | 二产占比 | % | 0 ~ 100 | formula_derived | true_if_measured | A- | 公式：第二产业增加值 ÷ GDP × 100%（或公报直接公布值）。 |
| `share_tertiary` | 第三产业占比 | 三产占比 | % | 0 ~ 100 | formula_derived | true_if_measured | A- | 公式：第三产业增加值 ÷ GDP × 100%（或公报直接公布值）。 |
| `industrial_growth` | 规模以上工业增加值增速 | 工业增速 | % | -40 ~ 60 | admin_mean_inherit | true_if_measured | A- | 规模以上工业增加值增速（仅明确增长句式）；标准单位 %（canonical_unit=%），单位换算见 unit_factors；映射 admin_mean_inherit（行政区统计均值空间继承（非格网实测：该格取其所属行政区统计均值/比率；格内空间差异未知，质量等级 C）），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `industrial_employees` | 规模以上工业企业从业人数 | 规上工业就业 | 万人 | 0 ~ 10000.0 | admin_pop_alloc | true_if_measured | B+ | 规模以上工业企业从业人数（官方公报/公开表机读覆盖不足）；当前未获取到可机读且无口径冲突的省级/地级原文值，格网与表中保留 null（空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0），单位 万人，映射 admin_pop_alloc。 |
| `employment_total` | 就业人员总数 | 就业人口 | 万人 | 0 ~ 15000.0 | admin_pop_alloc | true_if_measured | A- | 公报“年末就业人员/从业人员”全社会口径人数；严格排除城镇新增就业、保险从业人员、死亡率分母等错配句式，多数省份公报不披露该指标故大量保留null。 |
| `employment_primary` | 第一产业就业人员 | 一产就业 | 万人 | 0 ~ 10000.0 | admin_pop_alloc | true_if_measured | B+ | 公报分产业就业人员绝对人数（仅匹配单位“万人”的人数句式，不匹配比例%）；官方公报披露率低，未披露保留null。 |
| `employment_secondary` | 第二产业就业人员 | 二产就业 | 万人 | 0 ~ 10000.0 | admin_pop_alloc | true_if_measured | B+ | 公报分产业就业人员绝对人数（仅匹配单位“万人”的人数句式，不匹配比例%）；官方公报披露率低，未披露保留null。 |
| `employment_tertiary` | 第三产业就业人员 | 三产就业 | 万人 | 0 ~ 10000.0 | admin_pop_alloc | true_if_measured | B+ | 公报分产业就业人员绝对人数（仅匹配单位“万人”的人数句式，不匹配比例%）；官方公报披露率低，未披露保留null。 |
| `industry_specialization_index` | 产业特色指数(二产区位商) | 特色产业方向 | 指数 | 0 ~ 1 | formula_derived | true_if_measured | B | 三次产业结构集中化指数 D = 0.5×(｜s1-1/3｜+｜s2-1/3｜+｜s3-1/3｜)，其中 s_i 为第 i 产业增加值占三次产业增加值合计的比重（s1+s2+s3=1）。0 表示三次产业完全均等，2/3（0.667）表示全部集中于单一产业。 |
| `steel_output` | 钢材产量 | 钢材产出 | 万吨 | 0 ~ 500000.0 | admin_area_alloc | true_if_measured | A- | 公报钢材产量（规模以上工业口径按原文）。 |
| `cement_output` | 水泥产量 | 水泥产出 | 万吨 | 0 ~ 5000000.0 | admin_area_alloc | true_if_measured | A- | 水泥产量（公报产品表）；标准单位 万吨（canonical_unit=万吨），单位换算见 unit_factors；映射 admin_area_alloc（行政区总量按六边形陆域面积加权下推（公式 V_h = V_admin × land_h / Σland_admin；质量），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `auto_output` | 汽车产量 | 汽车产出 | 万辆 | 0 ~ 10000.0 | admin_area_alloc | true_if_measured | A- | 汽车产量（公报产品表）；标准单位 万辆（canonical_unit=万辆），单位换算见 unit_factors；映射 admin_area_alloc（行政区总量按六边形陆域面积加权下推（公式 V_h = V_admin × land_h / Σland_admin；质量），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |

### 主题 `mineral`（6 项）

| ID | 中文名 | 文明风标签 | 单位 | 有效范围 | 格网映射 | 零值策略 | 参考等级 | 统计口径与限制说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `mineral_coal_reserve` | 煤炭查明/保有资源储量 | 煤炭资源储量 | 亿吨 | 0 ~ 10000.0 | admin_area_alloc | null_if_missing | A- | 自然资源部《中国矿产资源报告》储量表原值（查明/保有资源量口径按报告原词注明），不可与年产量相加。 |
| `mineral_iron_reserve` | 铁矿资源储量(矿石量) | 铁矿资源储量 | 亿吨 | 0 ~ 10000.0 | admin_area_alloc | null_if_missing | A- | 铁矿资源储量(矿石量)（官方公报/公开表机读覆盖不足）；当前未获取到可机读且无口径冲突的省级/地级原文值，格网与表中保留 null（未披露或无来源时保留 null，绝不填 0），单位 亿吨，映射 admin_area_alloc。 |
| `mineral_copper_reserve` | 铜矿资源储量(金属量) | 铜矿资源储量 | 万吨 | 0 ~ 100000.0 | admin_area_alloc | null_if_missing | A- | 铜矿资源储量(金属量)（官方公报/公开表机读覆盖不足）；当前未获取到可机读且无口径冲突的省级/地级原文值，格网与表中保留 null（未披露或无来源时保留 null，绝不填 0），单位 万吨，映射 admin_area_alloc。 |
| `mineral_gold_reserve` | 金矿资源储量(金属量) | 金矿资源储量 | 吨 | 0 ~ 100000.0 | admin_area_alloc | null_if_missing | A- | 金矿资源储量(金属量)（官方公报/公开表机读覆盖不足）；当前未获取到可机读且无口径冲突的省级/地级原文值，格网与表中保留 null（未披露或无来源时保留 null，绝不填 0），单位 吨，映射 admin_area_alloc。 |
| `quarry_site_count` | 露天矿/采石场开采面代表点数 | 露天矿点(制图) | 处 | 0 ~ 5000 | polygon_rep_point_count | partial_inventory | B | OSM/Overture land_use 中 resource_extraction=quarry 开采面代表点计数（含砂石黏土等非金属露天矿，非全国矿产查明矿产地名录）。 |
| `quarry_area_km2` | 露天矿开采面相交面积 | 露天矿开采面积 | km² | 0 ~ 1000 | polygon_intersect_area | partial_inventory | B | OSM/Overture quarry 开采面与六边形相交面积（km²），直观反映露天采矿空间强度。 |

### 主题 `population`（16 项）

| ID | 中文名 | 文明风标签 | 单位 | 有效范围 | 格网映射 | 零值策略 | 参考等级 | 统计口径与限制说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `pop_total` | 人口总量 | 人口规模 | 万人 | 0 ~ 200000.0 | raster_zonal_sum | true_if_measured | A- | 格网默认展示 WorldPop 2020 1km 栅格人口（万人）；省/地/县行政表展示官方公报常住人口（万人），详情中同时列出两者并注明口径差异与年份。 |
| `pop_raster_persons` | WorldPop格网人口(原始人) | 格网人口(人) | 人 | 0 ~ 100000000.0 | raster_zonal_sum | true_if_measured | A- | WorldPop 1km 栅格人口像元求和（人）；非普查分县表原值。 |
| `pop_density` | 人口密度 | 人口密度 | 人/km² | 0 ~ 150000 | formula_derived | true_if_measured | B+ | 公式：人口总量(人) ÷ 六边形陆域面积(km²)；陆域面积含海岛陆域，不含开阔海域。 |
| `urbanization_rate` | 城镇化率 | 城镇化水平 | % | 0 ~ 100 | admin_mean_inherit | true_if_measured | A | 常住人口城镇化率（%）；港澳台无大陆同口径数据时为 null。空间分布为所属行政区均值继承。 |
| `birth_rate` | 人口出生率 | 出生率 | ‰ | 0 ~ 50 | admin_mean_inherit | true_if_measured | A | 户籍/常住口径按公报原注。 |
| `death_rate` | 人口死亡率 | 死亡率 | ‰ | 0 ~ 50 | admin_mean_inherit | true_if_measured | A | 载体：央广网浙江频道刊发浙江日报全文公报；标准单位 ‰（canonical_unit=‰），单位换算见 unit_factors；映射 admin_mean_inherit（行政区统计均值空间继承（非格网实测：该格取其所属行政区统计均值/比率；格内空间差异未知，质量等级 C）），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `natural_growth_rate` | 人口自然增长率 | 自然增长率 | ‰ | -20 ~ 50 | admin_mean_inherit | true_if_measured | A | 载体：央广网浙江频道刊发浙江日报全文公报；标准单位 ‰（canonical_unit=‰），单位换算见 unit_factors；映射 admin_mean_inherit（行政区统计均值空间继承（非格网实测：该格取其所属行政区统计均值/比率；格内空间差异未知，质量等级 C）），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `sex_ratio` | 性别比 | 性别比 | 女=100 | 70 ~ 130 | admin_mean_inherit | true_if_measured | A | 七普公报或年度人口抽样口径。 |
| `aging_rate_65` | 65岁及以上人口占比 | 老龄人口占比 | % | 0 ~ 45 | admin_mean_inherit | true_if_measured | A | 七普公报分地区年龄构成或省公报 65 岁及以上占比。 |
| `aging_rate_60` | 60岁及以上人口占比 | 老年人口占比 | % | 0 ~ 50 | admin_mean_inherit | true_if_measured | A | 七普人口年龄构成比重（%）；标准单位 %（canonical_unit=%），单位换算见 unit_factors；映射 admin_mean_inherit（行政区统计均值空间继承（非格网实测：该格取其所属行政区统计均值/比率；格内空间差异未知，质量等级 C）），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `pop_census_official` | 普查常住人口(公报) | 普查常住人口 | 万人 | 0 ~ 200000.0 | admin_pop_alloc | true_if_measured | A | 人口普查公报分地区常住人口（人/万人换算），普查时点口径（如2020-11-01零时），区别于年度抽样推算常住人口与WorldPop栅格人口。 |
| `township_count_official` | 乡镇街道区划单位数 | 乡级区划数 | 个 | 0 ~ 100000.0 | admin_area_alloc | true_if_measured | A | 民政部民政统计数据中乡级行政区划单位数（镇、乡、街道合计或分项口径按原表），用于说明乡镇层级官方基数。 |
| `pop_total_2000` | 2000年格网人口(WorldPop) | 2000人口 | 万人 | 0 ~ 100000.0 | raster_zonal_sum | true_if_measured | A- | WorldPop 1km 人口栅格（2000年文件）按像元归属求和换算为万人（人×1e-4）；属于模型栅格化人口非分县普查原表。 |
| `pop_total_2010` | 2010年格网人口(WorldPop) | 2010人口 | 万人 | 0 ~ 100000.0 | raster_zonal_sum | true_if_measured | A- | WorldPop 1km 人口栅格（2010年文件）按像元归属求和换算为万人（人×1e-4）；属于模型栅格化人口非分县普查原表。 |
| `pop_total_2020` | 2020年格网人口(WorldPop) | 2020人口 | 万人 | 0 ~ 100000.0 | raster_zonal_sum | true_if_measured | A- | WorldPop 1km 人口栅格（2020年文件）按像元归属求和换算为万人（人×1e-4）；属于模型栅格化人口非分县普查原表。 |
| `pop_total_2024` | 2024年格网人口(WorldPop) | 2024人口 | 万人 | 0 ~ 100000.0 | raster_zonal_sum | true_if_measured | A- | WorldPop 1km 人口栅格（2024年文件）按像元归属求和换算为万人（人×1e-4）；属于模型栅格化人口非分县普查原表。 |

### 主题 `terrain`（6 项）

| ID | 中文名 | 文明风标签 | 单位 | 有效范围 | 格网映射 | 零值策略 | 参考等级 | 统计口径与限制说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `elevation_mean` | 平均海拔 | 平均海拔 | m | -500 ~ 9000 | raster_zonal_mean | true_if_measured | A- | Copernicus DEM GLO-90 六边形内像元平均高程（DSM，单位 m）。 |
| `elevation_min` | 最低海拔 | 最低海拔 | m | -500 ~ 9000 | raster_zonal_mean | true_if_measured | A- | 六边形陆域内 DEM 最低高程（m）。 |
| `elevation_max` | 最高海拔 | 最高海拔 | m | -500 ~ 9000 | raster_zonal_mean | true_if_measured | A- | 六边形陆域内 DEM 最高高程（m，点极值随网格大小变化）。 |
| `elevation_relief` | 地形高差 | 地形起伏高差 | m | 0 ~ 9000 | formula_derived | true_if_measured | A- | 公式：elevation_max − elevation_min（六边形内相对高差，米）。 |
| `slope_mean` | 平均坡度 | 平均坡度 | 度 | 0 ~ 90 | raster_zonal_mean | true_if_measured | A- | 由 DEM 水平/垂直梯度计算坡度（度）后在六边形内平均；源高程格网分辨率在详情面板注明。 |
| `slope_gt25_share` | 坡度大于25°面积占比 | 陡坡比例 | % | 0 ~ 100 | raster_zonal_mean | true_if_measured | A- | 六边形内坡度>25°像元数占有效陆域像元数的比例（%），反映山地陡峭程度与土地开垦限制。 |

### 主题 `transport`（25 项）

| ID | 中文名 | 文明风标签 | 单位 | 有效范围 | 格网映射 | 零值策略 | 参考等级 | 统计口径与限制说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `rail_length_km` | 铁路线相交几何长度 | 铁路网长度 | km | 0 ~ 3000 | line_intersect_length | true_if_measured | B | Overture/OSM 轨距明确的铁路（standard_gauge、narrow_gauge，剔除地铁/轻轨/有轨电车/单轨与轨距不明段）几何线在格内的长度合计。注意：OSM 复线铁路双轨分别绘制、且含站场股道与联络线，本指标为股道级几何长度合计，数值大于官方运营营业里程；官方铁路营业里程另见 rail_mileage_official。仅用于交通走廊空间密度比较。 |
| `hsr_length_km` | 高铁走廊铁路线长度 | 高铁走廊长度 | km | 0 ~ 2000 | line_intersect_length | true_if_measured | B- | OSM/Overture 中 routes 关系名称含“高速铁路/高铁/客运专线”的铁路段与六边形相交长度；未命名走廊可能漏计，口径见方法说明。 |
| `road_length_km` | 公路网相交几何长度 | 公路网长度 | km | 0 ~ 15000.0 | line_intersect_length | true_if_measured | B | Overture/OSM 主要公路网（motorway+trunk+primary+secondary，含高速与国道省道主干线，不含 residential/tertiary/service 等支路）线要素在格内几何长度合计（双向分离车道分别计长），不等同于官方公路总里程（官方里程见 road_mileage_official）。 |
| `expressway_length_km` | 高速公路主线几何长度 | 高速主线长度 | km | 0 ~ 3000 | line_intersect_length | true_if_measured | B | Overture/OSM class=motorway 道路中心/方向线在格内几何长度合计。OSM 双向高速通常按两条单向方向线分别绘制（motorway_link 匝道未计入），故长度大于官方高速通车里程；官方高速里程另见 expressway_mileage_official。用于空间走廊密度比较。 |
| `expressway_mileage_official` | 高速公路通车里程(公报) | 高速营业里程 | 公里 | 0 ~ 20000 | admin_area_alloc | true_if_measured | A | 省统计公报高速公路里程（公里/万公里），行政区官方统计口径。 |
| `road_density` | 路网几何密度 | 路网密度 | km/100km² | 0 ~ 1500.0 | formula_derived | true_if_measured | B | 主要公路网几何长度 ÷ 六边形几何面积（hex_area_km2）× 100（单位 km/100km²）。分母与相交长度使用同一六边形几何区域，避免海岸小陆域格用陆域面积作分母造成密度虚高。 |
| `port_count` | 主要港口点位数 | 港口数量 | 个 | 0 ~ 200 | point_in_hex_count | partial_inventory | B+ | Natural Earth 10m 主要港口点位坐标落点计数（主要制图港口口径）。 |
| `port_cargo_tons` | 港口货物吞吐量 | 港口货运吞吐 | 万吨 | 0 ~ 200000.0 | point_in_hex_sum | true_if_matched | A- | 交通运输部全国港口货物、集装箱吞吐量表分港数值（万吨），按港口名称匹配 NE/OSM 港口坐标后坐标落点求和；未匹配港口列入省级统计表但不上图伪造点位。 |
| `port_container_teu` | 港口集装箱吞吐量 | 港口集装箱吞吐 | 万TEU | 0 ~ 10000.0 | point_in_hex_sum | true_if_matched | A- | 港口集装箱吞吐量（原始空间计算指标），标准单位 万TEU，映射 point_in_hex_sum（坐标落点求和（真实经纬度点位落在六边形内，数值字段累加））；仅对已匹配真实坐标对象累加，未匹配对象不摊入。 |
| `airport_count` | 民用及军民合用主要机场数(NE) | 机场数量 | 个 | 0 ~ 100 | point_in_hex_count | partial_inventory | B+ | Natural Earth 10m airports 中 type 为 major/mid（含军民合用 major/military 混合类）的机场点位坐标落点计数；非民航局实时颁证机场全量台账，民航局网页直连因 WAF 拦截已停用。 |
| `airport_passengers` | 机场旅客吞吐量 | 机场客流 | 万人次 | 0 ~ 30000.0 | point_in_hex_sum | true_if_measured | A | 机场旅客吞吐量（原始空间计算指标），标准单位 万人次，映射 point_in_hex_sum（坐标落点求和（真实经纬度点位落在六边形内，数值字段累加））；空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `airport_cargo_tons` | 机场货邮吞吐量 | 机场货邮 | 万吨 | 0 ~ 10000.0 | point_in_hex_sum | true_if_measured | A | 机场货邮吞吐量（原始空间计算指标），标准单位 万吨，映射 point_in_hex_sum（坐标落点求和（真实经纬度点位落在六边形内，数值字段累加））；空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `freight_volume` | 货运量 | 货运规模 | 万吨 | 0 ~ 20000000 | admin_pop_alloc | true_if_measured | A- | 货运量（公报口径）；标准单位 万吨（canonical_unit=万吨），单位换算见 unit_factors；映射 admin_pop_alloc（行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `freight_turnover` | 货物周转量 | 货物周转 | 亿吨公里 | 0 ~ 5000000 | admin_pop_alloc | true_if_measured | A- | 载体：央广网浙江频道刊发浙江日报全文公报；标准单位 亿吨公里（canonical_unit=亿吨公里），单位换算见 unit_factors；映射 admin_pop_alloc（行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `passenger_volume` | 客运量 | 客运规模 | 万人 | 0 ~ 5000000 | admin_pop_alloc | true_if_measured | A- | 客运量（公报口径）；标准单位 万人（canonical_unit=万人），单位换算见 unit_factors；映射 admin_pop_alloc（行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `vehicle_ownership` | 民用汽车拥有量 | 汽车保有量 | 万辆 | 0 ~ 80000 | admin_pop_alloc | true_if_measured | A- | 载体：央广网浙江频道刊发浙江日报全文公报；标准单位 万辆（canonical_unit=万辆），单位换算见 unit_factors；映射 admin_pop_alloc（行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，），空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `rail_mileage_official` | 铁路营业里程(公报) | 铁路营业里程 | 公里 | 0 ~ 300000 | admin_area_alloc | true_if_measured | A | 省/国家铁路局公报铁路营业里程（公里/万公里换算），官方运营里程口径，区别于OSM几何相交长度。 |
| `hsr_mileage_official` | 高铁营业里程(公报) | 高铁营业里程 | 公里 | 0 ~ 100000 | admin_area_alloc | true_if_measured | A | 公报高速铁路营业里程（公里/万公里换算），官方运营口径。 |
| `road_mileage_official` | 公路通车里程(公报) | 公路通车里程 | 公里 | 0 ~ 8000000 | admin_area_alloc | true_if_measured | A | 公报公路通车里程/公路线路里程（官方统计口径，区别于OSM道路几何长度）。 |
| `civil_air_pax` | 机场旅客吞吐量(公报口径) | 航空客流规模 | 万人次 | 0 ~ 300000.0 | admin_pop_alloc | true_if_measured | A | 公报/民航月度统计中的机场旅客吞吐量（万人次），行政区或全国/大区域口径，非单一机场。 |
| `civil_air_cargo` | 机场货邮吞吐量(公报口径) | 航空货邮规模 | 万吨 | 0 ~ 20000.0 | admin_area_alloc | true_if_measured | A | 公报/民航统计中的货邮吞吐量（万吨），非航空承运货邮运输量。 |
| `aviation_pax_transport` | 民航旅客运输量(承运) | 民航承运客流 | 万人 | 0 ~ 200000.0 | admin_pop_alloc | true_if_measured | A | 民航承运人旅客运输量（万人），与机场旅客吞吐量口径不同，分列展示。 |
| `port_cargo_prov_sum` | 分省港口货物吞吐量合计 | 省域港口吞吐 | 万吨 | 0 ~ 3000000 | admin_area_alloc | true_if_measured | A | 交通运输部港口吞吐量表分省“XX合计”行货物吞吐量自年初累计（万吨），含沿海/内河按原表口径。 |
| `port_teu_prov_sum` | 分省港口集装箱吞吐量合计 | 省域集装箱吞吐 | 万TEU | 0 ~ 60000 | admin_area_alloc | true_if_measured | A | 交通运输部港口吞吐量表分省“XX合计”行集装箱吞吐量自年初累计（万TEU）。 |
| `train_station_poi_count` | 火车站与铁路货运站POI数 | 铁路站点POI | 个 | 0 ~ 2000 | point_in_hex_count | partial_inventory | B | Overture places taxonomy.primary 为 train_station 或 railroad_freight 的点位坐标落点计数（OSM/POI 测绘口径，含各等级客货运站）。 |

### 主题 `water`（6 项）

| ID | 中文名 | 文明风标签 | 单位 | 有效范围 | 格网映射 | 零值策略 | 参考等级 | 统计口径与限制说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `water_resources_total` | 水资源总量 | 水资源总量 | 亿m³ | 0 ~ 60000 | admin_area_alloc | true_if_measured | A- | 水利部《中国水资源公报》分省水资源总量（亿m³）；格网按陆域面积下推仅为背景参考，降水与产流非线性，质量标 C。 |
| `water_surface_total` | 地表水资源量 | 地表水资源 | 亿m³ | 0 ~ 100000.0 | admin_area_alloc | true_if_measured | A | 地表水资源量（官方公报/公开表机读覆盖不足）；当前未获取到可机读且无口径冲突的省级/地级原文值，格网与表中保留 null（空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0），单位 亿m³，映射 admin_area_alloc。 |
| `water_use_total` | 用水总量 | 用水总量 | 亿m³ | 0 ~ 20000 | admin_pop_alloc | true_if_measured | A- | 用水总量（原始空间计算指标），标准单位 亿m³，映射 admin_pop_alloc（行政区总量按格网人口加权下推（公式 V_h = V_admin × pop_h / Σpop_admin；质量等级 C，为估算分配而非官方格网统计））；空间实测/几何计算指标；缺失像元或范围外保留 null，真实几何长度为0处为真0。 |
| `river_length_km` | 主要河流中心线长度 | 河流长度(制图) | km | 0 ~ 100000.0 | line_intersect_length | true_if_measured | B | Natural Earth 10m rivers_lake_centerlines 与六边形相交长度（1:10m 制图河流口径，非全部沟渠水系）。 |
| `lake_area_km2` | 湖泊水面面积(NE) | 湖泊面积 | km² | 0 ~ 100000.0 | polygon_intersect_area | true_if_measured | B+ | Natural Earth 10m 湖泊面与六边形相交面积（km²）。 |
| `surface_water_good_pct` | 地表水Ⅰ-Ⅲ类断面比例 | 地表水优良率 | % | 0 ~ 100 | admin_mean_inherit | true_if_measured | A | 国家地表水考核断面中Ⅰ-Ⅲ类水质断面比例（%）。 |

## 5. 综合指标（《文明》风表达指数）组成、权重与公式

所有综合指标均为**非官方统计的研究性标准化指数**，其组成字段、权重、归一化常数全部固定公开，绝不使用“战力/发展值”等无定义名称。

- **缺失处理规则**：成分值为 null（缺失/不可比/无记录极值）时绝不按 0 代入公式；仅使用非 null 成分按 Σ(w_i*N_i)/Σ(w_i_非空) 重归一化（N(x) 本身截断 0–100）。若可用权重占初始总权重比例 completeness < 0.5（允许 1e-9 浮点舍入容差，即判断 completeness >= 0.5 - 1e-9），则综合指标值输出为 null。
- **质量标记**：综合指标质量等级取组成成分最低等级与映射方式等级的综合；包含省域均值继承成分时综合指标额外标注 'contains_admin_inherited'。


### `civ_economy` 经济产出能力指数（文明风标签：经济产出）

- **定义**：综合地区生产总值（含下推估算成分，明确标注）、人均GDP与财政收入的标准化指数（非国家统计指标）。
- **公式文本**：S = Σw_i·N_i / Σw_i(非空)：GDP 50% [N=100·ln(1+x/50)/ln(1+80000/50)]、人均GDP 30% [0→20万元线性]、财政收入 20% [log1p, scale=10, ref=12000亿元]。格网经济成分多由所属行政区公报值按公开规则映射（均值继承或人口权重下推），详情面板逐项标明，非六边形实测值。

| 组成字段 | 权重 | 原单位 | 归一化参数 | 权重设定理由 |
| --- | --- | --- | --- | --- |
| `gdp` (地区生产总值(GDP)) | 0.5 | 亿元 | log1p: scale=50, ref=80000 | 经济总量核心规模（格网为上级行政区人口加权下推估算时标 C） |
| `gdp_per_capita` (人均GDP) | 0.3 | 元/人 | linear: min=0.0, ref=200000 | 人均产出水平（行政区均值继承标 C） |
| `fiscal_revenue` (一般公共预算收入) | 0.2 | 亿元 | log1p: scale=10, ref=12000 | 财政收入能力（人口加权下推估算标 C） |

### `civ_population` 人口规模与集聚指数（文明风标签：人口规模）

- **定义**：直接基于 WorldPop 1km 格网人口总量与人口密度（由格网人口/陆域面积计算）的空间指数，不含行政均值平涂。
- **公式文本**：S = 0.60·N(pop_total) + 0.40·N(pop_density)（两者均非空时；单成分非空按可用权重计算并显示完整度）：人口(万人) log1p(scale=0.05万人, ref=300万人)，人口密度(人/km²) log1p(scale=1, ref=2000人/km²)。基础人口为 WorldPop 1km 栅格分区求和，密度=人口(人)/陆域面积(km²)。

| 组成字段 | 权重 | 原单位 | 归一化参数 | 权重设定理由 |
| --- | --- | --- | --- | --- |
| `pop_total` (人口总量) | 0.6 | 万人 | log1p: scale=0.05, ref=300 | 格网人口规模 |
| `pop_density` (人口密度) | 0.4 | 人/km² | log1p: scale=1, ref=2000 | 单位陆域人口密度 |

### `civ_science` 科研与教育能力指数（文明风标签：科研能力）

- **定义**：由教育部官方高校名单数量、R&D 经费投入强度、七普大学文化程度人口占比组成。
- **公式文本**：权重：高校数 35% [log1p scale=0.5所, ref=60所]、R&D强度 35% [0→7%线性]、每10万人大学文化程度人口 30% [0→50000人线性]。高校所数按名单“所在地”行政区代表点落点（非校园精确门牌），R&D强度与受教育比例为所属行政区统计均值空间继承（标 C）。

| 组成字段 | 权重 | 原单位 | 归一化参数 | 权重设定理由 |
| --- | --- | --- | --- | --- |
| `university_count` (普通高等学校数量) | 0.35 | 所 | log1p: scale=0.5, ref=60 | 教育部官方高校所数（按城市代表点落点） |
| `rd_intensity` (R&D经费投入强度) | 0.35 | % | linear: min=0.0, ref=7.0 | R&D 经费投入强度（省公报/R&D公报口径） |
| `edu_college_per_100k` (每10万人大学文化程度人口) | 0.3 | 人/10万人 | linear: min=0.0, ref=50000 | 每10万人大学文化程度人口（七普） |

### `civ_energy` 能源设施与网络指数（文明风标签：能源能力）

- **定义**：完全由空间实测/众包测绘的能源设施几何点位与输电线路长度构成的空间能力指数（不混入省级下推装机，省公报装机/发电量在详情另列）。
- **公式文本**：权重：风机点位数 25% [log1p scale=2, ref=600]、发电厂代表点数 25% [log1p scale=1, ref=40处]、输电线路相交长度 30% [log1p scale=2, ref=400km]、高压变电站(≥200kV)数 20% [log1p scale=1, ref=20座]。四项全部为六边形内 OSM/Overture 设施几何映射（面取代表点），库内未收录记为 0 并标明为部分覆盖库口径。

| 组成字段 | 权重 | 原单位 | 归一化参数 | 权重设定理由 |
| --- | --- | --- | --- | --- |
| `wind_turbine_count` (OSM风力发电机点位/面代表点数) | 0.25 | 台(处) | log1p: scale=2, ref=600 | 真实风电机组点位规模 |
| `power_plant_count` (OSM发电厂面代表点数) | 0.25 | 处 | log1p: scale=1, ref=40 | 发电厂设施点数量 |
| `transmission_line_length_km` (OSM主干输电线路相交长度) | 0.3 | km | log1p: scale=2, ref=400 | 主干输电网络长度 |
| `substation_hv_count` (OSM标注高压变电站数(≥200kV)) | 0.2 | 座 | log1p: scale=1, ref=20 | 高压电网枢纽节点 |

### `civ_agriculture` 耕地与粮食生产能力指数（文明风标签：农业能力）

- **定义**：由遥感耕地基础面积与粮食产量（按耕地权重下推的估算成分明确标注）构成的农业能力指数。
- **公式文本**：S = 0.45·N(cropland_area_km2) + 0.55·N(grain_output)：ESA耕地格网面积(km²) 45% [log1p scale=5, ref=800km²]、粮食产量(万吨) 55% [log1p scale=1, ref=150万吨]。其中格网耕地面积来自 ESA WorldCover 10m 分类（质量 A-），格网粮食产量为上级公报粮食产量按耕地面积权重分配的估算值（标 C，公式 V_h=V_admin·crop_h/Σcrop_admin）。

| 组成字段 | 权重 | 原单位 | 归一化参数 | 权重设定理由 |
| --- | --- | --- | --- | --- |
| `cropland_area_km2` (耕地面积(ESA格网)) | 0.45 | km² | log1p: scale=5, ref=800 | ESA 遥感耕地空间面积（实测栅格统计） |
| `grain_output` (粮食产量) | 0.55 | 万吨 | log1p: scale=1, ref=150 | 粮食产量（省/地公报按 ESA 耕地面积权重下推估算） |

### `civ_transport` 交通网络能力指数（文明风标签：交通能力）

- **定义**：完全由铁路、高速公路、主要公路网与真实相交几何长度及火车站 POI 落点构成，不含行政区平涂估算。
- **公式文本**：权重：铁路相交长度 30% [log1p scale=5, ref=400km]、高速主线相交长度 30% [log1p scale=3, ref=200km]、主要公路相交长度 25% [log1p scale=10, ref=1200km]、火车站/货运站POI数 15% [log1p scale=1, ref=30个]。前 3 项为 OSM/Overture 线段与六边形精确几何相交长度（排除地铁/轻轨），全部为空间几何量，非格网内无记录即为几何长度 0。

| 组成字段 | 权重 | 原单位 | 归一化参数 | 权重设定理由 |
| --- | --- | --- | --- | --- |
| `rail_length_km` (铁路线相交几何长度) | 0.3 | km | log1p: scale=5, ref=400 | 铁路几何网络长度 |
| `expressway_length_km` (高速公路主线几何长度) | 0.3 | km | log1p: scale=3, ref=200 | 高速主线几何长度 |
| `road_length_km` (公路网相交几何长度) | 0.25 | km | log1p: scale=10, ref=1200 | 主要公路网长度 |
| `train_station_poi_count` (火车站与铁路货运站POI数) | 0.15 | 个 | log1p: scale=1, ref=30 | 铁路客货运站点枢纽数 |

### `civ_culture` 自然保护与文化资源指数（文明风标签：自然与文化资源）

- **定义**：由真实保护地面相交面积、森林遥感覆盖和文博历史遗产 POI 点位密度构成。
- **公式文本**：权重：保护地相交面积 35% [log1p scale=3, ref=800km²]、树覆盖占比 30% [0→85%线性]、文博历史遗产 POI 数 35% [log1p scale=3, ref=250处]。全部由空间面/栅格/点直接计算。

| 组成字段 | 权重 | 原单位 | 归一化参数 | 权重设定理由 |
| --- | --- | --- | --- | --- |
| `protected_area_km2` (保护地面相交面积) | 0.35 | km² | log1p: scale=3, ref=800 | 保护地面相交面积 |
| `forest_share` (树覆盖/林地遥感占比) | 0.3 | % | linear: min=0.0, ref=85 | 树覆盖遥感本底 |
| `cultural_heritage_poi_count` (文博与历史遗产POI数) | 0.35 | 处 | log1p: scale=3, ref=250 | 文博/遗址/纪念地 POI 集聚 |

### `civ_disaster_risk` 多灾种历史实证背景风险指数（文明风标签：灾害背景风险）

- **定义**：仅由历史地震能量释放、历史影响台风频次与陡坡地形孕灾背景三个空间实证指标构成（非精算保险风险，不含省级损失摊派）。
- **公式文本**：S = 0.35·N(eq_energy_tj) + 0.35·N(typhoon_storm_count) + 0.30·N(slope_gt25_share)：历史强震能量释放(TJ, 10^(1.5M+4.8)J/1e12求和) 35% [log1p scale=1, ref=1e6 TJ]、50km缓冲影响台风个数 35% [0→40个线性]、坡度>25°面积占比 30% [0→80%线性]。三个成分全部在六边形内由真实事件/地形数据计算，无省级平摊；历史目录未覆盖时段的小震/弱风暴存在低估（方法说明详述）。

| 组成字段 | 权重 | 原单位 | 归一化参数 | 权重设定理由 |
| --- | --- | --- | --- | --- |
| `eq_energy_tj` (历史地震释放能量合计) | 0.35 | TJ | log1p: scale=1, ref=1000000.0 | 1900-2025 M≥5 历史地震能量释放规模 |
| `typhoon_storm_count` (影响热带气旋个数(50km缓冲去重)) | 0.35 | 个 | linear: min=0.0, ref=40 | 1950-2025 影响热带气旋个数（50km缓冲去重） |
| `slope_gt25_share` (坡度大于25°面积占比) | 0.3 | % | linear: min=0.0, ref=80 | 坡度>25°面积占比（地形孕灾背景） |

## 6. 城市功能 6 类判定公式与等级规则

城市功能六类判定：基于城市所在六边形（优先 L12 12.5km 网格，无覆盖回退 L25 25km 网格）上的纯空间实测指标按固定锚点归一化到 0–100 后加权合成。缺失成分按可用权重重归一化，可用权重占比<0.5 则该分项为 null。得分最高者为主导功能（若最高分<20 标为一般聚落/未显著专业化），次高为次主导功能。全部为公开固定常数，不随视图重算。

仅使用非 null 成分按 Σ(w_i*N_i)/Σw_i(非空) 重归一化；可用权重比例 completeness<0.5 时该分项为 null


- **综合交通枢纽型（`hub_transport`，标识色 `#d4a64a`）**：
| 空间成分（所在 L12 优先、L25 兜底格） | 权重 | 归一化常数 |
| --- | --- | --- |
| `train_station_poi_count`（火车站与铁路货运站POI数） | 0.35 | log1p scale=2, ref=40 |
| `rail_length_km`（铁路线相交几何长度） | 0.3 | log1p scale=5, ref=300 |
| `expressway_length_km`（高速公路主线几何长度） | 0.2 | log1p scale=10, ref=400 |
| `airport_count`（民用及军民合用主要机场数(NE)） | 0.15 | linear min=0, ref=2 |

- **工业与能源设施型（`industry_energy`，标识色 `#c86b4b`）**：
| 空间成分（所在 L12 优先、L25 兜底格） | 权重 | 归一化常数 |
| --- | --- | --- |
| `power_plant_count`（OSM发电厂面代表点数） | 0.3 | log1p scale=1, ref=30 |
| `quarry_area_km2`（露天矿开采面相交面积） | 0.2 | log1p scale=0.5, ref=15 |
| `transmission_line_length_km`（OSM主干输电线路相交长度） | 0.25 | log1p scale=10, ref=600 |
| `builtup_share`（建成区地表覆盖占比） | 0.25 | linear min=0, ref=80 |

- **港口贸易型（`port_trade`，标识色 `#4e91b8`）**：
| 空间成分（所在 L12 优先、L25 兜底格） | 权重 | 归一化常数 |
| --- | --- | --- |
| `port_cargo_tons`（港口货物吞吐量） | 0.55 | log1p scale=100, ref=20000 |
| `port_container_teu`（港口集装箱吞吐量） | 0.45 | log1p scale=10, ref=500 |

- **科教研发型（`science_education`，标识色 `#7e6bb8`）**：
| 空间成分（所在 L12 优先、L25 兜底格） | 权重 | 归一化常数 |
| --- | --- | --- |
| `university_poi_count`（高校/校区POI点位数） | 0.45 | log1p scale=3, ref=80 |
| `research_institute_poi_count`（科研机构POI数） | 0.3 | log1p scale=1, ref=20 |
| `health_poi_count`（医疗机构POI点位数） | 0.25 | log1p scale=20, ref=400 |

- **历史文化与旅游资源型（`culture_tourism`，标识色 `#5a9e7c`）**：
| 空间成分（所在 L12 优先、L25 兜底格） | 权重 | 归一化常数 |
| --- | --- | --- |
| `cultural_heritage_poi_count`（文博与历史遗产POI数） | 0.4 | log1p scale=5, ref=200 |
| `leisure_tourism_poi_count`（休闲旅游类POI数） | 0.35 | log1p scale=2, ref=80 |
| `protected_area_km2`（保护地面相交面积） | 0.25 | log1p scale=10, ref=500 |

- **农业与生态型（`agriculture_ecology`，标识色 `#8aa64b`）**：
| 空间成分（所在 L12 优先、L25 兜底格） | 权重 | 归一化常数 |
| --- | --- | --- |
| `cropland_area_km2`（耕地面积(ESA格网)） | 0.45 | log1p scale=5, ref=600 |
| `forest_share`（树覆盖/林地遥感占比） | 0.3 | linear min=0, ref=85 |
| `grass_share`（草地面积占比） | 0.25 | linear min=0, ref=80 |

**城市等级口径**：等级参考 Natural Earth populated_places 的 featurecla 与 pop_max 字段：featurecla 含首都类标国家首都，含行政中心类标省会/首府；其余按 NE pop_max（估计人口，各点基准年不一，非普查口径）分档（>=100万、20万–100万、<20万）并并列展示 megacity 标记与 pop_max 原值。
