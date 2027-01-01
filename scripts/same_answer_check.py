#!/usr/bin/env python3
"""Same answer, whoever asks: the website's route and the MCP server, asked the same questions, must agree.

For each question:
  the site's route   node runs loadmap_api.js (the very script the tabs load) to build the address a tab asks
                     for those choices; that address is fetched.
  the MCP's route    the MCP tool is called through the MCP layer, as Claude would call it.
The two answers must be identical in every field. The questions are every choice the live summary offers (each
fund family, situation, firm, charge), some combinations, every sales charge table with an amount, the
wording changes, searches of every kind, every choice of the Names rule tab and every choice of the Fee changes
tab. The summary's numbers must also equal the totals the passages contract gives, and the Fee changes tab's
numbers and date must agree with each other and with the freshness answer.

Exit 1 on any difference. Free: no AI, public data. Run hourly by .github/workflows/uptime.yml.

  python scripts/same_answer_check.py            # against the live API
  MF_API=https://another-copy python scripts/same_answer_check.py
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))
import contract as C  # noqa: E402

NODE = """
const L = require(process.argv[1]), base = process.argv[2], asks = JSON.parse(require("fs").readFileSync(0, "utf8"));
console.log(JSON.stringify(asks.map(function (a) {
  if (a.tab === "summary") return L.address(base, "summary");
  if (a.tab === "freshness") return L.address(base, "freshness");
  if (a.tab === "coverage") return L.address(base, "coverage");
  if (a.tab === "passages") return L.address(base, "passages", L.passagesQuestion(a.choice, a.offset, a.limit));
  if (a.tab === "changes") return L.address(base, "changes", L.changesQuestion(a.offset, a.limit));
  if (a.tab === "search") return L.address(base, "search", L.searchQuestion(a.q, a.scope, a.offset, a.limit));
  if (a.tab === "names") return L.address(base, "names", L.namesQuestion(a.choice, a.offset, a.limit));
  if (a.tab === "fee_changes") return L.address(base, "fee_changes", L.feeChangesQuestion(a.choice, a.offset, a.limit));
  if (a.tab === "etf_classes") return L.address(base, "etf_classes", L.etfClassesQuestion(a.choice, a.offset, a.limit));
  return L.address(base, "breakpoints", a.table ? L.breakpointsQuestion(a.table, a.amount) : undefined);
})));
"""


def site_addresses(asks: list[dict]) -> list[str]:
    """The addresses the site's tabs ask for these choices, built by the site's own script."""
    out = subprocess.run(["node", "-e", NODE, str(ROOT / "loadmap_api.js"), C.API], input=json.dumps(asks),
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def site_answer(url: str) -> dict:
    """The answer at the address a tab asks. A connection that drops or an API still waking is asked again after
    the same waits the page uses (loadmap_api.js); a refusal is an answer."""
    import time
    for wait in (*C.WAITS, None):
        try:
            status, body = C.fetch(url)
        except OSError:
            status, body = 0, b""
        if status == 200 or 400 <= status < 500 or not wait:
            break
        time.sleep(wait)
    try:
        return {"status": status, "answer": json.loads(body)}
    except ValueError:
        return {"status": status, "answer": None}


def mcp_answer(server, ask: dict) -> dict:
    """The same question through the MCP tool. The page's "the fund's own waivers only" is firm="none"."""
    c = ask.get("choice") or {}
    name, args = {
        "summary": ("loadmap_summary", {}),
        "freshness": ("loadmap_freshness", {}),
        "coverage": ("library_coverage", {}),
        "passages": ("find_waiver_passages", {
            "when": c.get("when", "current"), "situation": c.get("situation"), "family": c.get("family"),
            "firm": C.FUND_OWN if c.get("firm") == "_fund" else c.get("firm"), "benefit": c.get("charge"),
            "q": c.get("q"), "offset": ask.get("offset", 0), "limit": ask.get("limit", 10)}),
        "changes": ("list_wording_changes", {"offset": ask.get("offset", 0), "limit": ask.get("limit", 5)}),
        "breakpoints": ("get_breakpoints", {"table": ask.get("table"), "amount": ask.get("amount")}),
        "search": ("search_library", {"query": ask.get("q"), "scope": ask.get("scope") or "all",
                                      "offset": ask.get("offset", 0), "limit": ask.get("limit", 20)}),
        "names": ("find_names_rule_rows", {**{k: c.get(k) for k in NAMES_CHOICES}, "latest_only": bool(c.get("latest_only")),
                                           "offset": ask.get("offset", 0), "limit": ask.get("limit", 100)}),
        "fee_changes": ("find_fee_changes", {**{k: c.get(k) for k in FEE_CHOICES},
                                             "offset": ask.get("offset", 0), "limit": ask.get("limit", 50)}),
        "etf_classes": ("find_etf_classes", {**{k: c.get(k) for k in ETF_CHOICES},
                                             "offset": ask.get("offset", 0), "limit": ask.get("limit", 25)}),
    }[ask["tab"]]
    args = {k: v for k, v in args.items() if v is not None}
    try:
        res = asyncio.run(server.mcp.call_tool(name, args))
    except Exception as e:  # noqa: BLE001  (a refusal reaches the model as the API's sentence)
        return {"status": "refused", "answer": {"error": str(e)}}
    sc = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
    if sc is None:
        sc = json.loads(res.content[0].text)
    return {"status": 200, "answer": sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc}


