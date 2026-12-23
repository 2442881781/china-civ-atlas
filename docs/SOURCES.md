# 数据源清单与下载版本记录（自动生成）

更新时间：配置 `updated_at=2026-12-22`；本清单由 `scripts/generate_docs.py` 直接读取 `config/sources.yaml` 与 `data/raw/download_manifest*.json` 生成。

## 1. 合法访问与使用政策

- 不使用 API 密钥、密码或私人凭据；所有外部 HTTP 请求均设置超时（连接/读取超时）与失败重试上限，WAF 拦截/验证码/付费墙/登录墙一律停止该来源。

- 不依赖无法核验的转载网站数据；唯一非统计局官网直发的公报文字件为浙江公报央广网刊发版（来源标注浙江日报、编制为浙江省统计局/国家统计局浙江调查总队），已降级质量等级 B+ 并在记录 `quality_grade` 与 `caliber_note` 显著标明；广东 2025 补充指标取自广东省人民政府门户网站《经济发展》栏目（非完整公报全文，单独 `method='prov_gov_official_page'` 标明）。

- 对无文字层的 JPG 表格或扫描图片 PDF 一律**不做 OCR 数字识别**（保留原始文件与跳过原因记录）。


### 1.5 用户列举权威机构/渠道逐项落实对照（透明交代未直接采用者的原因）

| 机构/渠道 | 实际获取与缓存情况 | 采用范围或未直接采用原因与合法替代 |
| --- | --- | --- |
| 国家统计局 | 国家年度统计公报 HTML/表、第六/七次人口普查公报、全国科技经费投入公报、数据发布索引 | 已采用（`nbs_annual_communique`、`nbs_census_bulletins`、`nbs_rd_communique`）；`data.stats.gov.cn` easyquery API 因 WAF UrlACL 403 列入排除源 |
| 各省市统计年鉴 / 统计公报 | 31 省统计公报（含广东/河北/山西/江西 2024–2025 官网直发补缺、浙江央广网刊发全文降级 B+ 标注） | 公报 HTML 与矢量文字 PDF 已解析（省核心指标 31/31 覆盖）；统计年鉴网页内嵌 `.jpg` 表格不做 OCR，故县/部分专题指标保留 null |
| 自然资源部 | 中国自然资源公报、矿产资源报告、三调公报入口（`mnr_bulletin` 18 个文件已缓存登记 SHA-256） | 已下载登记但未作为数值主源：矿产资源/国土调查分项报告多为大 PDF 图表或口径复杂，未强行提取避免错配；矿产主题用省公报原煤/原油/天然气产量与 OSM 露天开采面呈现 |
| 生态环境部 | 生态环境状况公报、城市空气质量月报 HTML/PDF（`mee_*` 约 95 个文件已缓存） | 省公报空气质量优良率 17 省、PM2.5 8 省已解析；MEE 月报部分 PDF 无文字层跳过不 OCR，且有文字月报仅披露前/后 20 城市名单与重点区域均值，未拼凑成全国城市浓度表 |
| 水利部 | 中国水资源公报、水旱灾害防御公报、水土保持公报（`mwr_*` 共 64 个文件已缓存登记） | 多份 60–80MB 公报为扫描图片 PDF 无文字层（`skipped_image_pdfs.json` 登记），不做 OCR；水资源/用水指标改由省公报可机读正文提取（水资源总量 10 省、用水 11 省） |
| 交通运输部 | 港口货物/集装箱吞吐年度 PDF（12 月期自年初累计）、交通运输行业发展统计公报、官网发布的民航月报 | 已采用：港口解析 268 条港口-年记录并分省汇总（18 省货吞吐、16 省 TEU）；货运周转量等取省公报 |
| 民航局 | `caac.gov.cn` 公报文章与栏目直连均 HTTP 404（WAF） | 列入 `excluded_sources`；机场点位用 Natural Earth 真实坐标机场（`type` 主要/中型），民航客运改用交通运输部官网民航统计 PDF 与省公报民航旅客吞吐 `civil_air_pax`，逐机场吞吐保留 null |
| 国家铁路局 | 铁道统计公报 2019–2025（`nra_bulletin` 7 个 HTML） | 已采用：全国铁路营业里程（16.5 万 km）与高铁营业里程存量序列（3.5→5.0 万 km，严格剔除投产新线增量）；省级里程另取省公报 |
| 国家能源局 | 电力工业统计、可再生能源并网运行公开信息（`nea` 5 个文件缓存） | 部分发布会网页口径非结构化；装机与发电指标主要取各省统计公报（装机 9 省 MW、发电 20 省亿千瓦时）与 OSM 电厂/风机/变电站/线路真实几何设施补充 |
| 中国气象局 | 地面气象站点资料公开服务需实名注册申请或仅提供个站查询，无免登录批量全国格点包 | 气象要素采用 NASA POWER 公开免登录格网再分析数据（MERRA-2 温/湿/风与 1° 辐射，2001–2024 月值），公开合法且口径可复算；未抓取需登录的气象库 |
| 中国地震局 | 地震速报公开网页多为近期滚动列表或分页接口不稳定，历史完整目录公开批量接口未稳定直连 | 地震采用 USGS ComCat 公开事件目录（免密钥、全球统一震级与坐标、含中国及邻区完整历史窗口 GeoJSON，SHA-256 已缓存），按 ID 去重并注明 mb/Mw 混合口径 |
| 应急管理部 / 国家防灾减灾 | 全国自然灾害基本情况年度公报 HTML（`mem_annual`）与第一次全国自然灾害综合风险普查公报（`mem_risk`） | 已采用/部分采用：全国自然灾害直接经济损失等由解析器提取（`disaster_total_loss` 等），风险普查公报用于参考口径；省洪旱分灾种损失因公报常合并报告而单列合并指标，不冒充纯洪涝 |
| 教育部 | 全国普通高等学校名单官方 `.xls`（截至 2025-06-20） | 已完整解析 2,919 所普通高校（31 省全有，含本科/专科层次与所在地），另按历年高校名单栏目做追溯；R&D 经费与强度 31 省全有 |
| 卫生健康部门 | `nhc.gov.cn` 直连返回 HTTP 412 WAF 拦截 | 列入 `excluded_sources` 不绕过；医疗资源改用各省统计公报医疗卫生机构床位（31 省）、机构数（25 省）、执业（助理）医师（16 省）及 OSM 医疗 POI 点位参考 |
| 国家林业和草原局 / 国家公园局 | 国家级自然保护区与国家级风景名胜区名录附件、首批国家公园面积官方原文 | 已采用：保护区/风景名胜区 255 条名录解析（部分公布函只下载到其中一类附件的省份保留 null 不补 0）；首批 5 个国家公园官方面积与证据句完整提取 |
| 中国地质调查局 | 地质图/矿产在线服务多依赖地图服务接口或部分需注册，未见稳定免登录矿产地批量公开数据包 | 矿产与矿业活动采用省公报原煤/原油/天然气产量、MNR 报告登记与 Overture/OSM 露天矿/采石场真实多边形（26,458 面），不虚构矿产地坐标或储量 |
| 各地政府数据开放平台 | 部分省市政府公报公开页面（如江西新站 content_ 全文 HTML、芜湖/铜陵公报、广东政府门户） | 合规直连公开 HTML 已用于补缺并登记 URL/SHA-256；遇 JS 模板壳无数据、软 404 撤稿页或反爬页面均跳过不入库 |
| OpenStreetMap / Overture | Overture release 2026-12-16.0 原始 S3 Parquet 分块下载（行政区划、交通段、基础设施、POI、保护地） | 已采用（ODbL-1.0 / CDLA-Permissive-2.0）；众包覆盖偏差在口径与质量等级中显著标注 |
| Natural Earth | 10m `_chn` 国界、省界、海岸、河流、湖泊、机场、港口、居民点、断续线参考与岛礁 23 个 zip | 已采用（公有领域）；制图示意线与小规模点位库局限已注明 |
| NASA | NASA POWER 气象与辐射公开网格 API（280 个分块 JSON 免密钥） | 已采用；NASA Earthdata 因需登录令牌列入排除源 |
| USGS | USGS ComCat 地震目录 GeoJSON 下载窗口（无截断 count 核对） | 已采用；USGS MRDS 矿床网页 403 列入排除源 |
| ESA | ESA WorldCover 2021 v200 公开 S3 COG（CC-BY-4.0）与 Copernicus DEM GLO-90（ESA/DLR 公开 S3 COG） | 已采用（免登录公开 COG）；JRC GHSL FTP 因官方假期停机维护排除，GlobeLand30 因注册登录排除，均改用上述免登录数据 |

