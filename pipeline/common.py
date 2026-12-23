from __future__ import annotations

import hashlib
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

import yaml
from pyproj import CRS

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
INTERIM_DIR = DATA_DIR / "interim"
PROCESSED_DIR = DATA_DIR / "processed"
WEB_DIR = ROOT / "web"
WEB_DATA_DIR = WEB_DIR / "data"
CONFIG_DIR = ROOT / "config"
DOCS_DIR = ROOT / "docs"
QA_DIR = ROOT / "qa"

for _d in (RAW_DIR, INTERIM_DIR, PROCESSED_DIR, WEB_DATA_DIR):
    _d.mkdir(parents=True, exist_ok=True)

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 "
    "ChinaCivAtlas/1.0 (+research; real-public-data-only)"
)

# CGCS2000 ellipsoid: a = 6378137 m, 1/f = 298.257222101 (exact GRS80 flattening)
ELLPS_CGCS2000 = "+a=6378137 +rf=298.257222101"
# National Albers equal-area projection for China (standard parallels 25N, 47N, central meridian 105E)
ALBERS_PROJ4 = (
    f"+proj=aea +lat_1=25 +lat_2=47 +lat_0=35 +lon_0=105 {ELLPS_CGCS2000} +units=m +no_defs"
)
CRS_WGS84 = CRS.from_epsg(4326)
CRS_CGCS2000_GEOG = CRS.from_epsg(4490)
CRS_ALBERS = CRS.from_proj4(ALBERS_PROJ4)

PIPELINE_VERSION = "1.0.0"


def setup_logger(name: str = "pipeline") -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
        )
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path | str, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def read_json(path: Path | str, default=None):
    p = Path(path)
    if not p.exists():
        return default
    with open(p, "r", encoding="utf-8") as f:
        return json.load(f)


def write_json(path: Path | str, obj, indent: int = 2) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=indent, allow_nan=False, default=_json_default)
    os.replace(tmp, p)


def _json_default(o):
    if hasattr(o, "item"):
        return o.item()
    if isinstance(o, (set, tuple)):
        return list(o)
    raise TypeError(f"Object of type {type(o).__name__} is not JSON serializable")


def load_yaml(path: Path | str):
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)
