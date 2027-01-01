"""Every tool of the MCP server asks one of the API's contracts, the same question the site's tab asks, and hands
the answer back unchanged (CEO, 31 Dec: the site and the MCP stay in sync). No network here: the API is stood in for."""
import asyncio
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("MF_PILOT_SOURCE", str(ROOT))
sys.path.insert(0, str(ROOT / "mcp_server"))

pytest.importorskip("mcp.server.mcpserver")
import contract as C  # noqa: E402
import server as S  # noqa: E402

TOOLS = {"loadmap_summary": "summary", "find_waiver_passages": "passages", "list_wording_changes": "changes",
         "get_breakpoints": "breakpoints", "loadmap_freshness": "freshness", "search_library": "search",
         "find_names_rule_rows": "names", "find_names_policy": "names", "list_names_events": "names",
         "library_coverage": "coverage", "find_fee_changes": "fee_changes", "find_etf_classes": "etf_classes"}
# a tool that cannot be called with nothing
NEEDS = {"search_library": {"query": "rights of accumulation"}, "find_names_policy": {"fund": "Federated Hermes"},
         "list_names_events": {"label": "liquidating"}}
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="node builds the addresses the site's tabs ask")


def call(name, **args):
    res = asyncio.run(S.mcp.call_tool(name, args))
    sc = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
    if sc is not None:
        return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
    return json.loads(res.content[0].text)


@pytest.fixture
def api(monkeypatch):
    """Stands in for the API: remembers every address asked and answers with something only it could have said."""
    asked = []

    def fetch(url, timeout=45):
        asked.append(url)
        return 200, json.dumps({"contract": url.split("/api/v1/")[1].split("?")[0], "said_by": "the API",
                                "nested": {"order": [3, 1, 2], "quote": "word for word \u2014 unchanged"}, "total": 41}).encode()
    monkeypatch.setattr(C, "fetch", fetch)
    return asked


def test_the_contract_tools_are_the_only_tools_offered():
    """The server offers the contract tools and nothing else. The older general tools (list_datasets,
    describe_dataset, query_dataset, get_record, get_methodology) filtered data sets themselves and also handed out
    the one-off 4 Dec sample, which is shown nowhere; they were retired on 31 Dec 2026."""
    names = {t.name for t in asyncio.run(S.mcp.list_tools())}
    assert names == set(TOOLS)
    code = (ROOT / "mcp_server" / "server.py").read_text(encoding="utf-8")
    for gone in ("import datasets", "site-data", "MF_PILOT_SOURCE", "rules_library", ".json"):
        assert gone not in code, f"server.py: {gone} is a way to data other than the contracts"


@pytest.mark.parametrize("tool, contract", sorted(TOOLS.items()))
def test_a_tool_hands_back_the_api_answer_unchanged(api, tool, contract):
    got = call(tool, **NEEDS.get(tool, {}))
    assert got == {"contract": contract, "said_by": "the API",
                   "nested": {"order": [3, 1, 2], "quote": "word for word \u2014 unchanged"}, "total": 41}
    assert len(api) == 1 and api[0].startswith(f"{C.API}/api/v1/{contract}")


def test_the_asking_code_never_looks_inside_an_answer():
    code = re.sub(r'""".*?"""', "", (ROOT / "mcp_server" / "contract.py").read_text(encoding="utf-8"), flags=re.S)
    for banned in ("sorted(", ".sort(", "len(", "sum(", "max(", "min(", '["passages"]', '["total"]', '["tables"]', '["changes"]'):
        assert banned not in code, f"contract.py: {banned} is the API's work"
    tools = (ROOT / "mcp_server" / "server.py").read_text(encoding="utf-8")
    block = tools[tools.index("# ---------------------------------------------------------------- Loadmap"):tools.index("def main()")]
    returns = re.findall(r"^    return (.+)$", block, flags=re.M)
    assert len(returns) == len(TOOLS) == 12 and all(r.startswith('C.ask("') for r in returns), "each tool returns the API's answer as it is"
    assert tools.count("@mcp.tool()") == len(TOOLS), "every tool of the server is one of these"


