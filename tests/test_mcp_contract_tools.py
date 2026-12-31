"""The MCP server's Loadmap tools ask the API's contracts, the same questions the site's tabs ask, and hand the
answer back unchanged (CEO, 31 Dec: the site and the MCP stay in sync). No network here: the API is stood in for."""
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
         "get_breakpoints": "breakpoints", "loadmap_freshness": "freshness", "search_library": "search"}
NEEDS = {"search_library": {"query": "rights of accumulation"}}      # a tool that cannot be called with nothing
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


def test_the_four_loadmap_tools_are_offered():
    names = {t.name for t in asyncio.run(S.mcp.list_tools())}
    assert set(TOOLS) <= names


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
    assert len(returns) == len(TOOLS) == 6 and all(r.startswith('C.ask("') for r in returns), "each tool returns the API's answer as it is"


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


def test_a_question_the_api_refuses_reaches_the_model_as_the_apis_own_sentence(monkeypatch):
    monkeypatch.setattr(C, "fetch", lambda url, timeout=45: (400, b'{"error": "fund families are: Alger, DWS"}'))
    with pytest.raises(Exception) as e:
        call("find_waiver_passages", family="Vanguard")
    assert "fund families are: Alger, DWS" in str(e.value)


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
                "freshness": {"contract": "freshness", "tabs": [{"tab": "t", "page": href, "data_through": "2026-12-23"}
                                                                 for href in MENU]},
                # One result of each kind; a search of one kind totals 1, of everything 3.
                "search": {"contract": "search", "total": 3 if "scope=all" in url else 1,
                           "by_kind": {"names_policy": 1, "waiver": 1, "breakpoint": 1},
                           "results": [{"passage_id": 9, "quote": NINE, "link": "L"}] if "scope=waivers" in url else []},
                }[name]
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
    assert json.loads(capsys.readouterr().out)["questions"] > 15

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

    # A freshness answer that leaves a tab of the menu out: the check must fail.
    def a_tab_missing(url, nth, body):
        return {**body, "tabs": body["tabs"][1:]} if url.endswith("/freshness") else body
    monkeypatch.setattr(C, "fetch", stand_in(a_tab_missing))
    assert K.main() == 1
    assert "freshness tabs are not the site's menu" in capsys.readouterr().out
