"""Download core public scientific datasets & specific verified bulletin attachments
with strict timeouts, SHA-256 caching, provenance and independent manifest.
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import re
import sys
import threading
from pathlib import Path
from urllib.parse import urljoin, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bs4 import BeautifulSoup

from pipeline.common import ROOT, setup_logger, write_json
from pipeline.download import DownloadManager

logger = setup_logger("core_science")

dm = DownloadManager(sources_yaml=ROOT / "config" / "sources.yaml", manifest_name="download_manifest_core.json")

_extra = {
    "ibtracs_wp": {"title": "IBTrACS v04r01 西北太平洋热带气旋最佳路径 CSV", "publisher": "NOAA NCEI", "license": "Public Domain (NOAA)", "unit": "度, knots, hPa", "format": "CSV"},
    "wri_gppd_130": {"title": "WRI Global Power Plant Database v1.3.0", "publisher": "World Resources Institute", "license": "CC BY 4.0", "unit": "MW", "format": "CSV in zip"},
}
for sid, m in _extra.items():
    dm.register_source_meta(sid, **m)

_sem_local = threading.BoundedSemaphore(4)


def fetch_safe(url, sid, subdir, fname=None, yr=None, referer=None, timeout=90, marker=None, max_retries=3):
    h = {"Referer": referer} if referer else None
    with _sem_local:
        try:
            r = dm.fetch(url, source_id=sid, subdir=subdir, filename=fname, data_year=yr, headers=h,
                         timeout=timeout, max_retries=max_retries, expected_content_marker=marker)
            logger.info("OK [%s] %s -> %s (%s B)", sid, url[-70:], r["status"], r.get("bytes"))
            return r
        except Exception as e:  # noqa: BLE001
            logger.warning("FAIL [%s] %s -> %s", sid, url, str(e)[:180])
            return None


def fetch_usgs_windowed(y0, y1, min_mag, prefix, out_records):
    base = (
        f"https://earthquake.usgs.gov/fdsnws/event/1/query?format=geojson"
        f"&minlatitude=16.5&maxlatitude=54.5&minlongitude=72&maxlongitude=136"
        f"&eventtype=earthquake&limit=20000&orderby=time-asc&minmagnitude={min_mag}"
    )
    u = f"{base}&starttime={y0}-01-01&endtime={y1}-12-31T23:59:59"
    fname = f"{prefix}_{y0}_{y1}.geojson"
    rec = fetch_safe(u, "usgs_earthquakes", "usgs_eq", fname, yr=None, timeout=120, marker=b'"features"')
    if not rec:
        return
    p = ROOT / rec["local_path"]
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        logger.error("USGS JSON parse fail %s: %s", fname, e)
        return
    count = d.get("metadata", {}).get("count", len(d.get("features", [])))
    n_feat = len(d.get("features", []))
    out_records.append({"file": str(p.relative_to(ROOT)), "y0": y0, "y1": y1, "min_mag": min_mag, "count_meta": count, "features": n_feat, "sha256": rec.get("sha256")})
    if count > n_feat:
        # truncated: split window into halves recursively
        logger.warning("USGS truncated window %d-%d (%d > %d), splitting", y0, y1, count, n_feat)
        if y1 - y0 >= 1:
            mid = (y0 + y1) // 2
            fetch_usgs_windowed(y0, mid, min_mag, prefix + "_split", out_records)
            fetch_usgs_windowed(mid + 1, y1, min_mag, prefix + "_split", out_records)
        else:
            # split by month via time strings
            for m0, m1 in (("01-01", "06-30"), ("07-01", "12-31")):
                u2 = f"{base}&starttime={y0}-{m0}T00:00:00&endtime={y1}-{m1}T23:59:59"
                f2 = f"{prefix}_{y0}_{m0[:2]}_{m1[:2]}_part.geojson"
                r2 = fetch_safe(u2, "usgs_earthquakes", "usgs_eq", f2, timeout=120, marker=b'"features"')
                if r2:
                    d2 = json.loads((ROOT / r2["local_path"]).read_text(encoding="utf-8"))
                    out_records.append({"file": str((ROOT / r2["local_path"]).relative_to(ROOT)), "y0": y0, "y1": y1, "min_mag": min_mag, "count_meta": d2.get("metadata", {}).get("count"), "features": len(d2.get("features", [])), "sha256": r2.get("sha256")})


def task_usgs():
    recs = []
    for y0, y1 in [(1900, 1919), (1920, 1939), (1940, 1959), (1960, 1979), (1980, 1999), (2000, 2012), (2013, 2025)]:
        fetch_usgs_windowed(y0, y1, 5.0, "usgs_m5", recs)
    for y0, y1 in [(2000, 2004), (2005, 2009), (2010, 2014), (2015, 2019), (2020, 2025)]:
        fetch_usgs_windowed(y0, y1, 4.0, "usgs_m4", recs)
    write_json(ROOT / "data" / "raw" / "usgs_eq" / "manifest_windows.json", recs)
    total_feat = sum(r["features"] for r in recs)
    bad = [r for r in recs if r["count_meta"] != r["features"]]
    logger.info("USGS done: %d window files, total features=%d, mismatched windows=%d", len(recs), total_feat, len(bad))


def task_ibtracs_gppd():
    fetch_safe(
        "https://www.ncei.noaa.gov/data/international-best-track-archive-for-climate-stewardship-ibtracs/v04r01/access/csv/ibtracs.WP.list.v04r01.csv",
        "ibtracs_wp", "ibtracs", "ibtracs.WP.list.v04r01.csv", timeout=300,
    )
    fetch_safe(
        "https://datasets.wri.org/private-admin/dataset/53623dfd-3df6-4bfc-8c09-0ba1f611f18b/resource/66bcdacc-3d0e-46ad-9271-a5a76b1853d2/download/globalpowerplantdatabasev130.zip",
        "wri_gppd_130", "wri_gppd", "globalpowerplantdatabasev130.zip", timeout=180, marker=b"PK",
    )


def fetch_page_and_attachments(url, sid, subdir, att_exts=(".xlsx", ".xls", ".pdf")):
    rec = fetch_safe(url, sid, subdir, timeout=45)
    if not rec:
        return
    p = ROOT / rec["local_path"]
    body = p.read_bytes()
    if b"wzwschallenge" in body[:20000] or b"WZWSREL" in body[:8000]:
        logger.info("WAF challenge skipped: %s", url)
        return
    bs = BeautifulSoup(body, "html.parser")
    base = url
    n = 0
    for a in bs.find_all("a", href=True):
        au = urljoin(base, a["href"]).split("#")[0]
        path = urlparse(au).path.lower()
        if path.endswith(att_exts) or re.search(r"/(P020|W020)\d+\.(pdf|xls|xlsx)$", path):
            ext = Path(path).suffix or ".pdf"
            h = hashlib.sha256(au.encode()).hexdigest()[:10]
            fetch_safe(au, sid, subdir, f"{sub}_{subn_hash(au)}_att_{n}{ext}" if False else f"att_{h}{ext}", referer=url, timeout=120)
            n += 1
            if n >= 8:
                break
    logger.info("Page %s parsed: attachments downloaded %d (tables on page: %d)", url, n, len(bs.find_all("table")))


def task_caac_mee():
    # Verified CAAC 2024 airport stats article with XLSX airport throughput rankings
    for u in [
        "https://www.caac.gov.cn/XXGK/XXGK/TJSJ/202503/t20250314_226932.html",
        "https://www.caac.gov.cn/XXGK/XXGK/TJSJ/202104/t20210409_207119.html",
        "https://www.caac.gov.cn/XXGK/XXGK/TJSJ/202505/t20250515_227513.html",
        "https://www.caac.gov.cn/PHONE/XWZX/MHYW/202602/t20260227_230131.html",
    ]:
        fetch_page_and_attachments(u, "caac_airports", "caac_verified")

    # CAAC stats index PHONE version from search result (listed in search index)
    for u in [
        "http://www.caac.gov.cn/PHONE/XXGK_17/XXGK/TJSJ/index_1222.html",
        "http://www.caac.gov.cn/XXGK/XXGK/TJSJ/TJSJ_1/",
    ]:
        rec = fetch_safe(u, "caac_airports", "caac_verified", timeout=30, max_retries=1)
        if not rec:
            continue
        body = (ROOT / rec["local_path"]).read_bytes()
        if b"wzwschallenge" in body[:20000]:
            continue
        bs = BeautifulSoup(body, "html.parser")
        links = []
        for a in bs.find_all("a", href=True):
            t = a.get_text(strip=True)
            if "机场生产统计公报" in t:
                au = urljoin(u, a["href"])
                links.append((t, au))
        for t, au in links[:8]:
            fetch_page_and_attachments(au, "caac_airports", "caac_verified")

    # MEE verified air quality articles + annual ecological bulletins via MEE search-free news index few pages
    mee_urls = [
        "https://www.mee.gov.cn/ywdt/xwfb/202301/t20230128_1014006.shtml",
        "https://www.mee.gov.cn/ywdt/xwfb/202207/t20220722_989445.shtml",
        "https://www.mee.gov.cn/ywdt/xwfb/202306/t20230619_1034166.shtml",
        "https://www.mee.gov.cn/hjzl/zghjzkgb/",
        "https://www.mee.gov.cn/hjzl/dqhj/",
    ]
    for u in mee_urls:
        fetch_page_and_attachments(u, "mee_ecology", "mee_verified")

    # MCT 5A portal JS-inspected API discovery: check downloaded mct_js files for endpoint strings
    mct_js_dir = ROOT / "data" / "raw" / "mct_js"
    api_candidates = set()
    if mct_js_dir.exists():
        for jf in mct_js_dir.glob("*.js"):
            txt = jf.read_text(encoding="utf-8", errors="ignore")
            for m in re.finditer(r'["\']((?:https?:)?/[^"\']*(?:5a|5A|scenic|lyjq|jlyj)[^"\']*)["\']', txt):
                api_candidates.add(m.group(1))
            for m in re.finditer(r'baseURL\s*[:=]\s*["\']([^"\']+)["\']', txt):
                api_candidates.add("BASE:" + m.group(1))
    write_json(ROOT / "data" / "processed" / "mct_5a_api_candidates.json", sorted(api_candidates)[:200])
    logger.info("MCT 5A API candidates extracted from official JS: %d", len(api_candidates))


def main():
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        f1 = ex.submit(task_usgs)
        f2 = ex.submit(task_ibtracs_gppd)
        f3 = ex.submit(task_caac_mee)
        f1.result()
        f2.result()
        f3.result()
    logger.info("CORE SCIENCE DOWNLOAD BATCH COMPLETE")


if __name__ == "__main__":
    main()
