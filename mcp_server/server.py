#!/usr/bin/env python3
"""MCP server for the Loadmap site (mfcompliancepilot.vercel.app): ask the data the site shows, get the same answer.

Every tool reads the published site files (dataset definitions + data, fingerprint-checked; see
datasets.py) and filters them with the same filters the site's pages use. Every row comes back with
its proof: the exact quote, the accession number, filing date and a link that opens the SEC filing
at that sentence. Each answer also gives the data version and a link to the same view on the site.

Read-only. No model calls; nothing is written anywhere.

  python mcp_server/server.py                       # stdio, reads the database through the API
  MF_PILOT_SOURCE=/path/to/site python mcp_server/server.py   # a local copy of the site's data files
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import contract as C  # noqa: E402
import datasets as D  # noqa: E402

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

SOURCE = D.Source(os.environ.get("MF_PILOT_SOURCE") or D.DATABASE)
MAX_LIMIT = 200

mcp = MCPServer(
    name="mf-pilot",
    title="Loadmap: mutual fund rules from SEC filings",
    instructions=(
        "Mutual fund rules and facts from public SEC filings, as shown on mfcompliancepilot.vercel.app (Loadmap). "
        "Answers match the site's pages exactly. For sales charge waivers, firm-specific waivers, wording changes "
        "and breakpoint tables use loadmap_summary, find_waiver_passages, list_wording_changes and get_breakpoints, "
        "and to search everything published by words use search_library: "
        "they return the API's contract answers, the same ones the site's tabs show; do not recount, re-filter or "
        "reorder them, and report data_through as how far the data runs. Always cite each row's accession number, "
        "filing date and link (it opens the filing at the quoted words). Quote wording word for word; never "
        "summarize a quote as if it were the filing. Rows whose row_role is 'notice' are notices (e.g. "
        "liquidation), not the fund's policy. Not legal or compliance advice. If the data does not cover "
        "something, say so."),
    website_url=D.SITE,
)


def _version(ds: D.Dataset) -> dict:
    d = ds.definition
    return {"dataset": d["id"], "generated_at": d.get("generated_at"), "data_sha256": d["data_sha256"][:12],
            "rows": d.get("row_count")}


def _row_out(row: dict, ds: D.Dataset) -> dict:
    names = [f["name"] for f in ds.definition.get("fields") or []]
    out = {k: row.get(k) for k in names if k in row}
    labels = ds.definition.get("labels") or {}
    if isinstance(row.get("labels"), list):
        out["label_names"] = [(labels.get(i) or {}).get("label", i) for i in row["labels"]]
    out["citation"] = {k: row.get(k) for k in ds.definition.get("citation_fields") or []}
    return out


def _refusal(fn):
    """Turn a question the data cannot answer (DatasetError) into a ToolError, whose message reaches the
    model (mcp 2.x hides the text of any other exception as a crash). The message says what is
    available, so the model can correct its question."""
    import functools

    @functools.wraps(fn)
    def wrapped(*a, **k):
        try:
            return fn(*a, **k)
        except (D.DatasetError, C.Refused) as e:
            raise ToolError(str(e)) from e
    return wrapped


def _run(dataset: str, filters: dict | None, limit: int, offset: int) -> dict:
    ds = SOURCE.dataset(dataset)
    rows = D.apply(ds.rows, ds.definition, filters or {})
    limit = max(1, min(int(limit), MAX_LIMIT))
    offset = max(0, int(offset))
    page = rows[offset:offset + limit]
    return {
        "version": _version(ds),
        "filters": filters or {},
        "total_matching": len(rows),
        "offset": offset,
        "returned": len(page),
        "more": offset + len(page) < len(rows),
        "site_link": D.page_link(ds.definition, filters),
        "rows": [_row_out(r, ds) for r in page],
        "not_advice": ds.definition.get("not_advice"),
    }


# ---------------------------------------------------------------- general tools (every dataset)

@mcp.tool()
@_refusal
def list_datasets() -> dict:
    """List the datasets (site pages) available, with their size and data version."""
    idx = SOURCE.index()
    return {"datasets": [{"id": d["id"], "title": d["title"], "rows": d["row_count"],
                          "data_sha256": d["data_sha256"][:12]} for d in idx["datasets"]],
            "site": D.SITE}


@mcp.tool()
@_refusal
def describe_dataset(dataset: str) -> dict:
    """Describe a dataset: its fields, the filters you can use (the same ones as its site page), every
    label with the rule that sets it, and its quality checks. Call this before query_dataset."""
    ds = SOURCE.dataset(dataset)
    d = ds.definition
    filters = []
    for f in d.get("filters") or []:
        g = {k: f[k] for k in ("id", "type", "label", "help", "options", "field") if k in f}
        if f.get("options_from") == "labels":
            g["options"] = sorted(d.get("labels") or {})
        filters.append(g)
    return {"version": _version(ds), "title": d["title"], "page": d["page"], "key": d["key"],
            "fields": d.get("fields"), "filters": filters, "labels": d.get("labels"),
            "quality": d.get("quality"), "methodology": d.get("methodology"),
            "filter_value_types": {
                "text": "a search string (case-insensitive, matches inside the listed fields)",
                "any_of": "a list of values; rows with any of them match",
                "equals": "one exact value",
                "token": "one or more whole values, any case, as a list or separated by commas/spaces "
                         "(e.g. ticker: \"FIFGX\" or [\"fifgx\", \"FSKAX\"]); rows with any of them match",
                "date_min / date_max": "a date YYYY-MM-DD (inclusive)",
                "exclude_label": "true to drop rows carrying that label"}}


@mcp.tool()
@_refusal
def query_dataset(dataset: str, filters: dict[str, Any] | None = None, limit: int = 25, offset: int = 0) -> dict:
    """Rows of a dataset matching the filters, exactly as its site page would show them.

    filters: {filter id: value}, using the filter ids from describe_dataset, e.g. for "names":
    {"label": ["liquidating"]}, {"q": "federated", "latest_only": true},
    {"form": "497", "filed_from": "2026-10-01"}, {"ticker": "FIFGX"}. Unknown filter ids are refused.
    Returns total_matching, a page of rows (limit, offset; max 200) each with its citation, and
    site_link, which opens the same filtered view on the site."""
    return _run(dataset, filters, limit, offset)


@mcp.tool()
@_refusal
def get_record(dataset: str, key: dict[str, str]) -> dict:
    """One row by its key (see describe_dataset 'key'; for names: accession and series_id)."""
    ds = SOURCE.dataset(dataset)
    want = "|".join(str(key.get(k, "")) for k in ds.definition["key"])
    for r in ds.rows:
        if D.key_of(r, ds.definition) == want:
            return {"version": _version(ds), "row": _row_out(r, ds)}
    raise D.DatasetError(f"no {dataset} row with {key}")


@mcp.tool()
@_refusal
def get_methodology(dataset: str = "names") -> dict:
    """How the data was produced and checked: every label and its rule, the quality checks, and the
    person review result. Use this to explain an answer or a label."""
    ds = SOURCE.dataset(dataset)
    d = ds.definition
    return {"version": _version(ds), "labels": d.get("labels"), "quality": d.get("quality"),
            "methodology": d.get("methodology"), "not_advice": d.get("not_advice")}


# ---------------------------------------------------------------- Names Rule tools (friendly names)

@mcp.tool()
@_refusal
def find_names_policy(fund: str | None = None, series_id: str | None = None, ticker: str | None = None,
                      latest_only: bool = True, limit: int = 25) -> dict:
    """A fund's 80% investment policy (Names Rule), word for word, with the filing it comes from.

    Search by fund name (any part of it, or a former name), by SEC series ID (S000...), or by ticker of
    any of the fund's share classes (e.g. "FIFGX"; any case; several separated by commas). Each row also
    gives the fund's trust, CIK, 811- number, share classes and tickers from the filing's SEC header
    (id_match says where they come from; 'header_filer' rows have trust and CIK but no tickers;
    'header_series' rows add the classes the header lists under the series ID; blank when not known, never
    guessed). A fund without tickers cannot be found by ticker: try its name.
    latest_only=True (default) gives each fund's latest filing; False includes earlier filings, i.e. the
    fund's history."""
    filters: dict[str, Any] = {"latest_only": latest_only}
    if series_id:
        filters["series_id"] = series_id.strip().upper()
    if ticker:
        filters["ticker"] = ticker
    if fund:
        filters["q"] = fund
    if not fund and not series_id and not ticker:
        raise D.DatasetError("give a fund name, a series_id or a ticker")
    return _run("names", filters, limit, 0)


