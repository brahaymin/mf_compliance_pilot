#!/usr/bin/env python3
"""MCP server for the MF Feedback Pilot site: ask the data the site shows, get the same answer.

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
import datasets as D  # noqa: E402
import library_search as S  # noqa: E402

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

SOURCE = D.Source(os.environ.get("MF_PILOT_SOURCE") or D.DATABASE)
MAX_LIMIT = 200

mcp = MCPServer(
    name="mf-pilot",
    title="MF Feedback Pilot data",
    instructions=(
        "Mutual fund rules and facts from public SEC filings, as shown on mfcompliancepilot.vercel.app. "
        "Answers match the site's pages exactly. Always cite each row's accession number, filing date "
        "and sec_filing_url (it opens the filing at the quoted sentence). Quote policy sentences word for "
        "word. Rows whose row_role is 'notice' are notices (e.g. liquidation), not the fund's policy. "
        "Pilot data, not legal or compliance advice. If the data does not cover something, say so."),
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
        except D.DatasetError as e:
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


@mcp.tool()
@_refusal
def search_library(query: str, dataset: str | None = None, filters: dict[str, Any] | None = None,
                   limit: int = 20, offset: int = 0) -> dict:
    """Search everything the site publishes at once (the site's Search page gives the same results).

    query: words that must all appear (any order, any case), or a "quoted phrase"; a fund name, ticker,
    series ID, trust, or words of the rule, e.g. "rights of accumulation AGTHX" or "letter of intent 13 months".
    dataset: limit to one dataset ("names" for 80% policies, "library" for sales-charge waivers, breakpoints
    and discount privileges); filters: that dataset's own filters (describe_dataset), e.g.
    {"kind": ["breakpoints"]}. Results are ranked (fund name and ticker matches first, then newest filing);
    each has the quote snippet, the filing's accession, date, form and sec_filing_url, and a status saying
    whether a person has checked that dataset. Cite them."""
    return S.search(SOURCE, query, dataset, filters, limit, offset)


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


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
