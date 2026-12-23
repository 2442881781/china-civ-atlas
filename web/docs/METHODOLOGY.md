# 方法说明（空间映射、物理统计公式与综合指标计算）

本文说明项目从原始公开数据到六边形格网指标、行政区统计表和《文明》风综合指数的完整计算方法。所有公式与代码实现一致，代码位置以 `pipeline/` 下模块为准。

## 1. 空间参考与投影

- **统一存储与计算坐标**：所有空间距离、相交长度、多边形面积和六边形几何计算均在 **CGCS2000 椭球 Albers 等积圆锥投影**（`+proj=aea +lat_1=25 +lat_2=47 +lat_0=35 +lon_0=105 +a=6378137 +rf=298.257222101 +units=m`）下完成。等积投影保证人口/耕地/面积加总和相交面积计算无面积畸变。
- 行政区源数据（Overture `division_area`、Natural Earth）为 WGS84 经纬度，经 `pyproj` / `shapely.transform` 投影到 Albers；前端矢量图层输出为 Albers 米坐标 GeoJSON（`coord_crs: CGCS2000_Albers_meter`），六边形中心 `(cx, cy)` 也是 Albers 米，前端画布只需线性仿射变换 `sx = (x - cam.cx)*scale + W/2`、`sy = (cam.cy - y)*scale + H/2`，不做近似投影。

## 2. 统一行政区划编码与边界模型

- **编码**：民政部 2024 年 6 位代码 `adcode`。`admin_master` 含 34 省级、333 地级、2,846 县级（共 3,213 个唯一码）；`admin_county` 为县级等价视图 2,850 个（补入东莞、中山、儋州、嘉峪关 4 个直筒子市作为县级等价单元并标 `is_county_equiv=True`）。
- **名称规范化与同名消歧**：名称匹配使用去除括号注记/民族自治修饰的标准化键（`norm_name`）与 `short_name`，同名地区通过所属省级代码与候选面空间重叠面积消歧；Overture/OSM 候选面与中国官方未缓冲省/地参考面进行面积重叠匹配并做一对一 `grp_id` 分配，避免一对多错配。
- **撤县设区/历史变化**：以同一 2024 基准码表对齐；`stats_best` 仅收录能与当前 `adcode` 精确匹配的省级和地级公报值（不按名称硬猜已撤销县）。县级区划变更另存民政部乡级变更代码表（`township_code_changes_2024.csv`）。
- **未匹配边界诚实留空**：2,850 个县级等价单元中 2,847 个匹配到真实边界，仅 `350527` 金门县、`500105` 江北区、`500112` 渝北区 3 个保留 `geometry=None`（原因见 `LIMITATIONS.md`），绝不拿功能区或邻国面冒充。

## 3. 六边形网格与唯一权威中心归属

### 3.1 三级 pointy-top 六边形
- 轴向坐标 `(q, r)`，原点 `(0,0)`，边长 `s`（L25 `s=25,000 m`，L12 `s=12,500 m`，L6 `s=6,250 m`）：
  `cx = √3 · s · (q + r/2)`，`cy = 1.5 · s · r`。
- 单个正六边形面积公式 `A_hex = (3√3 / 2) · s²`（L25 = 1,623.7976 km²，L12 = 405.9494 km²，L6 = 101.4874 km²）；相邻六边形中心距恒为 `√3 · s`（QA 抽样最大距离误差 <1 m，邻接对称无重复）。
- 候选格生成自中国陆域参考面（未缓冲陆域计算 `land_area_km2`；5 km 近岸缓冲仅用于格存在判定；陆域面积 `<0.05 km²` 的纯近海微小格剔除）。因此格多边形可包含少量海域/跨行政边界部分，这由前端叠加的半透明行政区边界线与格中心归属说明共同呈现。
- 部分河口/岛屿狭窄水道位置因陆域面积阈值未生成格，其中被 6 个邻格完全包围的 L6 孤立位置仅 7 个（占 0.007%，QA 作为离散几何警告附 `(q,r)` 坐标列出，不按缺失填 0）。

