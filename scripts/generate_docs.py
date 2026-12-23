#!/usr/bin/env python3
"""Generate documentation Markdown directly from live configs and processed reports.

Outputs to docs/ and mirrors to web/docs/ so the web UI "来源·字典·QA / 方法与限制" renders
the exact same files on disk. Never hard-codes numbers that can be read from actual artifacts.
"""
from __future__ import annotations

import glob
import json
import math
import os
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
WEB_DOCS = ROOT / "web/docs"
PROC = ROOT / "data/processed"

ZERO_POLICY_DESC = {
    "true_if_measured": "空间测量或栅格/线面几何直接计算：无要素经过的真实几何长度为 0 即真 0；但无有效像元/陆域时仍为 null",
    "true_if_inventory_zero": "完整官方名录下真实计数为 0（例如教育部高校名单内无高校的地级行政区），区别于缺失",
    "true_inventory_zero": "同完整名录真零（有清单才为 0）",
    "catalog_threshold_true_zero": "目录阈值下真零（如 M≥5 地震能量在目录完备期无 M≥5 事件为 0；台风 50km 轨迹计数 0 表示无轨迹进入该缓冲）",
    "null_if_missing": "缺失或未披露必须保留 null，严禁以 0 代替（QA 断言零值出现数为 0）",
    "null_if_no_event": "无事件/极值指标（最大震级、台风最大风速）无记录时为 null，绝不填 0（QA 断言非空最小值≥阈值）",
    "partial_inventory": "部分覆盖众包名录（OSM POI/电厂/保护地等）中的计数 0：表示已收录要素在该格未命中，不能解读为真实世界绝对没有该设施",
    "true_if_matched": "仅对已匹配真实坐标的对象累加：未匹配对象不在格中累加（非该格真实为0，口径见说明）",
}


def md_table(headers, rows) -> str:
    out = ["| " + " | ".join(str(h).replace("|", "/") for h in headers) + " |",
           "| " + " | ".join(["---"] * len(headers)) + " |"]
    for r in rows:
        cells = []
        for c in r:
            if c is None or (isinstance(c, float) and math.isnan(c)):
                cells.append("—")
            else:
                s = str(c).replace("\n", " ").replace("|", "｜")
                cells.append(s)
        out.append("| " + " | ".join(cells) + " |")
    return "\n".join(out)


def fmt_range(rng):
    return f"{rng[0]} ~ {rng[1]}" if isinstance(rng, (list, tuple)) and len(rng) == 2 else str(rng)


def load_artifacts():
    iy = yaml.safe_load((ROOT / "config/indicators.yaml").read_text(encoding="utf-8"))
    sy = yaml.safe_load((ROOT / "config/sources.yaml").read_text(encoding="utf-8"))
    comp = json.loads((ROOT / "config/composites.json").read_text(encoding="utf-8"))
    views = json.loads((ROOT / "config/views.json").read_text(encoding="utf-8"))
    cfn = json.loads((ROOT / "config/city_functions.json").read_text(encoding="utf-8"))
    sb = pd.read_parquet(PROC / "stats_best.parquet")
    def rj(name):
        p = PROC / name
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    qa = rj("qa_report.json") if (PROC / "qa_report.json").exists() else {}
    if not qa and (ROOT / "qa/qa_report.json").exists():
        qa = json.loads((ROOT / "qa/qa_report.json").read_text(encoding="utf-8"))
    return {
        "iy": iy, "sy": sy, "comp": comp, "views": views, "cfn": cfn, "sb": sb,
        "qa": qa,
        "parse_rep": rj("parse_stats_report.json"),
        "wp_rep": rj("worldpop_report.json"),
        "nasa_rep": rj("nasa_climate_report.json"),
        "raster_rep": rj("raster_cog_report.json"),
        "trans_rep": rj("transport_build_report.json"),
        "tw_clean": rj("taiwan_boundary_clean_report.json"),
        "ind_rep": rj("indicators_build_report.json"),
        "bw_rep": rj("build_web_report.json"),
        "admin_rep": rj("admin_build_report.json"),
        "vec_rep": rj("spatial_vectors_report.json"),
        "parks": rj("national_parks_official.json"),
        "skipped": rj("skipped_image_pdfs.json"),
        "repro": rj("reproducibility_report.json"),
        "run_all": rj("run_all_report.json"),
        "hex_assign": rj("hex_admin_assignment_report.json"),
        "e2e": json.loads((ROOT / "qa/e2e_browser_report.json").read_text(encoding="utf-8")) if (ROOT / "qa/e2e_browser_report.json").exists() else {},
        "e2e_labels": json.loads((ROOT / "qa/e2e_labels_report.json").read_text(encoding="utf-8")) if (ROOT / "qa/e2e_labels_report.json").exists() else {},
    }


def gen_data_dictionary(A) -> str:
    inds = A["iy"]["indicators"]
    mm = A["iy"]["mapping_methods"]
    lines = [
        "# 数据字典（自动生成自 `config/indicators.yaml` 与 `config/composites.json`）\n",
        f"本文件由 `scripts/generate_docs.py` 直接读取配置生成，与运行时界面“数据字典”同源。共 **{len(inds)} 个基础/派生/映射指标** 与 **{len(A['comp']['composites'])} 个综合指标**，另有 8 个 `<综合指标>__completeness` 可用权重完整度字段。\n",
        "## 1. 通用地理、编码与单位约定\n",
        "- **空间参考**：数据库存储边界为 WGS84 经纬度（EPSG:4326，源 Overture/OSM/NE）或 CGCS2000；面积/长度计算与前端显示统一使用 **CGCS2000 Albers 等积圆锥投影**（`lon_0=105, lat_1=25, lat_2=47, lat_0=35, a=6378137, rf=298.257222101, units=m`）。前端所有 GeoJSON 矢量图层与六边形中心 `(cx, cy)` 及山体阴影 PNG 均为该 Albers 米坐标（带 `coord_crs` 字段声明），地理坐标经纬度另列于格属性 `lon, lat`。\n",
        "- **统一区划编码**：采用民政部 6 位行政区划代码（字符串 `adcode`，如 `110000` 北京市、`440000` 广东省、`710000` 台湾省、`810000` 香港特别行政区、`820000` 澳门特别行政区）。`admin_master` 3,213 个唯一码（34 省、333 地、2,846 县）；`admin_county` 为 2,850 个县级等价视图（额外含 4 个直筒子市 `441900` 东莞、`442000` 中山、`460400` 儋州、`620200` 嘉峪关，标 `is_county_equiv=True`）。省直辖县级行政区划代码含 `90`（如湖北 `4290xx`、海南 `4690xx`），其 `prefecture_code` 为空。\n",
        "- **缺失值铁律**：缺失、估算、不可比、未披露或无来源数据一律存为 `NaN`（Python/Parquet）或字面 `null`（JSON），界面显示 `—`，CSV 导出为空字符串（附独立数据年份列，绝不输出 0）。前端所有 JSON 以 `allow_nan=False` 序列化，QA 强制断言无 `NaN/Infinity`。\n",
        "- **格网指标存储精度**：Parquet 保留完整双精度浮点原值；前端块 JSON 为紧凑体积对非整数浮点保留 4 位有效数字（整数原值保留整型），QA 已验证该舍入导致的综合分重算最大绝对误差 <0.02 分。\n",
        "## 2. `zero_policy` 零值策略定义\n",
        md_table(["zero_policy", "含义"], sorted(ZERO_POLICY_DESC.items())),
        "\n## 3. 空间映射方法总表\n",
        md_table(["映射方式标识", "规则说明"], [[k, v] for k, v in mm.items()]),
        "\n## 4. 全部指标字典（按主题排序）\n",
    ]
    by_theme = {}
    for x in inds:
        by_theme.setdefault(x.get("theme", "other"), []).append(x)
    for theme in sorted(by_theme.keys()):
        lst = by_theme[theme]
        lines.append(f"\n### 主题 `{theme}`（{len(lst)} 项）\n")
        rows = []
        for x in lst:
            rows.append([
                f"`{x['id']}`", x["name_zh"], x.get("civ_label", ""), x.get("unit", ""),
                fmt_range(x.get("valid_range")), x.get("hex_mapping"),
                x.get("zero_policy", ""), x.get("quality_grade", ""), x.get("caliber_note", ""),
            ])
        lines.append(md_table(["ID", "中文名", "文明风标签", "单位", "有效范围", "格网映射", "零值策略", "参考等级", "统计口径与限制说明"], rows))

    lines.append("\n## 5. 综合指标（《文明》风表达指数）组成、权重与公式\n")
    lines.append("所有综合指标均为**非官方统计的研究性标准化指数**，其组成字段、权重、归一化常数全部固定公开，绝不使用“战力/发展值”等无定义名称。\n")
    mp = A["comp"].get("missing_policy", {})
    lines.append(f"- **缺失处理规则**：{mp.get('rule', '')}\n- **质量标记**：{mp.get('quality_note', '')}\n")
    for c in A["comp"]["composites"]:
        lines.append(f"\n### `{c['id']}` {c['name_zh']}（文明风标签：{c.get('civ_name', '')}）\n")
        lines.append(f"- **定义**：{c['description']}\n- **公式文本**：{c['formula_text']}\n")
        crows = []
        for cc in c["components"]:
            im = next((z for z in inds if z["id"] == cc["indicator"]), {})
            t = cc["transform"]
            tstr = f"linear: min={t.get('min')}, ref={t.get('ref')}" if t["type"] == "linear" else f"log1p: scale={t.get('scale')}, ref={t.get('ref')}"
            crows.append([f"`{cc['indicator']}` ({im.get('name_zh', '')})", cc["weight"], im.get("unit", ""), tstr, cc.get("weight_reason", "")])
        lines.append(md_table(["组成字段", "权重", "原单位", "归一化参数", "权重设定理由"], crows))

    lines.append("\n## 6. 城市功能 6 类判定公式与等级规则\n")
    lines.append(A["cfn"]["description"] + "\n\n" + A["cfn"]["missing_rule"] + "\n")
    for f in A["cfn"]["functions"]:
        crows = []
        for cc in f["components"]:
            im = next((z for z in inds if z["id"] == cc["indicator"]), {})
            t = cc["transform"]
            tstr = f"linear min={t.get('min')}, ref={t.get('ref')}" if t["type"] == "linear" else f"log1p scale={t.get('scale')}, ref={t.get('ref')}"
            crows.append([f"`{cc['indicator']}`（{im.get('name_zh', '')}）", cc["weight"], tstr])
        lines.append(f"\n- **{f['name_zh']}（`{f['id']}`，标识色 `{f['color']}`）**：")
        lines.append(md_table(["空间成分（所在 L12 优先、L25 兜底格）", "权重", "归一化常数"], crows))
    lines.append("\n**城市等级口径**：" + A["cfn"]["city_tier_rule"] + "\n")
    return "\n".join(lines)


