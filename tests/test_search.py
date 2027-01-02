"""Search. Since 31 Dec 2026 the Search tab, the MCP tool search_library and the site's older address api/search.py
all ask the API's "search" contract and show its answer unchanged (the answers themselves are locked in the API's
own tests). The older search engine and the 4 Dec 2026 sample it searched were removed on 2 Jan 2027 (CEO approved;
open list L35, L43); nothing on the site or in the MCP used them."""
import asyncio
import json
import os
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))


def load_api():
    import importlib.util
    spec = importlib.util.spec_from_file_location("api_search", ROOT / "api" / "search.py")
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)
    return api


def test_the_sites_older_search_address_hands_back_the_contract_answer_unchanged(monkeypatch):
    """api/search.py works nothing out: it asks the API's "search" contract the way the Search tab does and returns
    what comes back."""
    api = load_api()
    asked = []

    def fetch(url, timeout=45):
        asked.append(url)
        return 200, json.dumps({"contract": "search", "said_by": "the API", "results": [{"quote": "word for word"}], "total": 41}).encode()
    monkeypatch.setattr(api.C, "fetch", fetch)
    status, body = api.answer({"q": ["  rights of accumulation "], "scope": ["breakpoints"], "offset": ["20"]})
    assert status == 200 and body == {"contract": "search", "said_by": "the API", "results": [{"quote": "word for word"}], "total": 41}
    assert asked == [api.C.address("search", {"q": "rights of accumulation", "scope": "breakpoints", "when": "current",
                                              "offset": 20, "limit": 20})]
    code = (ROOT / "api" / "search.py").read_text(encoding="utf-8")
    for banned in ("library_search", "datasets", "sorted(", ".sort(", "len(", '["results"]', '["total"]'):
        assert banned not in code.split('"""', 2)[2], f"api/search.py: {banned} is the API's work"


def test_search_says_so_plainly_when_the_api_cannot_be_reached_or_refuses(monkeypatch):
    api = load_api()
    monkeypatch.setattr(api.C.time, "sleep", lambda s: None)
    monkeypatch.setattr(api.C, "fetch", lambda url, timeout=45: (502, b"{}"))
    status, body = api.answer({"q": ["breakpoint"]})
    assert status == 503 and "did not answer" in body["error"]
    monkeypatch.setattr(api.C, "fetch", lambda url, timeout=45: (400, b'{"error": "type at least one word to search for (up to 200 characters)"}'))
    status, body = api.answer({"q": [""]})
    assert status == 400 and "at least one word" in body["error"]
    status, body = api.answer({"q": ["x"], "limit": ["many"]})
    assert status == 400 and "whole numbers" in body["error"]


def test_the_search_page_only_asks_the_contract_and_shows_what_comes_back():
    js = re.sub(r"/\*.*?\*/", "", (ROOT / "library.js").read_text(encoding="utf-8"), flags=re.S)
    js = re.sub(r"^\s*//.*$", "", js, flags=re.M)
    assert js.count('LOADMAP.ask("search", window.LOADMAP.searchQuestion(') == 1
    for banned in ("fetch(", "api/search", ".json", ".sort(", ".reduce(", "Math.max", "new Date"):
        assert banned not in js, f"library.js: {banned} is the API's work"
    assert js.count(".filter(") == 2            # both only drop empty pieces of a line of text it is laying out
    html = (ROOT / "library.html").read_text(encoding="utf-8")
    assert html.index('src="loadmap_api.js') < html.index('src="library.js')
    scopes = re.findall(r'class="chip" data-scope="([^"]*)"', html)
    assert scopes == ["", "names", "waivers", "breakpoints"]           # the contract's scopes ("" = all)
    node = __import__("shutil").which("node")
    if node:
        out = __import__("subprocess").run(
            [node, "-e", "const L=require(process.argv[1]);console.log(JSON.stringify(L.searchQuestion(' a b ','',0,20)))",
             str(ROOT / "loadmap_api.js")], capture_output=True, text=True, check=True).stdout
        sys.path.insert(0, str(ROOT / "mcp_server"))
        import contract as C
        assert json.loads(out) == C.search_question(" a b ")


def test_mcp_tool_and_the_older_address_give_the_one_answer(monkeypatch):
    pytest.importorskip("mcp.server.mcpserver")
    import server
    api = load_api()
    asked = []

    def fetch(url, timeout=45):
        asked.append(url)
        return 200, json.dumps({"contract": "search", "asked": url, "total": 3}).encode()
    monkeypatch.setattr(server.C, "fetch", fetch)
    monkeypatch.setattr(api.C, "fetch", fetch)
    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert "search_library" in names
    res = asyncio.run(server.mcp.call_tool("search_library", {"query": "breakpoint", "limit": 5}))
    sc = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
    sc = sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
    if sc is None:
        sc = json.loads(res.content[0].text)
    status, body = api.answer({"q": ["breakpoint"], "limit": ["5"]})
    assert status == 200 and sc == body and asked[0] == asked[1]
