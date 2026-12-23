"""Batch 1: download verified public raw files + crawl official index pages for
communiqués and attachments, recording every URL, parent link and SHA-256.
"""
from __future__ import annotations

import concurrent.futures as cf
import json
import re
import sys
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urljoin, urlparse, urlunparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import yaml
from bs4 import BeautifulSoup

from pipeline.common import ROOT, setup_logger, utc_now_iso, write_json
from pipeline.download import DownloadManager

logger = setup_logger("batch1")

SOURCES_YAML = ROOT / "config" / "sources.yaml"
dm = DownloadManager(sources_yaml=SOURCES_YAML)

EXTRA_SOURCES = {
    "nbs_rd_communique": {
        "title": "全国科技经费投入统计公报",
        "publisher": "国家统计局、科学技术部、财政部",
        "license": "政府公开统计信息",
        "quality_grade": "A",
        "statistical_scope": "全国及分地区 R&D 经费投入与投入强度（附表）",
        "unit": "亿元、%",
        "format": "HTML+HTML table",
    },
    "prov_census_bulletins": {
        "title": "地方第七次/第六次全国人口普查公报（国家统计局专栏汇总或链接至各省统计局）",
        "publisher": "各省、自治区、直辖市统计局 / 人口普查领导小组办公室",
        "license": "政府公开统计信息",
        "quality_grade": "A",
        "statistical_scope": "2020年（或2010年）地方人口普查公报；部分省份含分县（市、区）常住人口 HTML 表",
        "unit": "人、万人、%、人/10万人",
        "format": "HTML / PDF / XLS",
    },
    "mwr_flood_drought": {
        "title": "中国水旱灾害防御公报",
        "publisher": "中华人民共和国水利部",
        "license": "政府公开统计公报",
        "quality_grade": "A-",
        "statistical_scope": "分省洪涝灾害与干旱灾害受灾人口、农作物受灾面积、直接经济损失等",
        "unit": "万人、千公顷、亿元（按原表）",
        "format": "HTML / PDF",
    },
    "mwr_soil_erosion": {
        "title": "中国水土保持公报",
        "publisher": "中华人民共和国水利部",
        "license": "政府公开统计公报",
        "quality_grade": "A",
        "statistical_scope": "分省水土流失面积与强度分级",
        "unit": "万km² / km²（按原表）",
        "format": "HTML / PDF",
    },
    "mwr_water_resources": {
        "title": "中国水资源公报",
        "publisher": "中华人民共和国水利部",
        "license": "政府公开统计公报",
        "quality_grade": "A-",
        "statistical_scope": "分省水资源总量、地表/地下水资源量、供用水总量",
        "unit": "亿m³（按原表）",
        "format": "HTML / PDF",
    },
    "mnr_mineral_report": {
        "title": "中国矿产资源报告",
        "publisher": "中华人民共和国自然资源部",
        "license": "政府公开政务信息",
        "quality_grade": "A-",
        "statistical_scope": "全国及分省主要矿产查明/保有资源储量、矿产勘查开发指标",
        "unit": "亿吨、万吨、吨、亿立方米（按原表）",
        "format": "HTML / PDF",
    },
    "mct_stats_bulletin": {
        "title": "文化和旅游发展统计公报与统计信息（文化和旅游部）",
        "publisher": "中华人民共和国文化和旅游部",
        "license": "政府公开政务信息",
        "quality_grade": "A",
        "statistical_scope": "全国文化和旅游机构、景区接待与收入统计",
        "unit": "万人次、亿元、个",
        "format": "HTML / PDF",
    },
    "mct_5a_portal": {
        "title": "文化和旅游部政务服务门户 5A级旅游景区查询",
        "publisher": "中华人民共和国文化和旅游部",
        "license": "政府公开政务服务信息（使用条款以门户网站声明为准）",
        "quality_grade": "A",
        "statistical_scope": "国家 5A 级旅游景区名录与所在省份/地市",
        "unit": "处",
        "format": "HTML / JSON",
    },
}

# add extra sources into config/sources.yaml once (so catalog documents everything fetched)
cfg_sources = yaml.safe_load(SOURCES_YAML.read_text(encoding="utf-8"))
existing_ids = {s["id"] for s in cfg_sources["sources"]}
for sid, meta in EXTRA_SOURCES.items():
    dm.register_source_meta(sid, **meta)
    if sid not in existing_ids:
        cfg_sources["sources"].append({"id": sid, "url": "", **meta})
SOURCES_YAML.write_text(yaml.safe_dump(cfg_sources, allow_unicode=True, sort_keys=False, width=120), encoding="utf-8")

# Host rate-limit semaphores (polite concurrency)
HOST_LIMITS = {
    "www.stats.gov.cn": 3,
    "www.mca.gov.cn": 2,
    "www.moe.gov.cn": 2,
    "www.mwr.gov.cn": 2,
    "www.mee.gov.cn": 2,
    "www.mot.gov.cn": 3,
    "www.caac.gov.cn": 2,
    "www.mnr.gov.cn": 2,
    "gi.mnr.gov.cn": 2,
    "www.nea.gov.cn": 2,
    "www.mem.gov.cn": 3,
    "data.worldpop.org": 2,
    "power.larc.nasa.gov": 2,
    "earthquake.usgs.gov": 2,
    "www.ncei.noaa.gov": 1,
    "datasets.wri.org": 2,
}
_sems: dict[str, threading.BoundedSemaphore] = {}
_sems_lock = threading.Lock()