NAMES_CHOICES = ("q", "ticker", "label", "form", "role", "filed_from", "filed_to", "latest_only", "series_id", "accession")


def names_questions(names: dict) -> list[dict]:
    """The Names rule tab: no choice, every label, form and row type the answer's menus offer, words, tickers,
    dates, one fund, a second page, some combinations, words in no filing."""
    menus, first = names["menus"], (names["rows"] or [{}])[0]
    with_ticker = next((r for r in names["rows"] if r.get("tickers")), {})
    asks = [{"tab": "names", "choice": {}}, {"tab": "names", "choice": {"latest_only": True}, "offset": 100, "limit": 20}]
    asks += [{"tab": "names", "choice": {"label": [m["id"]]}, "limit": 20} for m in menus["labels"]]
    asks += [{"tab": "names", "choice": {"form": f}, "limit": 20} for f in menus["forms"]]
    asks += [{"tab": "names", "choice": {"role": r["id"]}, "limit": 20} for r in menus["roles"]]
    asks += [
        {"tab": "names", "choice": {"q": " Municipal ", "latest_only": True}, "limit": 20},
        {"tab": "names", "choice": {"q": "S&P 500 caf\u00e9"}, "limit": 20},
        {"tab": "names", "choice": {"q": "zzzz not in any filing"}},
        {"tab": "names", "choice": {"ticker": ", ".join(with_ticker.get("tickers", [])[:2]).lower()}, "limit": 20},
        {"tab": "names", "choice": {"label": [m["id"] for m in menus["labels"][:2]], "form": menus["forms"][-1],
                                    "filed_from": "2026-07-01", "filed_to": names["data_through"]}, "limit": 20},
        {"tab": "names", "choice": {"series_id": first.get("series_id")}, "limit": 20},
    ]
    return asks


FEE_CHOICES = ("q", "field", "direction", "min_change", "series_id", "accession")


ETF_CHOICES = ("q", "ticker", "series_id", "cik")


def etf_questions(etfs: dict) -> list[dict]:
    """The MF to ETF tab: landing (its first ten funds), "Show more", words that fit, words with odd characters,
    words that fit nothing, and one fund asked for by its name, its series ID, a ticker and its trust."""
    first = (etfs["funds"] or [{}])[0]
    ticker = next((c["ticker"] for c in first.get("classes") or [] if c.get("ticker")), None)
    asks = [
        {"tab": "etf_classes", "choice": {}, "limit": 10},
        {"tab": "etf_classes", "choice": {}, "offset": 10},
        {"tab": "etf_classes", "choice": {"q": " ETF "}},
        {"tab": "etf_classes", "choice": {"q": "S&P 500 caf\u00e9"}, "limit": 5},
        {"tab": "etf_classes", "choice": {"q": "zzzz not in any filing"}},
        {"tab": "etf_classes", "choice": {"q": (first.get("fund_name") or "fund")[:30]}},
        {"tab": "etf_classes", "choice": {"series_id": first.get("series_id")}},
        {"tab": "etf_classes", "choice": {"cik": first.get("cik")}, "limit": 5},
    ]
    if ticker:
        asks.append({"tab": "etf_classes", "choice": {"ticker": ticker}})
    return asks


