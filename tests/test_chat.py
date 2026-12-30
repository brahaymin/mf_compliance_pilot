"""The chat assistant (api/chat.py): input limits, the search tool loop, sources, and failure messages.
No model is called: a fake client stands in for the Claude API."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("api_chat", ROOT / "api" / "chat.py")
chat = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chat)
# On the site the chat reads the database through the API; these tests read the same data sets from the files
# they are built as, so no test needs the network.
chat.SOURCE = chat.D.Source(ROOT)


def test_the_chat_reads_the_database_by_default(monkeypatch):
    monkeypatch.delenv("MF_PILOT_SOURCE", raising=False)
    fresh_copy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh_copy)
    assert fresh_copy.SOURCE.base == fresh_copy.D.DATABASE == "https://mf-api-ochre.vercel.app/api/site-data/"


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
    monkeypatch.setattr(off.S, "search", lambda *a, **k: pytest.fail("the switched-off chat searched"))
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


def test_searches_then_answers_with_only_the_sources_it_cites(monkeypatch):
    hit = chat.S.search(chat.SOURCE, "AGTHX", limit=1)["results"][0]
    fake = Fake([NS(stop_reason="tool_use", content=[tool_use("AGTHX")]),
                 NS(stop_reason="end_turn", content=[text(f"See [{hit['title']}]({hit['sec_filing_url']}).")])])
    monkeypatch.setattr(chat, "_client", fake)
    status, body = chat.handle(json.dumps({"messages": [{"role": "user", "content": "AGTHX policy?"}]}).encode(), "1.2.3.4")
    assert status == 200 and body["searches"] == 1
    assert [s["url"] for s in body["sources"]] == [hit["sec_filing_url"]]
    first, second = fake.calls
    assert first["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert first["fallbacks"] == "default" and first["max_tokens"] == chat.MAX_TOKENS
    results = second["messages"][-1]["content"]
    assert results[0]["type"] == "tool_result" and results[0]["tool_use_id"] == "t1"
    assert hit["accession"] in results[0]["content"]


def test_search_rounds_are_capped(monkeypatch):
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
    for page in ["index.html", "library.html", "fees.html"]:
        assert "chat.js?v=" in (ROOT / page).read_text(encoding="utf-8")