## 2. 启用的数据源目录

| ID | 名称 | 发布机构 | 下载/来源地址 | 发布日期 | 数据年份 | 统计口径 | 层级 | 单位 | 格式 | 许可证 | 质量说明 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `mca_codes_2024` | 2024年中华人民共和国县以上行政区划代码 | 中华人民共和国民政部 | https://www.mca.gov.cn/mzsj/xzqh/2025/202401xzqh.html | 2025-04-25 | 2024 | 全国县以上行政区划；开发区、园区等功能区不在范围；台湾省、香港、澳门暂缺地市和区县信息；标记*的XX90汇总码为省直辖县级汇总码 | 省、地、县 | 6位行政区划代码（GB/T 2260） | html (Excel HTML) | 政府公开政务信息（民政部网站公开发布，注明来源使用） | A：官方权威区划代码与名称；不含功能区非法定区划；乡镇级仅公布变更部分。 |
| `mca_below_2024` | 2024年中华人民共和国县以下行政区划代码变更情况 | 中华人民共和国民政部 | https://www.mca.gov.cn/mzsj/xzqh/2025/202402xzqh.html | 2025-04-25 | 2024 | 2024年度乡级区划代码变更记录（9位乡级代码）及批复文号 | 乡、镇、街道（变更部分） | 9位乡级代码 | html | 政府公开政务信息 | A：仅含当年变更的乡级区划代码，不是全国全部乡镇完整名录；完整度在界面明确说明。 |
| `mca_stats_index` | 民政部统计数据与行政区划统计（季度民政统计数据索引） | 中华人民共和国民政部 | https://www.mca.gov.cn/n156/n2679/ | 2026 | 2025 | 分省行政区划单位数（地级、县级、镇/乡/街道数量）等民政季度统计表 | 省 | 个/万人/亿元（按表） | html index | 政府公开政务信息 | A：索引页，子表 URL 由管线从该页发现并记录来源链。 |
| `mca_codes_index` | 民政部行政区划代码历史年度索引 | 中华人民共和国民政部 | https://www.mca.gov.cn/n156/n186/ | 2024-04-25 | 2018-2023 | 历年县以上行政区划代码及变更情况索引 | 省、地、县 | 代码 | html index | 政府公开政务信息 | A：用于追踪撤县设区、县改市等代码变更历史。 |
| `overture_divisions` | Overture Maps Divisions GeoParquet（含 OSM 来源行政区划面） | Overture Maps Foundation（底层来源 OpenStreetMap contributors） | https://www.stats.gov.cn/ | 2026-12-16 | 2026 | 全球行政边界；中国区域筛选 country=CN 及 bbox(73,17)-(135.5,54.5)；OSM admin_level=4/6/7/8 对应省/地县/乡等层级，按名称与民政部码匹配 | 省、地、县、部分乡镇 | WGS84 经纬度多边形 | GeoParquet (WKB, ODbL/OSM + CDLA-Permissive-2.0 Overture) | ODbL-1.0（OpenStreetMap 派生几何）与 CDLA-Permissive-2.0（Overture 数据集）；需署名 © OpenStreetMap contributors 与 Overture Maps Foundation | B：众包边界，非自然资源部官方勘定界；用于空间可视化与面积映射，省级另用 Natural Earth 交叉核验；乡镇面仅覆盖 OSM 已绘制部分，明确标记非完整乡镇名录。 |
| `ne_admin0_chn` | Natural Earth 10m Admin 0 Countries（中国视角版 _chn） | Natural Earth | https://naturalearth.s3.amazonaws.com/10m_cultural/ne_10m_admin_0_countries_chn.zip | 2022-05-01 | 2022 | 国家尺度主权与国界表示（_chn 为中国官方视角表示版本）；含陆地与附属岛屿几何 | 国家 | 经纬度多边形 (WGS84) | Shapefile in zip | Public Domain (CC0) | B：1:10m 小比例尺制图综合边界；提供中国视角国界参考，非 1:100万 法定勘界线。 |
| `ne_admin1` | Natural Earth 10m Admin 1 States and Provinces | Natural Earth | https://naturalearth.s3.amazonaws.com/10m_cultural/ne_10m_admin_1_states_provinces.zip | 2022-05-01 | 2022 | 省级行政区面（含 ISO_3166_2 / postal / name_zh 等字段）；单独核验港澳台记录 | 省 | 经纬度多边形 (WGS84) | Shapefile in zip | Public Domain (CC0) | B：小比例尺制图边界；与民政部代码通过 iso_3166_2 (CN-XX) 显式映射，港澳台映射单独记录。 |
| `ne_maritime_chn` | Natural Earth 10m Boundary Lines Maritime Indicator（_chn 中国视角版） | Natural Earth | https://naturalearth.s3.amazonaws.com/10m_cultural/ne_10m_admin_0_boundary_lines_maritime_indicator_chn.zip | 2022-05-01 | 2022 | 中国视角海上边界指标线；用于标示南海诸岛相关示意参考线（非精确法定坐标点连线） | 海域示意线 | 经纬度线 (WGS84) | Shapefile in zip | Public Domain (CC0) | C：制图示意线，非海洋划界精确测量坐标；界面与文档明确声明边界仅供数据可视化参考。 |
| `ne_physical_base` | Natural Earth 10m 基础自然地理图层（陆地、海岸线、河流中心线、湖泊、自然区域与山峰点） | Natural Earth | https://naturalearth.s3.amazonaws.com/10m_physical/ne_10m_land.zip | 2022-05-01 | 2022 | 全球河流、湖泊、陆地、海岸线、自然地理区域、高程山峰点、冰川、公园与保护地；中国范围按 bbox 空间裁剪 | 线/面/点要素 | km、km²、m（按原字段） | Shapefile in zip | Public Domain (CC0) | B：小比例尺制图综合水系与地名点；河流长度/湖泊面积为几何量算，非水利部断面实测。 |
| `ne_transport_pois` | Natural Earth 10m 交通与城市点位（机场、港口、铁路、公路、居民点） | Natural Earth | https://naturalearth.s3.amazonaws.com/10m_cultural/ne_10m_airports.zip | 2022-05-01 | 2022 | 全球机场（含IATA/ICAO）、港口、铁路、公路线、居民点（含pop_max估计人口）及城市建成区面；pop_max 各城市普查年份不一 | 点/线/面 | km、m（pop_max 为人） | Shapefile in zip | Public Domain (CC0) | B：pop_max 为 NE 整理的城市人口估计值且基准年不一（约2010-2020），界面显示年份与质量提示；交通线长度由相交几何精确计算。 |
| `overture_transport` | Overture Maps Transportation Segments（OSM 道路与铁路段） | Overture Maps Foundation / OpenStreetMap contributors | https://www.stats.gov.cn/ | 2026-12-16 | 2026 | 中国范围 bbox 内 OSM 公路（motorway/trunk/primary 等 class）与铁路段；几何相交长度 | 路段（聚合到六边形） | km | GeoParquet | ODbL-1.0 (OSM) / CDLA-Permissive-2.0 (Overture) | B：OSM 路网在中国发达地区覆盖较好，偏远地区存在缺漏；里程为几何相交长度，与交通部营业里程统计口径不同。 |
| `overture_places` | Overture Maps Places POI（医院、高校/学校、交通枢纽、景区等） | Overture Maps Foundation（聚合 OpenStreetMap、Microsoft 等来源，逐行 sources 字段记录） | https://www.stats.gov.cn/ | 2026-12-16 | 2026 | 中国 bbox 范围内 POI，按 categories.primary 精确分类；坐标为 OSM/贡献者点位 | 点位（坐标落点到六边形） | 个/处 | GeoParquet | ODbL-1.0 / CDLA-Permissive-2.0（详见逐行 sources.license） | B：POI 为兴趣点设施位置，非卫生/教育部门行政统计全部机构数；与统计公报机构数并列展示并注明口径差异。 |
| `overture_base_infra` | Overture Maps Base 基础设施与土地利用（电网设施、变电站、线路、保护地等） | Overture Maps Foundation / OpenStreetMap contributors | https://www.stats.gov.cn/ | 2026-12-16 | 2026 | 中国 bbox 内 base/infrastructure（电力线路、变电站、通信等 subtype）及 base/land_use 中保护地/公园类面 | 线/面（聚合到六边形） | km、km²、个 | GeoParquet | ODbL-1.0 (OSM) / CDLA-Permissive-2.0 (Overture) | B：电网设施为 OSM 测绘的输电线路与变电站子集，非电网公司全部资产台账；明确标注覆盖口径。 |
| `worldpop_pop_1km` | WorldPop 中国 1km 格网人口（Global_2000_2020_1km 与 Global_2015_2030 R2024B/R2025A） | WorldPop（University of Southampton / WorldPop Research Group） | https://data.worldpop.org/GIS/Population/Global_2000_2020_1km/2020/CHN/chn_ppp_2020_1km_Aggregated.tif | 2020-06-22 | 2000, 2010, 2020（另探测 R2024B/R2025A 新年份） | 中国范围 1km 格网常住人口空间分布（WorldPop 建模栅格人口，非逐人行政登记；国家汇总口径为 UN 校准或普查校准，按具体文件名与元数据说明） | 1km 栅格（分区求和到六边形/行政区） | 人 | GeoTIFF (WGS84) | CC BY 4.0 (International) / WorldPop 数据使用条款（要求署名） | A-：空间分布为模型栅格化结果；其全国总量可与普查/公报核对（QA 中输出比值），区域内部空间分布误差需明示。 |
| `nbs_annual_communique` | 国民经济和社会发展统计公报（国家统计局年度公报 HTML 与内嵌表格） | 国家统计局 | https://www.stats.gov.cn/sj/tjgb/ndtjgb/ | 2002-2026 | 2001-2025 | 全国口径年度经济社会发展统计公报；部分公报明确不含港澳台，按公报注释逐条记录 | 全国 | 亿元、万人、万吨、亿千瓦时等（原表原注） | HTML + HTML <table> | 政府公开统计信息（国家统计局版权页：引用需注明来源） | A：官方权威发布，部分早期公报为纯文本段落，正则提取附带原文句子作为证据；提取失败保留 null。 |
| `nbs_census_bulletins` | 人口普查公报专栏（含第七次、第六次人口普查公报及分地区受教育/城镇化/年龄结构） | 国家统计局 / 国务院人口普查领导小组办公室 | https://www.stats.gov.cn/sj/tjgb/rkpcgb/ | 2010-2021 | 2010, 2020 | 大陆31个省、自治区、直辖市（普查公报注明不含港澳台或单独列示）分地区常住人口、性别比、年龄、城镇化、每10万人受教育程度 | 省（大陆31省） | 人、%、人/10万人 | HTML / 内嵌表格（个别公告若仅 JPG 则跳过该表并记录，不 OCR） | 政府公开统计信息 | A：普查时点常住人口口径（2020-11-01 零时）；与年度抽样推算常住人口存在口径差异，明确区分。 |
| `nbs_data_release_index` | 国家统计局数据发布索引（含能源生产、工业生产、科技经费投入统计公报等） | 国家统计局 | https://www.stats.gov.cn/sj/zxfb/ | 2018-2026 | 2018-2025 | 全国与分地区月度/年度产品产量、能源生产、R&D 经费等官方发布 | 全国/省 | 原表注明 | HTML | 政府公开统计信息 | A：只解析 HTML <table> 或正文明确数字；若为图片表则跳过并标缺失。 |
| `provincial_stats_bureaus` | 各省、自治区、直辖市统计局年度国民经济和社会发展统计公报（省级公开数据） | 31个省级统计局（港澳台另列） | https://www.stats.gov.cn/xglj/gjjtj/202302/t20230219_1913504.html | 2019–2026（各省历年公报各自发布日期，见各记录发布日期或原文） | 2015-2024（按各省公报实际年份） | 各省年度统计公报（常住人口或户籍人口、现价 GDP、人均 GDP、三次产业、居民收入、财政、粮食、教育、卫生、货运、旅游等，按各省口径注释） | 省（部分省局汇总页链接到地市公报） | 万人/人、亿元/万元/元、万吨、万千瓦等（自动单位换算并记录） | HTML + HTML <table> | 政府公开统计信息 | A-：各省统计口径、价格可比价与现价、户籍与常住口径可能不同；每条数值保留原文句子证据与单位换算因子；未解析字段保留 null。 |
| `copernicus_dem_glo90` | Copernicus DEM GLO-90（30弧秒 ≈ 90m 数字表面模型，公开 S3 COG） | European Space Agency (ESA) / DLR（Copernicus DEM 公开数据集） | https://copernicus-dem-90m.s3.amazonaws.com/ | 2021 | DSM 采集约 2011-2015（TanDEM-X 任务） | 全球 30 arc-second 数字表面高程（DSM，含地表建筑/植被影响，非裸地 DTM）；中国陆域及近岸按分块窗口读取 | 1°×1° COG 瓦片（分区统计到六边形） | m（高程）、度（坡度，由邻域梯度计算） | Cloud Optimized GeoTIFF (float32, WGS84) | Copernicus DEM Licence（开放免费使用，需署名 ESA/DLR；商用非商用均允许，按许可文本署名） | A-：DSM 非 DTM；坡度与起伏度由 DEM 数值梯度计算（非测站点实测坡度）；按 3 弧秒（90m）或概览 ~180m 像元计算，分块均值到六边形。 |
| `esa_worldcover_2021` | ESA WorldCover 2021 v200 10m 全球土地覆盖产品 | European Space Agency (ESA) | https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_N39E111_Map.tif | 2021-10 | 2021 | 2021 年全球 10m 土地覆盖分类（11 类：10树/林、20灌丛、30草地、40耕地、50建成区、60裸地、70冰雪、80水体、90草本湿地、95红树林、100苔藓地衣）；中国陆域分块读取概览层做类别面积统计 | 10m 栅格（概览层聚合面积加权到六边形） | 面积占比（0-1）或百分比（%）、面积 km² | Cloud Optimized GeoTIFF (uint8, WGS84) | CC BY 4.0 | A-：分类为遥感模型分类结果，总体精度约 74-76%（ESA 官方声明）；湿地仅指 90 类草本湿地（不含全部内陆水体/稻田湿地口径）；国土三调口径另列自然资源部公报，二者不混加。 |
| `mwr_water_bulletin` | 中国水资源公报、中国水旱灾害防御公报、水土保持公报（水利部） | 中华人民共和国水利部 | http://www.mwr.gov.cn/sj/tjgb/szygb/ | 2015-2026 | 2014-2025（按公报实际年份） | 全国及分省水资源总量、地表/地下水资源量、供用水量、洪涝干旱受灾人口/面积/直接经济损失、水土流失面积 | 省/全国 | 亿m³、万人、千公顷、亿元、km²（原表注明） | HTML 链接到 PDF（pdfplumber 仅提取可选文本，不 OCR） | 政府公开统计公报 | A-：分省表经 pdfplumber 解析后逐行校验省份名与数值个数；解析不全的行保留 null 并记录原 PDF 页码。 |
| `mnr_natural_resources` | 中国自然资源公报、第三次全国国土调查主要数据公报、矿产地质相关年报（自然资源部） | 中华人民共和国自然资源部 | https://www.mnr.gov.cn/sj/ | 2021-2026 | 2019-2025 | 全国耕地/林地/草地/湿地等国土面积、自然保护地、地质灾害发生数、矿产资源储量等 | 全国（部分公报分省） | 万公顷/万km²/亿吨/处（原表注明） | HTML / 矢量 PDF | 政府公开政务信息 | A：国土调查口径与 ESA 遥感分类口径不同，界面分开标注，不相加。 |
| `nasa_power_grid` | NASA POWER 气象与太阳能网格数据（MERRA-2 / GEOS 同化再分析，monthly & climatology regional） | NASA Langley Research Center (POWER Project) | https://power.larc.nasa.gov/api/temporal/climatology/regional | 持续更新 | 2001-2024（逐月），长期气候态（API header 返回具体时段） | 0.625°经度 × 0.5°纬度 网格：2m气温(T2M)、校正降水(PRECTOTCORR)、地表短波辐射(ALLSKY_SFC_SW_DWN)、10m风速(WS10M)、2m最高温(T2M_MAX)；按双线性插值到六边形中心并注明源网格分辨率 | 0.5°×0.625° 网格（空间插值到六边形） | °C、mm/day（换算为 mm/月时乘当月天数）、kWh/m²/day、m/s（严格按响应 parameters.units 字段核对） | JSON (GeoJSON FeatureCollection) | Public Domain / NASA 数据使用政策（要求注明 NASA POWER 来源，非政府背书声明） | B+：卫星/再分析同化网格，非地面气象站观测；山区和海岛局地降水误差较大；界面标注“再分析网格估算值”。 |
| `nea_energy` | 国家能源局电力与可再生能源并网运行统计/发布会公开数据 | 国家能源局 | https://www.nea.gov.cn/ | 2018-2026 | 2018-2025 | 全国及可获取分省的水电、风电、光伏、生物质发电装机与发电量、能源消费结构等（仅解析 HTML 文本/表格） | 全国（分省需核验出处页） | 万千瓦/亿千瓦、亿千瓦时（换算为 MW / TWh 并记录） | HTML | 政府公开信息 | A-：NEA 新闻发布实录包含大量全国总量；分省数值仅在正文或表格明确给出省份与口径时录入。 |
| `mot_transport` | 交通运输部港口货物/集装箱吞吐量、公路水路/交通运输行业发展统计公报 | 中华人民共和国交通运输部 | https://www.mot.gov.cn/shuju/tongjishuju/gangkoutuntuliang/ | 2015-2026 | 2014-2025 | 全国及分港口货物/集装箱吞吐量、公路里程、内河航道、货运量、客货运输；公报原注不含港澳台 | 全国/省/港口点 | 万吨、万TEU、万公里、公里、亿吨公里（按表注明） | HTML + HTML <table> / PDF | 政府公开统计信息 | A：港口坐标通过名称匹配 Natural Earth ports 或 Overture 港口点位，匹配不上的港口保留在统计表但不伪造坐标（不参与点位映射）。 |
| `mct_culture_tourism` | 文化和旅游部统计公报与 5A 级旅游景区公开名单 | 中华人民共和国文化和旅游部 | https://www.mct.gov.cn/ | 2018-2026 | 2017-2025 | 全国文化、文物和旅游统计数据及国家级 5A 景区名单（不含港澳台景区） | 全国/景区（按省名列示） | 家、万人次、亿元 | HTML | 政府公开政务信息 | A-：5A 名单为景区名录与所在省份（部分含具体地市）；坐标仅在有可核验点位来源时关联，否则按所在城市/县代表点落点并标明。 |
| `nfga_forestry` | 国家林业和草原局统计年鉴入口、森林资源/自然保护地/国家公园公开资料 | 国家林业和草原局（国家公园管理局） | https://www.forestry.gov.cn/lyDetail.htm?30035 | 2024 | 2020-2024 | 森林面积、森林覆盖率、草原综合植被盖度、自然保护地与国家公园公开资料（具体口径按原文注明） | 全国/省（按公开表实际覆盖） | 万公顷、%、个 | HTML / PDF / XLS | 政府公开政务信息 | A-：森林覆盖率（郁闭度口径）与 ESA WorldCover 10% 阈值树覆盖面积占比不同，两者分别展示并说明口径差异。 |
| `moe_universities_2025` | 全国普通高等学校名单（截至 2025 年 6 月 20 日） | 中华人民共和国教育部 | https://www.moe.gov.cn/jyb_xxgk/s5743/s5744/202506/W020250627301230138068.xls | 2025-06-27 | 2025 | 中国内地普通高等学校（本科、专科/高职，按省分组，含学校标识码、主管部门、所在地市、办学层次、备注；不含港澳台高校） | 高校点位（所在地市代表点落点）/ 省汇总 | 所 | XLS (BIFF8) | 政府公开政务信息 | A：官方名单精确到所；原表仅给“所在地”城市名，无经纬度，故采用所在地行政区代表点映射并在界面注明（同城多校聚合于该代表点所在格，不伪造校园坐标）。 |
| `moe_universities_index` | 教育部高等学校名单历年栏目（用于提取往年高校名单） | 中华人民共和国教育部 | https://www.moe.gov.cn/jyb_xxgk/s5743/s5744/ | 2021-2025 | 2021-2025 | 历年普通高等学校名单附件（XLS/XLSX） | 高校/省 | 所 | HTML index -> XLS | 政府公开政务信息 | A：用于高校数量历年变化与省域科研/高教能力趋势。 |
| `usgs_earthquakes` | USGS ANSS Comprehensive Catalog (ComCat) FDSN Event Web Service 地震目录 | U.S. Geological Survey (USGS) Earthquake Hazards Program | https://earthquake.usgs.gov/fdsnws/event/1/query?format=geojson&starttime=1900-01-01&endtime=2025-12-31&minlatitude=17&maxlatitude=54.5&minlongitude=72&maxlongitude=136&minmagnitude=5.0&eventtype=earthquake&limit=20000&orderby=time-asc | 实时滚动更新（抓取日期见 retrieved_at） | 1900-2025 | 中国周边 bbox(72-136E, 17-54.5N) M>=5.0 地震目录（震级矩震级/体波震级按 properties.magType 原样记录），并补充 2000-2025 M>=4.0 目录 | 地震点（震中坐标落点） | 震级 M、深度 km、能量焦耳 J = 10^(1.5*M + 4.8)（标准 Gutenberg-Richter 经验式，明确公式） | GeoJSON | Public Domain (USGS) | A-：USGS ComCat 汇编多机构台网解（含 CENC/ISC 等贡献），早期小震与深源震完整性受历史监测网限制；M<4.0 事件不纳入以避免目录不完整偏差。 |
| `ibtracs_wp` | IBTrACS v04r01 西北太平洋热带气旋最佳路径数据集（CSV） | NOAA National Centers for Environmental Information (NCEI) / WMO 热带气旋最佳路径归档 | https://www.ncei.noaa.gov/data/international-best-track-archive-for-climate-stewardship-ibtracs/v04r01/access/csv/ibtracs.WP.list.v04r01.csv | 滚动更新至 2025/2026 季节 | 1842-2025/2026 | 西北太平洋（含南海）热带气旋轨迹点（经纬度、时间、风速 knot、气压 hPa、各机构风压字段 USA/CMA/JMA/HKO 等、风暴名称与季节） | 轨迹点（聚合影响圆/缓冲区到六边形） | knot（1 knot = 0.514444 m/s，换算公式公开）、hPa | CSV | Public Domain (NOAA / US Government) | A：多机构最佳路径融合产品（CMA、JMA、JTWC 等风速口径略有差异，优先记录 USA 与 CMA 风速并注明选用字段）；1970 年前卫星前时代弱风暴可能漏记。 |
| `mem_disaster_annual` | 应急管理部全国自然灾害基本情况（年度/月度） | 中华人民共和国应急管理部 / 国家防灾减灾救灾委员会办公室 | https://www.mem.gov.cn/xw/yjglbgzdt/202501/t20250117_518491.shtml | 2019-2026 | 2018-2025 | 全国自然灾害总体与分灾种（洪涝地质、台风、干旱、地震、风雹、低温雪灾、森林草原火灾）受灾人次、死亡失踪、农作物受灾面积、直接经济损失；部分公报附分省或重大灾害说明 | 全国（附特定重大事件点名） | 万人次/万人、人、千公顷、亿元（换算记录） | HTML | 政府公开信息 | A：全国年度灾情用于全国趋势与校验；分灾种全国损失不直接摊派到省份，空间分布由普查风险公报与实证事件（台风路径、地震震中、洪旱公报、地质灾害点）提供并明确标注。 |
| `mem_risk_census_2024` | 第一次全国自然灾害综合风险普查公报汇编（1-11号公报） | 国务院第一次全国自然灾害综合风险普查领导小组办公室 / 应急管理部等 | https://www.mem.gov.cn/xw/yjglbgzdt/202405/t20240507_487067.shtml | 2024-05-07 | 2020-2022 普查基准（历史灾种回溯年份各异，按各公报正文） | 全国及分省地震、地质、气象（暴雨/台风/干旱/高温等）、水旱、森林草原火灾等灾种风险区划与历史灾害普查统计 | 全国/省（部分给市/县统计表） | 处、万km²、万人、亿元、次数等（按各公报表格） | HTML 附件 PDF（矢量 PDF，pdfplumber 文本/表格提取，不 OCR） | 政府公开政务信息 | A：权威风险普查成果；空间聚合到格网时仅使用明确可映射的指标（如分省指标面积加权仅作省级展示或明确标为省域下推估算），灾害风险格网指数另由实证点线面数据构成并公开公式。 |
| `mee_ecology` | 生态环境部全国生态环境状况公报、城市空气质量状况报告与地表水环境质量 | 中华人民共和国生态环境部 | https://www.mee.gov.cn/hjzl/zghjzkgb/ | 2018-2026 | 2018-2025 | 全国及分省/重点城市 PM2.5、PM10、SO2、NO2 平均浓度，空气质量优良天数比例，地表水优良（Ⅰ-Ⅲ类）断面比例；具体口径（339城/地级及以上城市/168城）按各期原文记录 | 全国/省/城市 | μg/m³、mg/m³、%、天 | HTML / PDF | 政府公开政务信息 | A：重点城市监测均值与全省人口/面积平均值口径不同；PM2.5 浓度单位 μg/m³ 与优良天数比例 % 分开存储。 |
| `nbs_rd_communique` | 全国科技经费投入统计公报 | 国家统计局、科学技术部、财政部 | https://www.stats.gov.cn/sj/tjgb/rdpcgb/qgkjjftrtjgb/202302/t20230206_1902121.html | 2019–2026（按各期公报官方发布日期，详见各记录 source_url 原文） | 2010–2025 | 全国及分地区 R&D 经费投入与投入强度（附表） | national | 亿元、% | HTML+HTML table | 政府公开统计信息 | A：政府/机构公开原文下载并登记 SHA-256；扫描图片 PDF 不做 OCR（详见 LIMITATIONS 与 skipped_image_pdfs.json），数值提取仅使用可机读正文/表格并保留原文证据句。 |
| `prov_census_bulletins` | 地方第七次/第六次全国人口普查公报（国家统计局专栏汇总或链接至各省统计局） | 各省、自治区、直辖市统计局 / 人口普查领导小组办公室 | https://www.stats.gov.cn/sj/tjgb/rkpcgb/qgrkpcgb/202302/t20230206_1902007.html | 2010-2021 | 2020 | 2020年（或2010年）地方人口普查公报；部分省份含分县（市、区）常住人口 HTML 表 | province/prefecture | 人、万人、%、人/10万人 | HTML / PDF / XLS | 政府公开统计信息 | A：政府/机构公开原文下载并登记 SHA-256；扫描图片 PDF 不做 OCR（详见 LIMITATIONS 与 skipped_image_pdfs.json），数值提取仅使用可机读正文/表格并保留原文证据句。 |
| `mwr_flood_drought` | 中国水旱灾害防御公报 | 中华人民共和国水利部 | http://www.mwr.gov.cn/sj/tjgb/zgshzhgb/ | 2019–2026（按各期公报官方发布日期，详见各记录 source_url 原文） | 2019–2025（按各公报对应统计年度） | 分省洪涝灾害与干旱灾害受灾人口、农作物受灾面积、直接经济损失等 | national | 万人、千公顷、亿元（按原表） | HTML / PDF | 政府公开统计公报 | A-：政府/机构公开原文下载并登记 SHA-256；扫描图片 PDF 不做 OCR（详见 LIMITATIONS 与 skipped_image_pdfs.json），数值提取仅使用可机读正文/表格并保留原文证据句。 |
| `mwr_soil_erosion` | 中国水土保持公报 | 中华人民共和国水利部 | http://www.mwr.gov.cn/sj/tjgb/zgstbcgb/202602/t20260211_2101541.html | 2019–2026（按各期公报官方发布日期，详见各记录 source_url 原文） | 2020–2025 | 分省水土流失面积与强度分级 | national | 万km² / km²（按原表） | HTML / PDF | 政府公开统计公报 | A：政府/机构公开原文下载并登记 SHA-256；扫描图片 PDF 不做 OCR（详见 LIMITATIONS 与 skipped_image_pdfs.json），数值提取仅使用可机读正文/表格并保留原文证据句。 |
| `mwr_water_resources` | 中国水资源公报 | 中华人民共和国水利部 | http://www.mwr.gov.cn/sj/tjgb/szygb/ | 2019–2026（按各期公报官方发布日期，详见各记录 source_url 原文） | 2014–2025 | 分省水资源总量、地表/地下水资源量、供用水总量 | national | 亿m³（按原表） | HTML / PDF | 政府公开统计公报 | A-：政府/机构公开原文下载并登记 SHA-256；扫描图片 PDF 不做 OCR（详见 LIMITATIONS 与 skipped_image_pdfs.json），数值提取仅使用可机读正文/表格并保留原文证据句。 |
| `mnr_mineral_report` | 中国矿产资源报告 | 中华人民共和国自然资源部 | http://gi.mnr.gov.cn/202503/t20250314_2881937.html | 2021-2026 | 2018–2025 | 全国及分省主要矿产查明/保有资源储量、矿产勘查开发指标 | national | 亿吨、万吨、吨、亿立方米（按原表） | HTML / PDF | 政府公开政务信息 | A-：政府/机构公开原文下载并登记 SHA-256；扫描图片 PDF 不做 OCR（详见 LIMITATIONS 与 skipped_image_pdfs.json），数值提取仅使用可机读正文/表格并保留原文证据句。 |
| `mct_stats_bulletin` | 文化和旅游发展统计公报与统计信息（文化和旅游部） | 中华人民共和国文化和旅游部 | https://zwgk.mct.gov.cn/zfxxgkml/tjxx/ | 2019–2026（按各期公报官方发布日期，详见各记录 source_url 原文） | 2019–2025（按各公报对应统计年度） | 全国文化和旅游机构、景区接待与收入统计 | national | 万人次、亿元、个 | HTML / PDF | 政府公开政务信息 | A：政府/机构公开原文下载并登记 SHA-256；扫描图片 PDF 不做 OCR（详见 LIMITATIONS 与 skipped_image_pdfs.json），数值提取仅使用可机读正文/表格并保留原文证据句。 |
| `mct_5a_portal` | 文化和旅游部政务服务门户 5A级旅游景区查询 | 中华人民共和国文化和旅游部 | https://zwfw.mct.gov.cn/wycx/5ajlyjq/ | 2019–2026（按各期公报官方发布日期，详见各记录 source_url 原文） | 2019–2025（按各公报对应统计年度） | 国家 5A 级旅游景区名录与所在省份/地市 | national/point_list | 处 | HTML / JSON | 政府公开政务服务信息（使用条款以门户网站声明为准） | A：政府/机构公开原文下载并登记 SHA-256；扫描图片 PDF 不做 OCR（详见 LIMITATIONS 与 skipped_image_pdfs.json），数值提取仅使用可机读正文/表格并保留原文证据句。 |
| `mot_civil_aviation` | 中国民航主要生产指标统计月报（交通运输部网站发布 PDF） | 中国民用航空局（交通运输部官网 mot.gov.cn 统计栏目发布） | https://www.mot.gov.cn/shuju/tongjishuju/minhang/ | 2024-2026（按月发布） | 2024-2025（仅采用12月份期当年累计为全年值） | 中国民航月度主要生产指标统计（含三、机场完成情况：全国机场旅客吞吐量、货邮吞吐量、起降架次及四大区域值；以及承运口径运输量） | 全国 / 东中西部东北四大区域 | 万人次、万吨、万架次 | 矢量文字 PDF（pdfplumber 提取） | 政府公开统计信息 | A：替代无法直连的 CAAC 页面，官方域名 mot.gov.cn 实测 200 且 PDF 有可提取矢量文字层；非12月期文件不取当年累计作为年度值。 |
| `overture_power_facilities` | OSM/Overture 电力设施几何（power=plant/generator/substation/line 标签） | OpenStreetMap contributors via Overture Maps Foundation | https://www.stats.gov.cn/ | 2026-12-16 | 2026 | base/infrastructure 中提取 source_tags 含 power 标签且值为 plant/generator/substation/line 的要素（剔除 tower/pole 输电铁塔电线杆噪声），保留 plant:source/generator:source、voltage 与 geometry | 点/面/线设施 | 处、座、台、km（相交长度） | GeoParquet 提取 | ODbL-1.0（OSM）/ CDLA-Permissive-2.0（Overture） | B：众包测绘设施位置与标签（中国风机、光伏阵列和电厂位置丰富），非能源局核准机组或电网公司资产台账；计数为已测绘记录数，0 表示库内未收录。 |
| `prov_communique` | 各省/地级行政区统计公报批次一（省统计局/人民政府官网 HTML 或 PDF） | 各省统计局、各省级/地级人民政府 | https://www.stats.gov.cn/ | 2019–2026（按各公报发布日期） | 2018–2025 | 各省/市国民经济和社会发展统计公报（部分 HTML 来自政府网站转载，逐条附原始 URL 与 SHA-256） | province/prefecture | 见逐指标 canonical_unit | HTML/PDF/DOC | 政府公开统计信息（转载件已在质量等级中降级标注） | B+/A-：逐条记录含 source_file, source_url, sha256, retrieved_at, snippet 原文证据句；个别公报标题年份据发布日期推定时在 year_source 标记。 |
| `prov_communique2` | 各省/地级行政区统计公报批次二（补充省统计局新站及地市公报） | 各省统计局、各地市人民政府/统计局 | https://www.stats.gov.cn/ | 2020–2026 | 2020–2025 | 各省/市国民经济和社会发展统计公报补充批次 | province/prefecture | 见逐指标 canonical_unit | HTML/PDF/DOC | 政府公开统计信息 | B+/A-：逐条记录含精确 source_url（已从下载清单反查校验非空率100%）、sha256 与原文证据句；个别官网转载全国公报已剔除出省级。 |
| `prov_communique_final` | 各省统计公报最终补缺批次（含甘肃/宁夏/江西等官网公报） | 各省统计局/人民政府 | https://www.stats.gov.cn/ | 2019–2026 | 2018–2025 | 省级国民经济和社会发展统计公报补缺批次 | province | 见逐指标 canonical_unit | HTML/PDF/DOC | 政府公开统计信息 | B+：部分公报发布日期推定数据年份的已在 year_source 标记并在 QA 警告展示。 |
| `nfga_nature_reserves` | 国家级自然保护区名录（国家林业和草原局公布函附件） | 国家林业和草原局 | https://www.forestry.gov.cn/ | 2023–2026（按各公布批次） | 截至公布批次 | 国家级自然保护区名录附件（部分批次仅下载到自然保护区或风景名胜区其中一类附件，未下载省份保留 null） | national/point_or_county_list | 处 / 公顷 | HTML/PDF | 政府公开信息 | A-/B+：严格解析附件文字表格，不 OCR；未下载到对应名录附件的省份格网/省表保留 null 而非 0。 |
| `nra_rail_bulletin` | 铁道统计公报（国家铁路局） | 国家铁路局 | https://www.nra.gov.cn/ | 2020–2026 | 2019–2025 | 全国铁路营业里程、高铁营业里程、铁路货运量等年度统计公报 | national | 公里、万吨 | HTML/PDF | 政府公开统计信息 | A：全国口径为主；省级铁路里程主要来自各省统计公报，口径年份见各记录。 |
| `prov_communique_repair_official` | 省级统计公报补缺批次（省统计局/省人民政府官网 2024–2025 综合公报 HTML 及官方 PDF 文字版） | 广东省统计局、河北省统计局、山西省统计局、江西省统计局、广东省人民政府门户网站 | https://www.stats.gov.cn/ | 2025–2026（各公报发布日期见原文） | 2023–2025 | 省国民经济和社会发展统计公报官方 HTML / 矢量文字 PDF（广东2025来自省政府官网经济发展栏目，非完整公报全文，已单独标注）；广东2025公报PDF与宁夏公报截图/扫描件不 OCR | province | 见逐指标 canonical_unit | HTML/PDF | 政府公开统计信息 | A-/B+：全部为省统计局或省政府门户网站直发原文；每条记录带原文证据句 snippet、source_url 与 sha256。广东2025公报官方PDF为扫描图片按政策跳过。 |

