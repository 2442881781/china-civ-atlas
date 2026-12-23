# 中国地图 · 文明风格互动地图（真实公开数据空间分析工具）

一个**只使用真实公开数据**、以《文明》式六边形地块与金边墨绿视觉语言表达的中国互动地图与数据分析工具。项目坚持：**绝不虚构任何数值、绝不把缺失/不可比数据填 0、不对图片表格或扫描 PDF 做 OCR 猜数、不绕过登录/验证码/付费墙/WAF**。每一个综合指数都公开其组成字段、固定权重与归一化公式，并在界面中展示来源行政区、数据年份与原文证据句。

> 法律与制图声明：本项目是研究与分析参考工具。省/市/县边界来自 OpenStreetMap/Overture（众包）与 Natural Earth 制图参考，南海断续线参考线来自 Natural Earth `maritime boundary indicator`（示意线，非精确法定坐标），**不是自然资源部标准地图或法定勘界成果**。正式出版、政务公开或地图编制请使用自然资源部标准地图服务并依法送审。

---

## 一、快速开始（浏览器直接打开）

所有前端数据已经预构建并打包在 `web/data/` 下（纯静态，无需后端 API、无需联网即可浏览全部功能）。因为浏览器安全策略禁止 `file://` 页面 `fetch` 本地 JSON，请通过本地静态服务器打开：

```bash
cd china-civ-atlas

# 方式 1（推荐，自动寻找空闲端口，支持并发分块加载）
.venv/bin/python scripts/serve.py --port 8080

# 方式 2（系统 Python 标准库也可，仅浏览前端无需第三方包）
python3 -m http.server 8080 --directory web
```

然后在 Chrome / Edge / Safari / Firefox 中打开终端打印的地址（例如 `http://127.0.0.1:8080/`）。
若直接双击 `index.html` 用 `file://` 打开，页面会显示友好提示框与一键复制的启动命令，不会静默白屏。

### 从 GitHub 克隆后运行

本仓库**仅包含代码、配置、文档与测试脚本**（`pipeline/`、`scripts/`、`config/`、`qa/` 测试代码、`web/js`、`web/index.html`、`web/styles.css` 与文档）。`data/`、`web/data/`、`qa/screenshots/` 与 QA 报告 JSON 均通过 `.gitignore` 排除，不随代码上传。

因此克隆代码后需先准备 `web/data/` 才能在浏览器看到数据地图（二选一）：
1. **复用已构建的前端数据**：把已有构建产物目录 `web/data/` 整体复制到新克隆目录的 `web/data/`，再运行 `python3 -m http.server 8080 --directory web`（仅浏览前端无需安装第三方 Python 包）。
2. **从原始公开数据完整重建**：先建虚拟环境并安装依赖，再运行管线（下载约数十 GB 原始公开数据并生成 `data/processed/` 与 `web/data/`）：

```bash
git clone https://github.com/2442881781/china-civ-atlas.git
cd china-civ-atlas
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/run_all.py            # 联网下载原始数据并完整构建（含 web/data）
# 若本机已有完整 data/raw/ 缓存，可离线重建：.venv/bin/python scripts/run_all.py --offline
.venv/bin/python scripts/serve.py --port 8080  # 启动本地预览
```

### 运行环境与依赖
- Python 3.12 虚拟环境位于项目内 `.venv/`（已安装 `geopandas, shapely, rasterio, pyarrow, pandas, numpy, scipy, pyproj, pypdf, pdfplumber, xlrd, pyyaml, requests, pytest` 等）。所有下载与计算都用 `.venv/bin/python` 执行。
- 前端为**原生 JavaScript + Canvas 2D + CSS**，无任何外部 CDN、React/Leaflet/D3 等大型依赖，断网也可完整运行。
- 不写入任何 API 密钥或密码。

---

## 二、功能与交互清单（对应用户第七、九节要求）