### 3.2 格中心行政归属链（一套真值供映射与前端共用）
由 `pipeline/fix_taiwan_geometry.py` 统一计算并写回 `hex_grid_{L25,L12,L6}.parquet` 的 `prov_code, pref_code, county_code`（同时复制为 `hex_final` 的 `center_*` 列，前后端完全同源）：
1. **精确落入县级多边形**（`admin_county` 非空面）：取 `(county.province_code, county.prefecture_code, county.adcode)`，省/地外键直接取自县级表自带字段，保证层级一致（如北京房山区格 → `prov=110000, pref=None, county=110111`，绝不落到邻省保定；仙桃等省直辖县 → `pref=None` 自动跳过地级用省级源）。
2. **未落县面但精确落入省级多边形**：`prov=命中省码, pref=None, county=None`。若罕见多面重叠，选面积较小者确定性消歧。
3. **未落任何省面（近岸/海域缓冲格）**：查找欧氏距离最近的省面，若距离 `≤ 25 km` 记为近岸省归属（`pref=None, county=None`）。
4. **距离所有省面 > 25 km 的远海格**：`prov=None, pref=None, county=None`（L25 仅 18 个远海格，QA 实测零远海错归台湾），**远海格不摊派任何陆地省份的社会经济统计**，公报映射字段自动保留 `null`。

## 4. 行政区统计数据到格网的映射规则（县 → 地 → 省优先级）

对 `hex_mapping` 为 `admin_*` 的指标，来源值取自 `stats_best`（各行政区最新可得代表年份记录，MOE 高校取 2025 官方名单聚合）。对每个格，按以下优先级选择第一个非空来源：
- **第 2 级（县级）**：`center_county_code` 在县级指标字典中 → 取县值（当前 `stats_best` 机读县级记录有限，主要为县表空间指标）。
- **第 1 级（地级）**：`center_pref_code` 非空且在地级字典中 → 取该地级值，`source_level=1`。
- **第 0 级（省级）**：`center_prov_code` 在省级字典中（大陆 31 省）→ 取该省值，`source_level=0`。
- **无来源**：港澳台、远海无归属或全国仅 0 省覆盖的指标 → 输出 **`NaN`（JSON `null`）**，绝不填 0。来源行政区和数据年份字典完整导出在 `web/data/admin_source_lookup.json`（`{prov, pref, county}` 各存 `[value, year]`），前端用完全相同的优先级函数实时查出详情显示的来源与年份，QA 第 14 项逐格交叉验证一致性（实测均值继承抽样 0 不一致）。

四类映射公式：

1. **`admin_mean_inherit`（均值/比率继承，标 C）**
   `V_h = V_src`（直接继承来源行政区的均值、比率、强度、浓度等）。
   说明：区划内格网空间差异未知，详情面板明示“行政均值空间继承，非格网实测”。
2. **`admin_pop_alloc`（人口权重份额分摊，标 C）**
   分子权重 `w_h` 为该格的 WorldPop 2020 人口 `Pop_WP(h)`；分母优先取**来源行政区多边形内 WorldPop 2020 人口分区求和总量** `P_src_zonal`（同模型口径）：
   `V_h = V_src × [ Pop_WP(h) / P_src_zonal ]`（当 `P_src_zonal` 非空且 `>0`；否则回退用该来源组内非空人口权重之和 `Σ_{j∈g, Pop_WP非空} Pop_WP(j)`）。
   - 人口为 `null` 的格：`V_h = null`（不分配，也**不抢占其它格份额**——这避免了“在少量非空格上重归一化导致个别小人口格分到全组巨额值”的放大谬误；修复后千人均床位稳定在约 3–9 张合理区间，极端异常清零）。
   - 人口真为 0（像元有效且值为 0）的格：`V_h = 0`（零人口权重的真实公式结果）。
   - 教育部高校三指标（`university_count, undergrad_schools, vocational_schools`）也走此规则：按学校 `prefecture_code` 聚合到地级（333 个地级市先初始化为真实 0，避免把“0 所高校城市”当缺失回退），无地级码的直辖市等落省级计数，再按人口份额分摊。
