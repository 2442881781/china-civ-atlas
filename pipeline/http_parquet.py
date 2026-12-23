"""HTTP Range backed Python file object for fast pyarrow Parquet reading on public S3.

Bypasses pyarrow's AWS SDK S3 client (which issues many small slow requests in this
network) in favor of requests HTTPS Range GET with connection pooling and merged
contiguous byte-range coalescing + block cache.
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from urllib.parse import urljoin

import pyarrow as pa
import pyarrow.parquet as pq
import requests

from .common import USER_AGENT, setup_logger

logger = setup_logger("http_parquet")


class BlockCache:
    def __init__(self, max_bytes: int = 512 * 1024 * 1024):
        self.max_bytes = max_bytes
        self.data: OrderedDict[tuple[str, int], bytes] = OrderedDict()
        self.size = 0
        self.lock = threading.Lock()
        self.hits = 0
        self.misses = 0
        self.net_bytes = 0

    def get(self, key):
        with self.lock:
            if key in self.data:
                self.data.move_to_end(key)
                self.hits += 1
                return self.data[key]
            return None

    def put(self, key, val):
        with self.lock:
            if key in self.data:
                self.size -= len(self.data[key])
                self.data.move_to_end(key)
            self.data[key] = val
            self.size += len(val)
            while self.size > self.max_bytes and self.data:
                _, old = self.data.popitem(last=False)
                self.size -= len(old)


class HTTPRangeFile:
    """File-like object over HTTPS with merged-range block caching."""

    def __init__(self, url: str, size: int, block_size: int = 4 * 1024 * 1024, cache: BlockCache | None = None):
        self.url = url
        self._size = size
        self.block_size = block_size
        self.cache = cache or BlockCache(256 * 1024 * 1024)
        self._pos = 0
        self._closed = False
        self._local = threading.local()

    def _session(self) -> requests.Session:
        s = getattr(self._local, "session", None)
        if s is None:
            s = requests.Session()
            s.headers.update({"User-Agent": USER_AGENT, "Accept-Encoding": "identity"})
            adapter = requests.adapters.HTTPAdapter(pool_connections=8, pool_maxsize=8, max_retries=2)
            s.mount("https://", adapter)
            s.mount("http://", adapter)
            self._local.session = s
        return s

    @property
    def closed(self) -> bool:
        return self._closed

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self._pos

    def seek(self, offset: int, whence: int = 0) -> int:
        if whence == 0:
            new_pos = offset
        elif whence == 1:
            new_pos = self._pos + offset
        elif whence == 2:
            new_pos = self._size + offset
        else:
            raise ValueError(whence)
        if new_pos < 0:
            raise ValueError("negative seek position")
        self._pos = min(new_pos, self._size) if new_pos >= 0 else 0
        return self._pos

    def close(self) -> None:
        self._closed = True

    def _fetch_block(self, bidx: int) -> bytes:
        key = (self.url, bidx)
        got = self.cache.get(key)
        if got is not None:
            return got
        start = bidx * self.block_size
        end = min(self._size, start + self.block_size) - 1
        r = self._session().get(self.url, headers={"Range": f"bytes={start}-{end}"}, timeout=(10, 60))
        if r.status_code not in (200, 206):
            raise IOError(f"HTTP {r.status_code} fetching range {start}-{end} from {self.url}")
        content = r.content
        if r.status_code == 200 and len(content) == self._size:
            # server ignored Range; slice requested window
            content = content[start:end + 1]
        with self.cache.lock:
            self.cache.misses += 1
            self.cache.net_bytes += len(content)
        self.cache.put(key, content)
        return content

    def read(self, n: int = -1) -> bytes:
        if self._closed:
            raise ValueError("I/O operation on closed file")
        if n is None or n < 0:
            n = self._size - self._pos
        n = min(n, max(0, self._size - self._pos))
        if n == 0:
            return b""
        start = self._pos
        end = start + n
        b0 = start // self.block_size
        b1 = (end - 1) // self.block_size

        # collect blocks, merging consecutive misses into one Range request
        blocks: dict[int, bytes] = {}
        missing_runs: list[tuple[int, int]] = []
        cur_run = None
        for bi in range(b0, b1 + 1):
            cached = self.cache.get((self.url, bi))
            if cached is not None:
                blocks[bi] = cached
                if cur_run is not None:
                    missing_runs.append(cur_run)
                    cur_run = None
            else:
                if cur_run is None:
                    cur_run = [bi, bi]
                else:
                    cur_run[1] = bi
        if cur_run is not None:
            missing_runs.append(cur_run)

        for lo, hi in missing_runs:
            s = lo * self.block_size
            e = min(self._size, (hi + 1) * self.block_size) - 1
            r = self._session().get(self.url, headers={"Range": f"bytes={s}-{e}"}, timeout=(10, 90))
            if r.status_code not in (200, 206):
                raise IOError(f"HTTP {r.status_code} fetching range {s}-{e} from {self.url}")
            raw = r.content
            if r.status_code == 200 and len(raw) == self._size:
                raw = raw[s:e + 1]
            with self.cache.lock:
                self.cache.misses += 1
                self.cache.net_bytes += len(raw)
            for bi in range(lo, hi + 1):
                bs = bi * self.block_size
                off0 = bs - s
                chunk = raw[off0:off0 + self.block_size]
                self.cache.put((self.url, bi), chunk)
                blocks[bi] = chunk

        out = bytearray()
        for bi in range(b0, b1 + 1):
            buf = blocks[bi]
            a = max(start - bi * self.block_size, 0)
            b = min(end - bi * self.block_size, len(buf))
            if b > a:
                out.extend(buf[a:b])
        self._pos += len(out)
        return bytes(out)


def list_public_s3_parquets(bucket_url: str, prefix: str) -> list[tuple[str, int, str]]:
    """Return [(https_url, size_bytes, key)] using S3 ListObjectsV2 over plain HTTPS."""
    import xml.etree.ElementTree as ET

    ns = {"s": "http://s3.amazonaws.com/doc/2006-03-01/"}
    out = []
    token = None
    sess = requests.Session()
    sess.headers.update({"User-Agent": USER_AGENT})
    while True:
        params = {"list-type": "2", "prefix": prefix, "max-keys": 1000}
        if token:
            params["continuation-token"] = token
        r = sess.get(bucket_url, params=params, timeout=(10, 30))
        r.raise_for_status()
        root = ET.fromstring(r.content)
        for c in root.findall("s:Contents", ns):
            k = c.find("s:Key", ns).text
            sz = int(c.find("s:Size", ns).text)
            if k.endswith(".parquet"):
                url = bucket_url.rstrip("/") + "/" + requests.utils.quote(k)
                out.append((url, sz, k))
        trunc = root.find("s:IsTruncated", ns)
        if trunc is not None and trunc.text == "true":
            token = root.find("s:NextContinuationToken", ns).text
        else:
            break
    return sorted(out, key=lambda x: x[2])


def open_parquet_http(url: str, size: int, cache: BlockCache | None = None) -> pq.ParquetFile:
    f = HTTPRangeFile(url, size, cache=cache)
    pf = pq.ParquetFile(f)
    pf._http_file = f  # keep reference alive
    return pf