## 3. 已排除的数据源（WAF/登录/付费/404/停机，合规停用并采用替代）

| ID | 名称 | URL | 排除原因 |
| --- | --- | --- | --- |
| `nbs_easyquery_api` | 国家统计局国家数据 easyquery 接口 | https://data.stats.gov.cn/easyquery.htm | 2026-12-22 实测返回 HTTP 403，WAF reason:UrlACL（网信 WAF 拦截非浏览器查询），按规则停用，改用 www.stats.gov.cn 统计公报 HTML 表格与部委官网公开数据。 |
| `nbs_xzqh_tjyqhdm` | 国家统计局统计用区划和城乡划分代码页面 | https://www.stats.gov.cn/sj/tjbz/tjyqhdmhcxhfdm/2023/index.html | 目录与 2023 子页分别返回 403/404，站点迁移且旧页下线，改用民政部 2024 县以上区划代码及县以下变更代码。 |
| `ghsl_jrc_ftp` | 欧盟 JRC GHSL 人口栅格 FTP 镜像 | https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/ | 2026-12-22 实测返回官方公告页：服务临时不可用至 1 月 4 日（假期维护），停用并改用 WorldPop 1km 栅格。 |
| `overpass_public` | Overpass API 公共端点 | https://overpass-api.de/api/interpreter | overpass-api.de 返回 502（公共队列满载并声明仅面向交互式工具），kumi 镜像数据库离线，mail.ru 504；改用公开 S3 上的 Overture Maps（其 OSM 子集保留 ODbL 来源标注）替代 OSM 查询。 |
| `raw_githubusercontent` | GitHub Raw 文件直连 | https://raw.githubusercontent.com/ | 2026-12-22 连接超时（20s 无响应），避免不可靠镜像转载，改用官方 S3 原始桶（如 naturalearth.s3.amazonaws.com）及 Overture 官方 S3。 |
| `nhc_wjw` | 国家卫生健康委员会官网 | https://www.nhc.gov.cn/ | 2026-12-22 返回 HTTP 412 Precondition Failed（WAF 前置条件拦截），不使用绕过手段；医疗指标改用国家统计局公报/各省统计公报 HTML 与 Overture 医疗机构点位。 |
| `wikidata_sparql` | Wikidata SPARQL 端点 | https://query.wikidata.org/sparql | 2026-12-22 连接超时，弃用。 |
| `usgs_mrds_web` | USGS MRDS 矿产站点旧入口 | https://mrdata.usgs.gov/ | 2026-12-22 返回 HTTP 403，弃用；矿产主题改用自然资源部《中国矿产资源报告》与《中国自然资源公报》及 Overture/OSM 矿产地类 POI（如有覆盖）。 |
| `nasa_earthdata_login` | NASA Earthdata / MODIS 需登录产品 | https://urs.earthdata.nasa.gov/ | 需要 Earthdata 登录账号与令牌，按规则不接入；地形改用无需登录的 Copernicus DEM GLO-90 公开 S3 桶。 |
| `globe_land30_portal` | GlobeLand30 国家基础地理信息中心下载门户 | http://www.globallandcover.com/ | 下载需要注册登录与申请，按规则改用 ESA WorldCover 2021 v200（CC-BY 4.0，无需登录）与自然资源部国土调查公报。 |
| `wri_gppd_130` | WRI Global Power Plant Database v1.3.0（CKAN 直链） | https://datasets.wri.org/private-admin/dataset/53623dfd-3df6-4bfc-8c09-0ba1f611f18b/resource/66bcdacc-3d0e-46ad-9271-a5a76b1853d2/download/globalpowerplantdatabasev130.zip | 2026-12-22 实测 CKAN package_show 返回的资源下载 URL（/private-admin/...）与标准 /dataset/... 下载路径均返回 HTTP 404 HTML 页面；资源已迁移至 api.resourcewatch.org 图层服务，免登录整表 CSV 直链不可用。按规则不从第三方转载站获取电厂 CSV，改为使用 OSM/Overture power=plant/generator/substation/line 设施几何数据与 NEA/省统计公报装机发电统计。 |
| `caac_airports` | 中国民用航空局官网机场生产统计公报页面 | https://www.caac.gov.cn/XXGK/XXGK/TJSJ/202503/t20250314_226932.html | 2026-12-22 实测 CAAC 公报文章页与栏目页对直接 HTTP 请求均返回 404（多个年份公报页及 PHONE 移动页均为 404），属于网站访问控制/WAF 拦截；不通过伪造浏览器环境或挑战绕过手段访问。机场位置改用 Natural Earth 10m airports 与 Overture/OSM POI；民航机场吞吐量改用交通运输部官网（mot.gov.cn）发布的中国民航主要生产指标统计 PDF 与各省统计公报。 |

