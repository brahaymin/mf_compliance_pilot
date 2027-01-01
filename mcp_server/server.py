#!/usr/bin/env python3
"""MCP server for the Loadmap site (mfcompliancepilot.vercel.app): ask the data the site shows, get the same answer.

Every tool asks one of the API's contracts (contract.py), the same question the site's tab asks, and hands the
answer back unchanged. The server holds no data and works nothing out: which rows fit, how many, in what order,
under which names and through which date is the API's answer. Every row comes back with its proof: the exact
quote, the accession number, the filing date and a link that opens the SEC filing at that sentence.

Read-only. No model calls; nothing is written anywhere.

  python mcp_server/server.py                       # stdio, asks the live API
  MF_API=https://another-copy python mcp_server/server.py
"""
from __future__ import annotations

import functools
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import contract as C  # noqa: E402

from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

SITE = "https://mfcompliancepilot.vercel.app/"

mcp = MCPServer(
    name="mf-pilot",
    title="Loadmap: mutual fund rules from SEC filings",
    instructions=(
        "Mutual fund rules and facts from public SEC filings, as shown on mfcompliancepilot.vercel.app (Loadmap). "
        "Answers match the site's pages exactly. For sales charge waivers, firm-specific waivers, wording changes "
        "and breakpoint tables use loadmap_summary, find_waiver_passages, list_wording_changes and get_breakpoints; "
        "for a fund's 80% investment policy (Names Rule) use find_names_policy, list_names_events and "
        "find_names_rule_rows; for fee table lines that changed between a fund's prospectus updates use "
        "find_fee_changes; for funds that offer an ETF share class beside mutual fund share classes, with each "
        "class's expenses, use find_etf_classes; to search everything published by words use search_library. "
        "They return the API's contract answers, the same ones the site's tabs show; do not recount, re-filter or "
        "reorder them, and report data_through as how far the data runs. Always cite each row's accession number, "
        "filing date and link (it opens the filing at the quoted words). Quote wording word for word; never "
        "summarize a quote as if it were the filing. Names Rule rows whose row_role is 'notice' are notices (e.g. "
        "liquidation), not the fund's policy. Not legal or compliance advice. If the data does not cover "
        "something, say so."),
    website_url=SITE,
)


