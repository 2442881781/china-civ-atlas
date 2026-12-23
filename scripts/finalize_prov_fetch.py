"""Final compliant fetch of official provincial communiqués using system curl
(avoids Python requests TLS handshake issues on some gov.cn sites, no WAF/captcha bypass,
skips HTTP >=400 via --fail, records every downloaded file with SHA-256 into manifest).
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import re
import subprocess
from pathlib import Path
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline.common import RAW_DIR, ROOT, setup_logger, utc_now_iso, write_json
from pipeline.download import DownloadManager

logger = setup_logger("final_prov_fetch")

dm = DownloadManager(sources_yaml=ROOT / "config" / "sources.yaml", manifest_name="download_manifest_final_prov.json")
dm.register_source_meta("prov_communique_final", title="省级/地级统计公报官方原文补抓（curl 客户端）", publisher="各省统计局/人民政府",
                        license="政府公开统计信息", quality_grade="A", format="HTML/PDF/DOC", statistical_scope="省/地统计公报官方原文")

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

ok_recs = []
fail_recs = []


def curl_dl(url: str, dest_dir: Path, dest_name: str | None = None, timeout: int = 25, referer: str | None = None) -> Path | None:
    ext = Path(urlparse(url).path).suffix.lower()
    if ext not in (".html", ".shtml", ".htm", ".pdf", ".doc", ".docx"):
        ext = ".html"
    dest_dir.mkdir(parents=True, exist_ok=True)
    fn = dest_name or f"cf_{hashlib.sha256(url.encode()).hexdigest()[:12]}{ext}"
    out = dest_dir / fn
    tmp = dest_dir / (fn + ".part")
    cmd = [
        "curl", "-L", "--fail", "--silent", "--show-error",
        "--connect-timeout", "10", "--max-time", str(timeout),
        "-A", UA, "-o", str(tmp), url,
    ]
    if referer:
        cmd.extend(["-e", referer])
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 10)
        if res.returncode != 0 or not tmp.exists() or tmp.stat().st_size < 500:
            if tmp.exists():
                tmp.unlink()
            fail_recs.append({"url": url, "error": (res.stderr or f"rc={res.returncode}")[:180]})
            return None
        # reject WAF challenge or HTML 404 soft pages
        head = tmp.read_bytes()[:20000]
        if b"wzwschallenge" in head or b"WZWSREL" in head[:5000]:
            tmp.unlink()
            fail_recs.append({"url": url, "error": "WAF challenge skipped"})
            return None
        import os
        os.replace(tmp, out)
        rec = dm.record_file(out, url, source_id="prov_communique_final", retrieval_method="curl_official_download")
        ok_recs.append({"url": url, "local_path": str(out.relative_to(ROOT)), "sha256": rec["sha256"], "bytes": rec["bytes"]})
        return out
    except Exception as e:
        if tmp.exists():
            tmp.unlink()
        fail_recs.append({"url": url, "error": str(e)[:180]})
        return None


def decode_html(b: bytes) -> str:
    m = re.search(rb'charset\s*=\s*["\']?\s*([A-Za-z0-9_-]+)', b[:4000], re.I)
    if m:
        try:
            return b.decode(m.group(1).decode(), errors="replace")
        except Exception:
            pass
    return b.decode("utf-8", errors="replace")


def links_of(html: str, base: str):
    bs = BeautifulSoup(html, "html.parser")
    out = []
    for a in bs.find_all("a", href=True):
        h = a["href"].strip()
        if not h or h.startswith(("javascript:", "#", "mailto:")):
            continue
        u = urljoin(base, h).split("#")[0]
        out.append((re.sub(r"\s+", " ", a.get_text(" ", strip=True)), u))
    return out


def main():
    tasks_done = 0

    # 1. Hunan explicit official URLs (verified curl 200)
    hunan_urls = [
        "https://www.hunan.gov.cn/hnszf/zfsj/tjgb/202503/t20250321_33620617.html",
        "https://www.hunan.gov.cn/hnszf/zfsj/tjgb/202403/t20240322_33262931.html",
        "https://www.hunan.gov.cn/hnszf/zfsj/tjgb/202303/t20230323_29297460.html",
        "https://www.hunan.gov.cn/hnszf/zfsj/tjgb/202104/t20210412_16465886.html",
        "https://www.hunan.gov.cn/hnszf/zfsj/tjgb/202203/t20220329_22724930.html",
        "https://www.hunan.gov.cn/hnszf/zfsj/tjgb/201903/t20190313_5294248_m.html",
        "https://www.hunan.gov.cn/hnszf/zfsj/tjgb/202603/t20260325_33941663.html",
    ]
    # 2. Jiangxi explicit official URLs
    jiangxi_urls = [
        "http://www.jiangxi.gov.cn/art/2024/4/2/art_5482_4838578.html",
        "http://www.jiangxi.gov.cn/art/2023/4/11/art_5482_4529172.html",
        "http://www.jiangxi.gov.cn/art/2022/12/16/art_5482_4300255.html",
        "http://www.jiangxi.gov.cn/art/2022/6/23/art_5482_4006096.html",
    ]

    def do_hn_jx():
        nonlocal tasks_done
        for u in hunan_urls:
            p = curl_dl(u, RAW_DIR / "prov_comm_430000", timeout=25)
            tasks_done += 1
        for u in jiangxi_urls:
            p = curl_dl(u, RAW_DIR / "prov_comm_360000", timeout=25)
            if p and p.suffix.lower() in (".html", ".shtml"):
                html = decode_html(p.read_bytes())
                # follow PDF/DOC attachment on same official domain
                for t, au in links_of(html, u):
                    if (".pdf" in au.lower() or ".doc" in au.lower()) and "jiangxi.gov.cn" in au:
                        curl_dl(au, RAW_DIR / "prov_comm_360000", timeout=45, referer=u)
                        tasks_done += 1
                        break

    # 3. Liaoning official PDFs from viewer.html?file= links in downloaded Liaoning index page
    def do_liaoning():
        nonlocal tasks_done
        for f in (RAW_DIR / "prov_comm_210000").glob("*.html"):
            txt = decode_html(f.read_bytes())
            for m in re.finditer(r'file=([^&"\'\s>]+\.pdf)[^"\'\s<]*', txt):
                pdf_path = m.group(1)
                if not pdf_path.startswith("/"):
                    continue
                pdf_url = urljoin("https://tjj.ln.gov.cn/", pdf_path)
                if "tjj.ln.gov.cn" not in pdf_url:
                    continue
                curl_dl(pdf_url, RAW_DIR / "prov_comm_210000", timeout=40)
                tasks_done += 1
        # also fetch Liaoning bulletin column page for older PDF links
        for u in ["https://tjj.ln.gov.cn/tjsj/tjgb/ndtjgb/", "https://tjj.ln.gov.cn/tjj/tjsj/tjgb/"]:
            p = curl_dl(u, RAW_DIR / "index_html", timeout=25)
            if p:
                txt = decode_html(p.read_bytes())
                for m in list(re.finditer(r'file=([^&"\'\s>]+\.pdf)[^"\'\s<]*', txt))[:8]:
                    pdf_url = urljoin(u, m.group(1))
                    curl_dl(pdf_url, RAW_DIR / "prov_comm_210000", timeout=40, referer=u)

    # 4. Ningxia official bulletin column -> article links
    def do_ningxia():
        nonlocal tasks_done
        for list_u in ["https://tj.nx.gov.cn/tjsj_htr/tjgb_htr/", "https://tj.nx.gov.cn/tjsj_htr/tjgb_htr/index_1.html"]:
            p = curl_dl(list_u, RAW_DIR / "index_html", timeout=25)
            if not p:
                continue
            html = decode_html(p.read_bytes())
            for t, au in links_of(html, list_u):
                ts = t.replace(" ", "")
                if "统计公报" in ts and re.search(r"20\d{2}", ts) and re.search(r"\.(s?html)$", au):
                    curl_dl(au, RAW_DIR / "prov_comm_640000", timeout=25, referer=list_u)
                    tasks_done += 1

    # 5. Shanxi official stats bureau column discovery via curl on homepage
    def do_shanxi():
        nonlocal tasks_done
        for u in ["https://tjj.shanxi.gov.cn/tjsj/tjgb/", "http://tjj.shanxi.gov.cn/tjsj/tjgb/", "https://tjj.shanxi.gov.cn/"]:
            p = curl_dl(u, RAW_DIR / "index_html", timeout=25)
            if not p:
                continue
            html = decode_html(p.read_bytes())
            links = links_of(html, u)
            idx_links = [(t, au) for t, au in links if "统计公报" in t and len(t) < 20]
            art_links = [(t, au) for t, au in links if "统计公报" in t and re.search(r"20\d{2}", t) and len(t) < 80]
            for t, au in idx_links[:3]:
                p2 = curl_dl(au, RAW_DIR / "index_html", timeout=25, referer=u)
                if p2:
                    ls2 = links_of(decode_html(p2.read_bytes()), au)
                    for t2, au2 in ls2:
                        if "统计公报" in t2 and re.search(r"20\d{2}", t2) and len(t2) < 90:
                            curl_dl(au2, RAW_DIR / "prov_comm_140000", timeout=25, referer=au)
                            tasks_done += 1
                            if tasks_done > 30:
                                return
            for t, au in art_links[:10]:
                curl_dl(au, RAW_DIR / "prov_comm_140000", timeout=25, referer=u)
                tasks_done += 1

    # 6. Jiangsu official stats bureau / gov portal index via curl
    def do_jiangsu():
        nonlocal tasks_done
        cand_urls = [
            "https://tj.jiangsu.gov.cn/col/col85666/index.html",
            "http://tj.jiangsu.gov.cn/col/col85666/index.html",
            "https://www.jiangsu.gov.cn/col/col88351/index.html",
            "https://stats.jiangsu.gov.cn/col/col85666/index.html",
        ]
        for u in cand_urls:
            p = curl_dl(u, RAW_DIR / "index_html", timeout=25)
            if not p:
                continue
            html = decode_html(p.read_bytes())
            ls = links_of(html, u)
            arts = [(t, au) for t, au in ls if "统计公报" in t and ("国民经济" in t or re.search(r"20\d{2}年", t))]
            for t, au in arts[:12]:
                if "jiangsu.gov.cn" in au:
                    curl_dl(au, RAW_DIR / "prov_comm_320000", timeout=30, referer=u)
                    # follow pdf/xls attachment if article HTML is shell
                    tasks_done += 1
            if arts:
                break

    # 7. NFGA park official area pages (海南热带雨林, 武夷山) + NDRC official Hainan page
    def do_parks():
        for u in [
            "https://www.forestry.gov.cn/c/www/kpgjgy/518130.jhtml",
            "https://www.fujian.gov.cn/xwdt/fjyw/202409/t20240905_6511622.htm",
            "https://www.gov.cn/lianbo/bumen/202409/content_6973143.htm",
        ]:
            curl_dl(u, RAW_DIR / "nfga_parks", dest_name=f"park_official_{hashlib.sha256(u.encode()).hexdigest()[:8]}.html", timeout=30)

    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(f) for f in (do_hn_jx, do_liaoning, do_ningxia, do_shanxi, do_jiangsu, do_parks)]
        for f in cf.as_completed(futs):
            try:
                f.result()
            except Exception as e:
                logger.warning("fetch group err: %s", e)

    write_json(ROOT / "logs" / "final_prov_fetch_report.json", {
        "finished_at": utc_now_iso(), "ok_count": len(ok_recs), "fail_count": len(fail_recs),
        "ok": ok_recs, "fails": fail_recs,
    })
    logger.info("Final prov fetch done: %d ok, %d failed", len(ok_recs), len(fail_recs))


if __name__ == "__main__":
    main()