@mcp.tool()
@_refusal
def list_names_events(label: str | list[str], since: str | None = None, latest_only: bool = True,
                      limit: int = 50, offset: int = 0) -> dict:
    """Funds with a status label: liquidating, may_deviate, merger, policy_change_pending,
    policy_change_effective, same_text_as_earlier, earlier_filing. since: only filings on or after this
    date (YYYY-MM-DD). E.g. label="liquidating"; label=["policy_change_pending", "merger"]."""
    labels = [label] if isinstance(label, str) else list(label)
    filters: dict[str, Any] = {"label": labels, "latest_only": latest_only}
    if since:
        filters["filed_from"] = since
    return _run("names", filters, limit, offset)


# ---------------------------------------------------------------- Loadmap (the API's contracts)
# The same questions the site's tabs ask (loadmap_api.js), answered by the API and handed back
# unchanged. Nothing here filters, counts, names, orders or dates: that is the API's work (its contracts/).

@mcp.tool()
@_refusal
def loadmap_summary() -> dict:
    """What Loadmap has on file, and every choice you can make. Call this first.

    Returns data_through (the newest filing read), counts (current_passages, all_passages, filings_linked,
    changes) and the fund families, situations (with the key to ask with), firms and charges, each with its
    number of passages. Use these exact values as arguments to find_waiver_passages. Covered fund families
    are the ones listed; a family not listed has not been read."""
    return C.ask("summary")