def _refusal(fn):
    """Turn a question the API refuses (contract.Refused) into a ToolError, whose message reaches the model
    (mcp 2.x hides the text of any other exception as a crash). The message is the API's own sentence, which
    says what can be asked, so the model can correct its question."""
    @functools.wraps(fn)
    def wrapped(*a, **k):
        try:
            return fn(*a, **k)
        except C.Refused as e:
            raise ToolError(str(e)) from e
    return wrapped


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
    order, with tab (its key), label, page, current_through (the ONE date to quote for the tab, the same date
    the website shows as "Data through") and current_basis (one sentence saying what that date is). Quote these
    two and no other date. The answer also carries the two dates current_through is picked from: data_through
    (the filing date of the newest filing that tab's data was taken from, or null when the tab is not built from
    dated filings, with basis saying so) and checked_through (the day through which the fund families' new
    filings have been read for the tab; it can be later than data_through when the newest filings print nothing
    for the tab; null where no such check runs).
    Use it to say how recent an answer can be before relying on it."""
    return C.ask("freshness")


@mcp.tool()
@_refusal
def library_coverage() -> dict:
    """How big the library of filings is, and how much of each kind the website shows: the Coverage tab's answer.

    Returns library (as last counted after a load: counted_on, filings, first_filing, newest_filing, trusts,
    trusts_with_a_filing, funds, share_classes, by_year, by_form_type), families (the fund families whose waiver
    passages are shown) and shown: one entry per kind the website shows (waiver passages, wording changes, sales
    charge tables, breakpoint passages, Names rule rows) with label, page, count and current (filed in the past
    12 months, where that applies). The library is every prospectus filing on file, whether or not anything was
    read from it; shown is counted from the same data the other tools answer from. Use it to say how much is
    covered before relying on an answer being complete."""
    return C.ask("coverage")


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


@mcp.tool()
@_refusal
def find_names_rule_rows(q: str | None = None, ticker: str | list[str] | None = None,
                         label: str | list[str] | None = None, form: str | None = None, role: str | None = None,
                         filed_from: str | None = None, filed_to: str | None = None, latest_only: bool = False,
                         series_id: str | None = None, accession: str | None = None, offset: int = 0,
                         limit: int = 50) -> dict:
    """Rows of the Names Rule tab (funds' 80% investment policies, word for word) that fit every choice given:
    the same answer as the site's Names rule tab.

    q: words the row must contain, as typed (fund name, former name, trust, policy wording, label, note).
    ticker: one or more tickers, any case. label: one or more of the labels in the answer's menus (liquidating,
    may_deviate, merger, policy_change_pending, policy_change_effective, same_text_as_earlier, earlier_filing).
    form: 485BPOS or 497. role: policy or notice. filed_from, filed_to: dates YYYY-MM-DD.
    latest_only: true leaves out rows a later filing of the same fund has replaced. series_id: one fund
    (S000...). accession: the rows of one filing. offset, limit: paging (limit up to 200).

    Returns the API's "names" contract unchanged: total (rows that fit), all_rows, rows (each with fund_name,
    series_id, trust, cik, tickers, share_classes, row_role, labels, status_note, quote, form_type, filing_date,
    accession and link, which opens the filing at the quote), menus (every label with the rule that sets it) and
    about (when the rows were last updated and how they were checked). Cite accession and link for every quote."""
    return C.ask("names", C.names_question(q, ticker, label, form, role, filed_from, filed_to, latest_only, series_id, accession, offset, limit))


@mcp.tool()
@_refusal
def find_names_policy(fund: str | None = None, series_id: str | None = None, ticker: str | None = None,
                      latest_only: bool = True, limit: int = 25) -> dict:
    """A fund's 80% investment policy (Names Rule), word for word, with the filing it comes from.

    Search by fund name (any part of it, or a former name), by SEC series ID (S000...), or by ticker of
    any of the fund's share classes (e.g. "FIFGX"; any case; several separated by commas). Each row also
    gives the fund's trust, CIK, 811- number, share classes and tickers from the filing's SEC header
    (id_match says where they come from; null when not known, never guessed). A fund without tickers cannot
    be found by ticker: try its name. latest_only=True (default) gives each fund's latest filing; False
    includes earlier filings, i.e. the fund's history. Returns the API's "names" contract unchanged (see
    find_names_rule_rows)."""
    if not (fund or series_id or ticker):
        raise C.Refused("give a fund name, a series_id or a ticker")
    return C.ask("names", C.names_question(q=fund, ticker=ticker, series_id=series_id, latest_only=latest_only, limit=limit))


@mcp.tool()
@_refusal
def list_names_events(label: str | list[str], since: str | None = None, latest_only: bool = True,
                      limit: int = 50, offset: int = 0) -> dict:
    """Funds with a status label: liquidating, may_deviate, merger, policy_change_pending,
    policy_change_effective, same_text_as_earlier, earlier_filing. since: only filings on or after this
    date (YYYY-MM-DD). E.g. label="liquidating"; label=["policy_change_pending", "merger"]. Returns the API's
    "names" contract unchanged (see find_names_rule_rows)."""
    return C.ask("names", C.names_question(label=label, filed_from=since, latest_only=latest_only, offset=offset, limit=limit))


@mcp.tool()
@_refusal
def find_fee_changes(q: str | None = None, field: str | None = None, direction: str | None = None,
                     min_change: float | None = None, series_id: str | None = None, accession: str | None = None,
                     offset: int = 0, limit: int = 50) -> dict:
    """Fee table lines that differ between a share class's prospectus update (form 485BPOS, the form a fund's
    yearly update is filed on) and the one before it: the same answer as the site's Fee changes tab.

    q: words the row must contain, as typed (fund name, trust, share class name or ticker).
    field: one fee line: management, 12b1, other, acquired, total, waiver or net (the answer's menus list them).
    direction: up or down. min_change: the smallest change to include, in percentage points (0.25 is a quarter
    point). series_id: one fund (S000...). accession: the rows of one filing, as the newer or the earlier one.
    offset, limit: paging (limit up to 200).

    Returns the API's "fee_changes" contract unchanged: total (rows that fit), all_rows, rows (each with
    fund_name, series_id, class_name, ticker, trust, cik, field_label, old, new, change in percentage points,
    direction, a note where a filer's tagging mistake was put right from the filing itself, and old_filing and
    new_filing, each with accession, form, filing_date, value, printed (the filing's own characters), row_label and
    link, which opens the filing at that row of the fee table), menus and about. The figures are the ones the fund
    tagged in each filing; the rows are read automatically and are not checked by a person, and a change made by a
    supplement in between shows when the next update is filed. Report the figures as given, do not recompute them,
    and cite both accession numbers and links."""
    return C.ask("fee_changes", C.fee_changes_question(q, field, direction, min_change, series_id, accession, offset, limit))


@mcp.tool()
@_refusal
def find_etf_classes(q: str | None = None, ticker: str | list[str] | None = None, series_id: str | None = None,
                     cik: int | None = None, offset: int = 0, limit: int = 25) -> dict:
    """Funds that offer an ETF share class beside mutual fund share classes of the same portfolio, each class with
    its expenses from the fund's newest prospectus update (form 485BPOS): the same answer as the site's MF to ETF
    tab.

    q: words to look for, as typed (fund name, trust, share class name, ticker, series or class ID). ticker: one or
    more tickers; funds with a share class that has any of them. series_id: one fund (S000...). cik: one trust.
    offset, limit: paging, in funds (limit up to 100).

    Returns the API's "etf_classes" contract unchanged: total (funds that fit), all_funds, all_classes,
    all_etf_classes, funds (each with fund_name, series_id, trust, cik and classes: the ETF class first, each with
    class_name, ticker, etf (true for the ETF class), its filing (accession, form, filing_date), total and net
    (each with value in percent, printed (the filing's own characters), row_label and link, which opens the filing
    at that row of the fee table; net is null when the filing prints none) and a note where a filer's tagging
    mistake was put right from the filing itself) and about. A fund always comes with all of its classes shown.
    Which class is the ETF class is the SEC's own name for it; the figures are the ones the fund tagged. The list
    is read automatically, is not checked by a person and is not complete: a fund whose figures or links could not
    be confirmed is left out. Report the figures as given, do not rank the classes or work out a difference unless
    asked, and cite the accession number and link of each figure."""
    return C.ask("etf_classes", C.etf_classes_question(q, ticker, series_id, cik, offset, limit))


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