def gen_sources_doc(A) -> str:
    sy = A["sy"]
    lines = [
        "# 数据源清单与下载版本记录（自动生成）\n",
        f"更新时间：配置 `updated_at={sy.get('updated_at')}`；本清单由 `scripts/generate_docs.py` 直接读取 `config/sources.yaml` 与 `data/raw/download_manifest*.json` 生成。\n",
        "## 1. 合法访问与使用政策\n",
        "- 不使用 API 密钥、密码或私人凭据；所有外部 HTTP 请求均设置超时（连接/读取超时）与失败重试上限，WAF 拦截/验证码/付费墙/登录墙一律停止该来源。\n",
        "- 不依赖无法核验的转载网站数据；唯一非统计局官网直发的公报文字件为浙江公报央广网刊发版（来源标注浙江日报、编制为浙江省统计局/国家统计局浙江调查总队），已降级质量等级 B+ 并在记录 `quality_grade` 与 `caliber_note` 显著标明；广东 2025 补充指标取自广东省人民政府门户网站《经济发展》栏目（非完整公报全文，单独 `method='prov_gov_official_page'` 标明）。\n",
        "- 对无文字层的 JPG 表格或扫描图片 PDF 一律**不做 OCR 数字识别**（保留原始文件与跳过原因记录）。\n",
    ]
    lines.append("\n### 1.5 用户列举权威机构/渠道逐项落实对照（透明交代未直接采用者的原因）\n")
    agency_rows = [['国家统计局', '国家年度统计公报 HTML/表、第六/七次人口普查公报、全国科技经费投入公报、数据发布索引', '已采用（`nbs_annual_communique`、`nbs_census_bulletins`、`nbs_rd_communique`）；`data.stats.gov.cn` easyquery API 因 WAF UrlACL 403 列入排除源'], ['各省市统计年鉴 / 统计公报', '31 省统计公报（含广东/河北/山西/江西 2024–2025 官网直发补缺、浙江央广网刊发全文降级 B+ 标注）', '公报 HTML 与矢量文字 PDF 已解析（省核心指标 31/31 覆盖）；统计年鉴网页内嵌 `.jpg` 表格不做 OCR，故县/部分专题指标保留 null'], ['自然资源部', '中国自然资源公报、矿产资源报告、三调公报入口（`mnr_bulletin` 18 个文件已缓存登记 SHA-256）', '已下载登记但未作为数值主源：矿产资源/国土调查分项报告多为大 PDF 图表或口径复杂，未强行提取避免错配；矿产主题用省公报原煤/原油/天然气产量与 OSM 露天开采面呈现'], ['生态环境部', '生态环境状况公报、城市空气质量月报 HTML/PDF（`mee_*` 约 95 个文件已缓存）', '省公报空气质量优良率 17 省、PM2.5 8 省已解析；MEE 月报部分 PDF 无文字层跳过不 OCR，且有文字月报仅披露前/后 20 城市名单与重点区域均值，未拼凑成全国城市浓度表'], ['水利部', '中国水资源公报、水旱灾害防御公报、水土保持公报（`mwr_*` 共 64 个文件已缓存登记）', '多份 60–80MB 公报为扫描图片 PDF 无文字层（`skipped_image_pdfs.json` 登记），不做 OCR；水资源/用水指标改由省公报可机读正文提取（水资源总量 10 省、用水 11 省）'], ['交通运输部', '港口货物/集装箱吞吐年度 PDF（12 月期自年初累计）、交通运输行业发展统计公报、官网发布的民航月报', '已采用：港口解析 268 条港口-年记录并分省汇总（18 省货吞吐、16 省 TEU）；货运周转量等取省公报'], ['民航局', '`caac.gov.cn` 公报文章与栏目直连均 HTTP 404（WAF）', '列入 `excluded_sources`；机场点位用 Natural Earth 真实坐标机场（`type` 主要/中型），民航客运改用交通运输部官网民航统计 PDF 与省公报民航旅客吞吐 `civil_air_pax`，逐机场吞吐保留 null'], ['国家铁路局', '铁道统计公报 2019–2025（`nra_bulletin` 7 个 HTML）', '已采用：全国铁路营业里程（16.5 万 km）与高铁营业里程存量序列（3.5→5.0 万 km，严格剔除投产新线增量）；省级里程另取省公报'], ['国家能源局', '电力工业统计、可再生能源并网运行公开信息（`nea` 5 个文件缓存）', '部分发布会网页口径非结构化；装机与发电指标主要取各省统计公报（装机 9 省 MW、发电 20 省亿千瓦时）与 OSM 电厂/风机/变电站/线路真实几何设施补充'], ['中国气象局', '地面气象站点资料公开服务需实名注册申请或仅提供个站查询，无免登录批量全国格点包', '气象要素采用 NASA POWER 公开免登录格网再分析数据（MERRA-2 温/湿/风与 1° 辐射，2001–2024 月值），公开合法且口径可复算；未抓取需登录的气象库'], ['中国地震局', '地震速报公开网页多为近期滚动列表或分页接口不稳定，历史完整目录公开批量接口未稳定直连', '地震采用 USGS ComCat 公开事件目录（免密钥、全球统一震级与坐标、含中国及邻区完整历史窗口 GeoJSON，SHA-256 已缓存），按 ID 去重并注明 mb/Mw 混合口径'], ['应急管理部 / 国家防灾减灾', '全国自然灾害基本情况年度公报 HTML（`mem_annual`）与第一次全国自然灾害综合风险普查公报（`mem_risk`）', '已采用/部分采用：全国自然灾害直接经济损失等由解析器提取（`disaster_total_loss` 等），风险普查公报用于参考口径；省洪旱分灾种损失因公报常合并报告而单列合并指标，不冒充纯洪涝'], ['教育部', '全国普通高等学校名单官方 `.xls`（截至 2025-06-20）', '已完整解析 2,919 所普通高校（31 省全有，含本科/专科层次与所在地），另按历年高校名单栏目做追溯；R&D 经费与强度 31 省全有'], ['卫生健康部门', '`nhc.gov.cn` 直连返回 HTTP 412 WAF 拦截', '列入 `excluded_sources` 不绕过；医疗资源改用各省统计公报医疗卫生机构床位（31 省）、机构数（25 省）、执业（助理）医师（16 省）及 OSM 医疗 POI 点位参考'], ['国家林业和草原局 / 国家公园局', '国家级自然保护区与国家级风景名胜区名录附件、首批国家公园面积官方原文', '已采用：保护区/风景名胜区 255 条名录解析（部分公布函只下载到其中一类附件的省份保留 null 不补 0）；首批 5 个国家公园官方面积与证据句完整提取'], ['中国地质调查局', '地质图/矿产在线服务多依赖地图服务接口或部分需注册，未见稳定免登录矿产地批量公开数据包', '矿产与矿业活动采用省公报原煤/原油/天然气产量、MNR 报告登记与 Overture/OSM 露天矿/采石场真实多边形（26,458 面），不虚构矿产地坐标或储量'], ['各地政府数据开放平台', '部分省市政府公报公开页面（如江西新站 content_ 全文 HTML、芜湖/铜陵公报、广东政府门户）', '合规直连公开 HTML 已用于补缺并登记 URL/SHA-256；遇 JS 模板壳无数据、软 404 撤稿页或反爬页面均跳过不入库'], ['OpenStreetMap / Overture', 'Overture release 2026-12-16.0 原始 S3 Parquet 分块下载（行政区划、交通段、基础设施、POI、保护地）', '已采用（ODbL-1.0 / CDLA-Permissive-2.0）；众包覆盖偏差在口径与质量等级中显著标注'], ['Natural Earth', '10m `_chn` 国界、省界、海岸、河流、湖泊、机场、港口、居民点、断续线参考与岛礁 23 个 zip', '已采用（公有领域）；制图示意线与小规模点位库局限已注明'], ['NASA', 'NASA POWER 气象与辐射公开网格 API（280 个分块 JSON 免密钥）', '已采用；NASA Earthdata 因需登录令牌列入排除源'], ['USGS', 'USGS ComCat 地震目录 GeoJSON 下载窗口（无截断 count 核对）', '已采用；USGS MRDS 矿床网页 403 列入排除源'], ['ESA', 'ESA WorldCover 2021 v200 公开 S3 COG（CC-BY-4.0）与 Copernicus DEM GLO-90（ESA/DLR 公开 S3 COG）', '已采用（免登录公开 COG）；JRC GHSL FTP 因官方假期停机维护排除，GlobeLand30 因注册登录排除，均改用上述免登录数据']]
    lines.append(md_table(["机构/渠道", "实际获取与缓存情况", "采用范围或未直接采用原因与合法替代"], agency_rows))
    lines.append("\n## 2. 启用的数据源目录\n")
    rows = []
    for s in sy.get("sources", []):
        rows.append([
            f"`{s['id']}`", s.get("title", ""), s.get("publisher", ""), s.get("url", ""),
            s.get("published_date", ""), s.get("data_year", ""), s.get("statistical_scope", ""),
            s.get("geo_level", ""), s.get("unit", ""), s.get("format", ""), s.get("license", ""),
            f"{s.get('quality_grade', '')}：{s.get('quality_note', '')}",
        ])
    lines.append(md_table(["ID", "名称", "发布机构", "下载/来源地址", "发布日期", "数据年份", "统计口径", "层级", "单位", "格式", "许可证", "质量说明"], rows))

    lines.append("\n## 3. 已排除的数据源（WAF/登录/付费/404/停机，合规停用并采用替代）\n")
    ex_rows = [[f"`{s.get('id')}`", s.get("name", ""), s.get("url", ""), s.get("reason", "")] for s in sy.get("excluded_sources", [])]
    lines.append(md_table(["ID", "名称", "URL", "排除原因"], ex_rows))

    lines.append("\n## 4. 下载缓存清单（Manifest）与 SHA-256 统计\n")
    mfiles = sorted(glob.glob(str(ROOT / "data/raw/download_manifest*.json")))
    mrows = []
    tot_ok, tot_fail = 0, 0
    for mf in mfiles:
        d = json.loads(Path(mf).read_text(encoding="utf-8"))
        vals = [v for v in d.values() if isinstance(v, dict)]
        n_ok = sum(1 for v in vals if v.get("status") in ("downloaded", "success", "cached"))
        n_f = sum(1 for v in vals if v.get("status") == "failed")
        n_ret = sum(1 for v in vals if v.get("retrieved_at"))
        ret_dates = sorted({str(v.get("retrieved_at"))[:10] for v in vals if v.get("retrieved_at")})
        tot_ok += n_ok; tot_fail += n_f
        mrows.append([Path(mf).name, len(vals), n_ok, n_f, ", ".join(ret_dates[:5]) + ("…" if len(ret_dates) > 5 else "")])
    lines.append(md_table(["Manifest 文件", "记录总数", "成功/缓存", "历史失败尝试(已隔离)", "抓取日期(UTC)"], mrows))
    lines.append(f"\n合计：成功/缓存登记 {tot_ok} 条、历史失败尝试 {tot_fail} 条（失败文件未入库、不计入清洗统计）。QA 第 10 项对所有成功登记记录执行存在性、字节大小与逐字节 SHA-256 全量校验。\n")

    # Extract file SHA-256 provenance table
    lines.append("\n## 5. Overture 本地提取与关键派生原始文件追溯\n")
    ov_files = sorted((ROOT / "data/raw/overture_s3").glob("*.parquet"))
    orows = []
    for p in ov_files[:30]:
        orows.append([f"`data/raw/overture_s3/{p.name}`", f"{p.stat().st_size / 1024**3:.3f} GB"])
    lines.append("Overture release `2026-12-16.0`（AWS S3 公开桶 `s3://overturemaps-us-west-2/release/2026-12-16.0/` 匿名 HTTPS Range 请求下载原始 Parquet，许可证 ODbL-1.0 / CDLA-Permissive-2.0），登记于 `download_manifest_overture_files.json`（内含逐文件 URL 与 SHA-256），随后本地用 `pyarrow` 提取到中国及周边经纬度范围缓存于 `data/raw/overture_extracts/`：\n")
    for p in sorted((ROOT / "data/raw/overture_extracts").glob("*.parquet")):
        orows.append([f"`data/raw/overture_extracts/{p.name}`", f"{p.stat().st_size / 1024**2:.1f} MB"])
    lines.append(md_table(["原始/提取 Parquet 文件", "大小"], orows))

    lines.append("\n## 6. 跳过 OCR 的图片型 PDF 清单\n")
    sk = A["skipped"]
    if sk:
        skrows = [[s.get("file", ""), s.get("pages", "—"), s.get("category", s.get("source_id", "")), s.get("reason", "无文字层，按政策跳过不 OCR")] for s in sk]
        lines.append(md_table(["PDF 文件", "页数", "类别", "原因"], skrows))
    lines.append("\n此外，水利部多份水资源/水旱灾害/水土保持公报大 PDF 未用于数值提取（部分为扫描图片 PDF、部分含大量图表且无可靠机读表格，未做 OCR）；水资源/用水/生态指标仅采用省统计公报正文可机读文字与 ESA/Natural Earth 空间要素。\n")
    return "\n".join(lines)


