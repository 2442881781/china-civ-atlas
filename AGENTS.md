# 项目工程与数据诚信规范（维护者与 Agent 必读）

## 运行环境
- **Python 一律使用项目虚拟环境解释器**：`.venv/bin/python`（Python 3.12，已装 geopandas/shapely/rasterio/pyarrow/scipy/pdfplumber/xlrd/pytest 等）。系统默认 `python3` 版本与依赖不同。
- 前端为**原生 JavaScript + Canvas 2D + CSS**，无构建步骤、无外部 CDN 依赖，直接由本地静态服务器提供 `web/` 目录（`.venv/bin/python scripts/serve.py`）。

## 数据诚信红线（不可违反）
1. **绝不虚构数据**：不得编造演示数值、坐标、多边形边界或容量。未获取到可靠来源的一律为 `NaN` / JSON `null`（前端显示“—”，CSV 导出为空字符串），**绝不用 0 代替缺失**（真零仅限明确 `zero_policy` 场景，如目录阈值无事件、完整名单零计数）。
2. **绝不 OCR 数字表格**：国家统计局年鉴 `.jpg` 表格、水利部/广东 2025 等无文字层扫描 PDF、宁夏公报截图 PNG 一律跳过并记录到 `skipped_image_pdfs.json`。
3. **合规访问**：遇登录、付费、验证码、WAF（403/412/404 拦截页）立即停止该来源并列入 `config/sources.yaml` 的 `excluded_sources`（写明原因与替代来源），不伪造浏览器绕过挑战、不硬编码密钥。外部请求必须设超时与异常处理。
4. **来源可追溯**：每条统计记录必须有 `source_url`（从 manifest 反查）、`sha256`、`source_id`（在 `sources.yaml` 中存在）与原文证据句 `snippet`。新下载文件用 `DownloadManager.record_file(...)` 登记进**独立的** `download_manifest_*.json`（避免并发写冲突），manifest 顶层格式为**扁平 `{key: entry_dict}`**（兼容 COG 脚本已对齐的格式）。
5. **人口下推防放大**：`admin_pop_alloc` 必须用 `本格 WorldPop 人口 / 来源行政区 WorldPop 总人口` 分母（或回退组内非空权重和）；**不得**在人口 `NaN` 格存在时仅在少数非空权重格上重归一化，否则小人口边缘格会被分到整组巨额值。

## 已验证的 API/数据陷阱（改动前必看）
- **Shapely `STRtree.query(input_geoms)`**：数组输入返回 `(输入几何索引, 树几何索引)`；**单个几何**输入只返回一维树索引数组（不要取 `[1]`）。`query_nearest(pts, all_matches=False, return_distance=True)` 返回 `(2×N 索引矩阵(第0行输入索引/第1行树索引), 距离数组)`。`map_points_to_hex` 用精确点-in-polygon 最近中心（点到格中心距离 ≤ s 为包含）。
- **地理 Parquet 读取**：不带 `geometry` 列读取时必须用 `pd.read_parquet`（`gpd.read_parquet` 会抛 `No geometry columns`）；缺失几何读入后是 `float NaN`，判断须 `hasattr(g, 'is_empty')` 或 `pd.isna`。
- **WorldPop `CHN` 1km**：`nodata=-99999`，实测不覆盖港澳台陆地，南界 `16.03°N`；人口非空需有效像元比例 ≥0.5 且中心不在港澳台（保留 `pop_valid_px_frac`）。
- **NASA POWER**：
  - `T2M_*` glob 会误匹配 `T2M_MAX_*`，必须用精确正则 `monthly_2001_2024_{PARAM}_lon\d+_\d+\.json`。
  - 键含 `YYYY13`（年度汇总键），仅取 `1..12` 月。
  - `ALLSKY_SFC_SW_DWN` 原生 **1.0°** 分辨率且单位 **`MJ/m^2/day`**（除以 3.6 转 kWh/m²/day）；温风湿原生 `0.625°×0.5°`；各参数分别用 scipy `LinearNDInterpolator` 插值，勿假设共用格索引。
- **公报增量句式陷阱**：高铁营业里程必须排除“投产新线…其中高速铁路 X 公里”（X 是年度增量不是存量！`qa/test_pipeline.py` 有永久回归断言 `value >= 30000 km`）；人均 GDP（“人均地区生产总值 X 元”）不得被“生产总值”子串绕过；就业必须排除“城镇新增/保险公司从业/10万人死亡率分母”。
- **编码**：HTML 先 `raw.decode('utf-8', errors='strict')` 失败再 `gb18030`（部分页面 meta 误标 GBK 实为 UTF-8，如河北 2024；浙江央广网公报为 GBK）。
- **前端 GeoJSON 懒加载与标注**：调用 `loadGeo` 前不要先 `cache.geo.set(url, null)`（`loadGeo` 已修复为忽略 `null` 占位，但优先用 `map.js` 的 `ensureGeo` 去重加载）；`geo/counties_alb/` 与 `geo/townships_alb/` 只有大陆 31 个省级文件，请求前排除 `71/81/82` 前缀避免 404。`build_web.py` 中 `muni`/`capital_muni` 仅授予 `featurecla` 含 `capital` 的直辖市行政中心点，切勿把直辖市面内普通居民点标成行政中心。
- **台湾边界 `710000`**：原始 Overture 合并含东沙/南沙远海与金门部件，必须经 `pipeline/fix_taiwan_geometry.py` 清洗（保留 `min_lon>=119.0E, min_lat>=21.5N` 本岛/澎湖部件），保持幂等与 `taiwan_boundary_clean_report.json` 审计记录。

## 构建、QA 与测试命令
- 完整离线重构建：`.venv/bin/python scripts/run_all.py --offline`
- 可重复性双轮哈希验证：`.venv/bin/python scripts/run_all.py --offline --verify-reproducibility`
- 单元测试：`.venv/bin/python -m pytest -q qa/test_pipeline.py`
- 数据质量检查（13+1 项）：`.venv/bin/python -m qa.checks`（链接缓存 6h；`--offline` 不探外网；`--skip-sha` 仅限调试）
- 浏览器 E2E（需本机 Chrome 与 Node ≥22，默认连 `127.0.0.1:8793` 或用 `ATLAS_URL` 指定本地服务）：`node qa/e2e_browser_test.mjs`；地名标注专项 E2E：`node qa/e2e_labels_test.mjs`
- 文档修改请改 `scripts/generate_docs.py` 后运行生成（`docs/`、`web/docs/` 与根 `README.md` 自动同步），不要只手改生成文件导致下次构建回退。
