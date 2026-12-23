"""Batch 1b: deterministic, provenance-tracked download of official public data.

Fixes over batch1:
- source_id passed as keyword argument
- relative links resolved per page's own URL (and <base href> if present), WZWS challenge URLs skipped
- deterministic filenames (SHA-256 suffix, never builtin hash())
- no global country-directory BFS (direct CHN paths for WorldPop)
- separate manifest file download_manifest_b1b.json for process isolation
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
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

logger = setup_logger("batch1b")

dm = DownloadManager(
    sources_yaml=ROOT / "config" / "sources.yaml",
    manifest_name="download_manifest_b1b.json",
)

EXTRA_META = {
    "prov_communique": {
        "title": "各省、自治区、直辖市国民经济和社会发展统计公报（省级统计局官网）",
        "publisher": "各省级统计局（官网入口经国家统计局地统计机构导航链接核验）",
        "license": "政府公开统计信息",
        "quality_grade": "A",
        "statistical_scope": "各省年度统计公报（常住人口、GDP、三次产业、收入、财政、粮食、教育、卫生、能源、交通、旅游等，按各省公报口径）",
        "unit": "按各字段公报原单位（亿元/万元/元、万人/人、万吨/吨、万千瓦等）",
        "format": "HTML + HTML <table>",
    },
    "pref_communique": {
        "title": "地级市/自治州/盟年度统计公报（省级统计局地方公报汇总或地方政府/统计局官网链接）",
        "publisher": "各地级行政区统计局",
        "license": "政府公开统计信息",
        "quality_grade": "A-",
        "statistical_scope": "地级行政区年度统计公报（仅收录有官方 HTML/PDF 且能确定性提取的指标）",
        "unit": "按公报原单位换算并记录",
        "format": "HTML / PDF",
    },
    "nbs_rd_communique": {
        "title": "全国科技经费投入统计公报",
        "publisher": "国家统计局、科学技术部、财政部",
        "license": "政府公开统计信息",
        "quality_grade": "A",
        "statistical_scope": "全国及分地区 R&D 经费投入与投入强度（附表）",
        "unit": "亿元、%",
        "format": "HTML + HTML table",
    },
    "prov_census_bulletins": {
        "title": "地方第七次人口普查公报（国家统计局地方普查公报专栏链接至各省官网）",
        "publisher": "各省级统计局 / 人口普查领导小组办公室",
        "license": "政府公开统计信息",
        "quality_grade": "A",
        "statistical_scope": "2020年地方人口普查公报（常住人口、年龄、受教育、城镇化；部分含分县表）",
        "unit": "人、万人、%",
        "format": "HTML / PDF",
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
        "statistical_scope": "分省水土流失面积与强度",
        "unit": "万km² / km²",
        "format": "HTML / PDF",
    },
    "mwr_water_resources": {
        "title": "中国水资源公报",
        "publisher": "中华人民共和国水利部",
        "license": "政府公开统计公报",
        "quality_grade": "A-",
        "statistical_scope": "分省水资源总量、地表/地下水资源量、供用水总量",
        "unit": "亿m³",
        "format": "HTML / PDF",
    },
    "mnr_mineral_report": {
        "title": "中国矿产资源报告",
        "publisher": "中华人民共和国自然资源部",
        "license": "政府公开政务信息",
        "quality_grade": "A-",
        "statistical_scope": "全国及分省主要矿产查明/保有资源储量等",
        "unit": "按原表",
        "format": "HTML / PDF",
    },
    "mct_stats_bulletin": {
        "title": "文化和旅游发展统计公报与统计信息",
        "publisher": "中华人民共和国文化和旅游部",
        "license": "政府公开政务信息",
        "quality_grade": "A",
        "statistical_scope": "全国文化和旅游机构、景区接待与收入统计",
        "unit": "万人次、亿元、个",
        "format": "HTML / PDF",
    },
}
for sid, m in EXTRA_META.items():
    dm.register_source_meta(sid, **m)

# Host rate limit semaphores
HOST_LIMITS = defaultdict(lambda: 2, {
    "www.stats.gov.cn": 3,
    "www.mca.gov.cn": 2,
    "www.mwr.gov.cn": 2,
    "www.mot.gov.cn": 3,
    "www.mem.gov.cn": 3,
    "www.mee.gov.cn": 2,
    "www.mnr.gov.cn": 2,
    "gi.mnr.gov.cn": 2,
    "www.caac.gov.cn": 2,
    "www.nea.gov.cn": 2,
    "data.worldpop.org": 2,
})
_sems: dict[str, threading.BoundedSemaphore] = {}
_slock = threading.Lock()


def get_sem(url):
    h = urlparse(url).netloc
    with _slock:
        if h not in _sems:
            _sems[h] = threading.BoundedSemaphore(HOST_LIMITS[h])
        return _sems[h]


records_log = []
failures = []
log_lock = threading.Lock()


def short_hash(u: str, n: int = 10) -> str:
    return hashlib.sha256(u.encode("utf-8")).hexdigest()[:n]


def clean_url(u: str) -> str:
    p = urlparse(u)
    return urlunparse(p._replace(fragment=""))


def fetch(url, source_id, subdir=None, filename=None, data_year=None, referer=None, timeout=45, max_retries=3, province_code=None, extra=None):
    headers = {"Referer": referer} if referer else None
    with get_sem(url):
        try:
            rec = dm.fetch(
                url,
                source_id=source_id,
                subdir=subdir or source_id,
                filename=filename,
                data_year=data_year,
                timeout=timeout,
                max_retries=max_retries,
                headers=headers,
            )
            with log_lock:
                r = {
                    "url": url, "source_id": source_id, "status": rec["status"],
                    "local_path": rec["local_path"], "sha256": rec.get("sha256"),
                    "data_year": data_year, "referer": referer,
                }
                if province_code:
                    r["province_code"] = province_code
                if extra:
                    r.update(extra)
                records_log.append(r)
            return rec
        except Exception as exc:  # noqa: BLE001
            with log_lock:
                failures.append({"url": url, "source_id": source_id, "error": str(exc)[:300]})
            logger.warning("FAIL [%s] %s : %s", source_id, url, str(exc)[:150])
            return None


# Fix accidental kwarg above: DownloadManager.fetch does not accept referer kwarg -> wrap properly below
_orig_fetch_impl = dm.fetch


def decode_html(body: bytes) -> str:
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


def parse_links(body: bytes, page_url: str):
    html = decode_html(body)
    bs = BeautifulSoup(html, "html.parser")
    base_tag = bs.find("base", href=True)
    base_url = urljoin(page_url, base_tag["href"]) if base_tag else page_url
    out = []
    skipped_wzws = 0
    for a in bs.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("javascript:", "mailto:", "#")):
            continue
        u = clean_url(urljoin(base_url, href))
        if not u.startswith(("http://", "https://")):
            continue
        if "WZWSREL" in u or "wzwschallenge" in u:
            skipped_wzws += 1
            continue
        txt = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
        out.append((txt, u))
    return out, html, skipped_wzws


def get_html_body(url: str, referer=None, cache_subdir="index_html"):
    """Fetch/cache HTML via DownloadManager and return decoded raw bytes (or None)."""
    parsed = urlparse(url)
    ext = Path(parsed.path).suffix.lower()
    if ext not in (".html", ".htm", ".shtml", ".htm"):
        fn = f"page_{short_hash(url, 12)}.html"
    else:
        stem = Path(parsed.path).stem[:40]
        fn = f"{stem}_{short_hash(url, 8)}.html"
    rec = fetch(url, source_id=_src_id_for_host(urlparse(url).netloc), subdir=cache_subdir,
                filename=fn, referer=referer, timeout=35, max_retries=2)
    if not rec:
        return None
    p = ROOT / rec["local_path"]
    if not p.exists():
        return None
    body = p.read_bytes()
    if len(body) < 100:
        return None
    if b"wzwschallenge" in body[:20000] or b"WZWSREL" in body[:8000]:
        logger.info("WAF challenge encountered, skipping per policy: %s", url)
        return None
    if b"403 Forbidden" in body[:2000] and len(body) < 2000:
        return None
    return body


def _src_id_for_host(host: str) -> str:
    mapping = {
        "www.stats.gov.cn": "nbs_data_release_index",
        "www.mca.gov.cn": "mca_codes_index",
        "www.mwr.gov.cn": "mwr_water_bulletin",
        "www.mot.gov.cn": "mot_transport",
        "www.mem.gov.cn": "mem_disaster_annual",
        "www.mee.gov.cn": "mee_ecology",
        "www.mnr.gov.cn": "mnr_natural_resources",
        "gi.mnr.gov.cn": "mnr_natural_resources",
        "www.caac.gov.cn": "caac_airports",
        "www.nea.gov.cn": "nea_energy",
        "www.moe.gov.cn": "moe_universities_index",
        "www.mct.gov.cn": "mct_stats_bulletin",
    }
    return mapping.get(host, "prov_communique" if host.endswith(".gov.cn") else "ne_physical_base")


def find_pagination(body: bytes, page_url: str, max_num=8):
    links, _, _ = parse_links(body, page_url)
    found = {}
    base_dir = page_url if page_url.endswith("/") else page_url.rsplit("/", 1)[0] + "/"
    for _, u in links:
        fn = u.rsplit("/", 1)[-1]
        m = re.fullmatch(r"index_(\d+)\.(?:html|shtml|htm)", fn, re.I)
        if m and u.rsplit("/", 1)[0] + "/" == base_dir.rstrip("/") + "/":
            n = int(m.group(1))
            if 1 <= n <= max_num:
                found[n] = u
    return [found[n] for n in sorted(found)]


def download_attachments_from_page(article_url, source_id, subdir, yr, body, allow_ext=(".pdf", ".xls", ".xlsx"),
                                   kw_filter=None, max_att=6, province_code=None):
    links, _, _ = parse_links(body, article_url)
    got = 0
    for t, au in links:
        path_l = urlparse(au).path.lower()
        is_att = path_l.endswith(allow_ext) or re.search(r"/P020\d+\.(pdf|xls|xlsx|zip)$", path_l) is not None or re.search(r"/W020\d+\.(pdf|xls|xlsx)$", path_l) is not None
        if not is_att:
            continue
        if kw_filter and not any(k in (t or "") or k in au for k in kw_filter):
            # allow generic 附件/下载 links
            if not re.search(r"附件|下载|公报|附表", t or ""):
                continue
        ext = Path(path_l).suffix
        if not ext or len(ext) > 5:
            ext = ".pdf"
        fn = f"att_{short_hash(au, 10)}{ext}"
        fetch(au, source_id=source_id, subdir=subdir, filename=fn, data_year=yr, referer=article_url,
              timeout=120, province_code=province_code)
        got += 1
        if got >= max_att:
            break


# ---------------------------------------------------------------------------
# Tasks
# ---------------------------------------------------------------------------

def task_worldpop_2024_and_ne_rest():
    # WorldPop R2024B 1km_ua constrained/unconstrained for 2020 and 2024
    for yr in (2020, 2024):
        base_u = f"https://data.worldpop.org/GIS/Population/Global_2015_2030/R2024B/{yr}/CHN/v1/1km_ua/"
        for kind in ("unconstrained/", "constrained/"):
            ku = base_u + kind
            rec = fetch(ku, source_id="worldpop_pop_1km", subdir="worldpop_dir", filename=f"dir_{yr}_{kind.strip('/')}_{short_hash(ku,6)}.html", timeout=30, max_retries=2)
            if not rec:
                continue
            body = (ROOT / rec["local_path"]).read_bytes()
            links, _, _ = parse_links(body, ku)
            tifs = [u for t, u in links if u.lower().endswith(".tif") and "chn" in u.lower()]
            for tu in tifs[:1]:
                fn = f"R2024B_{yr}_{kind.strip('/')}_" + tu.rsplit("/", 1)[-1]
                fetch(tu, source_id="worldpop_pop_1km", subdir="worldpop", filename=fn, data_year=yr, referer=ku, timeout=300)
    # Remaining NE zips not yet in cache (minor islands, etc.)
    ne_extra = [
        "https://naturalearth.s3.amazonaws.com/10m_cultural/ne_10m_minor_islands.zip",
        "https://naturalearth.s3.amazonaws.com/10m_cultural/ne_10m_admin_0_countries_lakes.zip",
        "https://naturalearth.s3.amazonaws.com/10m_cultural/ne_10m_admin_0_boundary_lines_disputed_areas.zip",
        "https://naturalearth.s3.amazonaws.com/10m_cultural/ne_10m_admin_0_disputed_areas.zip",
    ]
    for u in ne_extra:
        fetch(u, source_id="ne_physical_base", subdir="ne", filename=u.rsplit("/", 1)[-1], timeout=120)


def task_nbs_and_mca():
    # NBS annual communiqués 2000-2025
    root = "https://www.stats.gov.cn/sj/tjgb/ndtjgb/"
    b0 = get_html_body(root)
    if b0:
        pages = [(root, b0)]
        for pu in find_pagination(b0, root, max_num=6):
            pb = get_html_body(pu, referer=root)
            if pb:
                pages.append((pu, pb))
        art = {}
        for pu, pb in pages:
            links, _, _ = parse_links(pb, pu)
            for t, u in links:
                if "国民经济和社会发展统计公报" in t and "解读" not in t and "评读" not in t and "一图读懂" not in t and "图解" not in t:
                    m = re.search(r"(20\d{2})年", t)
                    if m and 2000 <= int(m.group(1)) <= 2025 and re.search(r"\.(html|shtml)$", u):
                        art[u] = int(m.group(1))
        logger.info("NBS annual communiqués found: %d", len(art))
        with cf.ThreadPoolExecutor(max_workers=3) as ex:
            futs = [ex.submit(fetch, u, "nbs_annual_communique", "nbs_annual_communique",
                              f"nbs_comm_{yr}_{short_hash(u,8)}.html", yr, root, 60) for u, yr in sorted(art.items(), key=lambda kv: kv[1])]
            for f in cf.as_completed(futs):
                f.result()

    # NBS census bulletins national + local index pages
    for sub in ("https://www.stats.gov.cn/sj/tjgb/rkpcgb/", "https://www.stats.gov.cn/sj/tjgb/rkpcgb/qgrkpcgb/",
                "https://www.stats.gov.cn/sj/tjgb/rkpcgb/dfrkpcgb/", "https://www.stats.gov.cn/sj/tjgb/rkpcgb/dfrkpcgb/qgrkpcgb/"):
        b0 = get_html_body(sub)
        if not b0:
            continue
        links, _, _ = parse_links(b0, sub)
        # discover any sub-column links on rkpcgb root
        if sub.endswith("rkpcgb/") and "dfrkpcgb" not in sub:
            extra_dirs = {u for t, u in links if u.endswith("/") and "rkpcgb" in u and u != sub}
            for ed in extra_dirs:
                get_html_body(ed, referer=sub)
        arts = {}
        for pu, pb in [(sub, b0)] + [(p, get_html_body(p, referer=sub)) for p in find_pagination(b0, sub, max_num=4)]:
            if not pb:
                continue
            ls, _, _ = parse_links(pb, pu)
            for t, u in ls:
                if "人口普查公报" in t and ".html" in u and "解读" not in t:
                    m = re.search(r"(20\d{2})年", t)
                    yr = int(m.group(1)) if m else (2020 if "七" in t else (2010 if "六" in t else None))
                    arts[u] = yr
                # local census links (to gov.cn stats bureau or sub-column pages with province census titles)
                elif ".html" in u and re.search(r"(北京|天津|河北|山西|内蒙古|辽宁|吉林|黑龙江|上海|江苏|浙江|安徽|福建|江西|山东|河南|湖北|湖南|广东|广西|海南|重庆|四川|贵州|云南|西藏|陕西|甘肃|青海|宁夏|新疆).{0,6}普查公报", t):
                    arts[u] = 2020 if ("七" in t or yr_is_2020(t)) else (2010 if "六" in t else None)
        logger.info("Census links from %s: %d", sub, len(arts))
        with cf.ThreadPoolExecutor(max_workers=3) as ex:
            futs = []
            for u, yr in arts.items():
                is_official_host = urlparse(u).netloc.endswith("stats.gov.cn")
                sid = "nbs_census_bulletins" if is_official_host else "prov_census_bulletins"
                futs.append(ex.submit(fetch, u, sid, "census_bulletins",
                                      f"census_{short_hash(u,10)}.html", yr, sub, 45))
            for f in cf.as_completed(futs):
                f.result()

    # R&D communiqués
    rd_root = "https://www.stats.gov.cn/sj/tjgb/rdpcgb/qgkjjftrtjgb/"
    b0 = get_html_body(rd_root)
    rd_urls = {
        "https://www.stats.gov.cn/sj/zxfb/202610/t20261016_1965512.html": 2025,
        "https://www.stats.gov.cn/sj/zxfb/202410/t20241002_1956810.html": 2023,
        "https://www.stats.gov.cn/sj/zxfb/202309/t20230918_1942920.html": 2022,
        "https://www.stats.gov.cn/sj/zxfb/202302/t20230203_1900438.html": 2018,
    }
    if b0:
        for pu, pb in [(rd_root, b0)] + [(p, get_html_body(p, referer=rd_root)) for p in find_pagination(b0, rd_root, max_num=5)]:
            if not pb:
                continue
            ls, _, _ = parse_links(pb, pu)
            for t, u in ls:
                if "科技经费投入统计公报" in t and "解读" not in t and re.search(r"\.(html|shtml)$", u):
                    m = re.search(r"(20\d{2})年", t)
                    rd_urls[u] = int(m.group(1)) if m else None
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        futs = [ex.submit(fetch, u, "nbs_rd_communique", "nbs_rd", f"nbs_rd_{yr}_{short_hash(u,8)}.html", yr, rd_root, 45)
                for u, yr in sorted(rd_urls.items(), key=lambda kv: (kv[1] or 0))]
        for f in cf.as_completed(futs):
            f.result()

    # NBS December energy production releases (分省原煤/原油/天然气/发电量 if HTML tables)
    zx_root = "https://www.stats.gov.cn/sj/zxfb/"
    b0 = get_html_body(zx_root)
    en_urls = {}
    if b0:
        for pu, pb in [(zx_root, b0)] + [(p, get_html_body(p, referer=zx_root)) for p in find_pagination(b0, zx_root, max_num=4)]:
            if not pb:
                continue
            ls, _, _ = parse_links(pb, pu)
            for t, u in ls:
                if "能源生产情况" in t and "解读" not in t and re.search(r"(12月份|全年|12月)", t):
                    m = re.search(r"(20\d{2})年", t)
                    yr = int(m.group(1)) if m else None
                    if yr and yr >= 2019:
                        en_urls[u] = yr
    logger.info("NBS Dec energy releases: %d", len(en_urls))
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        futs = [ex.submit(fetch, u, "nbs_data_release_index", "nbs_energy_release", f"nbs_energy_{yr}_{short_hash(u,8)}.html", yr, zx_root, 45)
                for u, yr in sorted(en_urls.items())]
        for f in cf.as_completed(futs):
            f.result()

    # MCA historical code pages (2018-2023) discovered from index
    mca_idx = "https://www.mca.gov.cn/n156/n186/"
    b0 = get_html_body(mca_idx)
    if b0:
        ls, _, _ = parse_links(b0, mca_idx)
        hist = []
        for t, u in ls:
            if "年中华人民共和国行政区划代码" in t and "变更" not in t:
                m = re.search(r"(20\d{2})年", t)
                if m and 2018 <= int(m.group(1)) <= 2023:
                    hist.append((u, int(m.group(1))))
        for u, yr in hist[:8]:
            rec = fetch(u, source_id="mca_codes_index", subdir="mca_hist", filename=f"mca_hist_{yr}_{short_hash(u,8)}.html", data_year=yr, referer=mca_idx)
            if rec:
                p = ROOT / rec["local_path"]
                if p.exists() and p.suffix in (".html", ".htm"):
                    body = p.read_bytes()
                    # find attached code html/xls inside article page (MCA content pages often iframe/embed the mzsj html or link attachments)
                    ls2, _, _ = parse_links(body, u)
                    sub_links = {au for t2, au in ls2 if ("xzqh.html" in au or "xzqh" in au and au.endswith(".html")) and au != u}
                    for au in sorted(sub_links)[:3]:
                        fetch(au, source_id="mca_codes_index", subdir="mca_hist_data", filename=f"mca_hist_data_{yr}_{short_hash(au,8)}.html", data_year=yr, referer=u)
                    download_attachments_from_page(u, "mca_codes_index", "mca_hist", yr, body, allow_ext=(".xls", ".xlsx"), max_att=3)
                    # some MCA content pages embed raw table rows directly -> already saved in HTML


def yr_is_2020(t: str) -> bool:
    return "七" in t or "2020" in t


# ---------------------------------------------------------------------------
# Provincial bureaus from NBS official footer links
# ---------------------------------------------------------------------------
PROV_NAME_TO_ADCODE = {
    "北京": "110000", "天津": "120000", "河北": "130000", "山西": "140000", "内蒙古": "150000",
    "辽宁": "210000", "吉林": "220000", "黑龙江": "230000", "上海": "310000", "江苏": "320000",
    "浙江": "330000", "安徽": "340000", "福建": "350000", "江西": "360000", "山东": "370000",
    "河南": "410000", "湖北": "420000", "湖南": "430000", "广东": "440000", "广西": "450000",
    "海南": "460000", "重庆": "500000", "四川": "510000", "贵州": "520000", "云南": "530000",
    "西藏": "540000", "陕西": "610000", "甘肃": "620000", "青海": "630000", "宁夏": "640000",
    "新疆": "650000",
}

PROV_FULL_NAME = {
    "110000": "北京市", "120000": "天津市", "130000": "河北省", "140000": "山西省", "150000": "内蒙古自治区",
    "210000": "辽宁省", "220000": "吉林省", "230000": "黑龙江省", "310000": "上海市", "320000": "江苏省",
    "330000": "浙江省", "340000": "安徽省", "350000": "福建省", "360000": "江西省", "370000": "山东省",
    "410000": "河南省", "420000": "湖北省", "430000": "湖南省", "440000": "广东省", "450000": "广西壮族自治区",
    "460000": "海南省", "500000": "重庆市", "510000": "四川省", "520000": "贵州省", "530000": "云南省",
    "540000": "西藏自治区", "610000": "陕西省", "620000": "甘肃省", "630000": "青海省", "640000": "宁夏回族自治区",
    "650000": "新疆维吾尔自治区",
}


def _parse_bureau_one(adcode: str, short_name: str, home_url: str):
    prov_stats = {"adcode": adcode, "name": PROV_FULL_NAME[adcode], "home": home_url, "communique_links": 0, "downloaded": 0, "index_url": None}
    b_home = get_html_body(home_url, referer=None, cache_subdir="prov_bureau_home")
    if not b_home:
        prov_stats["error"] = "homepage unreachable or blocked"
        return prov_stats

    # candidate 统计公报 / 数据发布 / 政府信息公开 index links from homepage
    links, _, _ = parse_links(b_home, home_url)
    cand_indexes = []
    for t, u in links:
        ts = t.replace(" ", "")
        if u.rstrip("/") == home_url.rstrip("/"):
            continue
        if re.search(r"\.(pdf|jpg|png|zip)$", u, re.I):
            continue
        if ("统计公报" in ts) or (ts in ("数据发布", "统计数据", "年度数据", "统计资料")):
            # prefer exact 统计公报 columns
            priority = 0 if "统计公报" in ts else 2
            cand_indexes.append((priority, ts, u))
    cand_indexes.sort(key=lambda x: x[0])
    # dedupe
    seen_idx = set()
    idx_urls = []
    for _, ts, u in cand_indexes:
        if u not in seen_idx:
            seen_idx.add(u)
            idx_urls.append((ts, u))
    idx_urls = idx_urls[:5]

    art_candidates: dict[str, tuple[int | None, str, str]] = {}
    pref_links: dict[str, str] = {}
    visited_idx = set()
    queue = [(ts, u, home_url, 0) for ts, u in idx_urls]
    while queue and len(visited_idx) < 12:
        ts, u, ref, depth = queue.pop(0)
        if u in visited_idx:
            continue
        visited_idx.add(u)
        b = get_html_body(u, referer=ref, cache_subdir="prov_bulletin_index")
        if not b:
            continue
        if depth == 0 and prov_stats["index_url"] is None and "统计公报" in ts:
            prov_stats["index_url"] = u
        # follow pagination of index
        sub_pages = [(u, b)]
        if depth == 0:
            for pu in find_pagination(b, u, max_num=6):
                pb = get_html_body(pu, referer=u, cache_subdir="prov_bulletin_index")
                if pb:
                    sub_pages.append((pu, pb))
        for pu, pb in sub_pages:
            ls, _, _ = parse_links(pb, pu)
            for t2, u2 in ls:
                ts2 = re.sub(r"\s+", "", t2)
                if u2 in visited_idx:
                    continue
                # year range on communiqué titles
                m = re.search(r"(20\d{2})\s*年", t2)
                yr = int(m.group(1)) if m else None
                if ("统计公报" in ts2 or "公报" == ts2[-2:]) and ("国民经济和社会发展" in ts2 or "经济社会发展" in ts2 or ("年度" in ts2 and "统计公报" in ts2) or re.search(r"^20\d{2}年", ts2)):
                    if "解读" in ts2 or "评读" in ts2 or "一图读懂" in ts2 or "简明" in ts2 or "新闻" in ts2:
                        continue
                    if "统计公报" not in ts2:
                        continue
                    if yr is not None and not (2015 <= yr <= 2025):
                        continue
                    if u2 not in art_candidates:
                        art_candidates[u2] = (yr, t2, pu)
                elif depth < 1 and ("统计公报" in ts2 or "地方公报" in ts2 or "各市" in ts2 or "市县公报" in ts2) and not re.search(r"\.(pdf|zip)$", u2):
                    queue.append((ts2, u2, pu, depth + 1))
                if depth >= 1 and ("公报" in ts2) and ("各市" in ts2 or "地市" in ts2 or "自治州" in ts2):
                    pref_links[u2] = ts2

    prov_stats["communique_links"] = len(art_candidates)
    # Prefer years 2024, 2023, 2022, 2021, 2020, 2019, 2015 (and 2025) with at most one article per year
    by_year = {}
    for u, (yr, t, ref) in art_candidates.items():
        key_y = yr or 0
        if key_y not in by_year:
            by_year[key_y] = []
        by_year[key_y].append((u, t, ref))
    chosen = []
    for target_yr in (2025, 2024, 2023, 2022, 2021, 2020, 2019, 2018, 2015):
        if target_yr in by_year:
            u, t, ref = by_year[target_yr][0]
            chosen.append((u, target_yr, ref, True))
    # if no years parsed (JS-rendered titles), take first 5 non-index article-looking URLs
    if not chosen:
        for u, (yr, t, ref) in list(art_candidates.items())[:6]:
            chosen.append((u, yr, ref, True))

    dl_ok = 0
    with cf.ThreadPoolExecutor(max_workers=2) as ex:
        futs = [ex.submit(fetch, u, "prov_communique", f"prov_comm_{adcode}",
                          f"prov_{adcode}_{yr or 'x'}_{short_hash(u,8)}.html", yr, ref, 45, 3, adcode)
                for (u, yr, ref, _) in chosen]
        for f in cf.as_completed(futs):
            r = f.result()
            if r:
                dl_ok += 1
    prov_stats["downloaded"] = dl_ok

    # Also probe 1-2 地市公报汇总 links (non-article) for prefecture communiqués
    pref_art_urls = {}
    for u2, t2 in list(pref_links.items())[:2]:
        pb = get_html_body(u2, referer=home_url, cache_subdir="pref_bulletin_index")
        if not pb:
            continue
        for purl in find_pagination(pb, u2, max_num=4):
            pb2 = get_html_body(purl, referer=u2, cache_subdir="pref_bulletin_index")
            if not pb2:
                continue
            ls2, _, _ = parse_links(pb2, purl)
            for t3, u3 in ls2:
                ts3 = re.sub(r"\s+", "", t3)
                if "统计公报" in ts3 and "国民经济和社会发展" in ts3:
                    m = re.search(r"(20\d{2})年", t3)
                    yr = int(m.group(1)) if m else None
                    if yr in (2024, 2023, 2022, 2020):
                        pref_art_urls.setdefault(u3, yr)
        ls1, _, _ = parse_links(pb, u2)
        for t3, u3 in ls1:
            ts3 = re.sub(r"\s+", "", t3)
            if "统计公报" in ts3 and "国民经济和社会发展" in ts3 and re.search(r"\.(html|shtml)$", u3):
                m = re.search(r"(20\d{2})年", t3)
                yr = int(m.group(1)) if m else None
                if yr in (2024, 2023, 2022, 2020):
                    pref_art_urls.setdefault(u3, yr)
    with cf.ThreadPoolExecutor(max_workers=2) as ex:
        futs = [ex.submit(fetch, u, "pref_communique", f"pref_comm_{adcode}",
                          f"pref_{adcode}_{yr}_{short_hash(u,8)}.html", yr, home_url, 40, 2)
                for u, yr in list(pref_art_urls.items())[:25]]
        for f in cf.as_completed(futs):
            f.result()
    return prov_stats


def task_provincial_bureaus():
    # NBS official footer links containing e.g. 北京局, 天津局 ... or 国家统计局北京调查总队 excluded
    ref_page = "https://www.stats.gov.cn/sj/tjgb/ndtjgb/"
    b = get_html_body(ref_page)
    bureaus = {}
    if b:
        links, _, _ = parse_links(b, ref_page)
        for t, u in links:
            ts = t.strip()
            m = re.fullmatch(r"([\u4e00-\u9fa5]{2,3})局", ts)
            if m:
                short = m.group(1)
                if short in PROV_NAME_TO_ADCODE:
                    bureaus[PROV_NAME_TO_ADCODE[short]] = u
    logger.info("Bureaus discovered from NBS footer: %d", len(bureaus))

    # Supplement verified standard domains for any province not in footer list, verify HTTP reachability
    fallback_domains = {
        "110000": "https://tjj.beijing.gov.cn/",
        "120000": "https://stats.tj.gov.cn/",
        "130000": "https://tjj.hebei.gov.cn/",
        "140000": "https://tjj.shanxi.gov.cn/",
        "150000": "https://tj.nmg.gov.cn/",
        "210000": "https://tjj.ln.gov.cn/",
        "220000": "https://tjj.jl.gov.cn/",
        "230000": "https://tjj.hlj.gov.cn/",
        "310000": "https://tjj.sh.gov.cn/",
        "320000": "https://tj.jiangsu.gov.cn/",
        "330000": "https://tjj.zj.gov.cn/",
        "340000": "https://tjj.ah.gov.cn/",
        "350000": "https://tjj.fujian.gov.cn/",
        "360000": "https://tjj.jiangxi.gov.cn/",
        "370000": "http://tjj.shandong.gov.cn/",
        "410000": "https://tjj.henan.gov.cn/",
        "420000": "https://tjj.hubei.gov.cn/",
        "430000": "https://tjj.hunan.gov.cn/",
        "440000": "https://stats.gd.gov.cn/",
        "450000": "https://tjj.gxzf.gov.cn/",
        "460000": "https://stats.hainan.gov.cn/",
        "500000": "https://tjj.cq.gov.cn/",
        "510000": "https://tjj.sc.gov.cn/",
        "520000": "https://stjj.guizhou.gov.cn/",
        "530000": "https://stats.yn.gov.cn/",
        "540000": "https://tjj.xizang.gov.cn/",
        "610000": "https://tjj.shaanxi.gov.cn/",
        "620000": "https://tjj.gansu.gov.cn/",
        "630000": "https://tjj.qinghai.gov.cn/",
        "640000": "https://tj.nx.gov.cn/",
        "650000": "https://tjj.xinjiang.gov.cn/",
    }
    for ac, u in fallback_domains.items():
        bureaus.setdefault(ac, u)

    bureaus_sorted = sorted(bureaus.items())
    results = []
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(_parse_bureau_one, ac, PROV_NAME_TO_ADCODE_INV[ac], u): ac for ac, u in bureaus_sorted}
        for f in cf.as_completed(futs):
            try:
                r = f.result()
                results.append(r)
                logger.info("Prov bureau %s %s: communiqué links=%d downloaded=%d idx=%s",
                            r["adcode"], r["name"], r["communique_links"], r["downloaded"], r.get("index_url"))
            except Exception as e:  # noqa: BLE001
                logger.exception("Prov bureau task error: %s", e)
    write_json(ROOT / "data" / "processed" / "prov_bureau_crawl_report.json",
               sorted(results, key=lambda x: x["adcode"]))


PROV_NAME_TO_ADCODE_INV = {v: k for k, v in PROV_NAME_TO_ADCODE.items()}


# ---------------------------------------------------------------------------
# Ministries crawls (clean relative resolution, own subdir per article)
# ---------------------------------------------------------------------------
def _fetch_article_subtree(article_url, source_id, subdir, yr, title, kw_att=(".pdf", ".xls", ".xlsx"), province_code=None):
    fn = f"art_{yr or 'x'}_{short_hash(article_url,10)}.html"
    rec = fetch(article_url, source_id=source_id, subdir=subdir, filename=fn, data_year=yr, referer=None, timeout=45, province_code=province_code)
    if not rec:
        return 0
    p = ROOT / rec["local_path"]
    if not p.exists():
        return 0
    body = p.read_bytes()
    if b"wzwschallenge" in body[:20000]:
        return 0
    # direct attachment links inside page
    links, _, _ = parse_links(body, article_url)
    n_att = 0
    for t, au in links:
        low = urlparse(au).path.lower()
        if low.endswith(kw_att) or re.search(r"/(P020|W020)\d+\.(pdf|xls|xlsx)$", low):
            if n_att >= 5:
                break
            ext = Path(low).suffix
            if not ext or len(ext) > 5:
                ext = ".pdf"
            r2 = fetch(au, source_id=source_id, subdir=subdir, filename=f"art_{short_hash(article_url,8)}_att_{n_att}{ext}",
                       data_year=yr, referer=article_url, timeout=120, province_code=province_code)
            if r2:
                n_att += 1
    return n_att


def generic_crawl(root_url, source_id, title_pred, max_articles, yr_range=(2015, 2026), max_pages=6,
                  kw_att=(".pdf", ".xls", ".xlsx"), subdir=None, direct_pdf_on_index=True):
    b0 = get_html_body(root_url)
    pages = [(root_url, b0)] if b0 else []
    if b0:
        for pu in find_pagination(b0, root_url, max_num=max_pages):
            pb = get_html_body(pu, referer=root_url)
            if pb:
                pages.append((pu, pb))
    arts = []
    seen = set()
    direct_files = []
    for pu, pb in pages:
        ls, _, _ = parse_links(pb, pu)
        for t, u in ls:
            low = urlparse(u).path.lower()
            if low.endswith((".pdf", ".xls", ".xlsx")) or re.search(r"/(P020|W020)\d+\.(pdf|xls|xlsx)$", low):
                if direct_pdf_on_index:
                    direct_files.append((u, t, pu))
                continue
            if u in seen:
                continue
            if not title_pred(t or ""):
                continue
            m = re.search(r"(20\d{2})\s*年", t or "")
            yr = int(m.group(1)) if m else None
            if yr is not None and not (yr_range[0] <= yr <= yr_range[1]):
                continue
            seen.add(u)
            arts.append((u, t, yr))
    arts = arts[:max_articles]
    sub = subdir or source_id
    logger.info("%s @ %s: articles=%d direct_files=%d", source_id, root_url, len(arts), len(direct_files))
    n_att = 0
    with cf.ThreadPoolExecutor(max_workers=3) as ex:
        futs = []
        for u, t, yr in arts:
            futs.append(ex.submit(_fetch_article_subtree, u, source_id, sub, yr, t, kw_att))
        for u, t, pu in direct_files[:max_articles]:
            m = re.search(r"(20\d{2})\s*年", t or "") or re.search(r"20(\d{2})", u)
            yr = int(m.group(1) if m and len(m.group(1)) == 4 else "20" + m.group(1)) if m else None
            if yr and not (yr_range[0] <= yr <= yr_range[1]):
                continue
            ext = Path(urlparse(u).path).suffix or ".pdf"
            futs.append(ex.submit(fetch, u, source_id, sub, f"direct_{yr or 'x'}_{short_hash(u,10)}{ext}", yr, pu, 120))
        for f in cf.as_completed(futs):
            try:
                r = f.result()
                if isinstance(r, int):
                    n_att += r
            except Exception as e:  # noqa: BLE001
                logger.warning("article subtree err: %s", e)
    logger.info("%s done, attachments saved: %d", source_id, n_att)


def task_ministries_clean():
    funcs = []

    def caac_task():
        # CAAC index TJSJ_1 (年度机场生产公报) and PHONE fallback
        idx_urls = [
            "http://www.caac.gov.cn/XXGK/XXGK/TJSJ/TJSJ_1/",
            "https://www.caac.gov.cn/XXGK/XXGK/TJSJ/TJSJ_1/",
            "http://www.caac.gov.cn/PHONE/XXGK_17/XXGK/TJSJ/TJSJ_1/",
            "http://www.caac.gov.cn/PHONE/XXGK_17/XXGK/TJSJ/index_1222.html",
        ]
        for iu in idx_urls:
            b = get_html_body(iu)
            if b and "机场生产统计公报" in decode_html(b):
                generic_crawl(
                    iu, "caac_airports",
                    title_pred=lambda t: "机场生产统计公报" in t,
                    max_articles=14, yr_range=(2015, 2026), max_pages=4,
                    kw_att=(".xlsx", ".xls", ".pdf"), subdir="caac",
                )
                break
        # also explicit 2024 and 2020 verified pages + MOE past university lists
        for u in ("https://www.caac.gov.cn/XXGK/XXGK/TJSJ/202503/t20250314_226932.html",
                  "https://www.caac.gov.cn/XXGK/XXGK/TJSJ/202104/t20210409_207119.html"):
            _fetch_article_subtree(u, "caac_airports", "caac", None, "", kw_att=(".xlsx", ".xls", ".pdf"))

    def mwr_task():
        for u, sid, pred, mx in [
            ("http://www.mwr.gov.cn/sj/tjgb/szygb/", "mwr_water_resources", lambda t: "水资源公报" in t and "公报" == t[-2:] or ("水资源公报" in t and "年度" not in t), 14),
            ("http://www.mwr.gov.cn/sj/tjgb/zgshzhgb/", "mwr_flood_drought", lambda t: "水旱灾害" in t and "公报" in t, 14),
            ("http://www.mwr.gov.cn/sj/tjgb/zgstbcgb/", "mwr_soil_erosion", lambda t: "水土保持公报" in t, 8),
        ]:
            generic_crawl(u, sid, pred, mx, yr_range=(2014, 2026), max_pages=6,
                          kw_att=(".pdf",), subdir=sid, direct_pdf_on_index=True)

    def mem_task():
        u = "https://www.mem.gov.cn/xw/yjglbgzdt/202405/t20240507_487067.shtml"
        _fetch_article_subtree(u, "mem_risk_census_2024", "mem_risk", 2024, "", kw_att=(".pdf", ".zip"))
        # also if page links to child pages with PDFs, follow links containing 公报
        b = get_html_body(u)
        if b:
            ls, _, _ = parse_links(b, u)
            child = [au for t, au in ls if "公报" in t and ".pdf" not in au.lower()][:15]
            for au in child:
                _fetch_article_subtree(au, "mem_risk_census_2024", "mem_risk", 2024, "", kw_att=(".pdf",))
        generic_crawl(
            "https://www.mem.gov.cn/xw/yjglbgzdt/", "mem_disaster_annual",
            title_pred=lambda t: "全国自然灾害基本情况" in t and "上半年" not in t and "季度" not in t and "月" not in re.sub(r"20\d{2}年", "", t),
            max_articles=12, yr_range=(2018, 2026), max_pages=6, subdir="mem_annual",
        )
        for u, yr in [
            ("https://www.mem.gov.cn/xw/yjglbgzdt/202501/t20250117_518491.shtml", 2024),
            ("https://www.mem.gov.cn/xw/yjglbgzdt/202401/t20240120_475697.shtml", 2023),
            ("https://www.mem.gov.cn/xw/zhsgxx/201901/t20190108_242580.shtml", 2018),
            ("https://www.mem.gov.cn/xw/bndt/202001/t20200116_343570.shtml", 2019),
        ]:
            fetch(u, source_id="mem_disaster_annual", subdir="mem_annual", data_year=yr, timeout=45)

    def mot_task():
        generic_crawl(
            "https://www.mot.gov.cn/shuju/tongjishuju/gangkoutuntuliang/", "mot_transport",
            title_pred=lambda t: "港口" in t and "吞吐量" in t and ("1-12月" in t or "全国港口货物" in t or "全年" in t),
            max_articles=18, yr_range=(2015, 2026), max_pages=10,
            kw_att=(".xls", ".xlsx", ".pdf"), subdir="mot_ports",
        )
        generic_crawl(
            "https://www.mot.gov.cn/shuju/fenxigongbao/hangyegongbao/", "mot_transport",
            title_pred=lambda t: "统计公报" in t and ("交通运输行业发展" in t or "公路水路交通运输行业发展" in t),
            max_articles=12, yr_range=(2015, 2026), max_pages=6,
            kw_att=(".pdf", ".xls"), subdir="mot_bulletin",
        )

    def mnr_task():
        generic_crawl(
            "https://www.mnr.gov.cn/sj/sjfw/kc_19263/zgkczybg/", "mnr_mineral_report",
            title_pred=lambda t: "中国矿产资源报告" in t,
            max_articles=6, yr_range=(2015, 2026), max_pages=4, kw_att=(".pdf",), subdir="mnr_mineral",
        )
        for u in ("http://gi.mnr.gov.cn/202503/t20250314_2881937.html", "https://www.mnr.gov.cn/dt/ywbb/202108/t20210826_2678340.html"):
            _fetch_article_subtree(u, "mnr_natural_resources", "mnr_bulletin", None, "", kw_att=(".pdf",))
        generic_crawl(
            "https://www.mnr.gov.cn/sj/tjgb/", "mnr_natural_resources",
            title_pred=lambda t: "自然资源公报" in t,
            max_articles=8, yr_range=(2018, 2026), max_pages=4, kw_att=(".pdf",), subdir="mnr_bulletin",
        )

    def mee_task():
        generic_crawl(
            "https://www.mee.gov.cn/ywdt/xwfb/", "mee_ecology",
            title_pred=lambda t: "空气质量状况" in t and ("1—12月" in t or "1-12月" in t or "12月及全年" in t),
            max_articles=12, yr_range=(2018, 2026), max_pages=45,
            kw_att=(".pdf", ".xls", ".xlsx"), subdir="mee_air", direct_pdf_on_index=False,
        )
        # direct crawl of specific verified monthly pages + provincial-level 生态环境状况公报 PDFs
        for u in [
            "https://www.mee.gov.cn/ywdt/xwfb/202301/t20230128_1014006.shtml",
            "https://www.mee.gov.cn/ywdt/xwfb/202207/t20220722_989445.shtml",
        ]:
            _fetch_article_subtree(u, "mee_ecology", "mee_air", None, "", kw_att=(".pdf", ".xlsx", ".xls"))

    def moe_mct_nea_task():
        # MOE previous university lists from index
        moe_idx = "https://www.moe.gov.cn/jyb_xxgk/s5743/s5744/"
        b0 = get_html_body(moe_idx)
        if b0:
            ls, _, _ = parse_links(b0, moe_idx)
            pages = [(moe_idx, b0)]
            for pu in find_pagination(b0, moe_idx, max_num=4):
                pb = get_html_body(pu, referer=moe_idx)
                if pb:
                    pages.append((pu, pb))
            for pu, pb in pages:
                ls, _, _ = parse_links(pb, pu)
                for t, u in ls:
                    if "全国高等学校名单" in t or "全国普通高等学校名单" in t:
                        _fetch_article_subtree(u, "moe_universities_index", "moe_hist", None, t, kw_att=(".xls", ".xlsx"))

        # MCT 5A portal & search & stats
        for u in ("https://zwfw.mct.gov.cn/wycx/5ajlyjq/", "https://www.mct.gov.cn/mctso/s?tab=all&siteCode=bm23000001&qt=国家5A级旅游景区"):
            get_html_body(u, cache_subdir="mct_5a")
        # fetch JS referenced on zwfw 5A page to find public JSON endpoint (record URLs & bodies via download)
        b5 = get_html_body("https://zwfw.mct.gov.cn/wycx/5ajlyjq/", cache_subdir="mct_5a")
        if b5:
            html = decode_html(b5)
            scripts = re.findall(r'<script[^>]+src=["\']([^"\']+)["\']', html)
            for s in scripts[:10]:
                su = urljoin("https://zwfw.mct.gov.cn/wycx/5ajlyjq/", s)
                rec = fetch(su, source_id="mct_5a_portal", subdir="mct_js", filename=f"js_{short_hash(su,8)}.js", timeout=30)
        # MCT 统计公报 via zwgk search or gkml
        for u in ("https://zwgk.mct.gov.cn/zfxxgkml/tjxx/", "https://www.mct.gov.cn/whzx/whyw/"):
            b = get_html_body(u, cache_subdir="mct_stats")
            if b:
                ls, _, _ = parse_links(b, u)
                for t, au in ls:
                    if "文化和旅游发展统计公报" in t and "解读" not in t:
                        _fetch_article_subtree(au, "mct_stats_bulletin", "mct_stats", None, t, kw_att=(".pdf", ".xls"))

        # NFGA forestry yearbook page & related statistical tables links
        bnf = get_html_body("https://www.forestry.gov.cn/lyDetail.htm?30035", cache_subdir="nfga")
        if bnf:
            ls, _, _ = parse_links(bnf, "https://www.forestry.gov.cn/lyDetail.htm?30035")
            for t, au in ls[:60]:
                if any(k in t for k in ("森林", "草地", "湿地", "保护", "公园", "火灾", "面积")) and (".htm" in au or ".pdf" in au):
                    fetch(au, source_id="nfga_forestry", subdir="nfga_tables", timeout=30)

        for u, yr in [
            ("https://www.nea.gov.cn/20250121/097bfd7c1cd3498897639857d86d5dac/c.html", 2024),
            ("https://www.nea.gov.cn/2024-01/26/c_1310762246.htm", 2023),
            ("https://www.nea.gov.cn/20260212/742b8c6a078347b0b39de676c05c5d58/c.html", 2025),
            ("https://www.nea.gov.cn/2024-04/29/c_1310773184.htm", 2024),
            ("https://www.nea.gov.cn/2019-12/26/c_138659627.htm", 2019),
        ]:
            _fetch_article_subtree(u, "nea_energy", "nea", yr, "", kw_att=(".pdf", ".xls", ".xlsx"))

    funcs = [caac_task, mwr_task, mem_task, mot_task, mnr_task, mee_task, moe_mct_nea_task]
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(f): f.__name__ for f in funcs}
        for f in cf.as_completed(futs):
            try:
                f.result()
                logger.info("Ministry group %s OK", futs[f])
            except Exception as e:  # noqa: BLE001
                logger.exception("Ministry group %s ERR: %s", futs[f], e)


def main():
    t0 = time.time()
    # Phase A: worldpop/NE + NBS/MCA in parallel
    with cf.ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(task_worldpop_2024_and_ne_rest)
        f2 = ex.submit(task_nbs_and_mca)
        f1.result()
        f2.result()
    # Phase B: provincial bureaus & ministries in parallel (separate host pools)
    with cf.ThreadPoolExecutor(max_workers=2) as ex:
        f1 = ex.submit(task_provincial_bureaus)
        f2 = ex.submit(task_ministries_clean)
        f1.result()
        f2.result()

    write_json(ROOT / "logs" / "batch1b_report.json", {
        "finished_at": utc_now_iso(),
        "elapsed_seconds": round(time.time() - t0, 1),
        "statuses": dict(Counter(r["status"] for r in records_log)),
        "total_records": len(records_log),
        "failure_count": len(failures),
        "failures": failures,
        "records": records_log,
    })
    logger.info("BATCH 1B DONE in %.1fs, statuses=%s, failures=%d",
                time.time() - t0, dict(Counter(r["status"] for r in records_log)), len(failures))


if __name__ == "__main__":
    main()