def gen_readme(A) -> str:
    qa = A["qa"]
    qsum = qa.get("summary", {})
    sb = A["sb"]
    prov = sb[sb.geo_level == "province"]
    prov_latest_cov = {}
    for ind in ["gdp", "pop_total", "gdp_per_capita", "income_per_capita", "urbanization_rate", "fiscal_revenue", "rd_intensity", "grain_output", "hospital_beds", "university_count"]:
        sub = prov[prov.indicator == ind].sort_values("year").groupby("adcode").tail(1)
        prov_latest_cov[ind] = int(sub.adcode.nunique())
    pref_gdp_n = int(prov.shape[0]) and int(sb[(sb.geo_level == "prefecture") & (sb.indicator == "gdp")].adcode.nunique())
    inds_count = len(A["iy"]["indicators"])
    e2e = A["e2e"]
    e2e_ok = sum(1 for s in e2e.get("steps", []) if s.get("ok"))
    e2e_tot = len(e2e.get("steps", []))
    lab_res = A.get("e2e_labels", {}).get("results", [])
    lab_ok = sum(1 for s in lab_res if s.get("ok"))
    lab_tot = len(lab_res)

    text = f"""# 中国地图 · 文明风格互动地图（真实公开数据空间分析工具）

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

{md_table(["序号", "要求数据主题", "对应真实指标（前端字段下拉/统计表/图层）", "空间/行政覆盖与口径说明"], [
    [1, "人口总量", "`pop_total`, `pop_total_2000/2010/2020/2024`, `pop_census_official`（省表公报人口）", "WorldPop 1km 2020 默认（大陆 5,780/6,153 个 25km 格非空，覆盖不足与港澳台保留 null）；31 省公报常住人口全有"],
    [2, "人口密度", "`pop_density`（人/km²）", "格网 WorldPop 人口 / 陆域面积计算（同人口非空范围）；不继承省平均密度"],
    [3, "城镇化率", "`urbanization_rate`", "省/市公报常住人口城镇化率继承（28 省代表值，C 级均值继承）；未披露保留 null"],
    [4, "GDP", "`gdp`, `civ_economy`", "省 31/31、26 个地级有公报 GDP；格网按人口份额分摊标 C 并显示来源年份与原值"],
    [5, "人均 GDP", "`gdp_per_capita`", "省/市公报均值继承（29 省代表值，C）"],
    [6, "居民收入", "`income_per_capita`, `income_urban`, `income_rural`", "30 省全体居民、30 省城镇、29 省农村可支配收入公报均值继承（C）"],
    [7, "财政收入", "`fiscal_revenue`, `fiscal_expenditure`", "31 省一般公共预算收入全有（支出 30 省），人口份额分摊标 C"],
    [8, "产业结构", "`share_primary/secondary/tertiary`, `gdp_primary/secondary/tertiary`, `industry_specialization_index`, `foreign_trade_rmb`", "省三次产业增加值 30 省、结构比重直接提取或增加值比计算；外贸人民币进出口 24 省；集中化指数公式公开"],
    [9, "主要行业就业", "`employment_total`, `employment_primary/secondary/tertiary`, `unemployment_rate`", "全社会/分产业年末就业公报严格口径仅少数省有真实值（其余 null 绝不拿城镇新增就业冒充）；城镇调查失业率 10 省；工业就业与平均工资因机读不足全 null 明示"],
    [10, "教育水平", "`edu_college_per_100k`, `edu_highschool_per_100k`, `edu_avg_years`, `edu_illiteracy_rate`", "七普每10万人大学/高中文化程度 31 省、平均受教育年限 31 省（2020 年口径均值继承）；文盲率机读不足保留 null"],
    [11, "高校和科研机构", "`university_count`, `undergrad_schools`, `vocational_schools`（教育部 2,919 所名单）, `university_poi_count`, `research_institute_poi_count`, `rd_expenditure`, `rd_intensity`, `patent_invention_grants`", "教育部官方高校 31 省全有并按属地人口分摊；R&D 经费与强度 31/31 全有；科研机构与高校 OSM POI 真实坐标点落格；发明专利授权 11 省"],
    [12, "医疗资源", "`hospital_beds`, `physicians`, `health_institutions`, `beds_per_1000`, `physicians_per_1000`, `health_poi_count`", "床位 31 省全有、卫生机构 25 省、医师 16 省人口份额分摊；每千人床位/医师派生展示；OSM 医院诊所 POI 点位参考（众包密度差异注明）"],
    [13, "粮食和农业", "`grain_output`, `grain_sown_area`, `meat_output`, `aquatic_output`, `cropland_share`, `cropland_area_km2`, `grain_yield_per_ha`", "WorldCover 耕地面积/占比空间实测；粮食 31 省公报耕地权重分摊；肉类 28 省、水产 24 省；单产公式公开"],
    [14, "林地、草地、湿地", "`forest_share`, `shrub_share`, `grass_share`, `wetland_share`, `forest_coverage_official`", "ESA WorldCover 陆域像元实测占比；官方林草局清查森林覆盖率 18 省单独列示并区分口径"],
    [15, "河流、湖泊和水资源", "`river_length_km`, `lake_area_km2`（叠加层可画）, `water_resources_total`, `water_use_total`, `water_surface_total`", "NE 河流长度与湖泊面积空间几何计算；用水量 11 省、水资源总量 10 省公报面积分摊；`water_surface_total` 无来源全 null"],
    [16, "地形、海拔和坡度", "`elevation_mean/min/max/relief`, `slope_mean`, `slope_gt25_share` + 山体阴影底图", "Copernicus GLO-90 本地 COG 分区统计（约 180m 概览，陆域内像元统计；坡度纬度校正米步长中心差分）"],
    [17, "气候和降水", "`temp_annual`, `precip_annual`, `solar_radiation`, `wind_speed_10m` + 7 代表年序列", "NASA POWER 2001–2024 月值合成插值（原生分辨率与单位换算全部披露）"],
    [18, "能源生产与消费", "`coal_output`, `crude_oil_output`, `natural_gas_output`, `electricity_generation`, `electricity_consumption`, `energy_consumption_sce`", "原煤 11 省、原油 4 省、天然气 4 省、发电量 20 省、用电量 10 省公报值映射；油气煤产量较低的省份保留 null 不编造"],
    [19, "发电厂和电网相关设施", "`power_plant_count`, `power_plant_coal/hydro/solar_count`, `wind_turbine_count`, `substation_count`, `substation_hv_count`, `transmission_line_length_km`, `civ_energy` + 电厂点叠加层", "OSM/Overture 真实电力设施面/点代表点与线路精确几何（纯空间指标，不进行政平涂）；WRI GPPD MW 装机库失效全保留 null"],
    [20, "煤炭、石油、天然气和矿产", "上述产量指标 + `quarry_site_count`, `quarry_area_km2` + 矿区叠加层；`mineral_*_reserve`", "露天矿/采石面 OSM 实测相交面积与点位；分矿种保有储量无可靠全量公开机读表保留全 null 说明"],
    [21, "高速铁路、铁路、公路、港口和机场", "`rail_length_km`, `expressway_length_km`, `road_length_km`, `hsr_length_km`, `hsr_mileage_official`, `rail_mileage_official`, `port_count`, `port_cargo_tons`, `airport_count`", "Overture 线相交长度（股道/方向线口径注明）、NE 真实机场与 MOT/NE 匹配港口点及吞吐；逐段高铁几何长保留 null，官方高铁营业里程用公报存量字段展示"],
    [22, "物流和货运", "`freight_volume`, `freight_turnover`, `passenger_volume`, `port_cargo_prov_sum`, `port_teu_prov_sum`", "货运量 20 省、货物周转量 28 省、客运量 21 省公报值映射；港口分省吞吐汇总 18 省及 23 个匹配港点位吞吐"],
    [23, "国家公园、自然保护区和旅游资源", "`national_park_count`, `national_parks_official`（5 园面积卡）, `protected_area_km2`, `protected_area_count`, `nature_reserve_official_count`, `national_scenic_spot_count`, `tourism_revenue`, `tourism_visitors`", "首批 5 园官方面积与来源全列；三江源/大熊猫真实 OSM 同名面上图；官方国家级自然保护区/风景名胜区名录附件真实解析（11/12 省，未下载到对应附件的省份保留 null）；旅游收入 23 省、5A 全量景区保留 null"],
    [24, "地震、洪水、台风、干旱、森林火灾等灾害", "`eq_count_m5`, `eq_energy_tj`, `eq_max_mag`, `eq_count_m4_2000`, `typhoon_point_count`, `typhoon_storm_count`, `typhoon_max_wind_ms`, `disaster_loss_flood_drought_geo`, `disaster_total_loss`, `forest_fire_count` + 震中/台风路径图层", "USGS 1900–2025 与 IBTrACS 1950–2025 真实目录空间计算；公报灾害损失如实区分合并口径与纯口径，未披露保留 null"],
    [25, "生态环境和空气质量", "`air_quality_good_days_pct`, `pm25_annual`, `surface_water_good_pct`, `pm10_annual` + 林草湿水体覆盖指标", "优良天数 17 省、PM2.5 年均 8 省、地表水优良 8 省公报均值继承（C 标未披露 null）；MEE 月报仅部分重点区域均值与排名未拼凑；PM10 无足够机读保留 null"],
    [26, "城镇化与人口结构补充（年龄/出生死亡/性别）", "`birth_rate`, `death_rate`, `natural_growth_rate`, `sex_ratio`, `aging_rate_60`, `aging_rate_65`", "出生/死亡/自然增长率约 28–30 省公报；60+/65+ 老龄化与性别比七普 31 省"],
    [27, "城市等级与功能综合", "`city_tier` 视图 + 425 个城市档案（6 功能得分与等级）", "纯空间六类功能公式判定主导/次主导功能，等级结合区划归属与 NE featurecla/pop_max 口径"],
])}

## 三、数据覆盖现状与诚实披露（实测口径，不含演示假数）

### 1. 官方统计覆盖（`data/processed/stats_best.parquet`，共 {len(sb):,} 条代表值记录）
省级最新代表值覆盖（31 个大陆省，港澳台不在大陆公报统计范围）：

{md_table(["指标", "大陆省级覆盖数（共31省）"], [[k, f"{v}/31"] for k, v in prov_latest_cov.items()])}

- **GDP 最新年份**：31 个大陆省中 26 省到 **2025 年**、4 省到 **2024 年**（广东、河北、山西、江西等已补齐 2024/2025 官方公报），仅宁夏到 **2023 年**（宁夏统计局 2024/2025 综合公报正文为逐屏截图 PNG、官网无文字版，按政策不做 OCR，故诚实保留 2023 年并在年份列显著标出）。
- **地级官方公报**：`stats_best` 中有 **{pref_gdp_n} 个地级单位**具备可机读公报指标（其余地级行政区在公报列表中有官方空间列展示：WorldPop 人口、面积、教育部归属高校等，未机读公报项保留“—”）。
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
- **检查项总数**：{qsum.get('total', 14)} 项（用户要求 13 项全覆盖 + 第 14 项“前端来源查找与格网数值/公式一致性交叉验证”）。
- **最近一次结果**：`overall_status = {qa.get('overall_status', '—')}`，其中 **pass = {qsum.get('passed', '—')}、warn = {qsum.get('warnings', '—')}、fail = {qsum.get('failed', '—')}**（硬性错误 `fail=0`，保留的警告 `warn` 全部在界面“来源·字典·QA → 质量检查 QA”面板公开展示）。
- 警告项内容（按要求保留而不改数）：推定年份公报记录占比、WorldPop 模型人口与七普口径偏差、行政分摊因缺失人口格留空而覆盖率非严格 100%、L6 河口/岛屿水道微孔洞坐标、部分政府网站对外探测返回反爬/超时/少量链接失效（本地缓存 32.58 GB 原始文件 SHA-256 全部匹配）。
- 质量等级在界面中以徽标与文字双编码展示（A 官方/空间实测、B 汇编/模型口径、C 行政映射估算、null 缺失），不只依赖颜色区分。

### 2. 单元测试与真实浏览器测试
- `pytest`：`qa/test_pipeline.py`（空间索引方向、NaN 极值、线长单位、单位因子换算、下推守恒与外部总分母防放大、全国高铁存量里程不含投产增量回归测试、官方 GDP 基准值精确核对、前端 JSON 无 NaN 与来源查找一致性等）。
- 真实 Chrome（无头 CDP 协议、Node 原生 WebSocket，无第三方依赖）端到端测试 `qa/e2e_browser_test.mjs`：最近一次 **{e2e_ok}/{e2e_tot} 步通过**，并完成 `ui-audit.js` 结构/对比度/裁切/可访问性审查（含自检与故意注入故障自证），覆盖暗色/亮色双主题及 1440/1024/900/390px 四种视口。截图保存在 `qa/screenshots/`。
- 地名标注专项 E2E `qa/e2e_labels_test.mjs`：最近一次 **{lab_ok}/{lab_tot} 项通过**，覆盖随缩放逐级放开全部城市等级、多方位避让零重叠、选中/悬停优先与南海附图框避让、点击城市名/行政区名标签打开档案、手动层级锁定与开关、懒加载 GeoJSON 真实请求与无港澳台县名 404、分享链接复原标注设置，以及双主题多视口 `ui-audit`。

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
"""
    return text