def host_sem(url: str) -> threading.BoundedSemaphore:
    host = urlparse(url).netloc or "default"
    limit = HOST_LIMITS.get(host, 3)
    with _sems_lock:
        if host not in _sems:
            _sems[host] = threading.BoundedSemaphore(limit)
        return _sems[host]


discovered_records = []
_disc_lock = threading.Lock()
failures = []


def fetch(url, source_id, subdir=None, filename=None, data_year=None, referer=None, published_date=None,
          timeout=60, max_retries=3, force=False, marker=None, meta_extra=None, statistical_scope=None):
    hdrs = {"Referer": referer} if referer else None
    sem = host_sem(url)
    with sem:
        try:
            rec = dm.fetch(
                url,
                source_id=source_id,
                subdir=subdir or source_id,
                filename=filename,
                data_year=data_year,
                timeout=timeout,
                max_retries=max_retries,
                force=force,
                headers=hdrs,
                expected_content_marker=marker,
            )
            if meta_extra:
                dm.register_source_meta(source_id, **meta_extra)
            with _disc_lock:
                discovered_records.append(
                    {
                        "url": url,
                        "source_id": source_id,
                        "status": rec["status"],
                        "sha256": rec.get("sha256"),
                        "local_path": rec.get("local_path"),
                        "referer": referer,
                        "data_year": data_year,
                    }
                )
            return rec
        except Exception as exc:  # noqa: BLE001
            with _disc_lock:
                failures.append({"url": url, "source_id": source_id, "error": str(exc)[:400]})
            logger.warning("FAIL %s -> %s", url, str(exc)[:180])
            return None


def fetch_html_text(url, timeout=30, retries=2, referer=None):
    """Fetch small HTML text for link discovery; skip WAF challenge pages immediately."""
    hdrs = {"Referer": referer} if referer else {}
    for attempt in range(retries + 1):
        try:
            with host_sem(url):
                r = dm.session.get(url, headers=hdrs, timeout=(12, timeout))
            if r.status_code in (429, 502, 503, 504) and attempt < retries:
                time.sleep(2.0 * (attempt + 1))
                continue
            if r.status_code != 200:
                return None
            body = r.content
            if b"wzwschallenge" in body[:15000] or b"WZWSREL" in body[:5000]:
                logger.info("SKIP WZWS challenge: %s", url)
                return None
            if len(body) < 80:
                return None
            # cache raw index HTML too via DownloadManager for provenance
            try:
                fetch(url, source_id=dm_source_for(url), subdir="index_pages", timeout=timeout, max_retries=1, referer=referer)
            except Exception:  # noqa: BLE001
                pass
            return body
        except Exception:  # noqa: BLE001
            if attempt >= retries:
                return None
            time.sleep(1.5)
    return None


def dm_source_for(url: str) -> str:
    host = urlparse(url).netloc
    return {
        "www.stats.gov.cn": "nbs_index_page",
        "www.mca.gov.cn": "mca_index_page",
        "www.mwr.gov.cn": "mwr_index_page",
        "www.mot.gov.cn": "mot_index_page",
        "www.mem.gov.cn": "mem_index_page",
        "www.mee.gov.cn": "mee_index_page",
        "www.mnr.gov.cn": "mnr_index_page",
        "www.caac.gov.cn": "caac_index_page",
        "www.moe.gov.cn": "moe_index_page",
        "www.nea.gov.cn": "nea_index_page",
        "www.mct.gov.cn": "mct_index_page",
        "zwfw.mct.gov.cn": "mct_5a_portal",
    }.get(host, "public_index_page")


def decode_html(body: bytes, url: str = "") -> str:
    m = re.search(rb'charset\s*=\s*["\']?\s*([A-Za-z0-9_-]+)', body[:5000], re.I)
    if m:
        enc = m.group(1).decode("ascii", errors="ignore").lower()
        try:
            return body.decode(enc, errors="replace")
        except LookupError:
            pass
    for enc in ("utf-8", "gb18030"):
        try:
            return body.decode(enc)
        except UnicodeDecodeError:
            continue
    return body.decode("utf-8", errors="replace")


def extract_links(body: bytes, base_url: str, keep_query=False):
    html = decode_html(body, base_url)
    bs = BeautifulSoup(html, "html.parser")
    out = []
    for a in bs.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("javascript:", "mailto:", "#")):
            continue
        u = urljoin(base_url, href)
        if not u.startswith(("http://", "https://")):
            continue
        if not keep_query:
            parsed = urlparse(u)
            if "wzwschallenge" in u or "WZWSREL" in u:
                continue
            u = urlunparse(parsed._replace(fragment=""))
        txt = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        out.append((txt, u))
    return out, html


def find_pagination(body: bytes, base_url: str, max_pages=6):
    links, _ = extract_links(body, base_url)
    pages = []
    pat = re.compile(r"index_\d+\.(?:html|shtml)$", re.I)
    base_dir = base_url.rstrip("/")
    if not base_url.endswith("/"):
        base_dir = base_url.rsplit("/", 1)[0]
    for _, u in links:
        fn = u.rsplit("/", 1)[-1]
        if pat.match(fn) and u.startswith(base_dir):
            m = re.search(r"index_(\d+)\.", u)
            n = int(m.group(1)) if m else 999
            if n <= max_pages:
                pages.append((n, u))
    # sort unique by n
    seen = {}
    for n, u in pages:
        seen[n] = u
    return [seen[n] for n in sorted(seen)]


