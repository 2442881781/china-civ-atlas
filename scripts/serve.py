#!/usr/bin/env python3
"""Serve the interactive atlas web app locally with Python's standard library (no dependencies).

Usage:
    python scripts/serve.py [--port 8080] [--bind 127.0.0.1]
"""
from __future__ import annotations

import argparse
import http.server
import os
import socket
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"


def find_free_port(start_port: int, bind: str) -> int:
    for p in range(start_port, start_port + 20):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                s.bind((bind, p))
                return p
        except OSError:
            continue
    return start_port


class AtlasHandler(http.server.SimpleHTTPRequestHandler):
    extensions_map = {
        **http.server.SimpleHTTPRequestHandler.extensions_map,
        ".js": "text/javascript; charset=utf-8",
        ".mjs": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
        ".json": "application/json; charset=utf-8",
        ".geojson": "application/geo+json; charset=utf-8",
        ".md": "text/markdown; charset=utf-8",
        ".svg": "image/svg+xml",
        ".png": "image/png",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(WEB_DIR), **kwargs)

    def end_headers(self):
        # Do not cache HTML/JS/CSS aggressively so local rebuilds show immediately
        if self.path.endswith((".html", ".js", ".css")) or self.path in ("/", ""):
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, fmt, *args):
        # Keep server output concise
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--bind", default="127.0.0.1")
    args = ap.parse_args()
    if not (WEB_DIR / "index.html").exists():
        raise SystemExit(f"未找到 {WEB_DIR}/index.html，请先运行数据构建脚本。")
    port = find_free_port(args.port, args.bind)
    httpd = http.server.ThreadingHTTPServer((args.bind, port), AtlasHandler)
    print("=" * 66)
    print("  中国地图 · 文明风格真实数据互动地图")
    print(f"  请在浏览器打开:  http://{args.bind}:{port}/")
    print("  数据目录:       web/data/ (只读静态服务)")
    print("  按 Ctrl+C 停止服务")
    print("=" * 66)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止本地服务器。")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