SAME_QUESTIONS = [
    # the choices on the site's page            the same question to the MCP tool
    ({"tab": "summary"}, ("loadmap_summary", {})),
    ({"tab": "freshness"}, ("loadmap_freshness", {})),
    ({"tab": "passages", "choice": {"when": "current"}}, ("find_waiver_passages", {})),
    ({"tab": "passages", "choice": {"when": "all", "situation": "ira", "family": "DWS", "firm": "Merrill",
                                   "charge": "waive_cdsc", "q": "  403(b) & Roth's "}, "offset": 20},
     ("find_waiver_passages", {"when": "all", "situation": "ira", "family": "DWS", "firm": "Merrill", "benefit": "waive_cdsc",
                               "q": "  403(b) & Roth's ", "offset": 20})),
    ({"tab": "passages", "choice": {"firm": "_fund"}}, ("find_waiver_passages", {"firm": "none"})),
    ({"tab": "passages", "choice": {"firm": "J.P. Morgan", "q": "caf\u00e9 \u2014 50%"}}, ("find_waiver_passages", {"firm": "J.P. Morgan", "q": "caf\u00e9 \u2014 50%"})),
    ({"tab": "changes"}, ("list_wording_changes", {})),
    ({"tab": "changes", "offset": 5}, ("list_wording_changes", {"offset": 5})),
    ({"tab": "breakpoints"}, ("get_breakpoints", {})),
    ({"tab": "breakpoints", "table": "17", "amount": " $30,000 "}, ("get_breakpoints", {"table": 17, "amount": " $30,000 "})),
    ({"tab": "breakpoints", "table": "17", "amount": ""}, ("get_breakpoints", {"table": 17})),
    ({"tab": "search", "q": " rights of accumulation "}, ("search_library", {"query": " rights of accumulation "})),
    ({"tab": "search", "q": '"letter of intent" caf\u00e9 & 80%', "scope": "breakpoints", "offset": 20},
     ("search_library", {"query": '"letter of intent" caf\u00e9 & 80%', "scope": "breakpoints", "offset": 20})),
    ({"tab": "search", "q": "DWS", "scope": "names", "limit": 5}, ("search_library", {"query": "DWS", "scope": "names", "limit": 5})),
    ({"tab": "coverage"}, ("library_coverage", {})),
    # The Fee changes tab. Its page asks 50 rows at a time, and one row when nothing is chosen.
    ({"tab": "fee_changes", "choice": {}, "limit": 1}, ("find_fee_changes", {"limit": 1})),
    ({"tab": "fee_changes", "choice": {}}, ("find_fee_changes", {})),
    ({"tab": "fee_changes", "choice": {"q": "  DGI Balanced caf\u00e9 & Co ", "field": "total", "direction": "up", "min_change": "0.25"}, "offset": 50},
     ("find_fee_changes", {"q": "  DGI Balanced caf\u00e9 & Co ", "field": "total", "direction": "up", "min_change": 0.25, "offset": 50})),
    ({"tab": "fee_changes", "choice": {"series_id": "S000071589", "accession": "0001580642-26-007191"}, "limit": 200},
     ("find_fee_changes", {"series_id": "S000071589", "accession": "0001580642-26-007191", "limit": 200})),
    # The MF to ETF tab. Its page asks ten funds on landing and 25 at a time after that.
    ({"tab": "etf_classes", "choice": {}, "limit": 10}, ("find_etf_classes", {"limit": 10})),
    ({"tab": "etf_classes", "choice": {}, "offset": 10}, ("find_etf_classes", {"offset": 10})),
    ({"tab": "etf_classes", "choice": {"q": "  Total Bond caf\u00e9 & Co "}}, ("find_etf_classes", {"q": "  Total Bond caf\u00e9 & Co "})),
    ({"tab": "etf_classes", "choice": {"ticker": "BND", "series_id": "S000002564", "cik": 794105}, "limit": 100},
     ("find_etf_classes", {"ticker": "BND", "series_id": "S000002564", "cik": 794105, "limit": 100})),
    ({"tab": "etf_classes", "choice": {"ticker": "bnd,VBTLX"}}, ("find_etf_classes", {"ticker": ["bnd", "VBTLX"]})),
    # The Names rule tab. Its page asks 100 rows at a time; the tools are told the same.
    ({"tab": "names", "choice": {}}, ("find_names_rule_rows", {"limit": 100})),
    ({"tab": "names", "choice": {"q": "  Federated Hermes ", "ticker": "fhesx, BOAT", "label": ["merger", "liquidating"],
                                 "form": "497", "role": "notice", "filed_from": "2026-10-01", "filed_to": "2026-10-31",
                                 "latest_only": True, "series_id": "S000045893"}, "offset": 100},
     ("find_names_rule_rows", {"q": "  Federated Hermes ", "ticker": "fhesx, BOAT", "label": ["merger", "liquidating"],
                               "form": "497", "role": "notice", "filed_from": "2026-10-01", "filed_to": "2026-10-31",
                               "latest_only": True, "series_id": "S000045893", "offset": 100, "limit": 100})),
    ({"tab": "names", "choice": {"q": "caf\u00e9 & S&P 500 \u2014 80%", "latest_only": True}, "limit": 25},
     ("find_names_policy", {"fund": "caf\u00e9 & S&P 500 \u2014 80%"})),
    ({"tab": "names", "choice": {"ticker": "fhesx", "series_id": "S000063461"}, "limit": 25},
     ("find_names_policy", {"ticker": "fhesx", "series_id": "S000063461", "latest_only": False})),
    ({"tab": "names", "choice": {"label": ["liquidating"], "latest_only": True}, "limit": 50},
     ("list_names_events", {"label": "liquidating"})),
    ({"tab": "names", "choice": {"label": ["policy_change_pending", "merger"], "filed_from": "2026-10-01"}, "offset": 50, "limit": 50},
     ("list_names_events", {"label": ["policy_change_pending", "merger"], "since": "2026-10-01", "latest_only": False, "offset": 50})),
]