3. **`admin_area_alloc`（陆域面积权重分摊，标 C）**
   `V_h = V_src × [ land_area_km2(h) / Σ_{j∈来源组} land_area_km2(j) ]`（陆域面积全格非空，组内总量严格守恒；仅面积类线性延伸指标，单位保持原指标单位并在口径中注明为统计参考分摊，例如 `rail_mileage_official` 官方营业里程不等于格内实测轨道线长）。
4. **`admin_cropland_alloc`（耕地权重分摊，标 C）**
   权重 `w_h = cropland_area_km2(h)`（ESA WorldCover 陆域耕地占比 × 陆域面积）；`V_h = V_src × w_h / Σ_{组内非空非负} w_j`。若某来源组耕地权重总和为 0 而源总量非 0，回退用组内陆域面积权重并在报告中标记 `fallback_rows`。

## 5. 纯空间指标的生成方法（不继承行政均值）

### 5.1 人口（WorldPop 1km GeoTIFF）
- 像元值为该 1km 像元内人口数（人），`nodata = -99999`。有效像元判据：非 nodata 且值 `≥0`。
- 用 `rasterio.features.rasterize(all_touched=False)` 按像元中心归属把六边形几何栅格化为索引图，分桶累加：有效像元数 `n_valid`、落在栅格矩形内的像元总数 `n_grid`、有效人口和 `S_p`。
- **覆盖保护规则**：仅当 `n_valid > 0` 且有效像元比例 `n_valid / n_grid ≥ 0.5` 且格中心省码不在 `710000/810000/820000` 时，`pop_total = S_p / 10,000`（万人）、`pop_raster_persons = S_p`（人）；否则 `pop_total = null`（例如实测 WorldPop `CHN` 在台北、香港、澳门陆地全部为 nodata，港澳台格人口强制 `null` 不当 0）。
- 默认 `pop_total` 与 `pop_total_2020` 采用 `chn_ppp_2020_1km_Aggregated.tif`（与七普同年份便于对照），2000/2010 采用同系列 `chn_ppp_{year}`；`pop_total_2024` 采用 `R2024B_2024_unconstrained_chn_pop_2024_UC_1km_R2024B_UA_v1.tif`（UN 校准 UA 版，与旧 chn_ppp 系列存在模型版本差异，详情与图例已注明）。
- 省/地/县行政区人口汇总用同一 `rasterize` 方法在各自多边形内分区求和（`worldpop_admin_sums.parquet`），供县级/地级空间人口表与 QA 汇总核对。

### 5.2 点位要素落点（`point_in_hex_count` / `point_in_hex_sum` / `point_in_hex_max`）
- 坐标点（Albers）用 `STRtree.query(points, predicate="intersects")` 落格（Shapely 返回 `(输入几何索引, 树几何索引)`，代码经单元测试防反转；重复边界命中取最小索引确定性消歧），只统计落在网格内的点（境外邻国点自动落在网格外排除）。
- `eq_max_mag` 使用 `max_per_hex`（`-inf` 初始化后回填 `NaN`）：格内无 M≥5 地震点时输出 `null`。
- **地震能量**（Gutenberg–Richter 经验公式）：单震能量 `E_J = 10^(1.5·M + 4.8)`（焦耳，对应 `E_erg = 10^(1.5M+11.8)`），换算为太焦 `1 TJ = 10^12 J`：
  `E_TJ = 10^(1.5·M + 4.8) / 10^12 = 10^(1.5·M − 7.2)`，对格内 M≥5 事件求和。USGS 目录先按 `feature.id` 跨文件去重（M≥5 取 1900–2025 窗口，另提供 2000–2025 年 M≥4 事件计数 `eq_count_m4_2000`）。无事件格 `eq_energy_tj = 0`（目录阈值真零）而 `eq_max_mag = null`。

