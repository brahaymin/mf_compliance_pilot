"""The chat assistant (api/chat.py): input limits, the search tool loop, sources, and failure messages.
No model is called: a fake client stands in for the Claude API. Nothing is fetched either: a stand-in answers for
the API's "search" contract, which is the only place the chat gets a search answer from."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("api_chat", ROOT / "api" / "chat.py")
chat = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chat)

LONG = "Class A shares may be purchased at net asset value by " + "certain persons, " * 100
HITS = [{"kind": "names_policy", "kind_label": "80% name policy", "title": "The Growth Fund of America",
         "quote": "The fund invests at least 80% of its assets in growth companies.", "trust": "GROWTH FUND OF AMERICA",
         "firm": None, "share_classes": None, "tickers": ["AGTHX", "A2", "A3", "A4", "A5", "A6", "A7", "A8"],
         "form_type": "485BPOS", "filing_date": "2026-10-30", "accession": "0000051931-26-001234",
         "link": "https://www.sec.gov/Archives/edgar/data/44201/000005193126001234/gfa.htm#:~:text=The%20fund", "score": 9},
        {"kind": "waiver", "kind_label": "Sales-charge waiver", "title": "DWS: the fund's own terms", "quote": LONG,
         "trust": "DEUTSCHE DWS INVESTMENT TRUST", "firm": None, "share_classes": "Class A", "tickers": [],
         "form_type": "497", "filing_date": "2026-11-24", "accession": "0000088053-26-001111",
         "link": "https://www.sec.gov/Archives/edgar/data/88053/000008805326001111/dws.htm#:~:text=Class%20A", "score": 5}]


@pytest.fixture
def api(monkeypatch):
    """Stands in for the API: records each address asked and answers the search contract."""
    asked = []

    def fetch(url, timeout=45):
        asked.append(url)
        body = {"contract": "search", "version": "1.0", "data_through": "2026-12-28", "total": len(HITS),
                "by_kind": {"names_policy": 1, "waiver": 1, "breakpoint": 0}, "offset": 0, "limit": 8, "results": HITS}
        return 200, json.dumps(body).encode()
    monkeypatch.setattr(chat.C, "fetch", fetch)
    return asked


def test_the_chat_asks_the_search_contract_and_works_nothing_out_itself(api):
    """One answer everywhere: the chat's search is the API's "search" answer, the one the Search tab and the MCP
    tool get. The chat only trims it for the model (a long quote is cut, and marked as cut)."""
    text, rows = chat.run_search({"query": "growth", "scope": "waivers", "when": "all"})
    assert api == [chat.C.address("search", chat.C.search_question("growth", "waivers", "all", 0, 8))]
    sent = json.loads(text)
    assert sent["total"] == 2 and sent["by_kind"] == {"names_policy": 1, "waiver": 1, "breakpoint": 0}
    assert sent["data_through"] == "2026-12-28"
    first, second = sent["results"]
    assert first["quote"] == HITS[0]["quote"] and first["quote_cut"] is False          # word for word
    assert first["link"] == HITS[0]["link"] and first["accession"] == HITS[0]["accession"]
    assert first["kind"] == "80% name policy" and first["form"] == "485BPOS" and len(first["tickers"]) == 6
    assert second["quote"] == LONG[:chat.QUOTE_CHARS] and second["quote_cut"] is True
    src = (ROOT / "api" / "chat.py").read_text(encoding="utf-8")
    assert "library_search" not in src and "datasets" not in src and "MF_PILOT_SOURCE" not in src
    assert 'C.ask("search", C.search_question(' in src


def test_a_search_the_api_refuses_reaches_the_model_as_the_apis_own_sentence(monkeypatch):
    monkeypatch.setattr(chat.C, "fetch", lambda url, timeout=45: (400, b'{"error": "type up to 100 characters"}'))
    text, rows = chat.run_search({"query": "x" * 150})
    assert json.loads(text) == {"error": "type up to 100 characters"} and rows == []


def test_the_chat_goes_by_the_sites_name_and_says_what_it_covers():
    assert "Loadmap" in chat.SYSTEM and "MF Feedback Pilot" not in chat.SYSTEM
    assert "DWS and Alger" in chat.SYSTEM and "not every passage has been checked by a person" in chat.SYSTEM
    assert "Never fill gaps from memory" in chat.SYSTEM and "never reword a quote" in chat.SYSTEM


class Fake:
    """Answers with the scripted responses in order and records each request."""
    def __init__(self, script):
        self.script, self.calls = list(script), []
        self.beta = NS(messages=NS(create=self.create))

    def create(self, **kw):
        self.calls.append(kw)
        return self.script.pop(0)


def tool_use(query, i="t1", **extra):
    return NS(type="tool_use", id=i, name="search_library", input={"query": query, **extra})


def text(t):
    return NS(type="text", text=t)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    chat._hits.clear()
    monkeypatch.setattr(chat, "_client", None)
    # The chat is switched off on the site (below). The tests of how it answers run with the switch on, so the
    # logic is still checked for the day it is switched back on.
    monkeypatch.setattr(chat, "ENABLED", True)
    yield


def test_the_chat_is_switched_off_and_calls_no_model(monkeypatch):
    """CEO, 30 Dec 2026: the chat is disabled; the page shows it as "In the works!"."""
    monkeypatch.delenv("MF_CHAT_ENABLED", raising=False)
    off = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(off)
    assert off.ENABLED is False                                   # off unless the server is told otherwise
    monkeypatch.setattr(off, "_client", Fake([]))                 # any call to the model would fail the test
    monkeypatch.setattr(off.C, "fetch", lambda *a, **k: pytest.fail("the switched-off chat searched"))
    status, body = off.handle(json.dumps({"messages": [{"role": "user", "content": "AGTHX policy?"}]}).encode(), "1.2.3.4")
    assert status == 503 and body["in_the_works"] is True and body["error"].startswith("In the works!")
    assert off._client.calls == []


def test_the_page_shows_the_chat_as_in_the_works_and_never_calls_the_service():
    js = (ROOT / "chat.js").read_text(encoding="utf-8")
    assert "var IN_THE_WORKS = true;" in js and '"In the works!"' in js
    off = js.index("if (IN_THE_WORKS) {\n    document.body.appendChild(fab);")
    assert js.index("return;", off) < js.index('fetch("api/chat", { headers', off)       # shown, then stop: no request
    assert "if (!q || busy || IN_THE_WORKS) return;" in js                                 # nothing can be asked
    assert "input.disabled = true; send.disabled = true;" in js


def test_searches_then_answers_with_only_the_sources_it_cites(monkeypatch, api):
    hit = HITS[0]
    fake = Fake([NS(stop_reason="tool_use", content=[tool_use("AGTHX")]),
                 NS(stop_reason="end_turn", content=[text(f"See [{hit['title']}]({hit['link']}).")])])
    monkeypatch.setattr(chat, "_client", fake)
    status, body = chat.handle(json.dumps({"messages": [{"role": "user", "content": "AGTHX policy?"}]}).encode(), "1.2.3.4")
    assert status == 200 and body["searches"] == 1
    assert [s["url"] for s in body["sources"]] == [hit["link"]]                    # the other result was not cited
    assert body["sources"][0]["form"] == "485BPOS" and body["sources"][0]["filing_date"] == "2026-10-30"
    first, second = fake.calls
    assert first["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert first["fallbacks"] == "default" and first["max_tokens"] == chat.MAX_TOKENS
    results = second["messages"][-1]["content"]
    assert results[0]["type"] == "tool_result" and results[0]["tool_use_id"] == "t1"
    assert hit["accession"] in results[0]["content"]


def test_search_rounds_are_capped(monkeypatch, api):
    script = [NS(stop_reason="tool_use", content=[tool_use("x", f"t{i}")]) for i in range(chat.MAX_SEARCHES + 1)]
    monkeypatch.setattr(chat, "_client", Fake(script))
    status, body = chat.handle(json.dumps({"messages": [{"role": "user", "content": "q"}]}).encode(), "a")
    assert status == 200 and body["searches"] == chat.MAX_SEARCHES + 1 and "narrower" in body["answer"]


def test_input_is_checked_and_trimmed():
    with pytest.raises(chat.ChatError):
        chat.clean_messages([])
    with pytest.raises(chat.ChatError):
        chat.clean_messages([{"role": "system", "content": "x"}])
    with pytest.raises(chat.ChatError):
        chat.clean_messages([{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}])
    msgs = [{"role": r, "content": "y" * 5000} for r in ["assistant"] + ["user", "assistant"] * 10 + ["user"]]
    out = chat.clean_messages(msgs)
    assert out[0]["role"] == "user" and out[-1]["role"] == "user"
    assert len(out) <= chat.MAX_TURNS and all(len(m["content"]) == chat.MAX_CHARS for m in out)


def test_rate_limit_and_missing_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    status, body = chat.handle(b'{"messages": [{"role": "user", "content": "hi"}]}', "b")
    assert status == 503 and "not set up" in body["error"]
    n, _ = chat.RATE
    assert all(chat.rate_ok("c", 1000.0 + i) for i in range(n))
    assert not chat.rate_ok("c", 1000.0 + n)
    assert chat.rate_ok("c", 1000.0 + chat.RATE[1] + 1)


def test_refusal_and_errors_give_plain_messages(monkeypatch):
    monkeypatch.setattr(chat, "_client", Fake([NS(stop_reason="refusal", content=[])]))
    status, body = chat.handle(b'{"messages": [{"role": "user", "content": "q"}]}', "d")
    assert status == 200 and "can't help" in body["answer"]
    class Boom(Exception):
        pass
    Boom.__name__ = "RateLimitError"
    def boom(**kw):
        raise Boom("secret detail")
    monkeypatch.setattr(chat, "_client", NS(beta=NS(messages=NS(create=boom))))
    status, body = chat.handle(b'{"messages": [{"role": "user", "content": "q"}]}', "e")
    assert status == 503 and "secret" not in json.dumps(body)
    assert chat.handle(b"not json", "f")[0] == 400


def test_tool_schema_and_every_page_loads_the_chat():
    t = chat.TOOLS[0]
    assert t["name"] == "search_library" and t["input_schema"]["additionalProperties"] is False
    assert t["input_schema"]["properties"]["scope"]["enum"] == ["names", "waivers", "breakpoints"]
    for page in ["index.html", "library.html", "fees.html"]:
        assert "chat.js?v=" in (ROOT / page).read_text(encoding="utf-8")