# ---------------------------------------------------------------------------
# 1. Static files
# ---------------------------------------------------------------------------
def task_static_files():
    logger.info("=== Static files batch start ===")
    # MCA
    fetch("https://www.mca.gov.cn/mzsj/xzqh/2025/202401xzqh.html", "mca_codes_2024", filename="mca_2024_county_above.html", marker="110101", timeout=45)
    fetch("https://www.mca.gov.cn/mzsj/xzqh/2025/202402xzqh.html", "mca_below_2024", filename="mca_2024_below_changes.html", marker="变更", timeout=45)
    fetch("https://www.mca.gov.cn/mzsj/xzqh/2025/202504tjsj.htm", "mca_stats_index", filename="mca_2025q4_stats.html", timeout=45)
    fetch("https://www.mca.gov.cn/n156/n186/", "mca_codes_index", filename="mca_codes_index.html", timeout=45)
    # MCA 2024 quarterly stats Q1-Q3 for crosscheck
    for q in ("01", "02", "03"):
        fetch(f"https://www.mca.gov.cn/mzsj/xzqh/2025/2025{q}tjsj.htm" if False else f"https://www.mca.gov.cn/mzsj/xzqh/2025/2025{int(q)}tjsj.htm",
              "mca_stats_index", filename=f"mca_2025q{q}_stats.html", timeout=30)

    # MOE
    fetch("https://www.moe.gov.cn/jyb_xxgk/s5743/s5744/202506/W020250627301230138068.xls", "moe_universities_2025", filename="moe_univ_2025.xls", marker=b"\xd0\xcf\x11\xe0", timeout=60)
    fetch("https://www.moe.gov.cn/jyb_xxgk/s5743/s5744/", "moe_universities_index", filename="moe_univ_index.html", timeout=45)

    # NE zips
    srcs = {s["id"]: s for s in yaml.safe_load(SOURCES_YAML.read_text(encoding="utf-8"))["sources"]}
    ne_urls = set()
    for sid in ("ne_admin0_chn", "ne_admin1", "ne_maritime_chn", "ne_physical_base", "ne_transport_pois"):
        s = srcs[sid]
        ne_urls.add(s["url"])
        for u in s.get("extra_urls", []):
            ne_urls.add(u)
    # add admin_0_countries for global sovereignty crosscheck + admin_0 map_units (港澳/台湾 map unit relations)
    ne_urls.add("https://naturalearth.s3.amazonaws.com/10m_cultural/ne_10m_admin_0_countries.zip")
    ne_urls.add("https://naturalearth.s3.amazonaws.com/10m_cultural/ne_10m_admin_0_map_units.zip")
    ne_urls.add("https://naturalearth.s3.amazonaws.com/10m_cultural/ne_10m_minor_islands.zip")
    for u in sorted(ne_urls):
        fn = u.rsplit("/", 1)[-1]
        fetch(u, "ne_physical_base" if "/physical/" in u else "ne_admin1", subdir="ne", filename=fn, timeout=120)

    # WorldPop 1km 2000, 2010, 2020 + metadata
    for yr in (2000, 2010, 2020):
        u = f"https://data.worldpop.org/GIS/Population/Global_2000_2020_1km/{yr}/CHN/chn_ppp_{yr}_1km_Aggregated.tif"
        fetch(u, "worldpop_pop_1km", subdir="worldpop", filename=f"chn_ppp_{yr}_1km_Aggregated.tif", data_year=yr, timeout=300)
    fetch("https://data.worldpop.org/GIS/Population/Global_2000_2020_1km/2020/CHN/chn_ppp_2020_metadata.html",
          "worldpop_pop_1km", subdir="worldpop", filename="chn_ppp_2020_metadata.html", timeout=60)
    # WorldPop newer releases R2024B / R2025A discovery
    for rel in ("R2024B", "R2025A"):
        u = f"https://data.worldpop.org/GIS/Population/Global_2015_2030/{rel}/"
        body = fetch_html_text(u)
        if not body:
            continue
        links, _ = extract_links(body, u)
        subdirs = [uu for _, uu in links if uu.endswith("/") and uu != u and not uu.endswith("Parent/")][-8:]
        # recursive search depth 3 for CHN 1km tif
        found_files = []
        stack = [(uu, 1) for uu in subdirs if "/Global_2015_2030/" in uu and "Parent" not in uu]
        visited = {u}
        while stack and len(found_files) < 8:
            cur, depth = stack.pop(0)
            if cur in visited or depth > 4:
                continue
            visited.add(cur)
            b = fetch_html_text(cur)
            if not b:
                continue
            ls, _ = extract_links(b, cur)
            for name, uu in ls:
                low = name.lower()
                if low.endswith(".tif") and ("chn" in low) and ("1km" in low) and any(y in low for y in ("2020", "2023", "2024", "2025")):
                    if "unadj" in low or "1km" in low:
                        found_files.append(uu)
                elif uu.endswith("/") and depth < 4 and (("1km" in uu) or ("CHN" in uu) or re.search(r"20(19|20|2\d)/", uu)):
                    if uu not in visited:
                        stack.append((uu, depth + 1))
        for uu in sorted(set(found_files))[:4]:
            fn = uu.rsplit("/", 1)[-1]
            m = re.search(r"_(20\d{2})_", fn)
            yr = int(m.group(1)) if m else None
            fetch(uu, "worldpop_pop_1km", subdir="worldpop", filename=f"{rel}_{fn}", data_year=yr, timeout=300)

    # WRI GPPD
    fetch("https://datasets.wri.org/private-admin/dataset/53623dfd-3df6-4bfc-8c09-0ba1f611f18b/resource/66bcdacc-3d0e-46ad-9271-a5a76b1853d2/download/globalpowerplantdatabasev130.zip",
          "wri_gppd_130", subdir="wri_gppd", filename="globalpowerplantdatabasev130.zip", marker=b"PK", timeout=180)

    # IBTrACS WP CSV
    fetch("https://www.ncei.noaa.gov/data/international-best-track-archive-for-climate-stewardship-ibtracs/v04r01/access/csv/ibtracs.WP.list.v04r01.csv",
          "ibtracs_wp", subdir="ibtracs", filename="ibtracs.WP.list.v04r01.csv", timeout=300)

    # USGS earthquakes: M>=5 1900-2025 (chunk by 25 years to guarantee no truncation), M>=4 2000-2025 (5-year chunks)
    usgs_base = "https://earthquake.usgs.gov/fdsnws/event/1/query?format=geojson&minlatitude=17&maxlatitude=54.5&minlongitude=72&maxlongitude=136&eventtype=earthquake&limit=20000&orderby=time-asc"
    for y0, y1 in ((1900, 1924), (1925, 1949), (1950, 1974), (1975, 1999), (2000, 2025)):
        u = f"{usgs_base}&starttime={y0}-01-01&endtime={y1}-12-31T23:59:59&minmagnitude=5.0"
        fetch(u, "usgs_earthquakes", subdir="usgs_eq", filename=f"usgs_m5_{y0}_{y1}.geojson", marker=b'"features"', timeout=120)
    for y0, y1 in ((2000, 2004), (2005, 2009), (2010, 2014), (2015, 2019), (2020, 2025)):
        u = f"{usgs_base}&starttime={y0}-01-01&endtime={y1}-12-31T23:59:59&minmagnitude=4.0"
        fetch(u, "usgs_earthquakes", subdir="usgs_eq", filename=f"usgs_m4_{y0}_{y1}.geojson", marker=b'"features"', timeout=120)

    logger.info("=== Static files batch done ===")