### 1. 12 个必备主题视图与多字段切换
`config/views.json` 定义 **12 个指定视图**：**地形、人口、GDP、人均收入、教育、产业、能源、农业、交通、生态、灾害风险、城市等级和功能**。
- 每个视图可切换**综合指数**（如“经济产出能力指数”“能源能力指数”）与**原始真实字段**（如人口(万人)、风机台数、铁路几何长度、林覆盖占比等），左栏下拉实时切换。
- 色带支持**线性全局 p5–p95 / min–max / 从 0 起**与**对数 `ln(1+x)` 色阶**（人口/GDP 等偏态数据自动推荐对数色阶，图例明示“颜色映射不改变数值”）。
- 缺失（`null`）格画为**灰色斜纹**，与真实低值清晰区分；行政统计映射估算指标可开启“斜纹标识”叠加层并显示黄色口径提示横幅；若切到全空字段，顶部明确横幅提示“全部保留 null 而非 0”。

### 2. 地理层级、缩放与多尺度六边形网格
- 支持**全国、省（34，含自治区/直辖市/特别行政区）、地（333，含地级市/自治州/盟）、县（2,850 县级等价视图，含 4 直筒子市）、部分乡镇（OSM 众包约 1.76 万面，明确标注非完整名录）以及 425 个主要城市点、机场、港口、铁路站点 POI、电厂、矿山、国家公园等要素图层**。
- 六边形基础边长 **25 km**（约 1,623.8 km²/格，6,153 格）；放大自动加密到 **12.5 km**（L12，24,159 格）与 **6.25 km**（L6，95,078 格），也可在左栏手动锁定 `25 / 12.5 / 6.25 km`。
- 拖动平移、滚轮以鼠标为锚点缩放、双击放大、右下角 `+ / − / ◎` 按钮与键盘 `+ - 方向键` 控制；南海诸岛在右下角**独立缩放示意附图框**展示（NE 示意断续线、NE 岛礁真实多边形与金点标示，金点点击可查看格数据）。
- 网格点击使用**点击瞬间世界坐标精确包含格（最近中心距离 ≤ s）**，不受渲染帧缓存影响；城市圆点、已绘制的城市名标签与行政区名称标签优先于地块响应（点击城市名直接打开城市档案，点击行政区名选中该区划并打开档案，悬停圆点或标签高亮并在底部状态栏显示名称）。
- **地名标注（左栏独立开关）**：`城市名称标注`（随缩放逐级放开全部等级：首都/直辖市行政中心/主省会首府全国图可见；百万级城市与同省次要 `Admin-1 capital` 在 `scale ≥ 0.00036` 进入候选；20万–100万级在 `scale ≥ 0.0008` 进入候选；一般居民点及台湾市区级点在 `scale ≥ 0.002` 进入候选；“城市等级和功能”视图全部等级进入候选）与 `行政区名称标注`（自动模式按缩放切换 省名 → 市名 → 县名，也可下拉锁定仅省/市/县级名称）。标签采用右/左/上/下/斜向及带引线远位等多候选方位做碰撞避让并尽量避开圆点；选中或悬停的城市、选中的行政区强制显示名称并加高亮圈/金框；城市点标签已画出时不再重复标注同名地级市名称（无 NE 城市点的地级市仍正常显示地名），所有标签自动绕开右下角南海附图框矩形区域。县名仅使用 `geo/counties_alb/` 中真实存在的 31 个大陆省级县级边界面，港澳台无县级文件名时不请求、不伪造地名；标注只改变文字摆放，不改任何数值。

### 3. 搜索、详情档案与证据追溯
- **搜索**（快捷键 `/`）：支持省/市/县全称、简称、`short_name`、6 位区划码与主要城市中文/英文名，键盘上下选择、回车定位；自动按 3,638 条索引匹配并打开对应详情。
- **点击格详情**：展示格号、中心经纬度、面积、精确中心归属链（省/地/县）、当前值与质量徽标；若综合指标则展示**成分表 + 每个成分当前来源行政区与年份 + 原值 x、N(x)、权重 w、加权贡献 + 可用权重完整度% + 实时代入重算值**；若为行政映射指标展示**来源行政区名称与编码、来源数据年份、来源原值、本格份额与验算**，以及异步加载的**原文证据句、官方链接、SHA-256 前缀与推定年份警告**；另附格内真实设施名录摘录（官方名单/OSM POI 名）与本地块 WorldPop 四期人口/气候 7 年趋势小图。
- **城市档案**：425 个严格落入省级区划面的城市点（剔除境外邻国边城），等级标签区分首都·直辖市/直辖市/省会首府/港澳特区/台湾省（NE 原始 `featurecla` 原值附列并注明口径），展示 6 类空间功能得分条与主导功能成分公式明细，点击“在地图上居中此城市”定位。