@needs_node
def test_the_mcp_asks_the_very_address_the_sites_tab_asks(api):
    spec = importlib.util.spec_from_file_location("same_answer_check", ROOT / "scripts" / "same_answer_check.py")
    K = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(K)
    site = K.site_addresses([q for q, _ in SAME_QUESTIONS])
    for (_, (tool, args)), address in zip(SAME_QUESTIONS, site):
        api.clear()
        call(tool, **args)
        assert api == [address], (tool, args)


def test_an_mf_to_etf_question_with_nothing_chosen_is_the_tabs_own():
    """The MF to ETF tab asks 25 funds at a time from the start; several tickers go as one list."""
    assert C.etf_classes_question() == {"q": "", "ticker": None, "series_id": None, "cik": None, "offset": 0, "limit": 25}
    assert C.etf_classes_question(" bond ", ("BND", "VBTLX"), "S000002564", 794105, 25, 0) == {
        "q": "bond", "ticker": "BND,VBTLX", "series_id": "S000002564", "cik": 794105, "offset": 25, "limit": 25}


def test_a_question_the_api_refuses_reaches_the_model_as_the_apis_own_sentence(monkeypatch):
    monkeypatch.setattr(C, "fetch", lambda url, timeout=45: (400, b'{"error": "fund families are: Alger, DWS"}'))
    with pytest.raises(Exception) as e:
        call("find_waiver_passages", family="Vanguard")
    assert "fund families are: Alger, DWS" in str(e.value)


def test_a_names_question_with_nothing_to_look_for_is_refused_before_the_api_is_asked(api):
    with pytest.raises(Exception) as e:
        call("find_names_policy")
    assert "give a fund name, a series_id or a ticker" in str(e.value) and api == []
    monkeypatch_free = [call("find_names_policy", ticker="ZZZZZ")]         # a ticker no fund has is still a question
    assert monkeypatch_free[0]["contract"] == "names" and "ticker=ZZZZZ" in api[0]