### 5.3 台风路径（IBTrACS v04r01 WP）
- 读取时跳过第 2 行单位行（核实 `WMO_WIND` 单位行字符串为 `kts`），时段取 **1950–2025 年卫星观测期**（避免早期航海观测稀疏偏差），空间筛选 `0–50°N, 95–140°E`。
- **风速口径**：统一用 `WMO_WIND`（RSMC 等 WMO 官方机构 10 分钟平均持续风速），换算 `m/s = kts × 0.514444`，不混用 JTWC 1 分钟风与 CMA 2 分钟风不同平均时距。
- `typhoon_point_count`：轨迹时次点落入格计数（轨迹频次，非去重风暴场数）。
- `typhoon_storm_count`：每场风暴（`SID`）按时间排序连成轨迹线（相邻重复点去重），在 Albers 米坐标下做 **固定 50 km 半径缓冲**（概化影响半径参数，非逐场实测风圈），统计与该缓冲多边形相交的六边形个数时**每场风暴在每格最多计 1 次**（去重）；目录时段内未受影响格为 0（目录阈值真零）。
- `typhoon_max_wind_ms`：取距格多边形距离 `≤ 50 km` 的轨迹点中 `10 ≤ wind_ms ≤ 130` 的最大值；无满足条件的格输出 **`null`**（QA 实测非空最小值 ≥18 m/s，全层 0 值出现次数为 0）。

### 5.4 线相交长度（`line_intersect_length`）
- 铁路与公路来自 Overture `transportation` 主题（50,048,538 段按 `batch_size=200,000` 流式读取，先按 `subtype/class` 过滤再 `shapely.from_wkb` 解码并一次投影 Albers 缓存分块）：
  - `rail_length_km`：`subtype='rail'` 且 `class ∈ {standard_gauge, narrow_gauge}`，剔除地铁/轻轨/有轨电车/单轨/轨距不明段。
  - `expressway_length_km`：`subtype='road'` 且 `class='motorway'`。
  - `road_length_km`：`subtype='road'` 且 `class ∈ {motorway, trunk, primary, secondary}`（含高速的主干道网，不含 residential/tertiary/service 支路）。
  - 长度计算：`shapely.length(shapely.intersection(line, hex_poly)) / 1000`（km）。
  - **口径警示**：OSM/Overture 复线铁路双轨分别绘制、高速双向车道分线绘制且含站场股道/联络线，因此**几何长度合计大于官方营业/通车里程**，本指标仅用于交通走廊空间密度比较；官方营业里程在省/全国公报字段 `rail_mileage_official`、`hsr_mileage_official`（全国 2025 铁路 16.5 万 km、高铁 5.0 万 km 已验证存量口径）中另列。
- `transmission_line_length_km`：Overture `power=line` 非线型剔除后（281,911 段有效线）与格精确相交长度。
- `river_length_km`：Natural Earth 1:10m 制图综合河流中心线在格内长度（非全国水文河道总长）。
- `hsr_length_km`：Overture `rail_flags` 无高铁标记且路线名全空，无法可靠逐段识别高铁走廊，**全保留 `null`**，绝不用普铁冒充高铁。

### 5.5 多边形要素（保护地、光伏、采石场、湖泊）
- **先筛相交候选 → 溶解重叠 → 拆 Polygon 部件求相交面积**：OSM/Overture 保护地面先与格网相交筛选，再 `union_all` 去重叠（避免国家级保护区与森林公园嵌套重叠重复计面积），拆分为互不重叠 Polygon 部件后计算与格的精确相交面积 `protected_area_km2`（可含格内少量海域保护投影部分，故上限不强行锁为陆域面积而按几何面积定义）。
- `protected_area_count` 为保护地代表点（`point_on_surface`）落格计数（众包口径标 `partial_inventory`）。
- `solar_pv_area_km2`：`power=plant & source=solar` 非点光伏电厂多边形与格相交面积（不含屋顶分布式组件面）。
- `quarry_site_count` / `quarry_area_km2`：OSM 露天开采面代表点计数与相交面积（众包矿业活动空间分布参考，非官方矿产储量）。

### 5.6 电力与科研教育点位
- OSM/Overture 电力设施：非线要素取真实坐标点或 `point_on_surface` 面内代表点落格（只计落格内，境外邻国框要素自动排除）：
  `power_plant_count`（`power=plant`）、煤/水/光伏电厂数（`energy_source` 细分）、`wind_turbine_count`（`power=generator, source=wind` 真实风机/机组点面代表点，非装机 MW）、`substation_count`、`substation_hv_count`（`voltage≥200,000 V` 即 ≥200kV）。