### 4. 分析工具（顶部按钮）
- **统计表**：省（34）、地（333）、县（2,850）三级 Tab，支持文本筛选、自定义增删指标列、点击列头升降序（**null 永远排最后**）、分页、显示各单元格来源年份；导出 **UTF-8 BOM CSV**（导出全部筛选结果而非仅当前页，值列与数据年份列并列，`null` 导出为空字符串）。
- **对比**：双对象 A/B 可混合选择省、市、县、城市或六边形格（搜索选择或从详情一键“加入对比 A/B”），并排显示值、年份与口径说明、差值 `B−A` 与比值 `B/A`（仅双方非空计算）、归一化条长对比条形图与 CSV 导出。
- **趋势**：支持全国公报多年序列、省/地/县多年公报序列（及县级 WorldPop 四期人口序列）、选中格人口与气温/降水代表年序列；支持真实值或“首年=100 指数”模式；**缺年超过阈值自动断开连线，绝不按 0 填补**；附逐年数据表与 CSV 导出。
- **散点图**：任选 X/Y 指标（含综合指数），范围可选当前已加载格、当前视口内格、省级或地级官方公报值；只使用**非空配对**计算样本量 `n`、Pearson 相关系数 `r`、`r²` 与线性回归方程 `y=a+b·x`，悬停看数值、点击点定位、导出散点 CSV。
- **来源·字典·QA**：6 个 Tab 展示 8 个综合指标公式卡片、190 个可搜索数据字典、启用与排除数据源清单、港澳台与南海范围口径说明、方法与限制 Markdown 文档（实时读取 `web/docs/`）以及 QA 报告与外部链接探测明细。
- **分享链接与导出图片**：`分享` 把当前视图、字段、色带、网格模式、相机位置、选中对象、对比 A/B、主题与地名标注开关/层级编码进 URL hash 并复制剪贴板（新窗口打开验证可完整复原）；`导出图片` 生成 1920px 宽高清 PNG（含墨绿金边标题、当前地图、南海附图框、色带与缺失图例、质量等级与来源免责声明）。
- **主题切换**：右上角 `◐` 切换**暗色墨绿史诗主题**与**亮色羊皮纸主题**（所有颜色走 CSS 变量 token，两套对比度均通过自动审查）。

---

### 0. 用户第五节 27 项数据主题逐项覆盖对照

下表严格区分“纯空间实测/栅格/几何指标”与“行政公报映射估算（C 级）”以及“保留 null 无可靠数据”：

