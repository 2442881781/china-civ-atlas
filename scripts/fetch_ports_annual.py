"""Fetch annual (December / Jan-Dec cumulative) MOT port throughput PDFs and
annual civil-aviation airport statistics PDFs (12月份期), plus NFGA national park area page.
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

logger = setup_logger("ports_yr")

dm = DownloadManager(sources_yaml=ROOT / "config" / "sources.yaml", manifest_name="download_manifest_ports_yr.json")
dm.register_source_meta("nfga_national_parks", title="国家公园官方保护面积公开页", publisher="国家林业和草原局",
                        license="政府公开政务信息", quality_grade="A", unit="万平方公里", statistical_scope="首批国家公园保护面积官方公开数据")

HOST_SEM = {}
_lock = threading.Lock()
ok_list, fail_list = [], []


def get_sem(url):
    h = urlparse(url).netloc
    with _lock:
        if h not in HOST_SEM:
            HOST_SEM[h] = threading.BoundedSemaphore(2)
        return HOST_SEM[h]


def fetch(u, sid, sub, fn=None, yr=None, ref=None, timeout=30, retries=2):
    fn = fn or f"f_{hashlib.sha256(u.encode()).hexdigest()[:10]}.html"
    h = {"Referer": ref} if ref else None
    with get_sem(u):
        try:
            r = dm.fetch(u, source_id=sid, subdir=sub, filename=fn, data_year=yr, headers=h, timeout=timeout, max_retries=retries)
            with _lock:
                ok_list.append({"url": u, "local_path": r["local_path"], "source_id": sid, "data_year": yr, "sha256": r.get("sha256")})
            return r
        except Exception as e:
            with _lock:
                fail_list.append({"url": u, "source_id": sid, "error": str(e)[:200]})
            return None


def hget(u, timeout=25):
    r = fetch(u, "mot_transport", "ports_yr_idx", f"idx_{hashlib.sha256(u.encode()).hexdigest()[:10]}.html", timeout=timeout, retries=1)
    if not r:
        return None
    b = (ROOT / r["local_path"]).read_bytes()
    if b"wzwschallenge" in b[:15000]:
        return None
    m = re.search(rb'charset\s*=\s*["\']?\s*([A-Za-z0-9_-]+)', b[:4000], re.I)
    enc = m.group(1).decode() if m else "utf-8"
    try:
        return b.decode(enc, errors="replace")
    except Exception:
        return b.decode("utf-8", errors="replace")


def parse_links(html, base):
    bs = BeautifulSoup(html, "html.parser")
    out = []
    for a in bs.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("javascript:", "#")):
            continue
        u = urljoin(base, href).split("#")[0]
        out.append((re.sub(r"\s+", " ", a.get_text(" ", strip=True)), u))
    return out


def find_december_articles(base_url, pages=30):
    """Collect articles whose title indicates December (1-12月 full-year cumulative) issue."""
    found = {}
    # MOT pagination format index_N.html (or index_1.shtml)
    for n in range(0, pages + 1):
        u = base_url if n == 0 else urljoin(base_url, f"index_{n}.html")
        html = hget(u)
        if html is None:
            # try .shtml pagination
            u2 = base_url if n == 0 else urljoin(base_url, f"index_{n}.shtml")
            if n > 0:
                html = hget(u2)
                if html is not None:
                    u = u2
            if html is None:
                continue
        links = parse_links(html, u)
        for t, au in links:
            ts = t.replace(" ", "")
            # annual cumulative: '1-12月', '1—12月', or 'XX年12月' or 'XX年全国港口货物'
            is_dec = bool(re.search(r"(?:1[-—－]12月|12月份|12月(?!下))", ts)) and "吞吐量" in ts or ("全国港口货物、集装箱吞吐量" in ts and re.search(r"20\d{2}年(?!1)\D*$", ts))
            is_civil_dec = ("民航" in ts and "统计" in ts and re.search(r"(?:12月份|1-12月|12月)", ts))
            if (is_dec or is_civil_dec) and not re.search(r"\.(pdf|xls)$", au, re.I):
                m = re.search(r"(20\d{2})年", ts)
                yr = int(m.group(1)) if m else None
                if yr and 2015 <= yr <= 2026:
                    found.setdefault(au, (ts, yr))
    return found


def fetch_article_pdfs(article_url, yr, sid, sub):
    b = hget(article_url, timeout=30)
    if not b:
        return
    # store article HTML too for provenance & title verification
    fn_html = f"dec_art_{yr}_{hashlib.sha256(article_url.encode()).hexdigest()[:10]}.html"
    p_html = ROOT / "data" / "raw" / sub / fn_html
    p_html.parent.mkdir(parents=True, exist_ok=True)
    p_html.write_text(b, encoding="utf-8")
    # Register raw HTML copy into manifest via record_file
    dm.record_file(p_html, article_url, source_id=sid, retrieval_method="html_save", data_year=yr)

    links = parse_links(b, article_url)
    n = 0
    for t, au in links:
        if re.search(r"\.(pdf|xls|xlsx)$", urlparse(au).path, re.I) or re.search(r"/[PW]020\d+\.(pdf|xls|xlsx)", au, re.I):
            ext = Path(urlparse(au).path).suffix or ".pdf"
            fetch(au, sid, sub, f"dec_{yr}_{hashlib.sha256(au.encode()).hexdigest()[:10]}{ext}", yr, article_url, timeout=90, retries=2)
            n += 1
            if n >= 4:
                break
    logger.info("Fetched Dec article %s (%d attachments) year=%d", t if (t := '') == None else article_url[-55:], n, yr)


def main():
    t0 = time.time()
    ports_root = "https://www.mot.gov.cn/shuju/tongjishuju/gangkoutuntuliang/"
    air_root = "https://www.mot.gov.cn/shuju/tongjishuju/minhang/"

    port_arts = find_december_articles(ports_root, pages=35)
    logger.info("Port December candidates found: %d", len(port_arts))

    air_arts = find_december_articles(air_root, pages=25)
    logger.info("Civil aviation December candidates found: %d", len(air_arts))

    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        futs = []
        for u, (t, yr) in port_arts.items():
            futs.append(ex.submit(fetch_article_pdfs, u, yr, "mot_transport", "mot_ports_annual"))
        for u, (t, yr) in air_arts.items():
            futs.append(ex.submit(fetch_article_pdfs, u, yr, "mot_transport", "mot_civil_annual"))
        for f in cf.as_completed(futs):
            f.result()

    # NFGA page with explicit national park areas (2926.jhtml has 三江源 19.07万 km² etc.)
    for u in ["https://www.forestry.gov.cn/c/www/gkjsxm/2926.jhtml", "https://www.forestry.gov.cn/main/5945/20210823/152800981385935.html",
              "https://www.forestry.gov.cn/c/www/zrgjgy/518491.jhtml"]:
        fetch(u, "nfga_national_parks", "nfga_parks", f"park_area_{hashlib.sha256(u.encode()).hexdigest()[:8]}.html", 2021, timeout=35, retries=2)

    write_json(ROOT / "logs" / "ports_yr_report.json", {
        "finished_at": utc_now_iso(), "elapsed_s": round(time.time() - t0, 1),
        "ok": len(ok_list), "fails": fail_list, "records": ok_list,
    })
    logger.info("PORTS/AVIATION ANNUAL DONE in %.1fs: %d ok, %d fails", time.time() - t0, len(ok_list), len(fail_list))


if __name__ == "__main__":
    main()
