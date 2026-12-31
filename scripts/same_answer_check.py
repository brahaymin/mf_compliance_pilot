#!/usr/bin/env python3
"""Same answer, whoever asks: the website's route and the MCP server, asked the same questions, must agree.

For each question:
  the site's route   node runs loadmap_api.js (the very script the tabs load) to build the address a tab asks
                     for those choices; that address is fetched.
  the MCP's route    the MCP tool is called through the MCP layer, as Claude would call it.
The two answers must be identical in every field. The questions are every choice the live summary offers (each
fund family, situation, firm, charge), some combinations, every sales charge table with an amount, the
wording changes and searches of every kind. The summary's numbers must also equal the totals the passages contract gives.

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
  if (a.tab === "passages") return L.address(base, "passages", L.passagesQuestion(a.choice, a.offset, a.limit));
  if (a.tab === "changes") return L.address(base, "changes", L.changesQuestion(a.offset, a.limit));
  if (a.tab === "search") return L.address(base, "search", L.searchQuestion(a.q, a.scope, a.offset, a.limit));
  return L.address(base, "breakpoints", a.table ? L.breakpointsQuestion(a.table, a.amount) : undefined);
})));
"""


def site_addresses(asks: list[dict]) -> list[str]:
    """The addresses the site's tabs ask for these choices, built by the site's own script."""
    out = subprocess.run(["node", "-e", NODE, str(ROOT / "loadmap_api.js"), C.API], input=json.dumps(asks),
                         capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def site_answer(url: str) -> dict:
    status, body = C.fetch(url)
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
        "passages": ("find_waiver_passages", {
            "when": c.get("when", "current"), "situation": c.get("situation"), "family": c.get("family"),
            "firm": C.FUND_OWN if c.get("firm") == "_fund" else c.get("firm"), "benefit": c.get("charge"),
            "q": c.get("q"), "offset": ask.get("offset", 0), "limit": ask.get("limit", 10)}),
        "changes": ("list_wording_changes", {"offset": ask.get("offset", 0), "limit": ask.get("limit", 5)}),
        "breakpoints": ("get_breakpoints", {"table": ask.get("table"), "amount": ask.get("amount")}),
        "search": ("search_library", {"query": ask.get("q"), "scope": ask.get("scope") or "all",
                                      "offset": ask.get("offset", 0), "limit": ask.get("limit", 20)}),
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


def questions(summary: dict, tables: list[dict]) -> list[dict]:
    asks: list[dict] = [{"tab": "summary"}, {"tab": "freshness"}, {"tab": "passages", "choice": {"when": "current"}},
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
    asks = questions(summary, tables)
    urls = site_addresses(asks)
    differ, totals = [], {}
    for ask, url in zip(asks, urls):
        site, mcp = site_answer(url), mcp_answer(S, ask)
        if site["status"] != 200 or site != mcp:
            differ.append({"question": ask, "site_address": url, "site_status": site["status"], "mcp_status": mcp["status"]})
        elif ask["tab"] == "passages" and not ask.get("offset"):
            totals[json.dumps(ask.get("choice"), sort_keys=True)] = site["answer"]["total"]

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
    print(json.dumps({"api": C.API, "data_through": summary["data_through"], "questions": len(asks),
                      "site_and_mcp_differ": differ, "summary_numbers_that_are_not_the_passage_totals": wrong}, indent=1))
    return 1 if differ or wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())