| 序号 | 要求数据主题 | 对应真实指标（前端字段下拉/统计表/图层） | 空间/行政覆盖与口径说明 |
| --- | --- | --- | --- |
| 1 | 人口总量 | `pop_total`, `pop_total_2000/2010/2020/2024`, `pop_census_official`（省表公报人口） | WorldPop 1km 2020 默认（大陆 5,780/6,153 个 25km 格非空，覆盖不足与港澳台保留 null）；31 省公报常住人口全有 |
| 2 | 人口密度 | `pop_density`（人/km²） | 格网 WorldPop 人口 / 陆域面积计算（同人口非空范围）；不继承省平均密度 |
| 3 | 城镇化率 | `urbanization_rate` | 省/市公报常住人口城镇化率继承（28 省代表值，C 级均值继承）；未披露保留 null |
| 4 | GDP | `gdp`, `civ_economy` | 省 31/31、26 个地级有公报 GDP；格网按人口份额分摊标 C 并显示来源年份与原值 |
| 5 | 人均 GDP | `gdp_per_capita` | 省/市公报均值继承（29 省代表值，C） |
| 6 | 居民收入 | `income_per_capita`, `income_urban`, `income_rural` | 30 省全体居民、30 省城镇、29 省农村可支配收入公报均值继承（C） |
| 7 | 财政收入 | `fiscal_revenue`, `fiscal_expenditure` | 31 省一般公共预算收入全有（支出 30 省），人口份额分摊标 C |
| 8 | 产业结构 | `share_primary/secondary/tertiary`, `gdp_primary/secondary/tertiary`, `industry_specialization_index`, `foreign_trade_rmb` | 省三次产业增加值 30 省、结构比重直接提取或增加值比计算；外贸人民币进出口 24 省；集中化指数公式公开 |
| 9 | 主要行业就业 | `employment_total`, `employment_primary/secondary/tertiary`, `unemployment_rate` | 全社会/分产业年末就业公报严格口径仅少数省有真实值（其余 null 绝不拿城镇新增就业冒充）；城镇调查失业率 10 省；工业就业与平均工资因机读不足全 null 明示 |
| 10 | 教育水平 | `edu_college_per_100k`, `edu_highschool_per_100k`, `edu_avg_years`, `edu_illiteracy_rate` | 七普每10万人大学/高中文化程度 31 省、平均受教育年限 31 省（2020 年口径均值继承）；文盲率机读不足保留 null |
| 11 | 高校和科研机构 | `university_count`, `undergrad_schools`, `vocational_schools`（教育部 2,919 所名单）, `university_poi_count`, `research_institute_poi_count`, `rd_expenditure`, `rd_intensity`, `patent_invention_grants` | 教育部官方高校 31 省全有并按属地人口分摊；R&D 经费与强度 31/31 全有；科研机构与高校 OSM POI 真实坐标点落格；发明专利授权 11 省 |
| 12 | 医疗资源 | `hospital_beds`, `physicians`, `health_institutions`, `beds_per_1000`, `physicians_per_1000`, `health_poi_count` | 床位 31 省全有、卫生机构 25 省、医师 16 省人口份额分摊；每千人床位/医师派生展示；OSM 医院诊所 POI 点位参考（众包密度差异注明） |
| 13 | 粮食和农业 | `grain_output`, `grain_sown_area`, `meat_output`, `aquatic_output`, `cropland_share`, `cropland_area_km2`, `grain_yield_per_ha` | WorldCover 耕地面积/占比空间实测；粮食 31 省公报耕地权重分摊；肉类 28 省、水产 24 省；单产公式公开 |
| 14 | 林地、草地、湿地 | `forest_share`, `shrub_share`, `grass_share`, `wetland_share`, `forest_coverage_official` | ESA WorldCover 陆域像元实测占比；官方林草局清查森林覆盖率 18 省单独列示并区分口径 |
| 15 | 河流、湖泊和水资源 | `river_length_km`, `lake_area_km2`（叠加层可画）, `water_resources_total`, `water_use_total`, `water_surface_total` | NE 河流长度与湖泊面积空间几何计算；用水量 11 省、水资源总量 10 省公报面积分摊；`water_surface_total` 无来源全 null |
| 16 | 地形、海拔和坡度 | `elevation_mean/min/max/relief`, `slope_mean`, `slope_gt25_share` + 山体阴影底图 | Copernicus GLO-90 本地 COG 分区统计（约 180m 概览，陆域内像元统计；坡度纬度校正米步长中心差分） |
| 17 | 气候和降水 | `temp_annual`, `precip_annual`, `solar_radiation`, `wind_speed_10m` + 7 代表年序列 | NASA POWER 2001–2024 月值合成插值（原生分辨率与单位换算全部披露） |
| 18 | 能源生产与消费 | `coal_output`, `crude_oil_output`, `natural_gas_output`, `electricity_generation`, `electricity_consumption`, `energy_consumption_sce` | 原煤 11 省、原油 4 省、天然气 4 省、发电量 20 省、用电量 10 省公报值映射；油气煤产量较低的省份保留 null 不编造 |
| 19 | 发电厂和电网相关设施 | `power_plant_count`, `power_plant_coal/hydro/solar_count`, `wind_turbine_count`, `substation_count`, `substation_hv_count`, `transmission_line_length_km`, `civ_energy` + 电厂点叠加层 | OSM/Overture 真实电力设施面/点代表点与线路精确几何（纯空间指标，不进行政平涂）；WRI GPPD MW 装机库失效全保留 null |
| 20 | 煤炭、石油、天然气和矿产 | 上述产量指标 + `quarry_site_count`, `quarry_area_km2` + 矿区叠加层；`mineral_*_reserve` | 露天矿/采石面 OSM 实测相交面积与点位；分矿种保有储量无可靠全量公开机读表保留全 null 说明 |
| 21 | 高速铁路、铁路、公路、港口和机场 | `rail_length_km`, `expressway_length_km`, `road_length_km`, `hsr_length_km`, `hsr_mileage_official`, `rail_mileage_official`, `port_count`, `port_cargo_tons`, `airport_count` | Overture 线相交长度（股道/方向线口径注明）、NE 真实机场与 MOT/NE 匹配港口点及吞吐；逐段高铁几何长保留 null，官方高铁营业里程用公报存量字段展示 |
| 22 | 物流和货运 | `freight_volume`, `freight_turnover`, `passenger_volume`, `port_cargo_prov_sum`, `port_teu_prov_sum` | 货运量 20 省、货物周转量 28 省、客运量 21 省公报值映射；港口分省吞吐汇总 18 省及 23 个匹配港点位吞吐 |
| 23 | 国家公园、自然保护区和旅游资源 | `national_park_count`, `national_parks_official`（5 园面积卡）, `protected_area_km2`, `protected_area_count`, `nature_reserve_official_count`, `national_scenic_spot_count`, `tourism_revenue`, `tourism_visitors` | 首批 5 园官方面积与来源全列；三江源/大熊猫真实 OSM 同名面上图；官方国家级自然保护区/风景名胜区名录附件真实解析（11/12 省，未下载到对应附件的省份保留 null）；旅游收入 23 省、5A 全量景区保留 null |
| 24 | 地震、洪水、台风、干旱、森林火灾等灾害 | `eq_count_m5`, `eq_energy_tj`, `eq_max_mag`, `eq_count_m4_2000`, `typhoon_point_count`, `typhoon_storm_count`, `typhoon_max_wind_ms`, `disaster_loss_flood_drought_geo`, `disaster_total_loss`, `forest_fire_count` + 震中/台风路径图层 | USGS 1900–2025 与 IBTrACS 1950–2025 真实目录空间计算；公报灾害损失如实区分合并口径与纯口径，未披露保留 null |
| 25 | 生态环境和空气质量 | `air_quality_good_days_pct`, `pm25_annual`, `surface_water_good_pct`, `pm10_annual` + 林草湿水体覆盖指标 | 优良天数 17 省、PM2.5 年均 8 省、地表水优良 8 省公报均值继承（C 标未披露 null）；MEE 月报仅部分重点区域均值与排名未拼凑；PM10 无足够机读保留 null |
| 26 | 城镇化与人口结构补充（年龄/出生死亡/性别） | `birth_rate`, `death_rate`, `natural_growth_rate`, `sex_ratio`, `aging_rate_60`, `aging_rate_65` | 出生/死亡/自然增长率约 28–30 省公报；60+/65+ 老龄化与性别比七普 31 省 |
| 27 | 城市等级与功能综合 | `city_tier` 视图 + 425 个城市档案（6 功能得分与等级） | 纯空间六类功能公式判定主导/次主导功能，等级结合区划归属与 NE featurecla/pop_max 口径 |