# ---------------------------------------------------------------------------
# 2. NASA POWER regional climate grids
# ---------------------------------------------------------------------------
def task_power():
    logger.info("=== NASA POWER regional grids start ===")
    bbox = "longitude-min=72.5&longitude-max=135.5&latitude-min=17.0&latitude-max=54.0"
    params = ["T2M", "PRECTOTCORR", "ALLSKY_SFC_SW_DWN", "WS10M", "T2M_MAX"]
    futs = []
    with cf.ThreadPoolExecutor(max_workers=2) as ex:
        for p in params:
            u_c = f"https://power.larc.nasa.gov/api/temporal/climatology/regional?parameters={p}&community=AG&{bbox}&format=JSON"
            futs.append(ex.submit(fetch, u_c, "nasa_power_grid", subdir="nasa_power", filename=f"climatology_{p}.json", timeout=240, marker=b'"features"'))
            u_m = f"https://power.larc.nasa.gov/api/temporal/monthly/regional?parameters={p}&community=AG&{bbox}&start=2001&end=2024&format=JSON"
            futs.append(ex.submit(fetch, u_m, "nasa_power_grid", subdir="nasa_power", filename=f"monthly_2001_2024_{p}.json", timeout=300, marker=b'"features"'))
        for f in cf.as_completed(futs):
            try:
                f.result()
            except Exception as e:  # noqa: BLE001
                logger.error("POWER task err: %s", e)
    logger.info("=== NASA POWER done ===")