def test_an_api_that_is_down_is_said_plainly(monkeypatch):
    monkeypatch.setattr(C.time, "sleep", lambda s: None)
    monkeypatch.setattr(C, "fetch", lambda url, timeout=45: (502, b"{}"))
    with pytest.raises(Exception) as e:
        call("loadmap_summary")
    assert "did not answer" in str(e.value)


def test_a_waking_api_is_asked_again_with_the_same_waits_the_page_uses(monkeypatch):
    """After a quiet spell the API needs 8 to 12 seconds; the page and the MCP both wait 1, 3 and 6 seconds."""
    waited, answers = [], iter([(502, b"{}"), (0, b""), (502, b"{}"), (200, b'{"contract": "summary", "ok": 1}')])
    monkeypatch.setattr(C.time, "sleep", waited.append)
    monkeypatch.setattr(C, "fetch", lambda url, timeout=45: next(answers))
    assert call("loadmap_summary") == {"contract": "summary", "ok": 1}
    assert waited == [1, 3, 6] == list(C.WAITS)
    js = (ROOT / "loadmap_api.js").read_text(encoding="utf-8")
    assert "var WAITS = [1000, 3000, 6000];" in js


# ------------------------------------------------------------ the hourly same-answer check itself

sys.path.insert(0, str(ROOT / "scripts"))
import site_chrome  # noqa: E402
MENU = [href for href, _, _ in site_chrome.LINKS]

NINE = "the words of passage nine, " * 6          # longer than the 80 characters the check looks a passage up by