def fee_questions(fees: dict) -> list[dict]:
    """The Fee changes tab: no choice (the one row the tab asks for on landing), every fee line and direction the
    answer's menus offer, a size, words, one fund, one filing from each side, a second page, some combinations,
    words in no filing."""
    menus, first = fees["menus"], (fees["rows"] or [{}])[0]
    newer, earlier = first.get("new_filing") or {}, first.get("old_filing") or {}
    asks = [{"tab": "fee_changes", "choice": {}, "limit": 1}]
    asks += [{"tab": "fee_changes", "choice": {"field": m["id"]}, "limit": 5} for m in menus["fields"]]
    asks += [{"tab": "fee_changes", "choice": {"direction": m["id"]}, "limit": 5} for m in menus["directions"]]
    asks += [
        {"tab": "fee_changes", "choice": {"min_change": "0.25"}},
        {"tab": "fee_changes", "choice": {"q": " Fund "}, "offset": 50},
        {"tab": "fee_changes", "choice": {"q": "S&P 500 caf\u00e9"}, "limit": 5},
        {"tab": "fee_changes", "choice": {"q": "zzzz not in any filing"}},
        {"tab": "fee_changes", "choice": {"q": (first.get("fund_name") or "fund")[:30], "field": menus["fields"][-1]["id"]}},
        {"tab": "fee_changes", "choice": {"field": menus["fields"][0]["id"], "direction": menus["directions"][0]["id"],
                                          "min_change": "0.05"}, "limit": 5},
        {"tab": "fee_changes", "choice": {"series_id": first.get("series_id")}},
        {"tab": "fee_changes", "choice": {"accession": newer.get("accession")}},
        {"tab": "fee_changes", "choice": {"accession": earlier.get("accession")}, "limit": 5},
    ]
    return asks


def questions(summary: dict, tables: list[dict]) -> list[dict]:
    asks: list[dict] = [{"tab": "summary"}, {"tab": "freshness"}, {"tab": "coverage"},
                        {"tab": "passages", "choice": {"when": "current"}},
                        {"tab": "passages", "choice": {"when": "all"}, "limit": 10}]
    for f in summary["families"]:
        asks.append({"tab": "passages", "choice": {"family": f["family"]}})
    for s in summary["situations"]:
        asks.append({"tab": "passages", "choice": {"situation": s["situation"]}})
    for f in summary["firms"]:
        asks.append({"tab": "passages", "choice": {"firm": f["firm"]}})
    for c in summary["charges"]:
        asks.append({"tab": "passages", "choice": {"charge": c["benefit"]}})
    asks += [
        {"tab": "passages", "choice": {"firm": "_fund"}},
        {"tab": "passages", "choice": {"firm": "_fund", "when": "all", "charge": "waive_cdsc"}, "offset": 10},
        {"tab": "passages", "choice": {"q": " Rollover ", "when": "all"}},
        {"tab": "passages", "choice": {"q": "403(b) plans & IRAs", "family": summary["families"][0]["family"]}},
        {"tab": "passages", "choice": {"q": "zzzz not in any filing"}},
        {"tab": "passages", "choice": {"situation": summary["situations"][0]["situation"], "when": "all",
                                       "family": summary["families"][-1]["family"]}, "offset": 20},
        {"tab": "changes"}, {"tab": "changes", "offset": 5}, {"tab": "changes", "offset": 150, "limit": 5},
        {"tab": "breakpoints"},
    ]
    for i, t in enumerate(tables):
        asks.append({"tab": "breakpoints", "table": str(t["table_id"]), "amount": ("100,000", "$24,999.99", "1000000")[i % 3]})
    asks.append({"tab": "breakpoints", "table": str(tables[0]["table_id"]), "amount": ""})
    # The Search tab: everything, each kind, a quoted phrase, a second page, a firm, words in no filing.
    asks += [{"tab": "search", "q": "rights of accumulation"}, {"tab": "search", "q": '"letter of intent"', "scope": "breakpoints"},
             {"tab": "search", "q": "80% municipal", "scope": "names"}, {"tab": "search", "q": " rollover IRA ", "scope": "waivers"},
             {"tab": "search", "q": summary["families"][0]["family"], "offset": 20},
             {"tab": "search", "q": "zzzz not in any filing"}]
    asks += [{"tab": "search", "q": f["firm"], "scope": "waivers", "limit": 5} for f in summary["firms"][:3]]
    return asks


