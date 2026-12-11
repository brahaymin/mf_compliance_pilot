"""GET /api/search?q=...&dataset=...&kind=...&limit=20&offset=0 : the site's search service (Vercel function).

Runs mcp_server/library_search.py on the files deployed with this release (fingerprint-checked against their
dataset definitions), so the Search page and the MCP tool search_library give the same answers.
Read-only; no model calls; nothing is stored or logged about the visitor.
"""
from __future__ import annotations

import json
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))
import datasets as D  # noqa: E402
import library_search as S  # noqa: E402

SOURCE = D.Source(ROOT)
MAX_Q = 200


def answer(params: dict[str, list[str]]) -> tuple[int, dict]:
    one = lambda k, d=None: (params.get(k) or [d])[0]  # noqa: E731
    q = (one("q", "") or "")[:MAX_Q]
    dataset = one("dataset") or None
    filters = {k: (v if len(v) > 1 else v[0]) for k, v in params.items()
               if k not in ("q", "dataset", "limit", "offset") and v and v[0] != ""}
    try:
        return 200, S.search(SOURCE, q, dataset, filters or None, int(one("limit", "20")), int(one("offset", "0")))
    except (D.DatasetError, ValueError) as e:
        return 400, {"error": str(e)}


class handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 (Vercel's Python runtime calls this name)
        status, body = answer(urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query))
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "public, s-maxage=300, max-age=60")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):  # no visitor logging
        pass