# ---------------------------------------------------------------------------
# 3. NBS indices & communiqués
# ---------------------------------------------------------------------------
def task_nbs():
    logger.info("=== NBS communiqués crawl start ===")
    # 3a. Annual statistical communiqués
    root = "https://www.stats.gov.cn/sj/tjgb/ndtjgb/"
    b0 = fetch_html_text(root, referer="https://www.stats.gov.cn/sj/")
    pages = [b0] if b0 else []
    for purl in find_pagination(b0, root, max_pages=6) if b0 else []:
        b = fetch_html_text(purl, referer=root)
        if b:
            pages.append(b)
    art_urls = {}
    for b in pages:
        links, _ = extract_links(b, root)
        for t, u in links:
            if re.search(r"国民经济和社会发展统计公报", t) and "解读" not in t and "一图读懂" not in t and "评读" not in t:
                m = re.search(r"(20\d{2})年", t)
                yr = int(m.group(1)) if m else None
                if yr and 2000 <= yr <= 2025 and ("公报" in t):
                    art_urls[u] = yr
    logger.info("NBS annual communiqué articles found: %d", len(art_urls))
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        futs = [ex.submit(fetch, u, "nbs_annual_communique", subdir="nbs_annual_communique",
                          filename=f"nbs_communique_{yr}_{u.rsplit('/',1)[-1]}",
                          data_year=yr, published_date=None, referer=root, timeout=60) for u, yr in art_urls.items()]
        for f in cf.as_completed(futs):
            f.result()

    # 3b. Census bulletins (national + local links)
    for sub in ("https://www.stats.gov.cn/sj/tjgb/rkpcgb/", "https://www.stats.gov.cn/sj/tjgb/rkpcgb/qgrkpcgb/"):
        b0 = fetch_html_text(sub, referer="https://www.stats.gov.cn/sj/tjgb/")
        if not b0:
            continue
        subpages = [b0]
        for purl in find_pagination(b0, sub, max_pages=4):
            b = fetch_html_text(purl, referer=sub)
            if b:
                subpages.append(b)
        # also follow child directory links on page (地方人口普查公报 etc.)
        links0, _ = extract_links(b0, sub)
        child_dirs = set()
        for t, u in links0:
            if u.endswith("/") and "rkpcgb" in u and u != sub:
                child_dirs.add((t, u))
        for t, udir in sorted(child_dirs):
            logger.info("Census subdir %s -> %s", t, udir)
            bd = fetch_html_text(udir, referer=sub)
            if bd:
                subpages.append(bd)
                for purl in find_pagination(bd, udir, max_pages=4):
                    bp = fetch_html_text(purl, referer=udir)
                    if bp:
                        subpages.append(bp)
        c_art = {}
        c_links_external = {}
        for b in subpages:
            links, _ = extract_links(b, sub)
            for t, u in links:
                if "wzwschallenge" in u or "WZWSREL" in u:
                    continue
                if "人口普查公报" in t and ("号" in t or re.search(r"20\d{2}", t) or "公报（" in t):
                    m = re.search(r"(20\d{2})年", t)
                    yr = int(m.group(1)) if m else (2020 if "七" in t else (2010 if "六" in t else None))
                    c_art[u] = (t[:30], yr)
                elif u.startswith("http") and "stats.gov.cn" not in u and "人口普查" in t:
                    c_links_external[u] = t[:30]
        logger.info("Census articles on stats.gov.cn: %d, external links: %d", len(c_art), len(c_links_external))
        with cf.ThreadPoolExecutor(max_workers=3) as ex:
            futs = []
            for u, (t, yr) in c_art.items():
                safe_t = re.sub(r"[\\/:*?\"<>|（）()\s]", "_", t)[:30]
                futs.append(ex.submit(fetch, u, "nbs_census_bulletins", subdir="nbs_census",
                                      filename=f"census_{safe_t}_{u.rsplit('/',1)[-1]}",
                                      data_year=yr, referer=sub, timeout=60))
            for u, t in c_links_external.items():
                safe_t = re.sub(r"[\\/:*?\"<>|（）()\s]", "_", t)[:30]
                futs.append(ex.submit(fetch, u, "prov_census_bulletins", subdir="prov_census",
                                      filename=f"prov_census_{safe_t}_{abs(hash(u))%100000}.html",
                                      referer=sub, timeout=45))
            for f in cf.as_completed(futs):
                f.result()

    # 3c. R&D funding communiqués
    rd_root = "https://www.stats.gov.cn/sj/tjgb/rdpcgb/qgkjjftrtjgb/"
    rd_urls = {}
    b0 = fetch_html_text(rd_root, referer="https://www.stats.gov.cn/sj/tjgb/")
    rd_pages = [b0] if b0 else []
    if b0:
        for purl in find_pagination(b0, rd_root, max_pages=5):
            b = fetch_html_text(purl, referer=rd_root)
            if b:
                rd_pages.append(b)
    for b in rd_pages:
        links, _ = extract_links(b, rd_root)
        for t, u in links:
            if "科技经费投入统计公报" in t and "解读" not in t and u not in ("", rd_root):
                m = re.search(r"(20\d{2})年", t)
                yr = int(m.group(1)) if m else None
                rd_urls[u] = yr
    # add explicit verified search URLs
    for u, yr in [
        ("https://www.stats.gov.cn/sj/zxfb/202610/t20261016_1965512.html", 2025),
        ("https://www.stats.gov.cn/sj/zxfb/202410/t20241002_1956810.html", 2023),
        ("https://www.stats.gov.cn/sj/zxfb/202309/t20230918_1942920.html", 2022),
        ("https://www.stats.gov.cn/sj/zxfb/202302/t20230203_1900438.html", 2018),
        ("https://www.stats.gov.cn/sj/tjgb/rdpcgb/qgkjjftrtjgb/202302/t20230206_1902129.html", 2019),
    ]:
        rd_urls.setdefault(u, yr)
    logger.info("R&D communiqué URLs: %d", len(rd_urls))
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        futs = [ex.submit(fetch, u, "nbs_rd_communique", subdir="nbs_rd", filename=f"nbs_rd_{yr or 'x'}_{u.rsplit('/',1)[-1]}",
                          data_year=yr, referer=rd_root, timeout=45) for u, yr in sorted(rd_urls.items())]
        for f in cf.as_completed(futs):
            f.result()

    # 3d. NBS monthly energy production releases (from zxfb index pages)
    zx_root = "https://www.stats.gov.cn/sj/zxfb/"
    b0 = fetch_html_text(zx_root, referer="https://www.stats.gov.cn/sj/")
    zx_pages = [b0] if b0 else []
    if b0:
        for purl in find_pagination(b0, zx_root, max_pages=4):
            b = fetch_html_text(purl, referer=zx_root)
            if b:
                zx_pages.append(b)
    en_urls = {}
    for b in zx_pages:
        links, _ = extract_links(b, zx_root)
        for t, u in links:
            if ("能源生产情况" in t or "规模以上工业" in t) and "解读" not in t and "月度报告" not in t:
                m = re.search(r"(20\d{2})年.*(12月份|12月|全年)", t)
                if m:
                    en_urls[u] = int(m.group(1))
    logger.info("NBS Dec energy/industry releases found: %d", len(en_urls))
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        futs = [ex.submit(fetch, u, "nbs_data_release_index", subdir="nbs_energy_release", data_year=yr, referer=zx_root, timeout=45)
                for u, yr in sorted(en_urls.items())]
        for f in cf.as_completed(futs):
            f.result()

    logger.info("=== NBS crawl done ===")