def main() -> int:
    import server as S
    summary = C.ask("summary")
    tables = C.ask("breakpoints")["tables"]
    names = C.ask("names", C.names_question(limit=20))
    fees = C.ask("fee_changes", C.fee_changes_question(limit=20))
    etfs = C.ask("etf_classes", C.etf_classes_question(limit=100))
    asks = questions(summary, tables) + names_questions(names) + fee_questions(fees) + etf_questions(etfs)
    urls = site_addresses(asks)
    differ, totals, fee_totals, etf_totals = [], {}, {}, {}
    for ask, url in zip(asks, urls):
        site, mcp = site_answer(url), mcp_answer(S, ask)
        if site["status"] != 200 or site != mcp:
            differ.append({"question": ask, "site_address": url, "site_status": site["status"], "mcp_status": mcp["status"]})
        elif ask["tab"] == "passages" and not ask.get("offset"):
            totals[json.dumps(ask.get("choice"), sort_keys=True)] = site["answer"]["total"]
        elif ask["tab"] == "fee_changes":
            fee_totals[json.dumps(ask.get("choice"), sort_keys=True)] = site["answer"]["total"]
        elif ask["tab"] == "etf_classes" and not ask.get("offset"):
            etf_totals[json.dumps(ask.get("choice"), sort_keys=True)] = site["answer"]["total"]

    def total(**choice):
        return totals.get(json.dumps(choice, sort_keys=True))
    # The summary's numbers are the totals the passages contract gives for the same choice.
    wrong = []
    if total(when="current") != summary["counts"]["current_passages"] or total(when="all") != summary["counts"]["all_passages"]:
        wrong.append("counts")
    wrong += [f"family {f['family']}" for f in summary["families"] if total(family=f["family"]) != f["current_passages"]]
    wrong += [f"situation {s['situation']}" for s in summary["situations"] if total(situation=s["situation"]) != s["current_passages"]]
    wrong += [f"firm {f['firm']}" for f in summary["firms"] if total(firm=f["firm"]) != f["current_passages"]]
    wrong += [f"charge {c['benefit']}" for c in summary["charges"] if total(charge=c["benefit"]) != c["current_passages"]]
    if total(firm="_fund") != summary["fund_own"]["current_passages"]:
        wrong.append("the funds' own waivers")
    # The freshness answer names every tab of the site's menu, each once, in menu order (the "Data through" line
    # of a page finds its tab by the menu's own address).
    sys.path.insert(0, str(ROOT / "scripts"))
    import site_chrome
    fresh = C.ask("freshness")
    menu = [href for href, _, _ in site_chrome.LINKS]
    if [t["page"] for t in fresh["tabs"]] != menu:
        wrong.append("freshness tabs are not the site's menu: " + ", ".join(t["page"] for t in fresh["tabs"]))
    # The Coverage tab's numbers are the numbers of the tabs that show the things: asked again here, right after
    # one another, from the answers the other contracts give.
    cov = C.ask("coverage")
    again = C.ask("summary")["counts"]
    shown = {x["kind"]: x for x in cov["shown"]}
    said = {"waiver passages": (shown["waiver"]["count"], again["all_passages"]),
            "current waiver passages": (shown["waiver"]["current"], again["current_passages"]),
            "wording changes": (shown["change"]["count"], again["changes"]),
            "sales charge tables": (shown["sales_charge_table"]["count"], len(tables)),
            "Names rule rows": (shown["names_policy"]["count"], names["all_rows"]),
            "library newest filing": (cov["library"]["newest_filing"], fresh["library"]["newest_filing"]),
            "library filings": (cov["library"]["filings"], fresh["library"]["filings"])}
    wrong += [f"coverage says {a} {what}; the tab that shows them says {b}" for what, (a, b) in said.items() if a != b]
    if not all(x["page"] in menu for x in cov["shown"]):
        wrong.append("coverage names a page that is not in the site's menu")
    # A search for one scope finds what the search for everything counts for that kind, and a waiver result is the
    # passage the passages contract gives (same quote, same source filing).
    everything = C.ask("search", C.search_question("sales charge"))
    for scope, kind in (("names", "names_policy"), ("waivers", "waiver"), ("breakpoints", "breakpoint")):
        if C.ask("search", C.search_question("sales charge", scope))["total"] != everything["by_kind"][kind]:
            wrong.append(f"search scope {scope} does not total its own count")
    if everything["total"] != sum(everything["by_kind"].values()):
        wrong.append("search total is not the sum of its kinds")
    for r in C.ask("search", C.search_question("sales charge", "waivers", limit=5))["results"]:
        # The passages contract takes up to 100 characters of the quote to look for.
        same = [p for p in C.ask("passages", C.passages_question(q=r["quote"][:80], limit=100))["passages"]
                if p["passage_id"] == r["passage_id"]]
        if not same or (same[0]["quote"], same[0]["source"]["link"]) != (r["quote"], r["link"]):
            wrong.append(f"search result {r['passage_id']} is not the passage of the passages contract")
    # A Names rule result of the search is a row of the Names rule tab (same quote, same link), and the tab's
    # count of every row is what asking with no choice totals.
    if names["total"] != names["all_rows"]:
        wrong.append("names: asking with no choice does not total every row")
    for r in C.ask("search", C.search_question("fund", "names", limit=3))["results"]:
        same = C.ask("names", C.names_question(series_id=r["series_id"], accession=r["accession"], limit=5))["rows"]
        if not same or (same[0]["quote"], same[0]["link"]) != (r["quote"], r["link"]):
            wrong.append(f"search result {r['accession']} {r['series_id']} is not a row of the names contract")
    # The Fee changes tab: asking with no choice totals every row; a row is one fee line and went up or down, so
    # the fee lines' totals and the two directions' totals each add up to every row; and the date in the tab's top
    # bar (freshness) is the date the fee changes answer itself gives.
    def fee_total(**choice):
        return fee_totals.get(json.dumps(choice, sort_keys=True))
    if fees["total"] != fees["all_rows"] or fee_total() != fees["all_rows"]:
        wrong.append("fee changes: asking with no choice does not total every row")
    by_line = [fee_total(field=m["id"]) for m in fees["menus"]["fields"]]
    if None in by_line or sum(by_line) != fees["all_rows"]:
        wrong.append("fee changes: the fee lines do not add up to every row")
    by_way = [fee_total(direction=m["id"]) for m in fees["menus"]["directions"]]
    if None in by_way or sum(by_way) != fees["all_rows"]:
        wrong.append("fee changes: up and down do not add up to every row")
    dated = [t.get("current_through") for t in fresh["tabs"] if t["page"] == "fees.html"]
    if dated != [fees["data_through"]]:
        wrong.append(f"fee changes: the tab's date is {dated}; its own answer says {fees['data_through']}")
    # The MF to ETF tab: asking with no choice totals every fund; every fund has an ETF class and another class;
    # when one answer holds every fund, its classes are the counts the answer states; and the date in the tab's top
    # bar (freshness) is the date the answer itself gives.
    if etfs["total"] != etfs["all_funds"] or etf_totals.get("{}") != etfs["all_funds"]:
        wrong.append("mf to etf: asking with no choice does not total every fund")
    if any(not any(c["etf"] for c in f["classes"]) or all(c["etf"] for c in f["classes"]) for f in etfs["funds"]):
        wrong.append("mf to etf: a fund is shown without an ETF class and another class")
    if len(etfs["funds"]) == etfs["all_funds"] and (
            sum(len(f["classes"]) for f in etfs["funds"]) != etfs["all_classes"]
            or sum(1 for f in etfs["funds"] for c in f["classes"] if c["etf"]) != etfs["all_etf_classes"]):
        wrong.append("mf to etf: the classes shown are not the counts the answer states")
    dated = [t.get("current_through") for t in fresh["tabs"] if t["page"] == "etf.html"]
    if dated != [etfs["data_through"]]:
        wrong.append(f"mf to etf: the tab's date is {dated}; its own answer says {etfs['data_through']}")
    print(json.dumps({"api": C.API, "data_through": summary["data_through"], "questions": len(asks),
                      "site_and_mcp_differ": differ, "summary_numbers_that_are_not_the_passage_totals": wrong}, indent=1))
    return 1 if differ or wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())