@mcp.tool()
@_refusal
def loadmap_freshness() -> dict:
    """How current the data is: the date each tab of the website runs through, and the library's newest filing.

    Returns library (filings, newest_filing, counted_on) and tabs: one entry per tab of the website in menu
    order, with tab (its key), label, page, data_through (the filing date of the newest filing that tab's data
    was taken from, or null when the tab is not built from dated filings), basis (what that date is) and
    checked_through (for the waiver tabs: the day through which the fund families' new filings were compared with
    the record; it can be later than data_through when the newest filings print no waiver wording; null elsewhere).
    Use it to say how recent an answer can be before relying on it."""
    return C.ask("freshness")


@mcp.tool()
@_refusal
def find_waiver_passages(situation: str | None = None, family: str | None = None, firm: str | None = None,
                         benefit: str | None = None, q: str | None = None, when: str = "current",
                         offset: int = 0, limit: int = 10) -> dict:
    """Sales charge waiver passages in the fund's own words, most recently filed first: the same answer as the
    site's "Find a passage" tab.

    situation: a key from loadmap_summary (e.g. "ira", "death_disability", "wrap_fee").
    family: a fund family from loadmap_summary (e.g. "DWS").
    firm: a firm (e.g. "Merrill", "Edward Jones"; any spelling a filing uses is understood), or "none" for
      the fund's own waivers that name no firm.
    benefit: "waive_front_end" (front-end sales charge) or "waive_cdsc" (contingent deferred sales charge).
    q: text the quote must contain.
    when: "current" (default; wording filed in the past 12 months) or "all" (older wording too).
    offset, limit: paging (limit up to 100). total is how many passages fit.

    Each passage has the quote (the filing's words, unchanged), its trust, share classes, whether it is
    current, first_filed and last_filed, source (form, date, accession and a link checked to open the filing at
    the quote) and filings (every filing that prints the same wording). Cite source for every quote."""
    return C.ask("passages", C.passages_question(when, situation, family, firm, benefit, q, offset, limit))


@mcp.tool()
@_refusal
def list_wording_changes(offset: int = 0, limit: int = 5) -> dict:
    """Where waiver wording changed, newest first: the same answer as the site's "What changed" tab.

    Each change has changed_on (the first filing with the new wording), the trust, the firm if it is one
    firm's, and before / after: the old and the new wording word for word, each with its filing (form, date,
    accession) and a checked link. total is how many changes are on file; limit up to 50."""
    return C.ask("changes", C.changes_question(offset, limit))


@mcp.tool()
@_refusal
def get_breakpoints(table: int | None = None, amount: str | None = None) -> dict:
    """Sales charge (breakpoint) tables exactly as the filings print them: the same answer as the site's
    "Breakpoints" tab.

    With no arguments, every table (table_id, label, trust, filing, heading, columns, rows, footnotes, link).
    table: one table_id. amount: a purchase amount in dollars ("30000" or "$30,000"); the printed row whose
    range holds it comes back with holds_amount true. Nothing is calculated: report the row's printed
    figures and cite the table's accession and link."""
    return C.ask("breakpoints", C.breakpoints_question(table, amount))


@mcp.tool()
@_refusal
def search_library(query: str, scope: str = "all", when: str = "current", limit: int = 20, offset: int = 0) -> dict:
    """Search everything the site publishes at once (the site's Search tab gives the same answer).

    query: words that must all appear (any order, any case), or a "quoted phrase": a fund name, ticker, trust,
    firm, or words of the rule, e.g. "rights of accumulation" or "Merrill rollover".
    scope: all (default), names (80% name policies), waivers (sales-charge waiver passages) or breakpoints
    (breakpoint passages). when: current (default: passages filed in the past 12 months) or all (older wording too).
    Returns the API's "search" contract unchanged: total, by_kind (how many results of each kind fit the words),
    and results, best match first, each with kind_label, title, quote (word for word), snippet, form_type,
    filing_date, accession and link (opens the filing at the quote). Waiver and breakpoint passages cover the
    fund families read so far (see loadmap_summary); 80% name policies cover every family. Cite accession and link."""
    return C.ask("search", C.search_question(query, scope, when, offset, limit))


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