- 医疗/高校/火车站/文博/休闲/科研机构 POI 来自 Overture `places`（`basic_category`/`taxonomy.primary`）真实 Point 落格计数：`health_poi_count`（医院/专科/基层诊所类）、`train_station_poi_count`、`cultural_heritage_poi_count`（historic_site/museum/monument）、`leisure_tourism_poi_count`、`university_poi_count`、`research_institute_poi_count`（新增科研机构的点位指标，与教育部高校计数互补）。
- 高校另有教育部 2025 官方名单 2,919 所按属地人口分摊指标（见第 4 节）。

### 5.7 港口与机场坐标与吞吐
- 机场：`Natural Earth 10m airports` 中 `type ∈ {major, mid, major and military, mid and military}` 的真实坐标点落格计数 `airport_count`（众包+制图库口径）。
- 港口：交通运输部 2020/2021 港口 PDF（12 月期“自年初累计”）解析 268 条港口-年记录。清洗时排除 `其中：` 子集、`#` 附注行、`市港口` 子项和 `内河` 重复行（如宁波舟山港合计 122,405 万吨含“其中宁波”62,340 与“舟山”60,065，只保留合计主行避免重复）。再用**显式一一别名表**匹配 Natural Earth `ports` 坐标（23 个港口匹配成功，且每个 NE 点只被一个 MOT 港口占用；例如深圳港因 NE 只有盐田港区 `Yantian` 点非全域代表，**拒绝强行匹配**，列在 `ports_matched_status.csv`）。
- `port_cargo_tons`（单位实为字典标注的**万吨**）与 `port_container_teu`（**万TEU**）只对匹配真实坐标的港口点累加官方吞吐；未匹配港口不画假点、不摊吞吐，省级官方港口吞吐汇总见省表 `port_cargo_prov_sum`。港澳台港口点（香港、基隆、高雄、台中）在 `ports_hk_tw_ref.geojson` 单独展示位置，因不在大陆 MOT 口径内吞吐保留 `null` 说明。

### 5.8 地形与地表覆盖（Copernicus GLO-90 COG 与 ESA WorldCover v200 COG）
- **下载与缓存**：匿名公开 S3 HTTPS COG（无需登录），设置 `GDAL_DISABLE_READDIR_ON_OPEN=EMPTY_DIR` 避免远程目录扫描；按与中国陆域相交的 **3°×3° 块（各 151 块，共 302 个本地 GeoTIFF）** 读取并落盘缓存于 `data/raw/cog_dem_3deg/` 与 `data/raw/cog_wc_3deg/`，SHA-256 登记在 `download_manifest_cog.json`。`--offline` / `--skip-download` 构建只读本地分块。
- **DEM**：读 overview 因子 2（约 180 m 等效分辨率）用 `Resampling.average` 合并为 3° 块；分区统计时先按块 bbox 预筛六边形，生成六边形索引栅格与中国陆域掩膜（`land_union` 拓扑保持简化 0.004° 用于像元掩膜，仅统计**陆域内**像元）：
  - `elevation_mean / elevation_min / elevation_max`：陆域内有效高程（`-500 < z < 9000 m`）像元均值/最小/最大值；无有效像元格为 `NaN`（L25 6,153 格中 6,140 格非空）。
  - **坡度**：纬度校正米步长中心差分（行纬度 `lat_i` 对应东西向像元间距 `dx_m = res_x_deg × 111320 × cos(lat_i)`，南北向 `dy_m = res_y_deg × 110574`），边界用单侧差分：
    `slope_deg = arctan( √( (∂z/∂x)^2 + (∂z/∂y)^2 ) ) × 180/π`。
    `slope_mean` 为陆域有效坡度像元均值；`slope_gt25_share` 为坡度 >25° 像元占有效像元的百分比（%）。注意由约 180 m 重采样 DEM 计算的坡度较原始 90 m 平滑（陡坡极值偏低），口径已在字典说明。