## 4. 下载缓存清单（Manifest）与 SHA-256 统计

| Manifest 文件 | 记录总数 | 成功/缓存 | 历史失败尝试(已隔离) | 抓取日期(UTC) |
| --- | --- | --- | --- | --- |
| download_manifest.json | 406 | 374 | 32 | 2026-12-22 |
| download_manifest_b1b.json | 508 | 493 | 15 | 2026-12-22 |
| download_manifest_b2.json | 170 | 169 | 1 | 2026-12-22 |
| download_manifest_cog.json | 302 | 302 | 0 | 2026-12-22 |
| download_manifest_core.json | 25 | 18 | 7 | 2026-12-22 |
| download_manifest_extra_ne.json | 1 | 1 | 0 | 2026-12-22 |
| download_manifest_final_prov.json | 113 | 113 | 0 | 2026-12-22 |
| download_manifest_nbs_annual.json | 8 | 8 | 0 | 2026-12-22 |
| download_manifest_overture_files.json | 51 | 51 | 0 | 2026-12-22 |
| download_manifest_ports_yr.json | 120 | 27 | 93 | 2026-12-22 |
| download_manifest_power.json | 280 | 280 | 0 | 2026-12-22 |
| download_manifest_prov2.json | 159 | 122 | 37 | 2026-12-22 |
| download_manifest_prov_repair.json | 16 | 16 | 0 | 2026-12-22 |

