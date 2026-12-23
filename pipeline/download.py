"""Reproducible download & raw-cache manager.

Guarantees:
- raw files kept separate from cleaned/derived outputs
- timeout, retry with exponential backoff, conditional GET (ETag / Last-Modified)
- SHA-256 computed for every stored artifact; manifest updated atomically
- incremental updates: unchanged remote files reuse local cache without re-download
- full provenance fields recorded per entry (url, publish date, fetch date, data year,
  statistical scope, geo level, unit, format, sha256, license, quality note, version history)
"""
from __future__ import annotations

import hashlib
import os
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
import yaml

from .common import (
    DATA_DIR,
    PIPELINE_VERSION,
    PROCESSED_DIR,
    RAW_DIR,
    USER_AGENT,
    read_json,
    sha256_file,
    setup_logger,
    utc_now_iso,
    write_json,
)

logger = setup_logger("download")

MANIFEST_PATH = DATA_DIR / "raw" / "download_manifest.json"
VERSIONS_PATH = DATA_DIR / "processed" / "version_history.json"


def _safe_filename(url: str, prefix: str | None = None) -> str:
    parsed = urlparse(url)
    name = Path(parsed.path).name
    if not name or "." not in name[-8:]:
        name = (name or "index") + ".html"
    name = "".join(c if (c.isalnum() or c in "._-()") else "_" for c in name)
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:10]
    stem, ext = os.path.splitext(name)
    base = f"{stem}_{digest}{ext}"[:160]
    if prefix:
        return f"{prefix}__{base}"
    return base


