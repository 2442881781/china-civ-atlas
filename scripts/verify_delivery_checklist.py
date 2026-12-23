#!/usr/bin/env python3
"""Read-only final delivery checklist audit against the user's explicit requirements.

Run after `run_all.py` and browser E2E tests complete:
    .venv/bin/python scripts/verify_delivery_checklist.py
Writes `qa/delivery_checklist.json` and exits non-zero if any mandatory item fails.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parent.parent


def load_json(p: Path, default=None):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def main():
    checks = []

    def add(category: str, name: str, ok: bool, detail):
        checks.append({"category": category, "name": name, "ok": bool(ok), "detail": detail})

    # 1. Project structure
    dirs = ["config", "pipeline", "scripts", "qa", "data/raw", "data/interim", "data/processed", "docs", "web/js", "web/data"]
    add("1 项目结构", "核心目录齐全", all((ROOT / d).is_dir() for d in dirs), dirs)

    # 2. Data source catalog & dictionary metadata completeness
    sy = yaml.safe_load((ROOT / "config/sources.yaml").read_text(encoding="utf-8"))
    srcs = sy.get("sources", [])
    req_fields = ["url", "published_date", "data_year", "statistical_scope", "geo_level", "unit", "format", "license", "quality_note"]
    missing_fields = []
    for s in srcs:
        for f in req_fields:
            v = s.get(f)
            if v is None or (isinstance(v, str) and not v.strip()):
                missing_fields.append(f"{s.get('id')}.{f}")
    # retrieval date may live on per-manifest records for batch sources; verify manifest records have retrieved_at
    mfiles = list((ROOT / "data/raw").glob("download_manifest*.json"))
    n_mrecs, n_m_with_ret_sha = 0, 0
    for mf in mfiles:
        d = load_json(mf, {})
        for v in d.values():
            if isinstance(v, dict) and v.get("status") in ("downloaded", "success"):
                n_mrecs += 1
                if v.get("retrieved_at") and v.get("sha256"):
                    n_m_with_ret_sha += 1
    add("2 数据源目录", "启用源元数据字段齐全且清单记录含抓取日期与SHA-256",
        len(srcs) > 0 and len(missing_fields) == 0 and n_mrecs > 0 and n_m_with_ret_sha == n_mrecs,
        {"active_sources": len(srcs), "excluded_sources": len(sy.get("excluded_sources", [])), "missing_fields_sample": missing_fields[:10], "manifest_ok_records": n_mrecs, "with_retrieved_at_and_sha": n_m_with_ret_sha})

    # 3. Admin levels
    m = pd.read_parquet(ROOT / "data/processed/admin_master.parquet", columns=["adcode", "level"])
    sb = pd.read_parquet(ROOT / "data/processed/stats_best.parquet", columns=["geo_level", "adcode"])
    ac_county = pd.read_parquet(ROOT / "data/processed/admin_county.parquet", columns=["adcode"])
    tw = (ROOT / "data/processed/township_osm_partial.parquet").exists()
    tw_changes = (ROOT / "data/processed/township_code_changes_2024.csv").exists()
    levels_ok = (len(m[m.level == "province"]) == 34 and len(m[m.level == "prefecture"]) == 333 and len(ac_county) == 2850
                 and {"710000", "810000", "820000"} <= set(m[m.level == "province"].adcode)
                 and (sb["adcode"] == "CN").any() and tw and tw_changes)
    add("1 地理范围与层级", "全国/省(34含港澳台)/地(333)/县(2850)/乡镇部分数据与变更表/点位齐全", levels_ok,
        {"national_in_stats": bool((sb["adcode"] == "CN").any()), "province": int((m.level == "province").sum()), "prefecture": int((m.level == "prefecture").sum()), "county_equiv": len(ac_county), "township_partial_and_mca_changes": tw and tw_changes})

    # 4. Indicators & composites definition integrity
    iy = yaml.safe_load((ROOT / "config/indicators.yaml").read_text(encoding="utf-8"))
    inds = iy["indicators"]
    ind_ids = [x["id"] for x in inds]
    ind_ok = len(ind_ids) == len(set(ind_ids)) and all(x.get("unit") and x.get("unit_factors") and x.get("valid_range") and x.get("hex_mapping") and x.get("zero_policy") and x.get("caliber_note") for x in inds)
    add("3-5 数据工程与字典", f"{len(inds)} 个指标定义完整、编码唯一", ind_ok, {"count": len(inds)})

    comp_cfg = json.loads((ROOT / "config/composites.json").read_text(encoding="utf-8"))["composites"]
    comp_ok = True
    bad_names = []
    for c in comp_cfg:
        wsum = sum(cc["weight"] for cc in c["components"])
        all_exist = all(cc["indicator"] in ind_ids for cc in c["components"])
        has_f = bool(c.get("formula_text") and c.get("components") and c.get("transform") if "transform" in c else True) and all("transform" in cc for cc in c["components"])
        if not (abs(wsum - 1.0) < 1e-6 and all_exist and c.get("formula_text") and has_f):
            comp_ok = False
        for s in (c.get("name_zh", "") + c.get("civ_name", "")):
            if s in ("战",):
                pass
        txt = c.get("name_zh", "") + c.get("civ_name", "")
        if "战力" in txt or "发展值" in txt:
            bad_names.append(txt)
    add("6 游戏化表达", "8 个综合指标权重和为1、成分真实存在、公式与参数公开、无“战力/发展值”黑箱命名", comp_ok and not bad_names and len(comp_cfg) == 8,
        {"count": len(comp_cfg), "bad_names": bad_names})

    # 5. Three hex grids exist with matching sizes
    hex_ok = True
    hex_counts = {}
    for tag, s_exp in [("L25", 25.0), ("L12", 12.5), ("L6", 6.25)]:
        h = pd.read_parquet(ROOT / "data/processed" / f"hex_grid_{tag}.parquet", columns=["hex_idx", "side_km"])
        hex_counts[tag] = len(h)
        if len(h) == 0 or float(h["side_km"].iloc[0]) != s_exp or not h["hex_idx"].is_unique:
            hex_ok = False
    add("4 统一网格", "25/12.5/6.25 km 三级网格唯一可放大", hex_ok, hex_counts)

    # 6. 12 required views
    views = json.loads((ROOT / "config/views.json").read_text(encoding="utf-8"))["views"]
    view_ids = {v["id"] for v in views}
    required_12 = {"terrain", "population", "gdp", "income", "education", "industry", "energy", "agriculture", "transport", "ecology", "disaster", "city_tier"}
    add("7 前端必备12视图", "12 个指定地图视图全部定义且默认字段有效", required_12 <= view_ids and all(v["default_field"] for v in views),
        sorted(view_ids))

    # 7. QA 13 required categories + no hard fail
    qa = load_json(ROOT / "qa/qa_report.json", {})
    qa_web = load_json(ROOT / "web/data/qa_report.json", {})
    qa_ids = {c["id"] for c in qa.get("checks", [])}
    req_qa_ids = {"admin_code_unique", "admin_name_complete", "year_explicit", "unit_consistent", "value_range_valid", "county_pop_sum_consistency", "gdp_sum_consistency", "lonlat_bounds", "hex_no_dup_or_hole", "raw_file_integrity", "download_link_alive", "source_version_change", "missing_not_zero"}
    qa_ok = req_qa_ids <= qa_ids and qa.get("summary", {}).get("failed", 1) == 0 and qa == qa_web and qa.get("quality_grades_distribution")
    add("8 自动化质量检查", "13 类必检项全覆盖且 0 fail、前端同步、含质量等级分布", bool(qa_ok), qa.get("summary"))

    # 8. Reproducibility and full build
    repro = load_json(ROOT / "data/processed/reproducibility_report.json", {})
    run_all_rep = load_json(ROOT / "data/processed/run_all_report.json", {})
    add("11 可重复完整构建", "离线 run_all 全部阶段成功且双轮聚合哈希完全一致（reproducibility_report）",
        bool(repro.get("identical")) and run_all_rep.get("reproducibility_verified") is True and "test" in run_all_rep.get("stages_executed", []),
        {"repro_identical": repro.get("identical"), "stages": run_all_rep.get("stages_executed"), "total_elapsed_s": run_all_rep.get("total_elapsed_s")})

    # 9. Browser E2E reports
    e2e = load_json(ROOT / "qa/e2e_browser_report.json", {})
    e2e_names = " ".join(s["name"] for s in e2e.get("steps", []))
    key_scenarios = ["搜索", "对比", "趋势", "散点", "CSV", "PNG", "分享链接", "城市"]
    e2e_ok = e2e.get("passed") is True and all(k in e2e_names for k in key_scenarios)
    add("7 浏览器功能与分享导出验证", "真实 Chrome E2E 全部通过且覆盖搜索/对比/趋势/散点/CSV/PNG/分享复原", e2e_ok,
        {"passed": e2e.get("passed"), "steps": len(e2e.get("steps", [])), "ui_audit_errors_in_normal_runs": sum(r["errorCount"] for r in e2e.get("uiAuditRuns", []) if "故意" not in r["label"])})

    # 10. Docs presence & sync
    doc_names = ["DATA_DICTIONARY.md", "SOURCES.md", "METHODOLOGY.md", "LIMITATIONS.md"]
    docs_ok = (ROOT / "README.md").exists() and (ROOT / "README.md").stat().st_size > 5000
    for dn in doc_names:
        p1, p2 = ROOT / "docs" / dn, ROOT / "web" / "docs" / dn
        if not p1.exists() or not p2.exists() or p1.read_bytes() != p2.read_bytes() or p1.stat().st_size < 5000:
            docs_ok = False
    add("12 文档齐全与同步", "README 与数据字典/方法/限制/来源文档齐全且 docs 与 web/docs 完全一致", docs_ok,
        {dn: (ROOT / "docs" / dn).stat().st_size if (ROOT / "docs" / dn).exists() else 0 for dn in doc_names})

    failed = [c for c in checks if not c["ok"]]
    out = {"all_passed": len(failed) == 0, "total": len(checks), "passed": len(checks) - len(failed), "failed": len(failed), "checks": checks}
    out_path = ROOT / "qa/delivery_checklist.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    for c in checks:
        print(f"[{'PASS' if c['ok'] else 'FAIL'}] {c['category']} - {c['name']}")
    print(f"\nDelivery checklist: {out['passed']}/{out['total']} passed -> {out_path}")
    raise SystemExit(0 if out["all_passed"] else 1)


if __name__ == "__main__":
    main()
