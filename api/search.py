"""GET /api/search?q=...&scope=...&when=...&limit=20&offset=0 : the site's older search address (Vercel function).

It hands back the API's "search" contract unchanged (mcp_server/contract.py), the same answer the Search tab and
the MCP tool search_library get, so there is one answer whoever asks. The Search tab itself asks the API directly
(loadmap_api.js); this address is kept for anything that still calls it.
Read-only; no model calls; no data file; nothing is stored or logged about the visitor.
"""
from __future__ import annotations

import json
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))
import contract as C  # noqa: E402

MAX_Q = 200


def answer(params: dict[str, list[str]]) -> tuple[int, dict]:
    one = lambda k, d=None: (params.get(k) or [d])[0]  # noqa: E731
    try:
        question = C.search_question((one("q", "") or "")[:MAX_Q], one("scope"), one("when"),
                                     int(one("offset", "0")), int(one("limit", "20")))
        return 200, C.ask("search", question)
    except ValueError:
        return 400, {"error": "offset and limit are whole numbers"}
    except C.Refused as e:                                  # the API's own plain sentence
        unreachable = "did not answer" in str(e)
        return (503 if unreachable else 400), {"error": str(e)}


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