合计：成功/缓存登记 1974 条、历史失败尝试 185 条（失败文件未入库、不计入清洗统计）。QA 第 10 项对所有成功登记记录执行存在性、字节大小与逐字节 SHA-256 全量校验。


## 5. Overture 本地提取与关键派生原始文件追溯

Overture release `2026-12-16.0`（AWS S3 公开桶 `s3://overturemaps-us-west-2/release/2026-12-16.0/` 匿名 HTTPS Range 请求下载原始 Parquet，许可证 ODbL-1.0 / CDLA-Permissive-2.0），登记于 `download_manifest_overture_files.json`（内含逐文件 URL 与 SHA-256），随后本地用 `pyarrow` 提取到中国及周边经纬度范围缓存于 `data/raw/overture_extracts/`：

| 原始/提取 Parquet 文件 | 大小 |
| --- | --- |
| `data/raw/overture_extracts/division_area_cn_bbox.parquet` | 759.4 MB |
| `data/raw/overture_extracts/division_points_cn_bbox.parquet` | 142.0 MB |
| `data/raw/overture_extracts/infra_power_cn_bbox.parquet` | 467.4 MB |
| `data/raw/overture_extracts/land_use_parks_mines_cn_bbox.parquet` | 46.9 MB |
| `data/raw/overture_extracts/places_poi_cn_bbox.parquet` | 34.5 MB |
| `data/raw/overture_extracts/transportation_segments_cn_bbox.parquet` | 7190.6 MB |