- **地表覆盖 ESA WorldCover v200（2021 年）**：读取原生 overview 16（`36000/16 = 2250` 像元/3°）采用 **`Resampling.mode`（众数）**——分类栅格绝不用均值重采样（避免把类 10 和类 50 平均成不存在的类 30）。11 个官方分类代码按互斥穷尽分组：
  | 指标 | WorldCover 类别代码 | 含义 |
| --- | --- | --- |
| `forest_share` | 10 | 乔木树冠覆盖（Tree cover；林草局清查森林覆盖率口径不同） |
| `shrub_share` | 20 | 灌木/灌丛（Shrubland） |
| `grass_share` | 30 | 草地（Grassland） |
| `cropland_share` | 40 | 耕地（Cropland） |
| `builtup_share` | 50 | 建设用地（Built-up） |
| `water_cover_share` | 80 | 永久水体（Permanent water） |
| `wetland_share` | 90, 95 | 草本湿地与红树林（Herbaceous wetland + Mangroves） |
| `bare_snow_share` | 60, 70, 100 | 裸地/稀疏植被、冰雪、苔藓地衣 |
  占比 = 类别像元数 ÷ 该格陆域有效类别像元总数 × 100（分母为 0 → `null`）。实测各占比之和均值约 **99.7–99.8%**。`cropland_area_km2 = cropland_share/100 × land_area_km2`。WorldCover 官方总体分类精度约 74–76%（见 `LIMITATIONS.md`）。
- **山体阴影底图**：把 3° DEM 分块重投影到统一 Albers 2 km 显示栅格（仅视觉底图用双线性），用法向量与西北光源方向点积计算山体阴影叠加高程分层设色（`sin45°` 光源高度），输出 RGBA PNG（非中国陆域 alpha=0 透明），前端按精确 Albers bounds 一次 `drawImage` 对齐。

### 5.9 气候与风能（NASA POWER 2001–2024 月值）
- 从本地 280 个 GeoJSON FeatureCollection 文件读取（文件名正则精确匹配 `monthly_2001_2024_<PARAM>_lonN_M.json`，避免 `T2M` glob 误匹配 `T2M_MAX`；键名精确过滤 `YYYYMM` 真实月份，忽略 API 返回的 `YYYY13` 年度汇总键）。填充值 `header.fill_value = -999.0` 及 `<-900` 全部剔除为 `NaN`。
- **原生分辨率与单位实测换算**：
  | 参数 | 原生网格 | 响应单位 | 换算到指标单位 |
| --- | --- | --- | --- |
| `T2M` | 0.625°×0.5° (MERRA-2) | `°C`（实测 JSON units='C'） | °C |
| `PRECTOTCORR` | 0.625°×0.5° | `mm/day` | 月降水 mm = mm/day × 当月天数 |
| `ALLSKY_SFC_SW_DWN` | **1.0°×1.0°**（辐射产品原生 1°，非 0.625°） | `MJ/m^2/day`（实测非 kWh） | `kWh/m²/day` = MJ/m²/day **÷ 3.6** |
| `WS10M` | 0.625°×0.5° | `m/s` | m/s |
- **年值与多年平均**：年均温/辐射/风用当月天数加权平均（要求该年有效月 ≥11）；年降水量为 12 个月总和（要求 12/12 月齐全，防止缺月低估年总量）；2001–2024 多年平均要求 ≥18/24 个有效年。
- **插值到六边形中心**：对每个参数**独立**用原生观测格点散点做 `scipy.interpolate.LinearNDInterpolator`（Delaunay 三角剖分线性插值），避免不同分辨率网格混用导致坐标错位；凸包外回退 `NearestNDInterpolator`。
- `wind_flux_10m`（风功率密度近似估算）：`P = 0.5 × ρ × v³ = 0.5 × 1.225 × v³ = 0.6125·v³`（W/m²）。注明：年均风速的立方不等于风速立方均值（未含 Weibull 分布/湍流修正），仅作相对比较。
- 格网气候多年序列另打包 7 个代表年（2001, 2005, 2010, 2015, 2020, 2023, 2024）年均温与年降水供点格趋势图。

## 6. 派生公式指标（`formula_derived`）汇总