## 三、数据覆盖现状与诚实披露（实测口径，不含演示假数）

### 1. 官方统计覆盖（`data/processed/stats_best.parquet`，共 7,706 条代表值记录）
省级最新代表值覆盖（31 个大陆省，港澳台不在大陆公报统计范围）：

| 指标 | 大陆省级覆盖数（共31省） |
| --- | --- |
| gdp | 31/31 |
| pop_total | 31/31 |
| gdp_per_capita | 29/31 |
| income_per_capita | 30/31 |
| urbanization_rate | 28/31 |
| fiscal_revenue | 31/31 |
| rd_intensity | 31/31 |
| grain_output | 31/31 |
| hospital_beds | 31/31 |
| university_count | 31/31 |

- **GDP 最新年份**：31 个大陆省中 26 省到 **2025 年**、4 省到 **2024 年**（广东、河北、山西、江西等已补齐 2024/2025 官方公报），仅宁夏到 **2023 年**（宁夏统计局 2024/2025 综合公报正文为逐屏截图 PNG、官网无文字版，按政策不做 OCR，故诚实保留 2023 年并在年份列显著标出）。
- **地级官方公报**：`stats_best` 中有 **24 个地级单位**具备可机读公报指标（其余地级行政区在公报列表中有官方空间列展示：WorldPop 人口、面积、教育部归属高校等，未机读公报项保留“—”）。
- **县级官方指标**：未获取全国可机读的官方县级 GDP 全量数据，因此**县表绝不填县级 GDP 原值**；提供真实区划几何面积、WorldPop 县级人口（模型口径 4 期）和明确标为“所属市参考”的地级公报 GDP/人口/收入参考列（列名与颜色徽标明确标注“参考”，不与县值混淆）。
- **就业与部分行业指标**：公报机读披露率低，三次产业就业人数仅个别省有可靠绝对人数句式（其余保留 null）；严格排除“城镇新增就业”“保险从业人员”“10万人死亡率分母”等错配句式。
- **31 个格网全空指标保留全 null**：包括 WRI GPPD（下载链接 404 已排除）装机/厂数 8 项、逐机场客货吞吐 2 项（民航局公报 WAF 404 已排除）、逐段高铁走廊长度 `hsr_length_km`（Overture 无可靠高铁标记，绝不把普铁当高铁）、5A 景区全量数、分矿种保有储量 4 项、纯洪涝损失/纯旱灾面积等。界面切到这些字段显示斜纹 null 与解释横幅。