def stand_in(alter=None):
    """An API for the check: consistent answers, with `alter(url, nth time asked)` able to change one."""
    seen = {}
    tally = {"current_passages": 7, "all_passages": 7}
    summary = {"contract": "summary", "data_through": "2026-11-24", "counts": {**tally, "filings_linked": 3, "changes": 2},
               "families": [{"family": "DWS", **tally}], "situations": [{"situation": "ira", "label": "IRAs", **tally}],
               "firms": [{"firm": "Merrill", **tally}], "fund_own": tally, "charges": [{"benefit": "waive_cdsc", "label": "CDSC", **tally}]}

    def fetch(url, timeout=45):
        seen[url] = seen.get(url, 0) + 1
        name = url.split("/api/v1/")[1].split("?")[0]
        body = {"summary": summary, "passages": {"contract": "passages", "total": 7, "passages": [{"quote": url}]},
                "changes": {"contract": "changes", "total": 2, "changes": []},
                "breakpoints": {"contract": "breakpoints", "tables": [{"table_id": 17, "rows": []}]},
                "freshness": {"contract": "freshness", "library": {"newest_filing": None, "filings": None},
                              "tabs": [{"tab": "t", "page": href, "data_through": "2026-12-23",
                                        "current_through": "2026-12-30" if href in ("fees.html", "etf.html") else "2026-12-23"} for href in MENU]},
                # Two funds with an ETF class each: five share classes, two of them ETF classes.
                "etf_classes": {"contract": "etf_classes", "data_through": "2026-12-30", "all_funds": 2, "all_classes": 5,
                                "all_etf_classes": 2, "total": 0 if "zzzz" in url else 2,
                                "funds": [{"fund_name": "Example Bond Fund", "series_id": "S000000003", "cik": 3, "said_at": url,
                                           "classes": [{"etf": True, "ticker": "EXBD"}, {"etf": False, "ticker": "EXBAX"},
                                                       {"etf": False, "ticker": None}]},
                                          {"fund_name": "Example Stock Fund", "series_id": "S000000004", "cik": 3,
                                           "classes": [{"etf": True, "ticker": None}, {"etf": False, "ticker": "EXSAX"}]}]},
                # Six fee changes: four on the total line and two on the net line, five up and one down.
                "fee_changes": {"contract": "fee_changes", "data_through": "2026-12-30", "all_rows": 6,
                                "total": (3 if "field=" in url and "direction=" in url else 4 if "field=total" in url
                                          else 2 if "field=net" in url else 5 if "direction=up" in url
                                          else 1 if "direction=down" in url else 6),
                                "menus": {"fields": [{"id": "total"}, {"id": "net"}], "directions": [{"id": "up"}, {"id": "down"}]},
                                "rows": [{"fund_name": "Example Fund", "series_id": "S000000002", "said_at": url,
                                          "new_filing": {"accession": "0000000002-26-000002"},
                                          "old_filing": {"accession": "0000000002-25-000001"}}]},
                # One result of each kind; a search of one kind totals 1, of everything 3.
                "search": {"contract": "search", "total": 3 if "scope=all" in url else 1,
                           "by_kind": {"names_policy": 1, "waiver": 1, "breakpoint": 1},
                           "results": [{"passage_id": 9, "quote": NINE, "link": "L"}] if "scope=waivers" in url else []},
                # The Coverage tab's numbers: the same as the other answers of this stand-in give.
                "coverage": {"contract": "coverage", "library": {"newest_filing": None, "filings": None},
                             "shown": [{"kind": "waiver", "page": MENU[0], "count": 7, "current": 7},
                                       {"kind": "change", "page": MENU[0], "count": 2, "current": None},
                                       {"kind": "sales_charge_table", "page": MENU[0], "count": 1, "current": None},
                                       {"kind": "breakpoint", "page": MENU[0], "count": 3, "current": 1},
                                       {"kind": "names_policy", "page": MENU[0], "count": 4, "current": None}]},
                # Every names question totals 4 of 4 rows; the row a Names search result must be is asked for by
                # its accession number.
                "names": {"contract": "names", "data_through": "2026-12-30", "total": 4, "all_rows": 4,
                          "menus": {"labels": [{"id": "liquidating"}, {"id": "merger"}], "forms": ["485BPOS", "497"],
                                    "roles": [{"id": "policy"}, {"id": "notice"}]},
                          "rows": [{"series_id": "S000000001", "accession": "0000000001-26-000001", "tickers": ["AAAAX", "BBBBX"],
                                    "quote": "invests at least 80%" if "accession=" in url else url, "link": "N"}]},
                }[name]
        if name == "search" and "scope=names" in url and "q=fund" in url:      # one Names rule result of the search
            body = {**body, "results": [{"series_id": "S000000001", "accession": "0000000001-26-000001",
                                         "quote": "invests at least 80%", "link": "N"}]}
        if name == "passages" and "passage%20nine" in url:       # the passage a waiver search result must be
            body = {**body, "passages": [{"passage_id": 9, "quote": NINE, "source": {"link": "L"}}]}
        return 200, json.dumps(alter(url, seen[url], body) if alter else body).encode()
    return fetch