| 指标 | 精确公式（输入任一缺失则输出 null） |
| --- | --- |
| `pop_density`（人/km²） | `pop_total(万人) × 10,000 / land_area_km2`（分子与分母同格） |
| `share_primary / secondary / tertiary`（%） | 先在来源行政区统计值层计算 `gdp_i / (gdp_1+gdp_2+gdp_3) × 100`（要求三者非空且总和>0、年份差≤2 年），再按来源继承到格，三者之和=100% |
| `industry_specialization_index`（指数） | `0.5 × (｜s1−1/3｜ + ｜s2−1/3｜ + ｜s3−1/3｜)`，其中 `si` 为三次产业份额（`s1+s2+s3=1`）；0=三产均等，2/3≈0.667=全部集中一产业 |
| `beds_per_1000`（床/千人） | `hospital_beds / (pop_total × 10)`。因床位按同一人口份额分配，该比值在来源组内恒等于 `V_beds_admin / (10 × P_src_zonal)`（来源行政区千人均床位） |
| `physicians_per_1000`（人/千人） | `physicians / (pop_total × 10)`（同上自洽） |
| `grain_yield_per_ha`（公斤/公顷） | `grain_output(万吨) × 10^7 kg / (grain_sown_area(千公顷) × 1000 ha) = grain_output × 10^4 / grain_sown_area` |
| `elevation_relief`（m） | `elevation_max − elevation_min`（要求 max ≥ min） |
| `wind_flux_10m`（W/m²） | `0.5 × 1.225 × wind_speed_10m³` |
| `road_density`（km/100km²） | `road_length_km / hex_area_km2 × 100`（分母为六边形几何面积而非陆域面积，与相交长度区域一致） |

## 7. 综合指标归一化与缺失重归一化 + 真实代入算例

### 7.1 公式定义
- 线性归一化（截断 0–100）：`N(x) = clip( 100 × (x − min) / (ref − min), 0, 100 )`。
- 对数归一化（截断 0–100，要求 `x ≥ 0`）：`N(x) = clip( 100 × ln(1 + x/scale) / ln(1 + ref/scale), 0, 100 )`。常数 `scale/ref/min` 固定不随视图或缩放变化。
- 缺失重归一化：`S = Σ_(i∈非空) (w_i · N_i) / Σ_(i∈非空) w_i`，**`null` 成分绝不按 0 代入**；可用权重比例 `completeness = Σ_非空 w_i / Σ_总 w_i`。若 `completeness < 0.5 - 1e-9`（含浮点容差），输出 `S = null`。每个综合分旁另存 `<id>__completeness` 字段并在前端公式明细面板显示完整度百分比与逐项来源年份。

### 7.2 真实格网代入算例（脚本自动从 `hex_final_L25.parquet` 读取，可手工复算）
选取地块 **`L25_13_16`**（中心经纬度 `115.8317°E, 39.8698°N`，中心归属省码 `110000`），综合指标 **经济产出能力指数（`civ_economy`）**：