## 6. 跳过 OCR 的图片型 PDF 清单

| PDF 文件 | 页数 | 类别 | 原因 |
| --- | --- | --- | --- |
| data/raw/prov_comm_440000/official_fix_gd_2025_9790e930.pdf | — | prov_comm | image_or_scanned_pdf_no_text_layer |
| data/raw/mwr_water_resources/art_7443848c_att_0.pdf | 38 | mwr_water_resources | 扫描图片型PDF无可用文字层，按政策跳过且不做OCR数字识别 |
| data/raw/mwr_flood_drought/art_8377bc04_att_0.pdf | 131 | mwr_flood_drought | 扫描图片型PDF无可用文字层，按政策跳过且不做OCR数字识别 |
| data/raw/mwr_flood_drought/art_e0f13614_att_0.pdf | 130 | mwr_flood_drought | 扫描图片型PDF无可用文字层，按政策跳过且不做OCR数字识别 |
| data/raw/mwr_soil_erosion/art_38a3d62a_att_0.pdf | 60 | mwr_soil_erosion | 扫描图片型PDF无可用文字层，按政策跳过且不做OCR数字识别 |
| data/raw/mwr_soil_erosion/art_754690ff_att_0.pdf | 62 | mwr_soil_erosion | 扫描图片型PDF无可用文字层，按政策跳过且不做OCR数字识别 |
| data/raw/mwr_soil_erosion/art_7af13bab_att_0.pdf | 68 | mwr_soil_erosion | 扫描图片型PDF无可用文字层，按政策跳过且不做OCR数字识别 |
| data/raw/mwr_soil_erosion/art_f82e7102_att_0.pdf | 66 | mwr_soil_erosion | 扫描图片型PDF无可用文字层，按政策跳过且不做OCR数字识别 |

此外，水利部多份水资源/水旱灾害/水土保持公报大 PDF 未用于数值提取（部分为扫描图片 PDF、部分含大量图表且无可靠机读表格，未做 OCR）；水资源/用水/生态指标仅采用省统计公报正文可机读文字与 ESA/Natural Earth 空间要素。