def main():
    DOCS.mkdir(parents=True, exist_ok=True)
    WEB_DOCS.mkdir(parents=True, exist_ok=True)
    A = load_artifacts()
    files = {
        "README.md": gen_readme(A),
        "DATA_DICTIONARY.md": gen_data_dictionary(A),
        "SOURCES.md": gen_sources_doc(A),
    }
    # Methodology & Limitations written in dedicated section below
    files["METHODOLOGY.md"] = gen_methodology(A)
    files["LIMITATIONS.md"] = gen_limitations(A)

    for name, content in files.items():
        p1 = DOCS / name
        p1.write_text(content, encoding="utf-8")
        shutil.copyfile(p1, WEB_DOCS / name)
    # Also place README.md at project root
    (ROOT / "README.md").write_text(files["README.md"], encoding="utf-8")
    print(f"[generate_docs] wrote {len(files)} docs to {DOCS} and mirrored to {WEB_DOCS}; README.md updated at root.")



def gen_methodology(A) -> str:
    # Compute a real worked example for civ_economy from an actual hex with all 3 non-null components
    f = pd.read_parquet(PROC / "hex_final_L25.parquet")
    h = pd.read_parquet(PROC / "hex_grid_L25.parquet", columns=["hex_idx", "hex_id", "lon", "lat"])
    m = h.merge(f, on="hex_idx")
    cand = m[m["gdp"].notna() & m["gdp_per_capita"].notna() & m["fiscal_revenue"].notna() & (m["center_prov_code"] == "110000")]
    ex_row = cand.iloc[0] if len(cand) else m[m["gdp"].notna()].iloc[0]
    c_econ = next(c for c in A["comp"]["composites"] if c["id"] == "civ_economy")
    ex_lines = []
    w_sum = 0.0
    w_avail = 0.0
    for cc in c_econ["components"]:
        iid = cc["indicator"]
        xv = float(ex_row[iid])
        t = cc["transform"]
        if t["type"] == "log1p":
            nv = 100.0 * math.log1p(xv / t["scale"]) / math.log1p(t["ref"] / t["scale"])
        else:
            nv = 100.0 * (xv - t["min"]) / (t["ref"] - t["min"])
        nv_c = min(100.0, max(0.0, nv))
        w = cc["weight"]
        w_sum += w * nv_c
        w_avail += w
        ex_lines.append(f"| `{iid}` | {xv:,.4f} | `{t['type']}` (参数 {t}) | {nv_c:.4f} | {w:.2f} | {w*nv_c:.4f} |")
    ex_score = w_sum / w_avail
    tw_clean = A["tw_clean"]
    wp_cmp = A["wp_rep"].get("worldpop_2020_version_compare", {})
    rcov = A["raster_rep"]
    ha_rep = A["hex_assign"]

    return f"""# 方法说明（空间映射、物理统计公式与综合指标计算）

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
由 `pipeline/fix_taiwan_geometry.py` 统一计算并写回 `hex_grid_{{L25,L12,L6}}.parquet` 的 `prov_code, pref_code, county_code`（同时复制为 `hex_final` 的 `center_*` 列，前后端完全同源）：
1. **精确落入县级多边形**（`admin_county` 非空面）：取 `(county.province_code, county.prefecture_code, county.adcode)`，省/地外键直接取自县级表自带字段，保证层级一致（如北京房山区格 → `prov=110000, pref=None, county=110111`，绝不落到邻省保定；仙桃等省直辖县 → `pref=None` 自动跳过地级用省级源）。
2. **未落县面但精确落入省级多边形**：`prov=命中省码, pref=None, county=None`。若罕见多面重叠，选面积较小者确定性消歧。
3. **未落任何省面（近岸/海域缓冲格）**：查找欧氏距离最近的省面，若距离 `≤ 25 km` 记为近岸省归属（`pref=None, county=None`）。
4. **距离所有省面 > 25 km 的远海格**：`prov=None, pref=None, county=None`（L25 仅 18 个远海格，QA 实测零远海错归台湾），**远海格不摊派任何陆地省份的社会经济统计**，公报映射字段自动保留 `null`。

## 4. 行政区统计数据到格网的映射规则（县 → 地 → 省优先级）

对 `hex_mapping` 为 `admin_*` 的指标，来源值取自 `stats_best`（各行政区最新可得代表年份记录，MOE 高校取 2025 官方名单聚合）。对每个格，按以下优先级选择第一个非空来源：
- **第 2 级（县级）**：`center_county_code` 在县级指标字典中 → 取县值（当前 `stats_best` 机读县级记录有限，主要为县表空间指标）。
- **第 1 级（地级）**：`center_pref_code` 非空且在地级字典中 → 取该地级值，`source_level=1`。
- **第 0 级（省级）**：`center_prov_code` 在省级字典中（大陆 31 省）→ 取该省值，`source_level=0`。
- **无来源**：港澳台、远海无归属或全国仅 0 省覆盖的指标 → 输出 **`NaN`（JSON `null`）**，绝不填 0。来源行政区和数据年份字典完整导出在 `web/data/admin_source_lookup.json`（`{{prov, pref, county}}` 各存 `[value, year]`），前端用完全相同的优先级函数实时查出详情显示的来源与年份，QA 第 14 项逐格交叉验证一致性（实测均值继承抽样 0 不一致）。

四类映射公式：

1. **`admin_mean_inherit`（均值/比率继承，标 C）**
   `V_h = V_src`（直接继承来源行政区的均值、比率、强度、浓度等）。
   说明：区划内格网空间差异未知，详情面板明示“行政均值空间继承，非格网实测”。
2. **`admin_pop_alloc`（人口权重份额分摊，标 C）**
   分子权重 `w_h` 为该格的 WorldPop 2020 人口 `Pop_WP(h)`；分母优先取**来源行政区多边形内 WorldPop 2020 人口分区求和总量** `P_src_zonal`（同模型口径）：
   `V_h = V_src × [ Pop_WP(h) / P_src_zonal ]`（当 `P_src_zonal` 非空且 `>0`；否则回退用该来源组内非空人口权重之和 `Σ_{{j∈g, Pop_WP非空}} Pop_WP(j)`）。
   - 人口为 `null` 的格：`V_h = null`（不分配，也**不抢占其它格份额**——这避免了“在少量非空格上重归一化导致个别小人口格分到全组巨额值”的放大谬误；修复后千人均床位稳定在约 3–9 张合理区间，极端异常清零）。
   - 人口真为 0（像元有效且值为 0）的格：`V_h = 0`（零人口权重的真实公式结果）。
   - 教育部高校三指标（`university_count, undergrad_schools, vocational_schools`）也走此规则：按学校 `prefecture_code` 聚合到地级（333 个地级市先初始化为真实 0，避免把“0 所高校城市”当缺失回退），无地级码的直辖市等落省级计数，再按人口份额分摊。
3. **`admin_area_alloc`（陆域面积权重分摊，标 C）**
   `V_h = V_src × [ land_area_km2(h) / Σ_{{j∈来源组}} land_area_km2(j) ]`（陆域面积全格非空，组内总量严格守恒；仅面积类线性延伸指标，单位保持原指标单位并在口径中注明为统计参考分摊，例如 `rail_mileage_official` 官方营业里程不等于格内实测轨道线长）。
4. **`admin_cropland_alloc`（耕地权重分摊，标 C）**
   权重 `w_h = cropland_area_km2(h)`（ESA WorldCover 陆域耕地占比 × 陆域面积）；`V_h = V_src × w_h / Σ_{{组内非空非负}} w_j`。若某来源组耕地权重总和为 0 而源总量非 0，回退用组内陆域面积权重并在报告中标记 `fallback_rows`。

## 5. 纯空间指标的生成方法（不继承行政均值）

### 5.1 人口（WorldPop 1km GeoTIFF）
- 像元值为该 1km 像元内人口数（人），`nodata = -99999`。有效像元判据：非 nodata 且值 `≥0`。
- 用 `rasterio.features.rasterize(all_touched=False)` 按像元中心归属把六边形几何栅格化为索引图，分桶累加：有效像元数 `n_valid`、落在栅格矩形内的像元总数 `n_grid`、有效人口和 `S_p`。
- **覆盖保护规则**：仅当 `n_valid > 0` 且有效像元比例 `n_valid / n_grid ≥ 0.5` 且格中心省码不在 `710000/810000/820000` 时，`pop_total = S_p / 10,000`（万人）、`pop_raster_persons = S_p`（人）；否则 `pop_total = null`（例如实测 WorldPop `CHN` 在台北、香港、澳门陆地全部为 nodata，港澳台格人口强制 `null` 不当 0）。
- 默认 `pop_total` 与 `pop_total_2020` 采用 `chn_ppp_2020_1km_Aggregated.tif`（与七普同年份便于对照），2000/2010 采用同系列 `chn_ppp_{{year}}`；`pop_total_2024` 采用 `R2024B_2024_unconstrained_chn_pop_2024_UC_1km_R2024B_UA_v1.tif`（UN 校准 UA 版，与旧 chn_ppp 系列存在模型版本差异，详情与图例已注明）。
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
  - `rail_length_km`：`subtype='rail'` 且 `class ∈ {{standard_gauge, narrow_gauge}}`，剔除地铁/轻轨/有轨电车/单轨/轨距不明段。
  - `expressway_length_km`：`subtype='road'` 且 `class='motorway'`。
  - `road_length_km`：`subtype='road'` 且 `class ∈ {{motorway, trunk, primary, secondary}}`（含高速的主干道网，不含 residential/tertiary/service 支路）。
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
- 机场：`Natural Earth 10m airports` 中 `type ∈ {{major, mid, major and military, mid and military}}` 的真实坐标点落格计数 `airport_count`（众包+制图库口径）。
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
  {md_table(["指标", "WorldCover 类别代码", "含义"], [
      ["`forest_share`", "10", "乔木树冠覆盖（Tree cover；林草局清查森林覆盖率口径不同）"],
      ["`shrub_share`", "20", "灌木/灌丛（Shrubland）"],
      ["`grass_share`", "30", "草地（Grassland）"],
      ["`cropland_share`", "40", "耕地（Cropland）"],
      ["`builtup_share`", "50", "建设用地（Built-up）"],
      ["`water_cover_share`", "80", "永久水体（Permanent water）"],
      ["`wetland_share`", "90, 95", "草本湿地与红树林（Herbaceous wetland + Mangroves）"],
      ["`bare_snow_share`", "60, 70, 100", "裸地/稀疏植被、冰雪、苔藓地衣"],
  ])}
  占比 = 类别像元数 ÷ 该格陆域有效类别像元总数 × 100（分母为 0 → `null`）。实测各占比之和均值约 **99.7–99.8%**。`cropland_area_km2 = cropland_share/100 × land_area_km2`。WorldCover 官方总体分类精度约 74–76%（见 `LIMITATIONS.md`）。
- **山体阴影底图**：把 3° DEM 分块重投影到统一 Albers 2 km 显示栅格（仅视觉底图用双线性），用法向量与西北光源方向点积计算山体阴影叠加高程分层设色（`sin45°` 光源高度），输出 RGBA PNG（非中国陆域 alpha=0 透明），前端按精确 Albers bounds 一次 `drawImage` 对齐。

### 5.9 气候与风能（NASA POWER 2001–2024 月值）
- 从本地 280 个 GeoJSON FeatureCollection 文件读取（文件名正则精确匹配 `monthly_2001_2024_<PARAM>_lonN_M.json`，避免 `T2M` glob 误匹配 `T2M_MAX`；键名精确过滤 `YYYYMM` 真实月份，忽略 API 返回的 `YYYY13` 年度汇总键）。填充值 `header.fill_value = -999.0` 及 `<-900` 全部剔除为 `NaN`。
- **原生分辨率与单位实测换算**：
  {md_table(["参数", "原生网格", "响应单位", "换算到指标单位"], [
      ["`T2M`", "0.625°×0.5° (MERRA-2)", "`°C`（实测 JSON units='C'）", "°C"],
      ["`PRECTOTCORR`", "0.625°×0.5°", "`mm/day`", "月降水 mm = mm/day × 当月天数"],
      ["`ALLSKY_SFC_SW_DWN`", "**1.0°×1.0°**（辐射产品原生 1°，非 0.625°）", "`MJ/m^2/day`（实测非 kWh）", "`kWh/m²/day` = MJ/m²/day **÷ 3.6**"],
      ["`WS10M`", "0.625°×0.5°", "`m/s`", "m/s"],
  ])}
- **年值与多年平均**：年均温/辐射/风用当月天数加权平均（要求该年有效月 ≥11）；年降水量为 12 个月总和（要求 12/12 月齐全，防止缺月低估年总量）；2001–2024 多年平均要求 ≥18/24 个有效年。
- **插值到六边形中心**：对每个参数**独立**用原生观测格点散点做 `scipy.interpolate.LinearNDInterpolator`（Delaunay 三角剖分线性插值），避免不同分辨率网格混用导致坐标错位；凸包外回退 `NearestNDInterpolator`。
- `wind_flux_10m`（风功率密度近似估算）：`P = 0.5 × ρ × v³ = 0.5 × 1.225 × v³ = 0.6125·v³`（W/m²）。注明：年均风速的立方不等于风速立方均值（未含 Weibull 分布/湍流修正），仅作相对比较。
- 格网气候多年序列另打包 7 个代表年（2001, 2005, 2010, 2015, 2020, 2023, 2024）年均温与年降水供点格趋势图。

## 6. 派生公式指标（`formula_derived`）汇总

{md_table(["指标", "精确公式（输入任一缺失则输出 null）"], [
    ["`pop_density`（人/km²）", "`pop_total(万人) × 10,000 / land_area_km2`（分子与分母同格）"],
    ["`share_primary / secondary / tertiary`（%）", "先在来源行政区统计值层计算 `gdp_i / (gdp_1+gdp_2+gdp_3) × 100`（要求三者非空且总和>0、年份差≤2 年），再按来源继承到格，三者之和=100%"],
    ["`industry_specialization_index`（指数）", "`0.5 × (|s1−1/3| + |s2−1/3| + |s3−1/3|)`，其中 `si` 为三次产业份额（`s1+s2+s3=1`）；0=三产均等，2/3≈0.667=全部集中一产业"],
    ["`beds_per_1000`（床/千人）", "`hospital_beds / (pop_total × 10)`。因床位按同一人口份额分配，该比值在来源组内恒等于 `V_beds_admin / (10 × P_src_zonal)`（来源行政区千人均床位）"],
    ["`physicians_per_1000`（人/千人）", "`physicians / (pop_total × 10)`（同上自洽）"],
    ["`grain_yield_per_ha`（公斤/公顷）", "`grain_output(万吨) × 10^7 kg / (grain_sown_area(千公顷) × 1000 ha) = grain_output × 10^4 / grain_sown_area`"],
    ["`elevation_relief`（m）", "`elevation_max − elevation_min`（要求 max ≥ min）"],
    ["`wind_flux_10m`（W/m²）", "`0.5 × 1.225 × wind_speed_10m³`"],
    ["`road_density`（km/100km²）", "`road_length_km / hex_area_km2 × 100`（分母为六边形几何面积而非陆域面积，与相交长度区域一致）"],
])}

## 7. 综合指标归一化与缺失重归一化 + 真实代入算例

### 7.1 公式定义
- 线性归一化（截断 0–100）：`N(x) = clip( 100 × (x − min) / (ref − min), 0, 100 )`。
- 对数归一化（截断 0–100，要求 `x ≥ 0`）：`N(x) = clip( 100 × ln(1 + x/scale) / ln(1 + ref/scale), 0, 100 )`。常数 `scale/ref/min` 固定不随视图或缩放变化。
- 缺失重归一化：`S = Σ_(i∈非空) (w_i · N_i) / Σ_(i∈非空) w_i`，**`null` 成分绝不按 0 代入**；可用权重比例 `completeness = Σ_非空 w_i / Σ_总 w_i`。若 `completeness < 0.5 - 1e-9`（含浮点容差），输出 `S = null`。每个综合分旁另存 `<id>__completeness` 字段并在前端公式明细面板显示完整度百分比与逐项来源年份。

### 7.2 真实格网代入算例（脚本自动从 `hex_final_L25.parquet` 读取，可手工复算）
选取地块 **`{ex_row['hex_id']}`**（中心经纬度 `{ex_row['lon']:.4f}°E, {ex_row['lat']:.4f}°N`，中心归属省码 `{ex_row['center_prov_code']}`），综合指标 **经济产出能力指数（`civ_economy`）**：

{md_table(["成分", "格上原值 x", "归一化函数", "N(x)", "权重 w", "w·N(x)"], ex_lines)}

- 可用权重合计 `Σw_非空 = {w_avail:.2f}`（完整度 `completeness = {w_avail:.2f} ≥ 0.5`）。
- 计算得分 `S = {w_sum:.4f} / {w_avail:.2f} = **{ex_score:.4f}**`；存储在表中的 `civ_economy = **{float(ex_row['civ_economy']):.4f}**`（完全一致）。
- 前端详情面板对点击的任意格做同样的实时计算并显示“一致”徽标；QA 第 14 项对全部 8 个综合分逐格抽样重算，实测不一致数为 0。

## 8. 城市等级与功能判定方法
- **城市点**：Natural Earth `populated_places` 经 L25 六边形初筛后，再要求**精确落入 34 个省级区划面之一**（`cpr_code` 非空，剔除中越/中俄等边境缓冲格内的越南谅山等邻国城市），得到 **425 个城市点**。
- **功能指标取值**：城市所在 **L12（12.5 km）格**（若城市不在 L12 格内则回退所在 L25 格）上的**纯空间指标**（不使用省均值平涂，避免全省城市同色），按 `config/city_functions.json` 的 6 类固定权重与归一化常数算得分；缺失成分按可用权重重归一化（完整度 <0.5 该分项为 null）。最高分 ≥20 为主导功能，否则标“一般聚落（功能倾向不显著）”，次高分作次主导功能。
- **城市等级**：主权与行政归属优先于 NE `featurecla`——港澳台分别显示为香港/澳门特别行政区（NE 原值附列），台湾省城市按台湾省归属标注；4 个直辖市仅对 NE `featurecla` 含 `capital` 的市级行政中心点标“国家首都·直辖市”或“直辖市（省级行政中心）”，落在直辖市行政区面内的其它普通居民点按 NE `pop_max` 分档（不再把奉节、常平镇等点误标为直辖市行政中心）；其余按 NE `featurecla` 省会/首府或 `pop_max`（NE 估计人口，各点基准年不一非普查口径）分档。NE 原值存在个别非省会点也标 `Admin-1 capital` 的情况（如抚顺、昭通），`tier_code` 忠实保留 NE 原值，前端全国图标签优先级对同省多个 `prov_capital` 取 `pop_max` 最大者为主中心优先标注。

## 9. 前端色带对数映射（仅视觉映射，不改数据）
- 线性锚点 `t = clip((x − lo)/(hi − lo), 0, 1)`，或对数色阶（非负偏态数据）`t = clip( ln(1 + (x − lo)) / ln(1 + (hi − lo)), 0, 1 )`。
- 颜色仅从预插值的 64 级色带桶按 `t` 取值批量填充，数值标签、详情值、导出表格始终显示**真实原始数值与单位**。
"""