| 成分 | 格上原值 x | 归一化函数 | N(x) | 权重 w | w·N(x) |
| --- | --- | --- | --- | --- | --- |
| ｜ |   | ` | g | d | p | ` |   | ｜ |   | 1 | , | 0 | 8 | 0 | . | 2 | 2 | 5 | 0 |   | ｜ |   | ` | l | o | g | 1 | p | ` |   | ( | 参 | 数 |   | { | ' | t | y | p | e | ' | : |   | ' | l | o | g | 1 | p | ' | , |   | ' | s | c | a | l | e | ' | : |   | 5 | 0 | , |   | ' | r | e | f | ' | : |   | 8 | 0 | 0 | 0 | 0 | } | ) |   | ｜ |   | 4 | 2 | . | 2 | 6 | 0 | 6 |   | ｜ |   | 0 | . | 5 | 0 |   | ｜ |   | 2 | 1 | . | 1 | 3 | 0 | 3 |   | ｜ |
| ｜ |   | ` | g | d | p | _ | p | e | r | _ | c | a | p | i | t | a | ` |   | ｜ |   | 2 | 3 | 9 | , | 0 | 0 | 0 | . | 0 | 0 | 0 | 0 |   | ｜ |   | ` | l | i | n | e | a | r | ` |   | ( | 参 | 数 |   | { | ' | t | y | p | e | ' | : |   | ' | l | i | n | e | a | r | ' | , |   | ' | m | i | n | ' | : |   | 0 | . | 0 | , |   | ' | r | e | f | ' | : |   | 2 | 0 | 0 | 0 | 0 | 0 | } | ) |   | ｜ |   | 1 | 0 | 0 | . | 0 | 0 | 0 | 0 |   | ｜ |   | 0 | . | 3 | 0 |   | ｜ |   | 3 | 0 | . | 0 | 0 | 0 | 0 |   | ｜ |
| ｜ |   | ` | f | i | s | c | a | l | _ | r | e | v | e | n | u | e | ` |   | ｜ |   | 1 | 3 | 8 | . | 5 | 8 | 4 | 2 |   | ｜ |   | ` | l | o | g | 1 | p | ` |   | ( | 参 | 数 |   | { | ' | t | y | p | e | ' | : |   | ' | l | o | g | 1 | p | ' | , |   | ' | s | c | a | l | e | ' | : |   | 1 | 0 | , |   | ' | r | e | f | ' | : |   | 1 | 2 | 0 | 0 | 0 | } | ) |   | ｜ |   | 3 | 8 | . | 0 | 5 | 6 | 7 |   | ｜ |   | 0 | . | 2 | 0 |   | ｜ |   | 7 | . | 6 | 1 | 1 | 3 |   | ｜ |

- 可用权重合计 `Σw_非空 = 1.00`（完整度 `completeness = 1.00 ≥ 0.5`）。
- 计算得分 `S = 58.7416 / 1.00 = **58.7416**`；存储在表中的 `civ_economy = **58.7416**`（完全一致）。
- 前端详情面板对点击的任意格做同样的实时计算并显示“一致”徽标；QA 第 14 项对全部 8 个综合分逐格抽样重算，实测不一致数为 0。

## 8. 城市等级与功能判定方法
- **城市点**：Natural Earth `populated_places` 经 L25 六边形初筛后，再要求**精确落入 34 个省级区划面之一**（`cpr_code` 非空，剔除中越/中俄等边境缓冲格内的越南谅山等邻国城市），得到 **425 个城市点**。
- **功能指标取值**：城市所在 **L12（12.5 km）格**（若城市不在 L12 格内则回退所在 L25 格）上的**纯空间指标**（不使用省均值平涂，避免全省城市同色），按 `config/city_functions.json` 的 6 类固定权重与归一化常数算得分；缺失成分按可用权重重归一化（完整度 <0.5 该分项为 null）。最高分 ≥20 为主导功能，否则标“一般聚落（功能倾向不显著）”，次高分作次主导功能。
- **城市等级**：主权与行政归属优先于 NE `featurecla`——港澳台分别显示为香港/澳门特别行政区（NE 原值附列），台湾省城市按台湾省归属标注；4 个直辖市仅对 NE `featurecla` 含 `capital` 的市级行政中心点标“国家首都·直辖市”或“直辖市（省级行政中心）”，落在直辖市行政区面内的其它普通居民点按 NE `pop_max` 分档（不再把奉节、常平镇等点误标为直辖市行政中心）；其余按 NE `featurecla` 省会/首府或 `pop_max`（NE 估计人口，各点基准年不一非普查口径）分档。NE 原值存在个别非省会点也标 `Admin-1 capital` 的情况（如抚顺、昭通），`tier_code` 忠实保留 NE 原值，前端全国图标签优先级对同省多个 `prov_capital` 取 `pop_max` 最大者为主中心优先标注。

## 9. 前端色带对数映射（仅视觉映射，不改数据）
- 线性锚点 `t = clip((x − lo)/(hi − lo), 0, 1)`，或对数色阶（非负偏态数据）`t = clip( ln(1 + (x − lo)) / ln(1 + (hi − lo)), 0, 1 )`。
- 颜色仅从预插值的 64 级色带桶按 `t` 取值批量填充，数值标签、详情值、导出表格始终显示**真实原始数值与单位**。