### 2. 港澳台与南海分离口径（单独说明，绝不悄悄混入或排除）
- **边界**：香港 `810000`、澳门 `820000` 用 Overture `subtype='dependency'` 陆域面（与 NE 交叉核对；澳门 IoU 较低因 NE 含海域而本工程为陆域面，详见文档）；台湾 `710000` 由 Overture 岛内行政面聚合后经规则清洗（剔除混入的东沙、南沙远海礁滩及金门关系部件，仅保留 `min_lon≥119.0E, min_lat≥21.5N` 的本岛与澎湖近岸部件，与 NE 台湾 IoU≈0.96），清洗过程与剔除部件明细记录于 `taiwan_boundary_clean_report.json`。
- **大陆公报不含港澳台**：所有行政公报来源的 GDP/收入/财政/床位/高校等指标在港澳台格自动为 `null`。
- **WorldPop `CHN` 栅格实测不覆盖港澳台陆地**：台北、香港、澳门采样均为 nodata `-99999`（且栅格南界为 `16.03°N`），故港澳台及远海覆盖不足格的格网人口一律为 `null`（绝不当 0）；而高程、坡度、气温降水、地表覆盖、设施点位、地震台风等**自然与空间连续指标在港澳台正常覆盖**。
- **金门县（350527）与重庆江北区（500105）/渝北区（500112）**：3 个县级单位保留空几何（`has_boundary=False`）与 `boundary_note` 说明原因——金门在 OSM 中归入台湾层级而民政部归福建泉州，为避免混淆两岸归属保留空面；重庆两区 OSM 画的是功能区“两江新区”，拒绝以功能区冒充法定行政区。
- **南海**：三沙市/西沙区/南沙区在 OSM 中 `country='XP'`，已按官方名称隶属海南省并在 `boundary_note` 注明；六边形 `zone='scs'` 格中远海超过 25km 无省面覆盖的格 `prov_code=null` 不摊派陆地省统计；NE 断续线为示意参考线，附图框非等比例嵌入。

---

## 四、质量检查与验证结果（自动化实测）

### 1. 数据质量检查（`python -m qa.checks`）
- **检查项总数**：14 项（用户要求 13 项全覆盖 + 第 14 项“前端来源查找与格网数值/公式一致性交叉验证”）。
- **最近一次结果**：`overall_status = warn`，其中 **pass = 9、warn = 5、fail = 0**（硬性错误 `fail=0`，保留的警告 `warn` 全部在界面“来源·字典·QA → 质量检查 QA”面板公开展示）。
- 警告项内容（按要求保留而不改数）：推定年份公报记录占比、WorldPop 模型人口与七普口径偏差、行政分摊因缺失人口格留空而覆盖率非严格 100%、L6 河口/岛屿水道微孔洞坐标、部分政府网站对外探测返回反爬/超时/少量链接失效（本地缓存 32.58 GB 原始文件 SHA-256 全部匹配）。
- 质量等级在界面中以徽标与文字双编码展示（A 官方/空间实测、B 汇编/模型口径、C 行政映射估算、null 缺失），不只依赖颜色区分。