# ---------------------------------------------------------------------------
# 4. Ministry crawls (CAAC, MWR, MEM, MOT, MNR, MEE, NFGA, MCT, NEA)
# ---------------------------------------------------------------------------
def crawl_and_fetch(root_url, source_id, title_filter, max_articles=40, attach_ext=(".pdf", ".xls", ".xlsx"),
                    attach_text_kw=None, pub_year_range=(2014, 2026), subdir=None, max_pages=5):
    b0 = fetch_html_text(root_url, referer=None)
    pages = [(root_url, b0)] if b0 else []
    if b0:
        for purl in find_pagination(b0, root_url, max_pages=max_pages):
            b = fetch_html_text(purl, referer=root_url)
            if b:
                pages.append((purl, b))
    art = []
    seen_u = set()
    for purl, b in pages:
        links, _ = extract_links(b, purl)
        for t, u in links:
            if u in seen_u or u.rstrip("/") == root_url.rstrip("/"):
                continue
            if re.search(r"\.(pdf|xls|xlsx|doc|docx|zip)$", u, re.I):
                continue
            if not title_filter(t):
                continue
            m = re.search(r"(20\d{2})年", t)
            yr = int(m.group(1)) if m else None
            if yr is not None and not (pub_year_range[0] <= yr <= pub_year_range[1]):
                continue
            seen_u.add(u)
            art.append((u, t, yr, purl))
    art = art[:max_articles]
    logger.info("%s: %d candidate articles (taking %d) from %s", source_id, len(art), len(art), root_url)
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        futs = []
        for u, t, yr, ref in art:
            fn = f"{source_id}_{yr or 'x'}_{u.rsplit('/',1)[-1]}"
            futs.append(ex.submit(_fetch_article_and_attach, u, source_id, fn, yr, ref, attach_ext, attach_text_kw, subdir or source_id))
        for f in cf.as_completed(futs):
            f.result()


def _fetch_article_and_attach(u, source_id, fn, yr, ref, attach_ext, attach_text_kw, subdir):
    rec = fetch(u, source_id, subdir=subdir, filename=fn, data_year=yr, referer=ref, timeout=45)
    if not rec or rec.get("status") in ("failed",):
        return
    p = ROOT / rec["local_path"]
    if not p.exists() or p.suffix.lower() not in (".html", ".htm"):
        return
    body = p.read_bytes()
    if b"wzwschallenge" in body[:15000]:
        logger.info("Skip article with WZWS challenge body: %s", u)
        return
    links, _ = extract_links(body, u)
    att_count = 0
    for t, au in links:
        if re.search(r"\.(pdf|xls|xlsx)$", au, re.I) or any(e in au.lower() for e in (".pdf?", ".xlsx?", ".xls?")) or "P020" in au:
            if not re.search(r"\.(pdf|xls|xlsx)(?:\?|$)", au, re.I) and not re.search(r"/P020\d+\.(pdf|xls|xlsx)", au, re.I):
                continue
            if attach_text_kw and not any(k in (t or "") or k in au for k in attach_text_kw):
                # if only generic "附件" text, still accept if URL ends with extension
                if not re.search(r"附件|下载|公报|名单|排名|吞吐", t or ""):
                    continue
            ext = Path(urlparse(au).path).suffix or ".pdf"
            afn = f"{fn.rsplit('.',1)[0]}_att_{att_count}{ext}"
            fetch(au, source_id, subdir=subdir, filename=afn, data_year=yr, referer=u, timeout=120)
            att_count += 1
            if att_count >= 6:
                break