class DownloadManager:
    def __init__(self, sources_yaml: Path | str | None = None, cache_dir: Path | None = None,
                 manifest_name: str = "download_manifest.json"):
        self.cache_dir = Path(cache_dir) if cache_dir else RAW_DIR
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.manifest_name = manifest_name
        self.manifest_path = self.cache_dir / manifest_name
        self.manifest: dict[str, Any] = read_json(self.manifest_path, default={}) or {}
        self.versions: list[dict[str, Any]] = read_json(VERSIONS_PATH, default=[]) or []
        self.sources: dict[str, Any] = {}
        self.source_overrides: dict[str, dict[str, Any]] = {}
        if sources_yaml:
            cfg = yaml.safe_load(Path(sources_yaml).read_text(encoding="utf-8")) or {}
            for s in cfg.get("sources", []):
                self.sources[s["id"]] = s
            self.excluded_sources = cfg.get("excluded_sources", [])
        else:
            self.excluded_sources = []
        self._lock = threading.RLock()
        self._tls = threading.local()

    @property
    def session(self) -> requests.Session:
        sess = getattr(self._tls, "session", None)
        if sess is None:
            sess = requests.Session()
            sess.headers.update(
                {
                    "User-Agent": USER_AGENT,
                    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
                    "Accept": "*/*",
                }
            )
            self._tls.session = sess
        return sess

    def register_source_meta(self, source_id: str, **meta) -> None:
        self.source_overrides[source_id] = meta

    def fetch(
        self,
        url: str,
        *,
        source_id: str,
        subdir: str | None = None,
        filename: str | None = None,
        data_year: int | str | None = None,
        published_date: str | None = None,
        statistical_scope: str | None = None,
        geo_level: str | None = None,
        unit: str | None = None,
        fmt: str | None = None,
        timeout: int = 45,
        max_retries: int = 4,
        force: bool = False,
        incremental: bool = True,
        headers: dict[str, str] | None = None,
        expected_content_marker: bytes | str | None = None,
        stream: bool = True,
        chunk_size: int = 1024 * 512,
    ) -> dict[str, Any]:
        """Download URL with cache, retry, timeout, incremental check, SHA-256 and provenance."""
        meta = dict(self.sources.get(source_id, {}))
        meta.update(self.source_overrides.get(source_id, {}))

        target_dir = self.cache_dir / (subdir or source_id)
        target_dir.mkdir(parents=True, exist_ok=True)
        fname = filename or _safe_filename(url, prefix=None)
        target_path = target_dir / fname

        key = f"{source_id}::{url}"
        prev_entry = self.manifest.get(key, {})
        now_iso = utc_now_iso()
        key = f"{source_id}::{url}::{target_path.name}"

        def build_record(status: str, extra: dict[str, Any]) -> dict[str, Any]:
            rec = {
                "source_id": source_id,
                "title": meta.get("title", source_id),
                "publisher": meta.get("publisher", ""),
                "url": url,
                "published_date": published_date if published_date is not None else meta.get("published_date"),
                "retrieved_at": prev_entry.get("retrieved_at") if status == "cache_hit" else now_iso,
                "last_checked_at": now_iso,
                "data_year": data_year if data_year is not None else meta.get("data_year"),
                "statistical_scope": statistical_scope or meta.get("statistical_scope"),
                "geo_level": geo_level or meta.get("geo_level"),
                "unit": unit or meta.get("unit"),
                "format": fmt or meta.get("format") or target_path.suffix.lstrip("."),
                "license": meta.get("license", "未注明（需人工核查使用条款）"),
                "license_url": meta.get("license_url"),
                "quality_note": meta.get("quality_note"),
                "quality_grade": meta.get("quality_grade", "B"),
                "status": status,
                "local_path": str(target_path.relative_to(self.cache_dir.parent.parent)),
                "pipeline_version": PIPELINE_VERSION,
            }
            rec.update(extra)
            return rec

        if (
            not force
            and incremental
            and target_path.exists()
            and prev_entry.get("sha256")
            and sha256_file(target_path) == prev_entry["sha256"]
            and prev_entry.get("url") == url
        ):
            if meta.get("always_revalidate"):
                pass
            else:
                logger.info("CACHE HIT %s", url)
                entry = build_record("cache_hit", {**prev_entry, "url": url, "last_checked_at": now_iso})
                with self._lock:
                    self.manifest[key] = entry
                    self._save_manifest()
                self._save_manifest()
                return entry

        req_headers = dict(headers or {})
        if incremental and target_path.exists() and not force:
            if prev_entry.get("etag"):
                req_headers["If-None-Match"] = prev_entry["etag"]
            if prev_entry.get("last_modified"):
                req_headers["If-Modified-Since"] = prev_entry["last_modified"]

        last_err: str | None = None
        for attempt in range(1, max_retries + 1):
            tmp_path = target_path.with_suffix(target_path.suffix + ".part")
            try:
                t0 = time.time()
                with self.session.get(
                    url, headers=req_headers, timeout=(15, timeout), stream=stream, allow_redirects=True
                ) as resp:
                    status_code = resp.status_code
                    if status_code == 304 and target_path.exists():
                        sha = sha256_file(target_path)
                        entry = build_record(
                            "revalidated_not_modified",
                            {
                                "sha256": sha,
                                "bytes": target_path.stat().st_size,
                                "http_status": 304,
                                "etag": prev_entry.get("etag"),
                                "last_modified": prev_entry.get("last_modified"),
                                "previous_sha256": sha,
                                "version_changed": False,
                            },
                        )
                        with self._lock:
                            self.manifest[key] = entry
                            self._save_manifest()
                        self._save_manifest()
                        logger.info("NOT MODIFIED (304) %s", url)
                        return entry

                    if status_code in (429, 500, 502, 503, 504) and attempt < max_retries:
                        wait_s = min(30.0, 2.0 ** attempt) + 0.3
                        logger.warning(
                            "HTTP %s for %s, retry %d/%d after %.1fs",
                            status_code, url, attempt, max_retries, wait_s,
                        )
                        time.sleep(wait_s)
                        continue

                    if status_code >= 400:
                        raise RuntimeError(f"HTTP {status_code} for {url}")

                    h = hashlib.sha256()
                    n_bytes = 0
                    with open(tmp_path, "wb") as f:
                        if stream:
                            for chunk in resp.iter_content(chunk_size=chunk_size):
                                if chunk:
                                    f.write(chunk)
                                    h.update(chunk)
                                    n_bytes += len(chunk)
                        else:
                            data = resp.content
                            f.write(data)
                            h.update(data)
                            n_bytes = len(data)
                    sha = h.hexdigest()

                    if n_bytes < 64:
                        raise RuntimeError(f"Downloaded file too small ({n_bytes} bytes): {url}")

                    if expected_content_marker is not None:
                        marker = (
                            expected_content_marker.encode("utf-8")
                            if isinstance(expected_content_marker, str)
                            else expected_content_marker
                        )
                        with open(tmp_path, "rb") as check_f:
                            head = check_f.read(200_000)
                        if marker not in head:
                            # for large zip/tif markers in central directory may be later; search whole small file
                            with open(tmp_path, "rb") as cf:
                                whole = cf.read()
                            if marker not in whole:
                                raise RuntimeError(
                                    f"Expected marker {marker!r} missing in response from {url} (possible WAF/challenge page)"
                                )

                    etag = resp.headers.get("ETag")
                    last_mod = resp.headers.get("Last-Modified")
                    content_type = resp.headers.get("Content-Type")
                    final_url = resp.url
                    elapsed = time.time() - t0

                os.replace(tmp_path, target_path)
                prev_sha = prev_entry.get("sha256")
                version_changed = bool(prev_sha and prev_sha != sha)
                if prev_sha != sha and prev_entry:
                    self.versions.append(
                        {
                            "url": url,
                            "source_id": source_id,
                            "checked_at": now_iso,
                            "old_sha256": prev_sha,
                            "new_sha256": sha,
                            "old_bytes": prev_entry.get("bytes"),
                            "new_bytes": n_bytes,
                        }
                    )
                    with self._lock:
                        write_json(VERSIONS_PATH, self.versions)

                entry = build_record(
                    "downloaded",
                    {
                        "sha256": sha,
                        "bytes": n_bytes,
                        "http_status": status_code,
                        "content_type": content_type,
                        "final_url": final_url,
                        "etag": etag,
                        "last_modified": last_mod,
                        "previous_sha256": prev_sha,
                        "version_changed": version_changed,
                        "download_seconds": round(elapsed, 3),
                    },
                )
                with self._lock:
                    self.manifest[key] = entry
                    self._save_manifest()
                self._save_manifest()
                logger.info("DOWNLOADED %s -> %s (%d bytes, %.2fs)", url, target_path.name, n_bytes, elapsed)
                return entry

            except Exception as exc:  # noqa: BLE001
                last_err = f"{type(exc).__name__}: {exc}"
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
                if attempt < max_retries:
                    wait_s = min(30.0, 1.8 ** attempt) + 0.5
                    logger.warning(
                        "Attempt %d/%d failed for %s: %s; sleeping %.1fs",
                        attempt, max_retries, url, last_err, wait_s,
                    )
                    time.sleep(wait_s)
                else:
                    logger.error("FAILED after %d attempts: %s (%s)", max_retries, url, last_err)

        fail_entry = build_record(
            "failed",
            {
                "sha256": prev_entry.get("sha256") if target_path.exists() else None,
                "bytes": target_path.stat().st_size if target_path.exists() else None,
                "error": last_err,
            },
        )
        with self._lock:
            self.manifest[key] = fail_entry
            self._save_manifest()
        self._save_manifest()
        if target_path.exists() and prev_entry.get("sha256"):
            return build_record(
                "stale_cache_after_failure",
                {
                    "sha256": prev_entry.get("sha256"),
                    "bytes": target_path.stat().st_size,
                    "error": last_err,
                },
            )
        raise RuntimeError(f"Download failed after {max_retries} attempts: {url} ({last_err})")

    def record_file(
        self,
        local_path: Path | str,
        url: str,
        *,
        source_id: str,
        retrieval_method: str = "download",
        extra: dict[str, Any] | None = None,
        published_date: str | None = None,
        data_year: int | str | None = None,
    ) -> dict[str, Any]:
        """Register a file downloaded by an external/chunked downloader into manifest with SHA-256."""
        p = Path(local_path).resolve()
        meta = dict(self.sources.get(source_id, {}))
        sha = sha256_file(p)
        key = f"{source_id}::{url}::{p.name}"
        with self._lock:
            prev = self.manifest.get(key, {})
            now_iso = utc_now_iso()
            entry = {
                "source_id": source_id,
                "title": meta.get("title", source_id),
                "publisher": meta.get("publisher", ""),
                "url": url,
                "published_date": published_date if published_date is not None else meta.get("published_date"),
                "retrieved_at": now_iso,
                "last_checked_at": now_iso,
                "data_year": data_year if data_year is not None else meta.get("data_year"),
                "statistical_scope": meta.get("statistical_scope"),
                "geo_level": meta.get("geo_level"),
                "unit": meta.get("unit"),
                "format": p.suffix.lstrip("."),
                "license": meta.get("license", ""),
                "license_url": meta.get("license_url"),
                "quality_note": meta.get("quality_note"),
                "quality_grade": meta.get("quality_grade", "B"),
                "status": "downloaded",
                "retrieval_method": retrieval_method,
                "local_path": str(p.relative_to(self.cache_dir.parent.parent)),
                "sha256": sha,
                "bytes": p.stat().st_size,
                "previous_sha256": prev.get("sha256"),
                "version_changed": bool(prev.get("sha256") and prev["sha256"] != sha),
                "pipeline_version": PIPELINE_VERSION,
            }
            if extra:
                entry.update(extra)
            with self._lock:
                self.manifest[key] = entry
                self._save_manifest()
            self._save_manifest()
            return entry

    def save_artifact_provenance(
        self,
        local_path: Path | str,
        *,
        source_id: str,
        url: str,
        retrieval_method: str,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Record provenance + SHA-256 for artifacts fetched via COG range windows or APIs."""
        p = Path(local_path)
        sha = sha256_file(p)
        key = f"{source_id}::{url}::{retrieval_method}::{p.name}"
        prev = self.manifest.get(key, {})
        meta = dict(self.sources.get(source_id, {}))
        now_iso = utc_now_iso()
        entry = {
            "source_id": source_id,
            "title": meta.get("title", source_id),
            "publisher": meta.get("publisher", ""),
            "url": url,
            "published_date": meta.get("published_date"),
            "retrieved_at": now_iso,
            "last_checked_at": now_iso,
            "data_year": meta.get("data_year"),
            "statistical_scope": meta.get("statistical_scope"),
            "geo_level": meta.get("geo_level"),
            "unit": meta.get("unit"),
            "format": p.suffix.lstrip("."),
            "license": meta.get("license", ""),
            "license_url": meta.get("license_url"),
            "quality_note": meta.get("quality_note"),
            "quality_grade": meta.get("quality_grade", "B"),
            "status": "cached_window" if "window" in retrieval_method else "generated_raw_extract",
            "retrieval_method": retrieval_method,
            "local_path": str(p.relative_to(self.cache_dir.parent.parent)),
            "sha256": sha,
            "bytes": p.stat().st_size,
            "previous_sha256": prev.get("sha256"),
            "version_changed": bool(prev.get("sha256") and prev["sha256"] != sha),
            "pipeline_version": PIPELINE_VERSION,
        }
        if extra:
            entry.update(extra)
        with self._lock:
            with self._lock:
                self.manifest[key] = entry
                self._save_manifest()
            self._save_manifest()
        return entry

    def _save_manifest(self) -> None:
        with self._lock:
            snapshot = dict(self.manifest)
            write_json(self.manifest_path, snapshot)


def main_check_links(out_path: Path | str, sources_yaml: Path | str) -> dict[str, Any]:
    """HEAD/Range probe of catalog URLs to detect dead links and version changes."""
    cfg = yaml.safe_load(Path(sources_yaml).read_text(encoding="utf-8")) or {}
    s = requests.Session()
    s.headers.update({"User-Agent": USER_AGENT})
    results = []
    for item in cfg.get("sources", []):
        probe_url = item.get("url")
        if not probe_url or not probe_url.startswith(("http://", "https://")):
            continue
        rec = {"id": item["id"], "url": probe_url, "checked_at": utc_now_iso()}
        try:
            r = s.get(
                probe_url,
                headers={"Range": "bytes=0-1023"},
                timeout=(10, 20),
                stream=True,
            )
            chunk = next(r.iter_content(512), b"")
            r.close()
            rec.update(
                {
                    "http_status": r.status_code,
                    "ok": r.status_code in (200, 206),
                    "etag": r.headers.get("ETag"),
                    "last_modified": r.headers.get("Last-Modified"),
                    "content_length": r.headers.get("Content-Length"),
                    "first512_sha256": hashlib.sha256(chunk).hexdigest(),
                }
            )
        except Exception as exc:  # noqa: BLE001
            rec.update({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        results.append(rec)
        logger.info("LINK %s %s -> %s", item["id"], probe_url, rec.get("http_status") or rec.get("error"))
    summary = {"checked_at": utc_now_iso(), "total": len(results), "ok": sum(1 for x in results if x["ok"]), "results": results}
    write_json(out_path, summary)
    return summary


if __name__ == "__main__":
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "check-links":
        out = Path(sys.argv[2]) if len(sys.argv) > 2 else PROCESSED_DIR / "link_check.json"
        cfg = sys.argv[3] if len(sys.argv) > 3 else "config/sources.yaml"
        main_check_links(out, cfg)
