"""The search service: one engine (mcp_server/search.py) behind the site's Search page (api/search.py) and
the MCP tool search_library. On the site it reads the database through the API; these tests read the same
data sets from the files they are built as."""
import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))
import datasets as D  # noqa: E402
import library_search as S  # noqa: E402

SRC = D.Source(ROOT)
LIB = json.loads((ROOT / "rules_library.json").read_text(encoding="utf-8"))


def test_every_word_must_match_and_both_datasets_are_searched():
    r = S.search(SRC, "rights of accumulation", limit=100)
    assert r["total_matching"] > 0 and r["by_dataset"]["library"] > 0
    for x in r["results"]:
        k = x["key"]
        row = next(y for y in LIB["rows"] if (y["accession"], y["kind"], y["quote"]) == (k["accession"], k["kind"], k["quote"]))
        text = " ".join(str(v) for v in row.values()).lower()
        assert all(w in text for w in ("rights", "accumulation"))
    assert S.search(SRC, "80% equity", limit=5)["by_dataset"]["names"] > 0


def test_phrase_ticker_ranking_and_citations():
    assert S.terms('"letter of intent" 13 months') == ["letter of intent", "13", "months"]
    r = S.search(SRC, "AGTHX", limit=50)
    assert r["results"] and all("AGTHX" in x["tickers"] for x in r["results"])
    for x in r["results"]:
        assert x["sec_filing_url"].startswith("https://www.sec.gov/") and x["accession"] and x["status"]
    best = S.search(SRC, "Growth Fund of America", limit=3)["results"][0]
    assert "growth fund of america" in best["title"].lower()


def test_dataset_filters_are_that_datasets_own():
    r = S.search(SRC, "sales charge", dataset="library", filters={"kind": "breakpoints"}, limit=100)
    assert r["total_matching"] > 0 and {x["kind"] for x in r["results"]} == {"Breakpoint"}
    with pytest.raises(D.DatasetError):
        S.search(SRC, "x", dataset="library", filters={"isin": "1"})
    with pytest.raises(D.DatasetError):
        S.search(SRC, "x", filters={"kind": "waivers"})          # filters need a dataset
    with pytest.raises(D.DatasetError):
        S.search(SRC, "   ")


def load_api():
    import importlib.util
    spec = importlib.util.spec_from_file_location("api_search", ROOT / "api" / "search.py")
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)
    return api


def test_the_site_search_reads_the_database_and_no_file(monkeypatch):
    monkeypatch.delenv("MF_PILOT_SOURCE", raising=False)
    api = load_api()
    assert api.SOURCE.base == D.DATABASE == "https://mf-api-ochre.vercel.app/api/site-data/"
    files = json.loads((ROOT / "tests" / "site_data_files.json").read_text(encoding="utf-8"))
    asked = []

    class Reply:
        def __init__(self, raw): self.raw = raw
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return self.raw

    def the_api(req, timeout=None):                       # stands in for the API: a data set by name
        assert req.full_url.startswith(D.DATABASE)
        name = req.full_url[len(D.DATABASE):]
        asked.append(name)
        return Reply((ROOT / files[name]).read_bytes())
    monkeypatch.setattr(D.urllib.request, "urlopen", the_api)
    status, body = api.answer({"q": ["rights of accumulation"], "limit": ["50"]})
    assert status == 200 and body == S.search(SRC, "rights of accumulation", limit=50)     # same answer as the files
    assert sorted(set(asked)) == ["datasets_index", "datasets_library", "datasets_names", "names_policy80",
                                  "rules_library"]


def test_search_says_so_plainly_when_the_database_cannot_be_reached(monkeypatch):
    monkeypatch.delenv("MF_PILOT_SOURCE", raising=False)
    api = load_api()

    def down(req, timeout=None):
        raise D.urllib.error.URLError("no route")
    import urllib.error  # noqa: F401
    monkeypatch.setattr(D.urllib.request, "urlopen", down)
    status, body = api.answer({"q": ["breakpoint"]})
    assert status == 503 and "database" in body["error"]


def test_api_answers_like_the_engine(monkeypatch):
    sys.path.insert(0, str(ROOT))
    monkeypatch.setenv("MF_PILOT_SOURCE", str(ROOT))
    api = load_api()
    status, body = api.answer({"q": ["letter of intent"], "dataset": ["library"], "kind": ["privileges"], "limit": ["5"]})
    assert status == 200
    assert body["results"] == S.search(SRC, "letter of intent", "library", {"kind": "privileges"}, 5)["results"]
    status, body = api.answer({"q": [""]})
    assert status == 400 and "error" in body


def test_library_rows_are_only_checked_rows_with_sec_links():
    assert LIB["rows"] and LIB["meta"]["row_count"] == len(LIB["rows"])
    for r in LIB["rows"]:
        assert r["kind"] in ("waivers", "breakpoints", "privileges")
        assert r["sec_filing_url"].startswith("https://www.sec.gov/Archives/edgar/data/")
        assert r["series_ids"] and r["accession"] and r["quote"] and r["labels"] == ["unchecked"]
        assert ("#:~:text=" in r["sec_filing_url"]) == r["exact_spot"]


def test_mcp_tool_returns_the_same_results():
    pytest.importorskip("mcp.server.mcpserver")
    os.environ["MF_PILOT_SOURCE"] = str(ROOT)
    import server
    names = {t.name for t in asyncio.run(server.mcp.list_tools())}
    assert "search_library" in names
    res = asyncio.run(server.mcp.call_tool("search_library", {"query": "breakpoint", "limit": 5}))
    sc = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
    sc = sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
    if sc is None:
        sc = json.loads(res.content[0].text)
    assert sc["results"] == S.search(SRC, "breakpoint", limit=5)["results"]