### 2. 单元测试与真实浏览器测试
- `pytest`：`qa/test_pipeline.py`（空间索引方向、NaN 极值、线长单位、单位因子换算、下推守恒与外部总分母防放大、全国高铁存量里程不含投产增量回归测试、官方 GDP 基准值精确核对、前端 JSON 无 NaN 与来源查找一致性等）。
- 真实 Chrome（无头 CDP 协议、Node 原生 WebSocket，无第三方依赖）端到端测试 `qa/e2e_browser_test.mjs`：最近一次 **31/31 步通过**，并完成 `ui-audit.js` 结构/对比度/裁切/可访问性审查（含自检与故意注入故障自证），覆盖暗色/亮色双主题及 1440/1024/900/390px 四种视口。截图保存在 `qa/screenshots/`。
- 地名标注专项 E2E `qa/e2e_labels_test.mjs`：最近一次 **33/33 项通过**，覆盖随缩放逐级放开全部城市等级、多方位避让零重叠、选中/悬停优先与南海附图框避让、点击城市名/行政区名标签打开档案、手动层级锁定与开关、懒加载 GeoJSON 真实请求与无港澳台县名 404、分享链接复原标注设置，以及双主题多视口 `ui-audit`。

---

## 五、可重复构建与工程管线

### 一键离线重构建（使用已缓存 `data/raw/` 原始数据，不访问外网）
```bash
# 完整离线重构建 + 全量测试与 QA（全量 SHA-256 校验）
.venv/bin/python scripts/run_all.py --offline

# 离线重构建 + 连续两次聚合数值一致性哈希验证
.venv/bin/python scripts/run_all.py --offline --verify-reproducibility
```

`run_all.py` 阶段顺序：统计公报解析 → 矢量空间聚合 → 铁路/公路流式长度 → 本地 COG 地形与地表覆盖分区统计 → 台湾边界清洗与统一六边形归属 → WorldPop/NASA 人口气候 → 统一指标与综合分 → 前端数据切片 → QA 检查 → 文档生成 → pytest。

### 数据工程能力清单
- **原始/清洗分离**：原始下载存 `data/raw/`（含 `.part` 原子替换防半成品），清洗与聚合结果存 `data/processed/`，前端静态产物存 `web/data/`，中间分块缓存存 `data/interim/`。
- **下载缓存与失败重试**：`pipeline/download.py` 支持超时、指数退避重试、HTTP 状态与内容标记校验（防 WAF HTML 冒充 PDF）、原子写入。
- **增量更新**：支持 `If-None-Match`（ETag）与 `If-Modified-Since`（Last-Modified）条件请求；COG 分块按本地 GeoTIFF 存在性与 SHA-256 增量跳过。
- **版本记录**：`data/processed/version_history.json` 维护基线与变更记录（与 `DownloadManager` 格式兼容）；manifest 每条记录 `version_changed` 与 `sha256`。
- **来源追溯**：`stats_best` 每条含 `source_file, source_url, source_id, sha256, retrieved_at, snippet, page_no, quality_grade, caliber_note, year_source`；`PROV_LUT` 跨全部 manifest 汇总并做类型防御。
- **单位换算与统一编码**：所有 `unit_factors` 与 `canonical_unit` 同步写入 `indicators.yaml`（QA 逐条核对 `value ≈ raw_value × unit_factor`），统一 6 位区划码并维护外键。

---

## 六、项目目录结构