@needs_node
def test_the_same_answer_check_passes_when_both_routes_agree_and_fails_on_any_difference(monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("same_answer_check", ROOT / "scripts" / "same_answer_check.py")
    K = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(K)
    monkeypatch.setattr(C, "fetch", stand_in())
    assert K.main() == 0
    assert json.loads(capsys.readouterr().out)["questions"] > 30

    # One word of one answer differs between the two routes: the check must fail and name the question.
    def one_word(url, nth, body):
        return {**body, "passages": [{"quote": "altered"}]} if "firm=Merrill" in url and nth == 2 else body
    monkeypatch.setattr(C, "fetch", stand_in(one_word))
    assert K.main() == 1
    report = json.loads(capsys.readouterr().out)
    assert [d["question"]["choice"] for d in report["site_and_mcp_differ"]] == [{"firm": "Merrill"}]

    # A summary number that is not the total the passages contract gives: the check must fail.
    def wrong_count(url, nth, body):
        return {**body, "total": 6} if "situation=ira" in url else body
    monkeypatch.setattr(C, "fetch", stand_in(wrong_count))
    assert K.main() == 1
    assert json.loads(capsys.readouterr().out)["summary_numbers_that_are_not_the_passage_totals"] == ["situation ira"]

    # A fee change answered differently on the two routes: the check must fail and name the question.
    def fee_differs(url, nth, body):
        return {**body, "rows": []} if "/fee_changes?" in url and "min_change=0.25" in url and nth == 2 else body
    monkeypatch.setattr(C, "fetch", stand_in(fee_differs))
    assert K.main() == 1
    assert [d["question"]["choice"] for d in json.loads(capsys.readouterr().out)["site_and_mcp_differ"]] == [{"min_change": "0.25"}]

    # Fee lines that do not add up to every row, and directions that do not: the check must fail and say which.
    def lines_miscount(url, nth, body):
        return {**body, "total": 3} if "/fee_changes?" in url and "field=net" in url and "direction=" not in url and "q=" not in url else body
    monkeypatch.setattr(C, "fetch", stand_in(lines_miscount))
    assert K.main() == 1
    assert json.loads(capsys.readouterr().out)["summary_numbers_that_are_not_the_passage_totals"] == ["fee changes: the fee lines do not add up to every row"]

    def ways_miscount(url, nth, body):
        return {**body, "total": 2} if "/fee_changes?" in url and "direction=down" in url and "field=" not in url else body
    monkeypatch.setattr(C, "fetch", stand_in(ways_miscount))
    assert K.main() == 1
    assert json.loads(capsys.readouterr().out)["summary_numbers_that_are_not_the_passage_totals"] == ["fee changes: up and down do not add up to every row"]

    # The date in the tab's top bar is not the date the fee changes answer gives: the check must fail.
    def another_day(url, nth, body):
        return {**body, "data_through": "2026-12-29"} if "/fee_changes?" in url else body
    monkeypatch.setattr(C, "fetch", stand_in(another_day))
    assert K.main() == 1
    assert "fee changes: the tab's date is ['2026-12-30']; its own answer says 2026-12-29" in capsys.readouterr().out

    # No choice that does not total every row: the check must fail.
    def short_total(url, nth, body):
        return {**body, "total": 5} if url.endswith("/fee_changes?offset=0&limit=1") else body
    monkeypatch.setattr(C, "fetch", stand_in(short_total))
    assert K.main() == 1
    assert "fee changes: asking with no choice does not total every row" in capsys.readouterr().out

    # An MF to ETF question answered differently on the two routes: the check must fail and name the question.
    def etf_differs(url, nth, body):
        return {**body, "funds": []} if "/etf_classes?" in url and "ticker=EXBD" in url and nth == 2 else body
    monkeypatch.setattr(C, "fetch", stand_in(etf_differs))
    assert K.main() == 1
    assert [d["question"]["choice"] for d in json.loads(capsys.readouterr().out)["site_and_mcp_differ"]] == [{"ticker": "EXBD"}]

    # No choice that does not total every fund: the check must fail.
    def short_funds(url, nth, body):
        return {**body, "total": 1} if url.endswith("/etf_classes?offset=0&limit=10") else body
    monkeypatch.setattr(C, "fetch", stand_in(short_funds))
    assert K.main() == 1
    assert "mf to etf: asking with no choice does not total every fund" in capsys.readouterr().out

    # A fund shown with no ETF class, or with nothing but ETF classes: the check must fail.
    for only in (False, True):
        def one_kind(url, nth, body, only=only):
            if "/etf_classes?" not in url:
                return body
            return {**body, "funds": [{**f, "classes": [{**c, "etf": only} for c in f["classes"]]} for f in body["funds"]],
                    "all_etf_classes": 5 if only else 0}
        monkeypatch.setattr(C, "fetch", stand_in(one_kind))
        assert K.main() == 1
        assert json.loads(capsys.readouterr().out)["summary_numbers_that_are_not_the_passage_totals"] == [
            "mf to etf: a fund is shown without an ETF class and another class"]

    # Classes that are not the counts the answer states: the check must fail.
    for miscount in ({"all_classes": 6}, {"all_etf_classes": 3}):
        def counts(url, nth, body, miscount=miscount):
            return {**body, **miscount} if "/etf_classes?" in url else body
        monkeypatch.setattr(C, "fetch", stand_in(counts))
        assert K.main() == 1
        assert json.loads(capsys.readouterr().out)["summary_numbers_that_are_not_the_passage_totals"] == [
            "mf to etf: the classes shown are not the counts the answer states"]

    # The date in the tab's top bar is not the date the MF to ETF answer gives: the check must fail.
    def etf_another_day(url, nth, body):
        return {**body, "data_through": "2026-12-29"} if "/etf_classes?" in url else body
    monkeypatch.setattr(C, "fetch", stand_in(etf_another_day))
    assert K.main() == 1
    assert "mf to etf: the tab's date is ['2026-12-30']; its own answer says 2026-12-29" in capsys.readouterr().out

    # A search answered differently on the two routes: the check must fail and name the question.
    def search_differs(url, nth, body):
        return {**body, "total": 99} if "/search?" in url and "zzzz" in url and nth == 2 else body
    monkeypatch.setattr(C, "fetch", stand_in(search_differs))
    assert K.main() == 1
    assert [d["question"]["q"] for d in json.loads(capsys.readouterr().out)["site_and_mcp_differ"]] == ["zzzz not in any filing"]

    # A search of one kind that does not total what the search of everything counts for it: the check must fail.
    def scope_miscounts(url, nth, body):
        return {**body, "total": 2} if "/search?" in url and "sales%20charge" in url and "scope=names" in url else body
    monkeypatch.setattr(C, "fetch", stand_in(scope_miscounts))
    assert K.main() == 1
    assert "search scope names does not total its own count" in capsys.readouterr().out

    # A waiver search result that is not the passage the passages contract gives: the check must fail.
    def not_the_passage(url, nth, body):
        return {**body, "passages": [{"passage_id": 9, "quote": "other words", "source": {"link": "L"}}]} if "passage%20nine" in url else body
    monkeypatch.setattr(C, "fetch", stand_in(not_the_passage))
    assert K.main() == 1
    assert "search result 9 is not the passage of the passages contract" in capsys.readouterr().out

    # A Names rule answer that differs between the two routes: the check must fail and name the question.
    def names_differ(url, nth, body):
        return {**body, "total": 5} if "/names?" in url and "form=497" in url and "label=" not in url and nth == 2 else body
    monkeypatch.setattr(C, "fetch", stand_in(names_differ))
    assert K.main() == 1
    assert [d["question"] for d in json.loads(capsys.readouterr().out)["site_and_mcp_differ"]] == [
        {"tab": "names", "choice": {"form": "497"}, "limit": 20}]

    # A Names rule result of the search that is not a row of the names contract: the check must fail.
    def not_the_row(url, nth, body):
        return {**body, "rows": [{**body["rows"][0], "quote": "other words"}]} if "/names?" in url and "accession=" in url else body
    monkeypatch.setattr(C, "fetch", stand_in(not_the_row))
    assert K.main() == 1
    assert "is not a row of the names contract" in capsys.readouterr().out

    # Asking the Names rule tab with no choice must total every row.
    def not_every_row(url, nth, body):
        return {**body, "all_rows": 9} if "/names?" in url else body
    monkeypatch.setattr(C, "fetch", stand_in(not_every_row))
    assert K.main() == 1
    assert "names: asking with no choice does not total every row" in capsys.readouterr().out

    # A Coverage answer whose count is not the count of the tab that shows the thing: the check must fail.
    def coverage_off(url, nth, body):
        return {**body, "shown": [{**x, "count": 5} if x["kind"] == "names_policy" else x for x in body["shown"]]} if url.endswith("/coverage") else body
    monkeypatch.setattr(C, "fetch", stand_in(coverage_off))
    assert K.main() == 1
    assert "coverage says 5 Names rule rows; the tab that shows them says 4" in capsys.readouterr().out

    # A freshness answer that leaves a tab of the menu out: the check must fail.
    def a_tab_missing(url, nth, body):
        return {**body, "tabs": body["tabs"][1:]} if url.endswith("/freshness") else body
    monkeypatch.setattr(C, "fetch", stand_in(a_tab_missing))
    assert K.main() == 1
    assert "freshness tabs are not the site's menu" in capsys.readouterr().out
