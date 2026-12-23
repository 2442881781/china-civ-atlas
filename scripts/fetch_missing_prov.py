"""Fetch missing provincial & prefecture-level statistical communiqués from official
government/statistics bureau portals, with deterministic provenance and title-based level classification.
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import re
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urljoin, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bs4 import BeautifulSoup

from pipeline.common import ROOT, setup_logger, utc_now_iso, write_json
from pipeline.download import DownloadManager

logger = setup_logger("fetch_prov")

dm = DownloadManager(sources_yaml=ROOT / "config" / "sources.yaml", manifest_name="download_manifest_prov2.json")

dm.register_source_meta("prov_communique2", **{
    "title": "省级国民经济和社会发展统计公报（省政府/省统计局官网补抓）",
    "publisher": "各省人民政府 / 省统计局",
    "license": "政府公开统计信息",
    "quality_grade": "A",
    "statistical_scope": "各省年度统计公报（按公报原文口径）",
    "unit": "按原文单位换算",
    "format": "HTML / PDF / DOC",
})

PROV_FULL = {
    "110000": "北京市", "120000": "天津市", "130000": "河北省", "140000": "山西省", "150000": "内蒙古自治区",
    "210000": "辽宁省", "220000": "吉林省", "230000": "黑龙江省", "310000": "上海市", "320000": "江苏省",
    "330000": "浙江省", "340000": "安徽省", "350000": "福建省", "360000": "江西省", "370000": "山东省",
    "410000": "河南省", "420000": "湖北省", "430000": "湖南省", "440000": "广东省", "450000": "广西壮族自治区",
    "460000": "海南省", "500000": "重庆市", "510000": "四川省", "520000": "贵州省", "530000": "云南省",
    "540000": "西藏自治区", "610000": "陕西省", "620000": "甘肃省", "630000": "青海省", "640000": "宁夏回族自治区",
    "650000": "新疆维吾尔自治区",
}
PROV_SHORT = {
    "北京市": "北京", "天津市": "天津", "河北省": "河北", "山西省": "山西", "内蒙古自治区": "内蒙古",
    "辽宁省": "辽宁", "吉林省": "吉林", "黑龙江省": "黑龙江", "上海市": "上海", "江苏省": "江苏",
    "浙江省": "浙江", "安徽省": "安徽", "福建省": "福建", "江西省": "江西", "山东省": "山东",
    "河南省": "河南", "湖北省": "湖北", "湖南省": "湖南", "广东省": "广东", "广西壮族自治区": "广西",
    "海南省": "海南", "重庆市": "重庆", "四川省": "四川", "贵州省": "贵州", "云南省": "云南",
    "西藏自治区": "西藏", "陕西省": "陕西", "甘肃省": "甘肃", "青海省": "青海", "宁夏回族自治区": "宁夏",
    "新疆维吾尔自治区": "新疆",
}

# Load MCA prefecture names for prefecture title matching
import pandas as pd
pref_df = pd.read_parquet(ROOT / "data" / "processed" / "admin_prefecture.parquet", columns=["adcode", "name", "province_code"])
PREF_BY_PROV: dict[str, list[tuple[str, str]]] = {}
for pc, sub in pref_df.groupby("province_code"):
    PREF_BY_PROV[pc] = sorted([(r["adcode"], r["name"]) for _, r in sub.iterrows()], key=lambda x: -len(x[1]))


def clean_t(s):
    return re.sub(r"\s+", "", (s or "").replace("\xa0", "")).replace("*", "")


def classify_title(raw_title: str, hint_prov: str | None = None):
    """Return (level, adcode, province_code, year) or None."""
    t = clean_t(raw_title)
    t = re.sub(r"^.*?公报[|丨—\-]*", t, t) if t.startswith("公报") else t
    if "统计公报" not in t:
        return None
    if any(k in t for k in ("解读", "一图", "图解", "发布", "计划", "预算", "教育经费", "科技经费", "R&D", "卫生", "环境")) and "国民经济和社会发展统计公报" not in t and "经济社会发展情况统计公报" not in t and "经济社会发展统计公报" not in t:
        return None
    m = re.search(r"(20\d{2})年", t)
    yr = int(m.group(1)) if m else None
    if yr is None or not (2010 <= yr <= 2025):
        return None

    # Check prefecture names first (longer specific strings like 海西蒙古族藏族自治州, 延边朝鲜族自治州)
    # If title contains '<pref>20XX年' or '<pref>国民经济' pattern
    cand_provs = [hint_prov] if hint_prov and hint_prov in PREF_BY_PROV else list(PREF_BY_PROV.keys())
    for pc in cand_provs:
        for pcode, pname in PREF_BY_PROV[pc]:
            # match exact pref name near year, avoid matching 湖北省 inside 湖北省武汉市? Exact pref name before year:
            pat = re.escape(pname) + r"(?:\s*\d{4}|20\d{2}年)"
            if re.search(pat, t):
                return ("prefecture", pcode, pc, yr)
            # handle 地区/自治州 abbreviated like 大兴安岭地区 vs full name exact already covered
    # Province-level match
    for pc, full in PROV_FULL.items():
        short = PROV_SHORT[full]
        # Province full or short immediately before 20XX年 or with 省/自治区
        if re.search(re.escape(full) + r"20\d{2}年", t) or re.search(re.escape(short) + r"(?:省|市|自治区|维吾尔自治区|回族自治区|壮族自治区)?20\d{2}年", t):
            # ensure not a city title containing province name later than city (e.g. 'XX省XX市2024...') -> prefecture check above catches city;
            # here title starts with province or province within first 8 chars
            if t.find(short) <= 6:
                return ("province", pc, pc, yr)
    return None


# Curated explicit article URLs from official gov / stats bureau pages (verified via search index)
EXPLICIT_URLS = [
    # 吉林 (220000)
    ("https://tjj.jl.gov.cn/tjsj/tjgb/ndgb/202503/t20250324_3419691.html", "220000"),
    ("https://tjj.jl.gov.cn/tjsj/tjgb/ndgb/202604/t20260427_3627028.html", "220000"),
    ("https://www.jl.gov.cn/shengqing/tzfz/ndbg/sjcx/zfsj/tjgb/202403/t20240326_3128572.html", "220000"),
    ("https://www.jl.gov.cn/shengqing/tzfz/ndbg/sjcx/zfsj/tjgb/202304/t20230407_2978740.html", "220000"),
    ("http://www.jl.gov.cn/shengqing/tzfz/ndbg/sjcx/zfsj/tjgb/202104/t20210412_2978738.html", "220000"),
    ("https://www.jl.gov.cn/shengqing/tzfz/ndbg/sjcx/zfsj/tjgb/202206/t20220602_2978739.html", "220000"),
    ("http://www.jl.gov.cn/shengqing/tzfz/ndbg/sjcx/zfsj/tjgb/202004/t20200403_2978737.html", "220000"),
    ("https://www.jl.gov.cn/shengqing/tzfz/ndbg/sjcx/zfsj/tjgb/201904/t20190430_2978736.html", "220000"),
    ("https://www.jl.gov.cn/shengqing/tzfz/ndbg/sjcx/zfsj/tjgb/201603/t20160321_2978733.html", "220000"),
    # 黑龙江 (230000)
    ("https://www.hlj.gov.cn/hlj/c108419/202603/c00_31954601.shtml", "230000"),
    ("https://hlj.gov.cn/hlj/c108419/202504/c00_31866784.shtml", "230000"),
    ("https://www.hlj.gov.cn/hlj/c108419/202406/c00_31742258.shtml", "230000"),
    ("https://www.hlj.gov.cn/hlj/c108419/202303/c00_31558765.shtml", "230000"),
    ("https://www.hlj.gov.cn/hlj/c108419/202203/c00_31186914.shtml", "230000"),
    ("https://www.hlj.gov.cn/hlj/c108419/202104/c00_31186891.shtml", "230000"),
    ("https://www.hlj.gov.cn/hlj/c108419/202005/c00_31186863.shtml", "230000"),
    ("https://www.hlj.gov.cn/hlj/c108419/202101/c00_31186857.shtml", "230000"),
    # 江西 (360000)
    ("http://www.jiangxi.gov.cn/art/2024/4/2/art_5482_4838578.html", "360000"),
    ("http://www.jiangxi.gov.cn/art/2023/4/11/art_5482_4529172.html", "360000"),
    ("http://www.jiangxi.gov.cn/art/2022/12/16/art_5482_4300255.html", "360000"),
    ("http://www.jiangxi.gov.cn/art/2022/6/23/art_5482_4006096.html", "360000"),
    # 山东 (370000)
    ("http://tjj.shandong.gov.cn/art/2026/3/3/art_104039_10322510.html", "370000"),
    ("http://tjj.shandong.gov.cn/art/2025/3/5/art_6196_10316729.html", "370000"),
    ("http://www.shandong.gov.cn/art/2025/3/5/art_97564_666959.html", "370000"),
    ("http://www.shandong.gov.cn/art/2024/3/3/art_305196_10347730.html", "370000"),
    ("http://www.shandong.gov.cn/art/2022/3/2/art_305196_10318831.html", "370000"),
    ("http://www.shandong.gov.cn/art/2020/2/29/art_305196_10318829.html", "370000"),
    # 湖南 (430000)
    ("https://www.hunan.gov.cn/hnszf/zfsj/tjgb/202603/t20260325_33941663.html", "430000"),
    ("https://www.hunan.gov.cn/hnszf/zfsj/tjgb/202503/t20250321_33620617.html", "430000"),
    ("https://www.hunan.gov.cn/hnszf/zfsj/tjgb/202403/t20240322_33262931.html", "430000"),
    ("https://www.hunan.gov.cn/hnszf/zfsj/tjgb/202303/t20230323_29297460.html", "430000"),
    ("https://www.hunan.gov.cn/hnszf/zfsj/tjgb/202203/t20220329_22724930.html", "430000"),
    ("https://www.hunan.gov.cn/hnszf/zfsj/tjgb/202104/t20210412_16465886.html", "430000"),
    ("https://www.hunan.gov.cn/zfsj/tjgb/201903/t20190313_5294248_m.html", "430000"),
    ("https://www.hunan.gov.cn/hnszf/zfsj/tjgb/201703/t20170309_4832923.html", "430000"),
    # 海南 (460000)
    ("https://www.hainan.gov.cn/hainan/tjgb/202603/2117e9de79e840a0b92d2305d1a56445.shtml", "460000"),
    ("https://www.hainan.gov.cn/hainan/tjgb/202503/930d3554f3f34205a1ea1a34730247b0.shtml", "460000"),
    ("https://www.hainan.gov.cn/hainan/tjgb/202402/240285520f9148fca830eb426f8d046e.shtml", "460000"),
    ("https://www.hainan.gov.cn/hainan/tjgb/202302/41a62acff4864c7fba975b3f4c732e46.shtml", "460000"),
    ("https://www.hainan.gov.cn/hainan/ndsj/202202/1860b21aed354a63a38111a0d28bf9ad.shtml", "460000"),
    ("https://www.hainan.gov.cn/hainan/tjgb/202003/eb3a424d5a514c819aa285c9bd39ba21.shtml", "460000"),
    ("https://www.hainan.gov.cn/hainan/tjgb/201901/3508453efdb443f3a4310be618b1a2d5.shtml", "460000"),
    ("https://www.hainan.gov.cn/hainan/tjgb/201601/769639b705034ae2be8ebbafd7c0e1b1.shtml", "460000"),
    # 甘肃 (620000)
    ("https://ydyl.gansu.gov.cn/gsydyl/news/gsdt/202603/t20260323_34819.html", "620000"),
    ("http://www.gansu.gov.cn/gsszf/gsyw/202503/174095898.shtml", "620000"),
    ("http://www.gansu.gov.cn/gsszf/gsyw/202403/173877932.shtml", "620000"),
    ("http://www.gansu.gov.cn/art/c103795/c103796/c103810/202004/211645.shtml", "620000"),
    # 新疆 (650000)
    ("https://www.xinjiang.gov.cn/xinjiang/tjgb/202607/2bb53ad182344d03a31714993ecd71af.shtml", "650000"),
    ("https://www.xinjiang.gov.cn/xinjiang/tjgb/202503/f0578f74e4e04369af0ee82566586397.shtml", "650000"),
    ("https://www.xinjiang.gov.cn/xinjiang/tjgb/202404/78f1b33dcaa94a9b83a8d291d0ff0461.shtml", "650000"),
    ("https://www.xinjiang.gov.cn/xinjiang/tjgb/202303/a527e6eb22524c40bc7fca952a05710e.shtml", "650000"),
    ("https://www.xinjiang.gov.cn/xinjiang/tjgb/202203/2325b36ee55d4c649313e764078a17e4.shtml", "650000"),
    ("https://www.xinjiang.gov.cn/xinjiang/tjgb/202106/5037ac528c58479dbaabddce9050a284.shtml", "650000"),
    ("https://www.xinjiang.gov.cn/xinjiang/tjgb/202102/4a4614eef08b472d98b3ff73f17909c0.shtml", "650000"),
    ("https://www.xinjiang.gov.cn/xinjiang/tjgb/202102/c7e378f5699742329d3d9a449bec926c.shtml", "650000"),
    ("https://www.xinjiang.gov.cn/xinjiang/tjgb/202102/aeac4d09402b4825a756363f3a997d50.shtml", "650000"),
    ("https://www.xinjiang.gov.cn/xinjiang/tjgb/202102/08a355b9e6fe4c56ac068fdba748ccee.shtml", "650000"),
    # 安徽 explicit
    ("https://www.ah.gov.cn/zfsj/tjgblmdz/sjtjgb/565313471.html", "340000"),
    # 浙江 PDF & HTML explicit
    ("https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web3549/site/attach/0/3cbf6afc047b4ad383789c1ec54272d2.pdf", "330000"),
    ("https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web3549/site/attach/0/cc12d08f2ce647018b7162d06854926a.pdf", "330000"),
    ("https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web3549/site/attach/0/41d78bddfad24f14929831ab9248a109.pdf", "330000"),
    ("https://www.zj.gov.cn/art/2021/3/3/art_1229219283_59085219.html", "330000"),
]

# Curated index pages to crawl for article links (depth 1 + pagination <=4)
INDEX_PAGES = [
    ("https://www.jiangsu.gov.cn/col/col88351/index.html", "320000"),
    ("http://www.jiangsu.gov.cn/col/col88351/index.html", "320000"),
    ("https://www.ah.gov.cn/zfsj/tjgb/index.html", "340000"),
    ("https://www.ah.gov.cn/zfsj/tjgblmdz/sjtjgbao/index.html", "340000"),
    ("http://www.ah.gov.cn/zfsj/tjgblmdz/sjtjgbao/index.html", "340000"),
    ("https://tjj.jl.gov.cn/tjsj/tjgb/ndgb/", "220000"),
    ("https://tjj.hlj.gov.cn/tjj/c106779/common_olist.shtml", "230000"),
    ("https://tjj.hlj.gov.cn/tjj/c106779/common_olist_1.shtml", "230000"),
    ("http://tjj.shandong.gov.cn/col/col6196/index.html", "370000"),
    ("http://www.shandong.gov.cn/col/col97617/index.html", "370000"),
    ("http://www.jiangxi.gov.cn/col/col5482/index.html", "360000"),
    ("https://tjj.hunan.gov.cn/hntj/tjfx/tjgb/index.html", "430000"),
    ("https://www.hainan.gov.cn/hainan/tjgb/", "460000"),
    ("http://tjj.qinghai.gov.cn/tjData/yearBulletin/", "630000"),
    ("http://tjj.qinghai.gov.cn/tjData/cityBulletin/", "630000"),
    ("https://tjj.xinjiang.gov.cn/tjj/tjgb/ist.shtml", "650000"),
    ("https://www.xinjiang.gov.cn/xinjiang/tjgb/", "650000"),
    # Additional prefecture-rich official indexes for provinces already partially covered
    ("http://tjj.qinghai.gov.cn/tjData/cityBulletin/index_1.html", "630000"),
    ("https://www.ah.gov.cn/zfsj/tjgblmdz/sjtjgbao/index_1.html", "340000"),
    ("https://www.ah.gov.cn/zfsj/tjgblmdz/sjtjgbao/index_2.html", "340000"),
    ("https://www.ah.gov.cn/zfsj/tjgblmdz/sjtjgbao/index_3.html", "340000"),
]

HOST_SEM = {}
_slock = threading.Lock()
results = []
fails = []


def host_sem(url):
    h = urlparse(url).netloc
    with _slock:
        if h not in HOST_SEM:
            HOST_SEM[h] = threading.BoundedSemaphore(2)
        return HOST_SEM[h]


def fetch_one(url, subdir, fname=None, yr=None, ref=None, timeout=28, retries=1):
    fn = fname or f"c_{hashlib.sha256(url.encode()).hexdigest()[:12]}" + (Path(urlparse(url).path).suffix if Path(urlparse(url).path).suffix.lower() in (".html", ".shtml", ".pdf", ".doc", ".docx", ".xls", ".xlsx") else ".html")
    h = {"Referer": ref} if ref else None
    with host_sem(url):
        try:
            r = dm.fetch(url, source_id="prov_communique2", subdir=subdir, filename=fn, data_year=yr, headers=h,
                         timeout=timeout, max_retries=retries)
            with _slock:
                results.append({"url": url, "local_path": r["local_path"], "subdir": subdir, "data_year": yr, "status": r["status"], "sha256": r.get("sha256")})
            return r
        except Exception as e:  # noqa: BLE001
            with _slock:
                fails.append({"url": url, "error": str(e)[:220]})
            return None


def decode(b):
    m = re.search(rb'charset\s*=\s*["\']?\s*([A-Za-z0-9_-]+)', b[:4000], re.I)
    if m:
        try:
            return b.decode(m.group(1).decode(), errors="replace")
        except Exception:
            pass
    for enc in ("utf-8", "gb18030"):
        try:
            return b.decode(enc)
        except Exception:
            pass
    return b.decode("utf-8", errors="replace")


def fetch_from_index(root_url, hint_prov):
    # index pages themselves are cached under index_pages_prov2
    rec = fetch_one(root_url, "index_pages_prov2", fname=f"idx_{hashlib.sha256(root_url.encode()).hexdigest()[:10]}.html", ref=None, timeout=22, retries=1)
    if not rec:
        return
    body = (ROOT / rec["local_path"]).read_bytes()
    if b"wzwschallenge" in body[:15000]:
        return
    html = decode(body)
    bs = BeautifulSoup(html, "html.parser")
    base_tag = bs.find("base", href=True)
    base_url = urljoin(root_url, base_tag["href"]) if base_tag else root_url

    links = []
    for a in bs.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith(("javascript:", "#", "mailto:")):
            continue
        u = urljoin(base_url, href).split("#")[0]
        if "WZWSREL" in u:
            continue
        t = a.get_text(" ", strip=True)
        links.append((t, u))

    # If JCMS index page uses client-side dataproxy (`module/web/jpage/dataproxy.jsp`), try extracting col id and fetching dataproxy
    if len([1 for t, _ in links if "统计公报" in t]) < 3 and ("dataproxy.jsp" in html or "col" in root_url):
        mcol = re.search(r"col(?:id)?['\"\s:=]+(\d{5,7})", html, re.I) or re.search(r"col/col(\d{5,7})", root_url)
        if mcol:
            cid = mcol.group(1)
            dp = f"{urlparse(root_url).scheme}://{urlparse(root_url).netloc}/module/web/jpage/dataproxy.jsp?startrecord=1&endrecord=60&perpage=20&col=1&appid=1&webid=1&path=/&columnid={cid}&sourceContentType=1&unitid=1&webname=gov&permissiontype=0"
            dp_rec = fetch_one(dp, "index_pages_prov2", fname=f"dp_{cid}_{hashlib.sha256(dp.encode()).hexdigest()[:8]}.json", ref=root_url, timeout=20, retries=0)
            if dp_rec:
                raw_dp = (ROOT / dp_rec["local_path"]).read_text(encoding="utf-8", errors="ignore")
                for m in re.finditer(r'href=["\']([^"\']+)["\'][^>]*>([^<]{6,80})</a>', raw_dp):
                    uu = urljoin(root_url, m.group(1))
                    links.append((m.group(2), uu))

    seen = set()
    for t, u in links:
        if u in seen:
            continue
        # Skip obvious non-communique links early
        if "统计公报" not in t and "公报" not in t:
            continue
        cls = classify_title(t, hint_prov)
        if cls is None:
            continue
        seen.add(u)
        lvl, adcode, pc, yr = cls
        sub = f"prov_comm_{adcode}" if lvl == "province" else f"pref_comm_{pc}"
        ext = Path(urlparse(u).path).suffix.lower()
        if ext not in (".html", ".shtml", ".pdf", ".doc", ".docx", ".xls"):
            ext = ".html"
        fn = f"c2_{lvl}_{adcode}_{yr}_{hashlib.sha256(u.encode()).hexdigest()[:10]}{ext}"
        r = fetch_one(u, sub, fname=fn, yr=yr, ref=root_url, timeout=30, retries=1)
        if r:
            r["extra_note"] = ""
        # Also record classification in sidecar map for parser convenience
        with _slock:
            if results:
                results[-1].update({"classified_level": lvl, "classified_adcode": adcode, "province_code": pc, "title": t})


def main():
    t0 = time.time()
    # 1. Explicit article URLs (parallel 8 workers, per-host limit 2)
    def do_exp(item):
        u, pc = item
        cls = classify_title(u, pc)
        # classify from URL year or fetch title after download
        m = re.search(r"(20\d{2})年", u)
        yr = int(m.group(1)) if m else None
        # for explicit URLs we know they are provincial unless path indicates city; fetch into prov_comm_<pc> first, parser re-verifies title!
        ext = Path(urlparse(u).path).suffix.lower()
        if ext not in (".html", ".shtml", ".pdf", ".doc", ".docx"):
            ext = ".html"
        fn = f"exp_{pc}_{hashlib.sha256(u.encode()).hexdigest()[:10]}{ext}"
        r = fetch_one(u, f"prov_comm_{pc}", fname=fn, yr=None, ref=None, timeout=35, retries=1)
        if r and results:
            with _slock:
                results[-1].update({"explicit_prov_hint": pc})

    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        list(ex.map(do_exp, EXPLICIT_URLS))
    logger.info("Explicit URLs processed. results=%d fails=%d", len(results), len(fails))

    # 2. Index pages (parallel 5 workers, bounded)
    with cf.ThreadPoolExecutor(max_workers=5) as ex:
        futs = [ex.submit(fetch_from_index, u, pc) for u, pc in INDEX_PAGES]
        for f in cf.as_completed(futs):
            try:
                f.result()
            except Exception as e:
                logger.warning("Index task error: %s", e)

    write_json(ROOT / "data" / "raw" / "prov2_fetch_report.json", {
        "finished_at": utc_now_iso(), "elapsed_s": round(time.time() - t0, 1),
        "ok_or_cached": len(results), "failures": fails, "records": results,
    })
    subs = Counter(r["subdir"] for r in results if r["subdir"].startswith(("prov_comm_", "pref_comm_")))
    logger.info("PROV2 fetch done in %.1fs: %d files by dir (sample: %s), %d fails",
                time.time() - t0, sum(subs.values()), subs.most_common(15), len(fails))


if __name__ == "__main__":
    main()