```text
china-civ-atlas/
├── README.md                     # 本文件（由 scripts/generate_docs.py 生成并同步 web/docs/）
├── config/                       # 配置层（数据源目录、指标字典、综合公式、视图与城市功能）
│   ├── sources.yaml              # 数据源清单（含港澳台/南海口径说明）与 excluded_sources
│   ├── indicators.yaml           # 指标定义、单位换算因子、有效范围、映射方式、零值策略
│   ├── composites.json           # 8 个综合指标组成字段、权重、归一化参数与缺失规则
│   ├── city_functions.json       # 6 类城市功能空间判定公式与等级口径
│   └── views.json                # 12 个主题视图、字段列表、色带配置
├── pipeline/                     # Python 数据管线（可独立运行也可由 run_all 编排）
│   ├── common.py                 # 路径、CGCS2000 Albers CRS、严格 JSON 写入、SHA-256 工具
│   ├── download.py               # 缓存/重试/超时/ETag增量/SHA-256/版本历史下载器
│   ├── admin_divisions.py        # 民政部编码与 Overture/NE 边界匹配、名称消歧与口径说明
│   ├── hexgrid.py                # L25/L12/L6 三级 pointy-top 六边形与邻接数组
│   ├── parse_stats.py            # 公报/普查/R&D/港口/林草/教育部名单正文与矢量表解析（不OCR）
│   ├── spatial_core.py           # STRtree 点落格/线相交/面相交矢量化核函数
│   ├── spatial_vectors.py        # POI/电力/保护地/NE/地震/台风矢量空间聚合与叠加层
│   ├── pop_climate_local.py      # WorldPop 栅格分区求和与 NASA 气候插值
│   ├── raster_cog_themes.py      # Copernicus DEM 与 ESA WorldCover COG 分块缓存与统计
│   ├── indicators.py             # 统一指标映射、派生公式、8 个综合分与守恒报告
│   ├── fix_taiwan_geometry.py    # 台湾远海关系部件清洗与统一格中心归属链（幂等可重复）
│   └── build_web.py              # 前端块切片、Albers 边界、三级表/序列、城市档案与字典打包
├── scripts/
│   ├── run_all.py                # 一键可重复离线构建总控与可重复性哈希验证
│   ├── compute_transport_lines.py# 50M 路段流式筛选与铁路/高速/主路长度聚合
│   ├── generate_docs.py          # 文档生成器（docs/ 与 web/docs/ 同步）
│   └── serve.py                  # 一键本地静态服务器（自动避让端口占用）
├── qa/
│   ├── checks.py                 # 13+1 项自动化数据质量检查（输出 qa_report 与 link_check）
│   ├── test_pipeline.py          # pytest 单元与基准回归测试
│   ├── e2e_browser_test.mjs      # 无头 Chrome CDP 真实浏览器 31+ 步端到端测试
│   ├── e2e_labels_test.mjs       # 地名标注、标签交互与多方位避让专项端到端测试
│   └── screenshots/              # 关键状态与主题截图、导出 PNG 样本
├── data/
│   ├── raw/                      # 原始下载与本地 COG 分块缓存（含 download_manifest*.json 与 SHA-256）
│   ├── interim/                  # 中间分块与原始几何备份
│   └── processed/                # 清洗后 Parquet/CSV、统计与空间构建报告、version_history.json
├── docs/                         # 方法与限制文档源（同步拷贝到 web/docs/ 供前端读取）
│   ├── DATA_DICTIONARY.md        # 190+8 指标完整数据字典（自动）
│   ├── SOURCES.md                # 数据源、排除源与下载清单（自动）
│   ├── METHODOLOGY.md            # 空间映射、物理/统计公式与算例
│   └── LIMITATIONS.md            # 范围、偏差、缺失与不确定性诚实披露
└── web/                          # 纯静态前端（原生 JS + Canvas）
    ├── index.html, styles.css
    ├── js/                       # util, data, charts, map, panels, main（6 个原生模块）
    ├── docs/                     # 与 docs/ 同步的 Markdown 文档（前端 fetch 渲染）
    └── data/                     # 预打包块、GeoJSON 叠加层、表、元数据、QA 报告与地形底图
```

## 七、文档索引
- 指标与公式完整明细：`docs/DATA_DICTIONARY.md`（前端“来源·字典·QA → 数据字典”亦可查）
- 数据源、排除源、许可证与下载清单：`docs/SOURCES.md`
- 空间映射公式、物理模型与实时代入算例：`docs/METHODOLOGY.md`
- 港澳台/南海/缺失/偏差/不确定性限制说明：`docs/LIMITATIONS.md`
