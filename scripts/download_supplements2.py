"""Download supplementary official public bulletins & PDFs (MEE, MEM, NRA, NFGA, MOT civil aviation)
with strict timeouts, retry, SHA-256 provenance and independent manifest file.
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import re
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bs4 import BeautifulSoup

from pipeline.common import ROOT, setup_logger, utc_now_iso, write_json
from pipeline.download import DownloadManager

logger = setup_logger("supp2")

dm = DownloadManager(sources_yaml=ROOT / "config" / "sources.yaml", manifest_name="download_manifest_b2.json")

for sid, m in {
    "nra_rail_bulletin": {
        "title": "铁道统计公报（国家铁路局）",
        "publisher": "国家铁路局",
        "license": "政府公开统计信息",
        "quality_grade": "A",
        "statistical_scope": "全国铁路营业里程、高速铁路里程、旅客/货物发送量与周转量、铁路投资等（不含港澳台，按公报注释）",
        "unit": "万公里/公里、亿人、亿吨、亿元",
        "format": "HTML / PDF",
    },
    "nfga_nature_reserves": {
        "title": "国家级自然保护区名录（国家林业和草原局分省公布函及附件）",
        "publisher": "国家林业和草原局",
        "license": "政府公开政务信息",
        "quality_grade": "A",
        "statistical_scope": "分省国家级自然保护区名称、总面积、核心保护区、一般控制区（公顷）、所在市/县",
        "unit": "公顷（ha）",
        "format": "PDF",
    },
    "nfga_national_parks": {
        "title": "国家公园设立与建设公开资料（国家林业和草原局）",
        "publisher": "国家林业和草原局",
        "license": "政府公开政务信息",
        "quality_grade": "A",
        "statistical_scope": "第一批5个国家公园名单、总面积与分布省域等官方公开说明",
        "unit": "万平方公里 / 个",
        "format": "HTML / PDF",
    },
}.items():
    dm.register_source_meta(sid, **m)

HOST_SEM = {}
_lock = threading.Lock()


def sem_for(url):
    h = urlparse(url).netloc
    with _lock:
        if h not in HOST_SEM:
            HOST_SEM[h] = threading.BoundedSemaphore(2 if "mwr" not in h else 2)
        return HOST_SEM[h]


logs_ok = []
logs_fail = []


def dl(url, sid, subdir, fname=None, yr=None, ref=None, timeout=60, retries=2):
    h = {"Referer": ref} if ref else None
    with sem_for(url):
        try:
            r = dm.fetch(url, source_id=sid, subdir=subdir, filename=fname, data_year=yr, headers=h,
                         timeout=timeout, max_retries=retries)
            with _lock:
                logs_ok.append({"url": url, "local_path": r["local_path"], "source_id": sid, "status": r["status"], "bytes": r.get("bytes"), "sha256": r.get("sha256")})
            return r
        except Exception as e:  # noqa: BLE001
            with _lock:
                logs_fail.append({"url": url, "source_id": sid, "error": str(e)[:250]})
            logger.warning("FAIL %s: %s", url, str(e)[:150])
            return None


def hget(url, ref=None, timeout=30):
    r = dl(url, sid=_sid_for(url), subdir="supp_index", fname=f"idx_{hashlib.sha256(url.encode()).hexdigest()[:10]}.html", ref=ref, timeout=timeout, retries=1)
    if not r:
        return None
    body = (ROOT / r["local_path"]).read_bytes()
    if b"wzwschallenge" in body[:20000] or b"WZWSREL" in body[:8000]:
        logger.info("WAF challenge skipped: %s", url)
        return None
    if len(body) < 1000:
        return None
    # MEE sometimes returns 200 with custom 404 message
    txt_head = body[:3000].decode("utf-8", errors="ignore")
    if "页面不存在" in txt_head or "地址有错" in txt_head:
        logger.info("Soft 404 skipped: %s", url)
        return None
    return body


def _sid_for(url):
    h = urlparse(url).netloc
    return {
        "www.mee.gov.cn": "mee_ecology",
        "www.mem.gov.cn": "mem_disaster_annual",
        "www.nra.gov.cn": "nra_rail_bulletin",
        "www.forestry.gov.cn": "nfga_national_parks",
        "www.mot.gov.cn": "mot_transport",
        "xxgk.mot.gov.cn": "mot_transport",
    }.get(h, "mnr_natural_resources")


def extract_links(body, base):
    m = re.search(rb'charset\s*=\s*["\']?\s*([A-Za-z0-9_-]+)', body[:5000], re.I)
    html = None
    if m:
        try:
            html = body.decode(m.group(1).decode(), errors="replace")
        except Exception:
            pass
    if html is None:
        html = body.decode("utf-8", errors="replace")
    bs = BeautifulSoup(html, "html.parser")
    out = []
    for a in bs.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("javascript:", "#", "mailto:")):
            continue
        u = urljoin(base, href).split("#")[0]
        if "WZWSREL" in u:
            continue
        out.append((re.sub(r"\s+", " ", a.get_text(" ", strip=True)), u))
    return out, html


def is_pdf_url(u):
    return bool(re.search(r"\.pdf$", u, re.I) or re.search(r"/[PW]020\d+\.pdf", u, re.I))


def crawl_list_page(root_url, sid, subdir, pred, max_arts=30, max_pages=4, att_must=False):
    pages = []
    b0 = hget(root_url)
    if b0:
        pages.append((root_url, b0))
        links, _ = extract_links(b0, root_url)
        pag = set()
        base_dir = root_url.rstrip("/") + "/"
        for _, u in links:
            m = re.search(r"index_(\d+)\.(?:html|shtml)$", u, re.I)
            if m and u.rsplit("/", 1)[0] + "/" == base_dir.rstrip("/") + "/":
                n = int(m.group(1))
                if 1 <= n <= max_pages:
                    pag.add((n, u))
        for n, u in sorted(pag):
            b = hget(u, ref=root_url)
            if b:
                pages.append((u, b))

    arts = []
    direct_pdfs = []
    seen = set()
    for pu, pb in pages:
        links, _ = extract_links(pb, pu)
        for t, u in links:
            if u in seen:
                continue
            if is_pdf_url(u):
                if pred(t or Path(urlparse(u).path).name):
                    direct_pdfs.append((u, t, pu))
                    seen.add(u)
                continue
            if pred(t or ""):
                seen.add(u)
                m = re.search(r"(20\d{2})年", t or "")
                yr = int(m.group(1)) if m else None
                arts.append((u, t, yr))

    arts = arts[:max_arts]
    logger.info("%s: %d direct pdfs, %d article pages", root_url, len(direct_pdfs), len(arts))

    def proc_art(u, t, yr):
        rec = dl(u, sid, subdir, f"art_{yr}_{hashlib.sha256(u.encode()).hexdigest()[:10]}.html", yr, root_url, timeout=35, retries=1)
        if not rec:
            return
        body = (ROOT / rec["local_path"]).read_bytes()
        if b"wzwschallenge" in body[:20000]:
            return
        ls, _ = extract_links(body, u)
        n = 0
        for t2, au in ls:
            if is_pdf_url(au):
                dl(au, sid, subdir, f"pdf_{hashlib.sha256(au.encode()).hexdigest()[:10]}.pdf", yr, u, timeout=120, retries=2)
                n += 1
                if n >= 4:
                    break

    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        futs = []
        for u, t, yr in arts:
            futs.append(ex.submit(proc_art, u, t, yr))
        for u, t, pu in direct_pdfs[:max_arts]:
            m = re.search(r"(20\d{2})年", t or "")
            yr = int(m.group(1)) if m else None
            futs.append(ex.submit(dl, u, sid, subdir, f"pdf_{hashlib.sha256(u.encode()).hexdigest()[:10]}.pdf", yr, pu, 180, 2))
        for f in cf.as_completed(futs):
            f.result()


def t_mee():
    # 1. Ecological environment status bulletins & annual stats yearbooks
    crawl_list_page(
        "https://www.mee.gov.cn/hjzl/sthjzk/", "mee_ecology", "mee_status",
        pred=lambda t: ("生态环境状况公报" in t and "图解" not in t and "一图" not in t) or ("生态环境统计年报" in t),
        max_arts=24, max_pages=3,
    )
    # explicit verified 2024 & 2023 PDF links from official domain (fallback)
    for u, yr in [
        ("https://www.mee.gov.cn/hjzl/sthjzk/zghjzkgb/202506/P020250604527010717462.pdf", 2024),
        ("https://www.mee.gov.cn/hjzl/sthjzk/zghjzkgb/202406/P020240604551536165161.pdf", 2023),
    ]:
        dl(u, "mee_ecology", "mee_status", f"mee_status_{yr}_{Path(urlparse(u).path).name}", yr, "https://www.mee.gov.cn/hjzl/sthjzk/", timeout=120)

    # 2. Air quality monthly reports (national 339 cities + ranking attachments)
    crawl_list_page(
        "https://www.mee.gov.cn/hjzl/dqhj/qgkqzlzk/", "mee_ecology", "mee_air_monthly",
        pred=lambda t: "空气质量" in t and "预报" not in t and ("月" in t),
        max_arts=36, max_pages=5,
    )
    crawl_list_page(
        "https://www.mee.gov.cn/hjzl/dqhj/cskqzlzkyb/", "mee_ecology", "mee_air_city",
        pred=lambda t: "空气质量" in t and len(t) < 80,
        max_arts=20, max_pages=4,
    )


def t_mem_nra_nfga():
    dl("https://www.mem.gov.cn/xw/yjglbgzdt/202405/W020240508313655815475.pdf", "mem_risk_census_2024", "mem_risk",
       "mem_risk_census_compilation_2024.pdf", 2024, "https://www.mem.gov.cn/xw/yjglbgzdt/202405/t20240507_487067.shtml", timeout=300, retries=3)

    # NRA bulletins
    nra_urls = [
        ("https://www.nra.gov.cn/xwzx/xwxx/xwlb/202605/t20260529_351348.shtml", 2025),
        ("https://www.nra.gov.cn/xwzx/xwxx/xwlb/202506/t20250606_348989.shtml", 2024),
        ("https://www.nra.gov.cn/xwzx/xwxx/xwlb/202406/t20240628_345561.shtml", 2023),
        ("https://www.nra.gov.cn/xwzx/xwxx/xwlb/202305/t20230529_341754.shtml", 2022),
        ("https://www.nra.gov.cn/xwzx/xwxx/xwlb/202204/t20220428_326348.shtml", 2021),
        ("https://www.nra.gov.cn/xwzx/xwxx/xwlb/202204/t20220405_280474.shtml", 2020),
        ("https://www.nra.gov.cn/xwzx/xwxx/xwlb/202204/t20220405_280355.shtml", 2019),
    ]
    for u, yr in nra_urls:
        b = hget(u, timeout=35)
        if b:
            dl(u, "nra_rail_bulletin", "nra_bulletin", f"nra_bulletin_{yr}.html", yr, timeout=45)
            ls, _ = extract_links(b, u)
            for t, au in ls:
                if is_pdf_url(au) and ("公报" in t or "统计" in t or "P020" in au or "W020" in au):
                    dl(au, "nra_rail_bulletin", "nra_bulletin", f"nra_pdf_{yr}_{hashlib.sha256(au.encode()).hexdigest()[:8]}.pdf", yr, u, timeout=90)

    # NFGA national parks official pages
    for u in [
        "https://www.forestry.gov.cn/c/www/zrgjgy/13312.jhtml",
        "https://www.forestry.gov.cn/c/www/xwdt/27560.jhtml",
        "https://www.forestry.gov.cn/c/www/lcgz/18825.jhtml",
        "https://www.forestry.gov.cn/lyj/1/gjgysylz/20210823/8462.html",
        "https://www.forestry.gov.cn/c/www/lcdt/695043.jhtml",
    ]:
        dl(u, "nfga_national_parks", "nfga_parks", f"nfga_park_{hashlib.sha256(u.encode()).hexdigest()[:8]}.html", 2021, timeout=45)

    # NFGA nature reserves announcement pages -> all PDF attachments
    for u in [
        "https://www.forestry.gov.cn/lyj/1/gsgg/20261106/695295.html",
        "https://www.forestry.gov.cn/lyj/1/lczc/20260624/677963.html",
        "https://www.forestry.gov.cn/lyj/1/gsgg/20260624/677958.html",
    ]:
        b = hget(u, timeout=40)
        if b:
            ls, _ = extract_links(b, u)
            for t, au in ls:
                if is_pdf_url(au) or ".pdf" in au.lower():
                    dl(au, "nfga_nature_reserves", "nfga_reserves", f"reserve_{hashlib.sha256(au.encode()).hexdigest()[:10]}.pdf", 2026, u, timeout=90)
            # follow links on page that go to other province list announcements (same forestry.gov.cn domain)
            for t, au in ls:
                if "forestry.gov.cn" in au and ("名录" in t) and au != u and not is_pdf_url(au):
                    b2 = hget(au, ref=u, timeout=30)
                    if b2:
                        ls2, _ = extract_links(b2, au)
                        for t2, au2 in ls2:
                            if is_pdf_url(au2):
                                dl(au2, "nfga_nature_reserves", "nfga_reserves", f"reserve_{hashlib.sha256(au2.encode()).hexdigest()[:10]}.pdf", 2026, au, timeout=90)

    # Also download verified Zhejiang & Fujian reserve PDFs directly
    for u in [
        "https://www.forestry.gov.cn/u/cms/www/202606/24162709zbb8.pdf",
        "https://www.forestry.gov.cn/u/cms/www/202606/24162650dkg4.pdf",
    ]:
        dl(u, "nfga_nature_reserves", "nfga_reserves", f"reserve_{Path(urlparse(u).path).name}", 2026, timeout=90)


def t_mot_air_and_ports():
    crawl_list_page(
        "https://www.mot.gov.cn/shuju/tongjishuju/minhang/", "mot_transport", "mot_civil_air",
        pred=lambda t: "民航" in t and ("统计" in t) and ("月" in t or "年" in t),
        max_arts=18, max_pages=4,
    )


def main():
    t0 = time.time()
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        f1 = ex.submit(t_mee)
        f2 = ex.submit(t_mem_nra_nfga)
        f3 = ex.submit(t_mot_air_and_ports)
        f1.result()
        f2.result()
        f3.result()
    write_json(ROOT / "logs" / "supp2_report.json", {
        "finished_at": utc_now_iso(), "elapsed_s": round(time.time() - t0, 1),
        "downloaded_or_cached": len(logs_ok), "failures": logs_fail, "records": logs_ok,
    })
    logger.info("SUPP2 DONE: %d ok/cached, %d failed (%.1fs)", len(logs_ok), len(logs_fail), time.time() - t0)


if __name__ == "__main__":
    main()
