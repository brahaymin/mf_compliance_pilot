"""GET /api/fund?ticker=VFIAX | ?series=S000002839 | ?q=part+of+a+name : one fund's published rules, from the database.

TEST API. It reads the Postgres rules database (Supabase) instead of the site's JSON files, through
mcp_server/db_queries.py. It is off unless this deployment has MF_READER_DATABASE_URL set (a read-only
login that sees the published views only); when off it answers 503 and changes nothing.
Every rule carries its accession number and an SEC link to the exact quote. Read-only; no visitor logging.
"""
from __future__ import annotations

import json
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))
import db_queries as Q  # noqa: E402


def answer(params: dict[str, list[str]], connect=Q.connect) -> tuple[int, dict]:
    one = lambda k: ((params.get(k) or [""])[0] or "").strip()  # noqa: E731
    series, ticker, q = one("series"), one("ticker"), one("q")
    if not (series or ticker or q):
        return 400, {"error": "ask with ?ticker=, ?series= or ?q= (part of a fund name)"}
    try:
        with connect() as con:
            if q and not (series or ticker):
                return 200, {"source": "database", "query": q, "funds": Q.find_funds(con, q)}
            sid = Q.resolve_series(con, series or None, ticker or None)
            found = Q.fund_rules(con, sid) if sid else None
    except Q.NotConfigured as e:
        return 503, {"error": str(e)}
    except ValueError as e:
        return 400, {"error": str(e)}
    except Exception:  # the database is down or slow: say so plainly, show nothing internal
        return 502, {"error": "the database did not answer; try again shortly"}
    if not found:
        return 404, {"error": "no fund found for that " + ("series id" if series else "ticker")}
    return 200, {"source": "database", **found}


class handler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802 (Vercel's Python runtime calls this name)
        status, body = answer(urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query))
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "public, s-maxage=300, max-age=60" if status == 200 else "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):  # no visitor logging
        pass