def task_ministries():
    logger.info("=== Ministries crawl start ===")

    def caac():
        # try modern index then phone index
        roots = [
            "http://www.caac.gov.cn/XXGK/XXGK/TJSJ/TJSJ_1/",
            "https://www.caac.gov.cn/XXGK/XXGK/TJSJ/TJSJ_1/",
            "http://www.caac.gov.cn/PHONE/XXGK_17/XXGK/TJSJ/TJSJ_1/",
            "http://www.caac.gov.cn/PHONE/XXGK_17/XXGK/TJSJ/index_1222.html",
        ]
        for r in roots:
            b = fetch_html_text(r)
            if b and ("机场生产统计公报" in decode_html(b) or "运输机场生产统计公报" in decode_html(b)):
                crawl_and_fetch(
                    r, "caac_airports",
                    title_filter=lambda t: "机场生产统计公报" in t or ("民航行业发展统计公报" in t),
                    max_articles=14,
                    attach_text_kw=["吞吐量排名", "公报", "机场"],
                    pub_year_range=(2015, 2026),
                    subdir="caac",
                )
                # for old PDF-only attachments download .pdf link in explicit 2024 page
                fetch("https://www.caac.gov.cn/XXGK/XXGK/TJSJ/202503/t20250314_226932.html", "caac_airports", subdir="caac", timeout=45)
                fetch("https://www.caac.gov.cn/XXGK/XXGK/TJSJ/202104/t20210409_207119.html", "caac_airports", subdir="caac", timeout=45)
                break

    def mwr():
        specs = [
            ("http://www.mwr.gov.cn/sj/tjgb/szygb/", "mwr_water_resources", lambda t: "水资源公报" in t and "地下" not in t, 14, ("公报", ".pdf")),
            ("http://www.mwr.gov.cn/sj/tjgb/zgshzhgb/", "mwr_flood_drought", lambda t: "水旱灾害" in t and "公报" in t, 14, ("公报", ".pdf")),
            ("http://www.mwr.gov.cn/sj/tjgb/zgstbcgb/", "mwr_soil_erosion", lambda t: "水土保持公报" in t, 8, ("公报", ".pdf")),
        ]
        for u, sid, tf, mx, kw in specs:
            crawl_and_fetch(u, sid, tf, max_articles=mx, attach_text_kw=list(kw), pub_year_range=(2015, 2026), subdir=sid, max_pages=5)
        # also follow direct PDF links on index pages themselves (MWR index often links directly to PDF!)
        for u, sid, _, _, _ in specs:
            b0 = fetch_html_text(u)
            if b0:
                links, _ = extract_links(b0, u)
                pdf_links = [(t, au) for t, au in links if ".pdf" in au.lower() and ("公报" in t or "P020" in au)]
                for t, au in pdf_links[:16]:
                    m = re.search(r"(20\d{2})年", t or au)
                    yr = int(m.group(1)) if m else None
                    if yr and yr >= 2015:
                        fetch(au, sid, subdir=sid, filename=f"{sid}_direct_{yr}_{au.rsplit('/',1)[-1][:60]}", data_year=yr, referer=u, timeout=120)

    def mem():
        # risk census compilation page + attachments
        u = "https://www.mem.gov.cn/xw/yjglbgzdt/202405/t20240507_487067.shtml"
        rec = fetch(u, "mem_risk_census_2024", subdir="mem_risk", filename="mem_risk_census_index.html", timeout=45)
        if rec and Path(ROOT / rec["local_path"]).exists():
            body = (ROOT / rec["local_path"]).read_bytes()
            links, _ = extract_links(body, u)
            pdfs = [(t, au) for t, au in links if ".pdf" in au.lower() or "P020" in au]
            logger.info("MEM risk census pdf links found on page: %d", len(pdfs))
            for i, (t, au) in enumerate(pdfs[:30]):
                fetch(au, "mem_risk_census_2024", subdir="mem_risk", filename=f"mem_risk_{i:02d}_{Path(urlparse(au).path).name[:50]}", referer=u, timeout=120)
        crawl_and_fetch(
            "https://www.mem.gov.cn/xw/yjglbgzdt/",
            "mem_disaster_annual",
            title_filter=lambda t: ("全国自然灾害基本情况" in t) and ("前三季度" not in t) and ("上半年" not in t) and ("季度" not in t) and (not re.search(r"\d+月", t.replace("2024年", "").replace("2025年", ""))),
            max_articles=14,
            attach_ext=(".pdf",),
            attach_text_kw=["附件"],
            pub_year_range=(2018, 2026),
            subdir="mem_annual",
        )
        for u, yr in [
            ("https://www.mem.gov.cn/xw/yjglbgzdt/202501/t20250117_518491.shtml", 2024),
            ("https://www.mem.gov.cn/xw/yjglbgzdt/202401/t20240120_475697.shtml", 2023),
            ("https://www.mem.gov.cn/xw/zhsgxx/201901/t20190108_242580.shtml", 2018),
            ("https://www.mem.gov.cn/xw/bndt/202001/t20200116_343570.shtml", 2019),
        ]:
            fetch(u, "mem_disaster_annual", subdir="mem_annual", data_year=yr, timeout=45)

    def mot():
        crawl_and_fetch(
            "https://www.mot.gov.cn/shuju/tongjishuju/gangkoutuntuliang/",
            "mot_transport",
            title_filter=lambda t: ("港口货物" in t and "吞吐量" in t and ("1-12月" in t or "全年" in t or "全国港口货物、集装箱吞吐量" in t or "年全国港口" in t)),
            max_articles=16,
            attach_text_kw=["吞吐量", "附件", ".xls", "表"],
            pub_year_range=(2015, 2026),
            subdir="mot_ports",
            max_pages=8,
        )
        crawl_and_fetch(
            "https://www.mot.gov.cn/shuju/fenxigongbao/hangyegongbao/",
            "mot_transport",
            title_filter=lambda t: "统计公报" in t and ("交通运输行业发展" in t or "公路水路交通运输行业发展" in t),
            max_articles=12,
            attach_text_kw=["公报", ".pdf", ".xls"],
            pub_year_range=(2015, 2026),
            subdir="mot_bulletin",
            max_pages=6,
        )

    def mnr():
        crawl_and_fetch(
            "https://www.mnr.gov.cn/sj/sjfw/kc_19263/zgkczybg/",
            "mnr_mineral_report",
            title_filter=lambda t: "中国矿产资源报告" in t,
            max_articles=6,
            attach_text_kw=[".pdf", "报告", "附件", "P020"],
            pub_year_range=(2015, 2026),
            subdir="mnr_mineral",
            max_pages=4,
        )
        fetch("http://gi.mnr.gov.cn/202503/t20250314_2881937.html", "mnr_natural_resources", subdir="mnr_bulletin", timeout=45)
        fetch("https://www.mnr.gov.cn/dt/ywbb/202108/t20210826_2678340.html", "mnr_natural_resources", subdir="mnr_bulletin", timeout=45)
        crawl_and_fetch(
            "https://www.mnr.gov.cn/sj/tjgb/",
            "mnr_natural_resources",
            title_filter=lambda t: "自然资源公报" in t,
            max_articles=8,
            attach_text_kw=[".pdf", "公报"],
            pub_year_range=(2018, 2026),
            subdir="mnr_bulletin",
            max_pages=3,
        )

    def mee():
        # monthly air quality articles: fetch January ones which carry 1-12月 full-year summary
        crawl_and_fetch(
            "https://www.mee.gov.cn/ywdt/xwfb/",
            "mee_ecology",
            title_filter=lambda t: ("空气质量状况" in t) and (("12月和1—12月" in t) or ("12月及全年" in t) or ("1-12月" in t) or ("1—12月" in t and "12月" in t)),
            max_articles=12,
            attach_text_kw=["附件", "城市", "排名", ".pdf"],
            pub_year_range=(2018, 2026),
            subdir="mee_air",
            max_pages=45,
        )
        # also inspect dqhj page and zghjzkgb raw html for pdf links / js feeds
        for u in ("https://www.mee.gov.cn/hjzl/dqhj/", "https://www.mee.gov.cn/hjzl/zghjzkgb/"):
            b = fetch_html_text(u)
            if b:
                html = decode_html(b)
                for m in re.finditer(r'["\']([^"\']+\.(?:pdf|json|shtml|html))["\']', html):
                    au = urljoin(u, m.group(1))
                    if ".pdf" in au.lower():
                        fetch(au, "mee_ecology", subdir="mee_bulletin", referer=u, timeout=90)

    def misc():
        fetch("https://www.forestry.gov.cn/lyDetail.htm?30035", "nfga_forestry", subdir="nfga", timeout=45)
        fetch("https://www.mct.gov.cn/zwfw/", "mct_5a_portal", subdir="mct", timeout=45)
        fetch("https://zwfw.mct.gov.cn/wycx/5ajlyjq/", "mct_5a_portal", subdir="mct", timeout=45)
        fetch("https://www.mct.gov.cn/mctso/s?tab=all&siteCode=bm23000001&qt=国家5A级旅游景区名单", "mct_5a_portal", subdir="mct", timeout=45)
        for u in ("https://zwgk.mct.gov.cn/zfxxgkml/tjxx/", "https://www.mct.gov.cn/gkml/"):
            b = fetch_html_text(u)
            if b:
                fetch(u, "mct_stats_bulletin", subdir="mct", timeout=45)
                links, _ = extract_links(b, u)
                cnt = 0
                for t, au in links:
                    if "统计公报" in t and "解读" not in t:
                        fetch(au, "mct_stats_bulletin", subdir="mct", referer=u, timeout=45)
                        cnt += 1
                        if cnt >= 8:
                            break
        # NEA verified power stats pages
        for u, yr in [
            ("https://www.nea.gov.cn/20250121/097bfd7c1cd3498897639857d86d5dac/c.html", 2024),
            ("https://www.nea.gov.cn/2024-01/26/c_1310762246.htm", 2023),
            ("https://www.nea.gov.cn/20260212/742b8c6a078347b0b39de676c05c5d58/c.html", 2025),
            ("https://www.nea.gov.cn/2024-04/29/c_1310773184.htm", 2024),
        ]:
            fetch(u, "nea_energy", subdir="nea", data_year=yr, timeout=45)
        # NRA railway stats via MOT tielu page (already linked on MOT home)
        fetch("https://www.mot.gov.cn/shuju/tongjishuju/tielu/", "mot_transport", subdir="mot_rail", timeout=45)

    funcs = [caac, mwr, mem, mot, mnr, mee, misc]
    with cf.ThreadPoolExecutor(max_workers=5) as ex:
        futs = {ex.submit(fn): fn.__name__ for fn in funcs}
        for f in cf.as_completed(futs):
            try:
                f.result()
                logger.info("Ministry subtask %s completed", futs[f])
            except Exception as e:  # noqa: BLE001
                logger.exception("Ministry subtask %s error: %s", futs[f], e)


def main():
    t0 = time.time()
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        futs = [ex.submit(task_static_files), ex.submit(task_power), ex.submit(task_nbs)]
        for f in cf.as_completed(futs):
            try:
                f.result()
            except Exception as e:  # noqa: BLE001
                logger.exception("Top batch error: %s", e)
    task_ministries()

    with _disc_lock:
        write_json(ROOT / "data" / "raw" / "discovered_downloads.json",
                   {"retrieved_window_end": utc_now_iso(), "elapsed_seconds": round(time.time() - t0, 1),
                    "downloaded_or_cached": len(discovered_records), "failures": failures, "records": discovered_records})
    statuses = Counter(r["status"] for r in discovered_records)
    logger.info("BATCH 1 COMPLETE in %.1fs. Statuses: %s, failures: %d",
                time.time() - t0, dict(statuses), len(failures))


if __name__ == "__main__":
    main()
