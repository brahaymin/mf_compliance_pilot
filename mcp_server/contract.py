"""Ask the API's contracts: the same questions Loadmap's tabs ask, the answer handed back unchanged.

The contracts (summary, passages, changes, breakpoints, freshness, search, names, coverage, fee_changes, etf_classes) are written down in the API repository, contracts/.
The website asks them through loadmap_api.js; the MCP server asks them here. Neither filters, counts, names,
orders or dates anything itself, so both give the same answer. Nothing in this file looks inside an answer.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

API = (os.environ.get("MF_API") or "https://mf-api-ochre.vercel.app").rstrip("/")
CONTRACTS = ("summary", "passages", "changes", "breakpoints", "freshness", "search", "names", "coverage", "fee_changes", "etf_classes")
FUND_OWN = "none"            # firm="none" asks for the fund's own waivers (no firm named)


class Refused(Exception):
    """The API's plain sentence for a question it cannot answer (a choice that does not exist, a bad amount)."""


def address(name: str, params: dict | None = None, base: str | None = None) -> str:
    """The address of one question, built the way loadmap_api.js builds it: what was not chosen is left out."""
    parts = [f"{urllib.parse.quote(str(k), safe=_KEEP)}={urllib.parse.quote(str(v), safe=_KEEP)}"
             for k, v in (params or {}).items() if v is not None and v != ""]
    return f"{(base or API).rstrip('/')}/api/v1/{name}" + ("?" + "&".join(parts) if parts else "")


_KEEP = "-_.!~*'()"         # the characters JavaScript's encodeURIComponent leaves as they are


def passages_question(when: str = "current", situation: str | None = None, family: str | None = None,
                      firm: str | None = None, benefit: str | None = None, q: str | None = None,
                      offset: int = 0, limit: int = 10) -> dict:
    return {"when": when or "current", "situation": situation, "family": family, "firm": firm, "benefit": benefit,
            "q": (q or "").strip(), "offset": offset or 0, "limit": limit or 10}


def changes_question(offset: int = 0, limit: int = 5) -> dict:
    return {"offset": offset or 0, "limit": limit or 5}


def breakpoints_question(table: int | str | None = None, amount: str | None = None) -> dict:
    return {"table": table, "amount": (str(amount) if amount is not None else "").strip()}


def search_question(q: str | None = None, scope: str | None = None, when: str | None = None,
                    offset: int = 0, limit: int = 20) -> dict:
    return {"q": (q or "").strip(), "scope": scope or "all", "when": when or "current", "offset": offset or 0,
            "limit": limit or 20}


def names_question(q: str | None = None, ticker: str | list[str] | None = None, label: str | list[str] | None = None,
                   form: str | None = None, role: str | None = None, filed_from: str | None = None,
                   filed_to: str | None = None, latest_only: bool = False, series_id: str | None = None,
                   accession: str | None = None, offset: int = 0, limit: int = 100) -> dict:
    """What the Names rule tab asks for these choices (loadmap_api.js, namesQuestion): several tickers or labels
    go as one list."""
    def many(value) -> str:
        return ",".join(str(v) for v in value) if isinstance(value, (list, tuple)) else (value or "")
    return {"q": (q or "").strip(), "ticker": many(ticker).strip(), "label": many(label), "form": form, "role": role,
            "filed_from": filed_from, "filed_to": filed_to, "latest_only": "true" if latest_only else None,
            "series_id": series_id, "accession": accession, "offset": offset or 0, "limit": limit or 100}


def fee_changes_question(q: str | None = None, field: str | None = None, direction: str | None = None,
                         min_change: float | str | None = None, series_id: str | None = None,
                         accession: str | None = None, offset: int = 0, limit: int = 50) -> dict:
    """What the Fee changes tab asks for these choices (loadmap_api.js, feeChangesQuestion)."""
    return {"q": (q or "").strip(), "field": field, "direction": direction, "min_change": min_change,
            "series_id": series_id, "accession": accession, "offset": offset or 0, "limit": limit or 50}


def etf_classes_question(q: str | None = None, ticker: str | list | tuple | None = None, series_id: str | None = None,
                         cik: int | None = None, offset: int = 0, limit: int = 25) -> dict:
    """What the MF to ETF tab asks for these choices (loadmap_api.js, etfClassesQuestion): several tickers go as
    one list."""
    tickers = ",".join(str(t) for t in ticker) if isinstance(ticker, (list, tuple)) else ticker
    return {"q": (q or "").strip(), "ticker": tickers, "series_id": series_id, "cik": cik,
            "offset": offset or 0, "limit": limit or 25}


def fetch(url: str, timeout: int = 45) -> tuple[int, bytes]:
    req = urllib.request.Request(url, headers={"User-Agent": "loadmap-mcp/1", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (the API's https address)
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


# After a quiet spell the API takes 8 to 12 seconds to wake up (measured 31 Dec 2026); a question that fails is asked
# again after these waits, the same ones the site's pages use (loadmap_api.js).
WAITS = (1, 3, 6)


def ask(name: str, params: dict | None = None) -> dict:
    """One contract's answer, exactly as the API gave it."""
    if name not in CONTRACTS:
        raise Refused("contracts are: " + ", ".join(CONTRACTS))
    url = address(name, params)
    for wait in (*WAITS, None):                      # None: the last try, nothing to wait for after it
        try:
            status, body = fetch(url)
        except OSError:
            status, body = 0, b""
        if status == 200:
            return json.loads(body)
        if 400 <= status < 500:                      # the API refuses the question: say why, do not ask again
            try:
                raise Refused(json.loads(body)["error"])
            except (ValueError, KeyError, TypeError):
                raise Refused(f"the API refused the question (status {status})") from None
        if wait:
            time.sleep(wait)
    raise Refused("the API did not answer; try again in a minute")