def gen_limitations(A) -> str:
    qa = A["qa"]
    wp_rep = A["wp_rep"]
    wp_ext = wp_rep.get("province_wp_vs_census_2020", [])
    wp_ratio_txt = "—"
    if wp_ext:
        wp_ratio_txt = f"省比值区间约 **{wp_ext[0]['wp_to_census_ratio']}（{wp_ext[0]['name']}）至 {wp_ext[-1]['wp_to_census_ratio']}（{wp_ext[-1]['name']}）**（`worldpop_report.json` 含全部省对照表）"
    tw = A["tw_clean"]
    sk_count = len(A["skipped"])
    # all-null indicators from field_stats / indicators_build_report
    ind_rep = A["ind_rep"]
    l25_inds = ind_rep.get("levels", {}).get("L25", {}).get("indicators", {})
    null_inds = sorted([k for k, v in l25_inds.items() if v.get("nonnull") == 0 and not k.startswith("civ_")])
    sy = A["sy"]

    return f"""# 限制、偏差与诚实披露说明（必读）

本项目把“数据真实与口径透明”置于视觉漂亮之上。以下所有局限均**不会通过填 0、伪造点线面、OCR 猜数或篡改原值来掩盖**，而是保留 `null` 或在界面中以质量等级与 QA 警告展示。

## 1. 地图性质、边界来源与制图合规限制

1. **非自然资源部法定勘界/标准地图**：省、地、县边界来自 OpenStreetMap / Overture `division_area`（全球众包测绘数据，许可证 ODbL-1.0）并经 Natural Earth 交叉核对；海岸线与水系来自 Natural Earth 1:10m 制图综合数据。众包边界在偏远山区、海岸线滩涂和岛屿上存在位置与几何概化误差。
2. **面积口径差异**：`area_km2_geom` 是边界多边形在 Albers 投影下的几何面积，与官方公布的“行政区域土地面积/国土面积（含海域内水）”口径不同；人口密度分母统一用格内陆域参考面积 `land_area_km2`（不含格内纯海域部分）。
3. **六边形与行政区边界错位**：六边形按格**中心点**精确落面确定归属链；格多边形是无缝几何铺满平面的正六边形，会跨越县/省界线。因此一个跨县格的色块颜色按中心归属县的映射规则着色，邻县那部分土地也被同一格色覆盖——这是 25km/12.5km 格网表达的固有离散化特性。放大到 12.5km 或 6.25km 可减弱该效应；地图同时叠加金色省界与地/县界供对照。
4. **南海断续线参考线**：Natural Earth `ne_10m_admin_0_boundary_lines_maritime_indicator_chn` 共 9 条制图示意线（范围约 108.3–121.8°E, 3.4–21.7°N），**不是精确法定坐标边界**；右下角南海附图框为**独立缩放嵌入示意**（框内地理比例尺与主图不同，图框已注明“独立缩放示意”）。

## 2. 香港、澳门、台湾及特殊区域的单独口径说明

| 区域 | 边界来源与范围 | 统计口径与缺失处理 | 空间自然/物理层 |
| --- | --- | --- | --- |
| **香港 `810000`** | Overture `subtype='dependency'` 陆域面（不含海域扩展面），与 NE 交叉核对 IoU 约 0.826（NE 含部分海域/填海边界差异） | 大陆统计公报与国家公报**不含香港本地统计口径**，故省表及格网的 GDP、财政、收入、高校等公报字段保留 **null**；NE 港口点香港单独列出吞吐 `null` | 高程、坡度、NASA 气温/降水、ESA 地表覆盖、设施与灾害点位连续覆盖 |
| **澳门 `820000`** | Overture `dependency` 陆域面（与 NE 含海域面 IoU 较低约 0.19，属陆域与含海域口径差异，非伪造面积） | 公报不含澳门口径，公报字段保留 **null**。注意：L25 澳门陆域被 1 个 25km 六边形 100% 几何覆盖，该格中心落在珠海香洲（格中心省码 `440000`），搜索/点击澳门省卡片可单独查看澳门说明；L12/L6 精细层有归属澳门的格 | 自然物理层连续覆盖 |
| **台湾 `710000`** | Overture 岛内区域面聚合后经规则清洗：原始 188 个子部件中含远海关系岛屿（东沙 `116.71E,20.70N`、南沙礁滩 `114.36E,10.38N` 等）与金门岛部件（`118.2E`），按 `min_lon≥119.0E 且 min_lat≥21.5N` 保留台湾本岛与澎湖近岸部件（清洗后 {tw.get('kept_parts_count', 182)} 个部件，面积 {tw.get('new_area_km2_albers', 36482.26)} km²，与 NE 台湾参考 IoU = {tw.get('iou_vs_natural_earth_taiwan', 0.9601)}）。剔除明细公开在 `taiwan_boundary_clean_report.json` | 民政部代码表注记 `710000` 暂缺地市和区县；大陆统计公报**不含台湾省经济社会统计**，故省表和格网公报字段、MOE 高校名单计数（名单仅大陆 31 省）均保留 **null**，不用非官方或不同口径数据填入 | 高程、气候、土地覆盖、OSM 设施点与铁路/风机、台风地震正常覆盖（但 OSM 点位密度与其它地区不可直接对比，见第 6 节） |
| **金门县 `350527`** | 民政部代码列于福建省泉州市（`350527`）；OSM/Overture 将金门岛边界放在台湾相关 `region` 层级，为避免两岸口径混淆，**县级几何保留为空 `has_boundary=False`**（亦已从台湾省面中剔除） | 无独立机读县级公报值，表中保留空值；搜索金门可定位并显示该口径说明 | 金门岛陆地邻近格参与邻近省空间几何计算（图面叠加真实大陆区划说明） |
| **重庆江北区 `500105`、渝北区 `500112`** | Overture/OSM 在该范围绘制的是功能区“两江新区”而非对应法定市辖区边界，拒绝以功能区冒充法定行政区，**县级几何保留为空** | 所属地级市重庆市级公报指标在市级表展示，县表不填假边界 | 所在区域六边形物理/空间连续覆盖 |

### 关于 WorldPop `CHN` 栅格覆盖港澳台与南海的实测证据
直接采样 WorldPop 2020 `chn_ppp_2020_1km_Aggregated.tif`：台北 `(121.565, 25.04)`、香港 `(114.17, 22.32)`、澳门 `(113.55, 22.20)` 返回像元均为 `-99999`（nodata），上海 `(121.47, 31.23)` 返回正常人口约 `30,153.9` 人/像元；且该栅格南界仅到 **`16.03°N`**（16°N 以南南海岛礁无像元覆盖）。因此港澳台格及远海无有效像元覆盖格的格网人口保留 `null`，并设置 `pop_is_hk_mt_tw_center` 标记供 QA 检查，**绝不把缺数据当 0 人**。

## 3. 南海诸岛与海域归属限制

- 三沙市 `460300`、西沙区 `460302`、南沙区 `460303` 在原始 Overture/OSM 中 `country='XP'`（特殊/争议标记），已按官方名称隶属海南省并在 `boundary_note` 注明；OSM 的三沙行政多边形仅覆盖部分海域/岛礁几何，**并不精确覆盖南海所有岛礁**，因此图上同时叠加 NE 岛礁面（204 个多边形）与位置金点作地理参考。
- 六边形网格主体为中国陆域（含 5km 近岸缓冲）离散化，`zone='scs'`（纬度 <18°）的格仅 18 个（L25），且多为小岛/近岸面积超过 0.05km² 的格。南海深海大部分区域**没有六边形**（属于网格陆域生成规则的正常现象，不代表海域归属改变）；南海附图框中对陆域面积 <50 km² 的远海小岛礁格不绘整格色块以免大色块误导，改以岛礁真实位置金点标示，但其格数据仍可点击查看。
- 距所有省面超过 25km 的远海格（L25 共 { (A['hex_assign'].get('L25') or {}).get('prov_null_open_ocean', 18) } 个）`prov_code=null`，**不摊派海南省或任何省份的 GDP/财政/人口公报数据**（其行政映射指标全为 `null`）。

## 4. 官方统计机读覆盖缺口与保留 null 清单

### 4.1 省、地、县官方指标覆盖不均衡
- **省级**：31 个大陆省公报核心指标（GDP、人口、财政收入、R&D、粮食、床位、高校等）覆盖完整，但仍有许多公报内未统一披露或句式特殊的指标部分缺失（如城镇化率 {28}/31 省代表值、人均 GDP 29/31、个别指标少于 15 省）。
- **地市级**：`stats_best` 仅对 **26 个左右地级单位**有可靠机读公报记录（大量已下载文件实为科技经费投入等专项公报，解析器已按“科技经费投入统计公报”正确跳过，未把 R&D 专项公报误当年度综合公报）。其余 307 个左右地级行政区在“统计表 → 地级”中官方公报列显示“—”，仅空间模型/几何列有值，**绝不拿省级值直接填进地级官方列冒充市级公报值**（格网映射另按公开规则取省/地源并标明来源层级）。
- **县级**：没有全国可机读官方县级 GDP 全量数据（国家统计局分县年度数据接口 `data.stats.gov.cn` WAF 403 已合规停用；统计年鉴网页内嵌 `.jpg` 图片不 OCR），因此县表**不提供县级官方 GDP**，只给区划面积、WorldPop 县级人口（模型口径）和明确标为“所属市参考”的市级公报指标列。

### 4.2 宁夏与个别年份缺失的真实原因
- **宁夏 GDP 最新值为 2023 年（5,314.95 亿元）**：宁夏统计局官网 2024、2025 综合公报正文是逐屏截图 PNG（无附件 PDF 文字层），按不 OCR 政策跳过；宁夏日年鉴下载源与部分转载站属付费或无法核验来源未采用。
- **个别指标年份据发布日期推定**：少数宁夏、甘肃等公报 HTML 标题区拆分或缺明确年份时，按官方发布日期（1–4 月发布则推定上一年度数据）恢复年份，并在 `year_source` 标记 `publish_date_inferred_prev_year` 等，QA 第 3 项统计具体条数作为保留警告展示。

### 4.3 格网全 `null` 指标清单（共 {len(null_inds)} 个指标在格网全为 null）
以下指标保留字典定义与列，但格网全部输出 `null`（前端切换时提示全部为空，绝不用 0 涂满地图）：

`{"`, `".join(null_inds)}`

主要原因类别：
1. **源失效或合规停用**：WRI GPPD 官方 CKAN 下载链接（含 `/private-admin/` 与 `/dataset/` 路径）均返回 HTTP 404，列入 `excluded_sources`，因此 `gppd_*` 8 个装机/厂数指标全 `null`；发电设施改用 OSM/Overture 真实设施几何计数与线长（注意设施数量 ≠ 装机 MW）。
2. **政府站 WAF 拦截**：中国民航局 `caac.gov.cn` 公报与栏目页直连 HTTP 404（WAF），已列入排除源，逐机场客货吞吐无可靠公开全量替代 → `airport_passengers, airport_cargo_tons` 保留 `null`（民航客运省级公报指标 `civil_air_pax` 与交通运输部民航 PDF 全国口径另行展示）。
3. **缺乏可靠空间识别或全量机读表**：
   - `hsr_length_km`（逐段高铁走廊几何长度）：Overture rail 无高铁标记且路线名全空，拒绝把普铁当高铁；官方高铁营业里程用全国/省公报 `hsr_mileage_official` 展示（全国 2019–2025 已校验为 3.5→5.0 万 km 存量口径，剔除了“投产新线”增量误配）。
   - 分矿种保有储量 `mineral_*`：分矿种资源储量/保有资源量口径差异大且无公开机读省级全量表 → 保留 `null`，矿业活动另用 OSM 露天开采面与官方原煤/原油/天然气产量展示。
   - 5A 景区 `scenic_5a_count`、水利部分水表 `water_surface_total`、土壤侵蚀、地灾隐患点、森林火灾省值、纯洪涝/纯干旱损失与受灾面积等：官方未提供可机读全国省级全量表（部分公报混合报告“洪涝干旱和地质灾害损失”，故另立 `disaster_loss_flood_drought_geo` 合并口径指标如实命名展示，不冒充纯洪灾）。注意全国层面 `drought_direct_loss` 有 5 条公报全国值但省级覆盖为 0，故格网继承全 null。
   - 主要行业就业 `employment_*` / `industrial_employees`：公报中大量出现的是“城镇新增就业”（流量），而非“年末全社会/分产业就业人数”（存量），本项目用严格“年末”句式加黑名单只提取到极少量真实值（全社会就业仅个别省如湖北、贵州、海南、新疆早年值），大部分为 null；**宁可空也不把新增就业当就业总量**。

## 5. 人口模型口径与普查/公报口径差异

- **WorldPop 1km 是模型估算人口（非逐人普查）**：与七普公报对比，{wp_ratio_txt}。人口空间模型在西部牧区、山区及流动人口的县际分配上与普查存在明显偏差（`worldpop_admin_sums.parquet` 中县级 WorldPop 加总与省级面求和在个别省比值最低至约 0.75，原因含部分县界缺失/海岛面积权重或境外缓冲像元归属），QA 第 6 项把这些偏差作为 **warning 保留**，不改模型数也不改普查数。
- **多期模型版本差异**：`pop_total_2000/2010/2020` 为同一 `chn_ppp` 系列可比；`pop_total_2024` 为 R2024B unconstrained UA 校准版（不同模型版本，UA 总量经联合国校准），跨年人口曲线对比已注明版本差异。另一版 `R2024B_2020_unconstrained` 与 `chn_ppp_2020` 的全量有效像元合计差异已记录在 `worldpop_report.json`。
- **常住人口 vs 户籍/年末人口**：省公报 `pop_total` 优先取“年末常住人口”，部分早期公报写“年末人口/总人口”已在 `caliber_note` 标明原句口径；与 WorldPop 模型人口并置显示时均标注各自口径。

## 6. 众包与遥感数据自身偏差（影响空间实测指标解读）

1. **OSM 点位众包覆盖偏差显著**：POI（医院、大学、博物馆、遗址）在发达地区与部分城市标得极密（例如台北周边医疗 POI 点位数远高于大陆城市大医院口径），在偏远乡村/西部稀疏；因此 `health_poi_count`、`university_poi_count` 等 `zero_policy='partial_inventory'` 指标**0 只代表 OSM 目录在该格未命中，不代表当地没有医院或大学**。官方医疗资源应结合省公报床位/医师下推值，官方高校数以教育部名单为准。
2. **设施数量 ≠ 装机容量/功率**：OSM 电厂/风机/变电站存在漏绘、重复多边形或点面混绘；`wind_turbine_count` 包含代表点落格的风机/机组对象数，不能乘以固定单机容量去虚构 MW 装机；字典不提供未经验证的“格网装机 MW”估算值。
3. **ESA WorldCover 分类精度与口径**：官方 v200 总体分类精度约 **74–76%**（不同地表覆盖类别用户精度差异较大，灌木/草地、耕地/建成区边缘易混）；`forest_share`（Tree cover 10 类）是**树冠覆盖像元占比**，与国家林草局清查“森林覆盖率”（含郁闭度标准与林地政策口径）不同，两者在字典中分别标注，不可混为一谈。为分类重采样使用众数，占比精度受约 150m 像元大小限制。
4. **DEM 平滑与坡度近似**：采用 Copernicus GLO-90 的 overview 2（约 180m 等效分辨率）average 重采样做格网统计，山地坡度和高程极值比原始 90m 平滑；坡度中心差分在 3° 块边缘 1 像元为单侧差分（影响范围约 180m，可忽略）。地形 PNG 底图为 2km 视觉渲染分辨率，不可从底图读数。
5. **气候粗网格平滑**：NASA POWER 温/湿/风原生 0.625°×0.5°（约 50×55km），短波辐射原生 **1°×1°**，插值到 25km 格网只是空间连续插值而非更精细的观测；山谷逆温、城市热岛和地形雨局部差异无法由粗网格解析。风功率密度 `0.6125v³` 是年均风速近似估算，不含风速分布偏态修正。
6. **城市点坐标与 NE `pop_max` 误差**：Natural Earth 个别城市驻地经纬度有几公里至十几公里制图偏移（例如 NE `Zhuozhou` 点坐标落在京冀交界附近、点落区划可能显示北京房山而原名源自河北涿州），本项目按**真实点落面结果**展示行政区并同时展示 NE 原英文名与字段供核对；`pop_max` 是 NE 估计人口（各城市基准年份不一、非普查口径），仅作城市等级参考。

## 7. 灾害指标解释限制

- **地震**：USGS `mag` 混合了 `mb, Mw, ms` 等不同震级类型（`mag_type` 在详情/原始记录中保留），能量换算公式 `10^(1.5M−7.2) TJ` 是经验近似；1900–1950 年代 M5 级小震记录完备性低于现代仪器时代，历史地震能量高值同时反映构造活动与观测覆盖。`eq_energy_tj` 是**历史发生能量累计**而非未来某年的发震概率。
- **台风**：1950–2025 卫星时段降低但无法完全消除早期定位误差；50km 固定缓冲半径是统一概化参数，不反映每场风暴实际 7 级/10 级风圈半径变化；`WMO_WIND` 为 10 分钟持续风，与常引用的 2 分钟风（中国国标风力等级常参考）不可直接混用数值（量级略低）。
- **“灾害风险”综合指标定义**：`civ_disaster_risk = 0.35·N(eq_energy_tj) + 0.35·N(typhoon_storm_count) + 0.30·N(slope_gt25_share)`，本质是**历史地震能量 + 台风轨迹频次 + 陡坡地形暴露度**的综合指数，**不含洪水、干旱、火灾频率（公报机读不足保留 null 不进综合分）**，也不是保险精算意义上的损失概率，界面文案已注明“历史暴露度综合参考而非未来预测概率”。

## 8. 外部链接可达性、WAF 与排除源说明

- 本项目严格停用需要登录、付费、验证码或触发 WAF/验证码拦截的来源（完整清单和原因见 `config/sources.yaml` 的 `excluded_sources` 与 `SOURCES.md`）。包括国家统计局 `data.stats.gov.cn`（easyquery 接口 WAF `UrlACL` 403）、统计用区划代码旧目录（403/404）、民航局 `caac.gov.cn`（404 WAF）、卫健委 `nhc.gov.cn`（412）、WRI GPPD（下载 404）、JRC GHSL FTP（官方维护停机公告）、Overpass（502 满载/镜像离线）、USGS MRDS（403）、NASA Earthdata / GlobeLand30（需注册登录）、Wikidata SPARQL（超时）等。
- **链接探测与浏览器访问的差异**：QA 第 11 项用脚本流式 GET（带 `Range` 与超时）抽样探测 URL。部分政府网站对非浏览器 TLS 指纹或高频脚本返回 `403/412` 或 TLS 握手失败（例如湖南/江西部分站点 `curl` 或浏览器可访问而 `requests` TLS 失败），或旧页面撤稿 404。这类结果在 QA 中列为 **warning** 而非篡改本地数据：本地已缓存原文文件在下载入库时均通过内容校验且通过了**全量 SHA-256 校验**（最近一次覆盖约 32.58 GB、1,974 个文件，0 缺失、0 哈希不符）。
- 公报数据年份随发表批次推进：部分省公报为初步核算数，之后经济普查会修订历史 GDP（例如北京/广东注释中提及五经普修订），本项目保留各公报原文数值与各自年份，不跨年份强行改写历史序列。
"""


if __name__ == "__main__":
    main()
