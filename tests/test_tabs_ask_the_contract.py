"""Loadmap's four tabs ask the API's contracts and show what comes back (CEO, 31 Dec: the website and the MCP stay in
sync and derive the right answers). The tabs' scripts may draw; they may not filter, count, name, order or date."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TABS = ("waivers.js", "breakpoints.js")


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def code(name: str) -> str:
    """The script without its comments."""
    return re.sub(r"(?m)^\s*//.*$|(?<=[;{}\s])//[^\n]*$", "", read(name))


def test_the_page_loads_the_one_way_to_ask_before_the_tabs():
    html = read("waivers.html")
    order = [html.index(f'<script src="{name}?') for name in ("loadmap_api.js",) + TABS]
    assert order == sorted(order)


@pytest.mark.parametrize("name", TABS)
def test_a_tab_reaches_the_database_only_through_the_contracts(name):
    js = code(name)
    assert "LOADMAP.ask(" in js
    for banned in ("fetch(", "XMLHttpRequest", "/api/", "vercel.app", "MF_DATA", ".json"):
        assert banned not in js, f"{name} must ask through loadmap_api.js, not {banned}"


@pytest.mark.parametrize("name", TABS)
def test_a_tab_works_nothing_out_itself(name):
    js = code(name)
    # No ordering, no picking rows out, no totals of its own, no names of families or firms, no date arithmetic.
    for banned in (".sort(", ".reduce(", ".some(", ".every(", ".find(", "new Date", "Date.", "RegExp", ".test(", ".match("):
        assert banned not in js, f"{name}: {banned} is the API's work (engine/loadmap.py)"
    for word in ("alger", "dws", "merrill", "ameriprise", "morgan"):
        assert word not in js.lower(), f"{name} names {word}; names come from the API"
    filters = re.findall(r"\.filter\(([^)]*)\)", js)
    assert all(f == "Boolean" for f in filters), "a tab may drop empty labels, nothing else"
    assert ">= r.low" not in js and "r.high" not in js, "which row holds an amount is the API's answer (holds_amount)"


def test_every_number_on_the_page_is_a_field_of_an_answer():
    js = code("waivers.js")
    for field in ("summary.counts.current_passages", "summary.counts.all_passages", "summary.counts.filings_linked",
                  "summary.counts.changes", "summary.data_through", "f.current_passages", "d.total"):
        assert field in js
    assert ".length.toLocaleString" not in js, "a count comes from the API, not from counting what was loaded"


def test_the_asking_script_only_asks_the_contracts():
    js = code("loadmap_api.js")
    assert '"/api/v1/"' in js and js.count("/api/") == 1
    assert 'DEFAULT = "https://mf-api-ochre.vercel.app"' in js


@pytest.mark.skipif(not shutil.which("node"), reason="node builds the addresses the tabs ask")
def test_the_choices_on_screen_become_the_question_asked():
    script = """
      const L = require(process.argv[1]);
      const ask = (c, o, n) => L.address("https://api", "passages", L.passagesQuestion(c, o, n));
      console.log(JSON.stringify([
        ask({ when: "current" }),
        ask({ when: "all", situation: "ira", family: "DWS", firm: "Merrill", charge: "waive_cdsc", q: "  Rollover " }, 20),
        ask({ firm: "_fund" }),
        L.address("https://api/", "changes", L.changesQuestion(5, 5)),
        L.address("https://api", "breakpoints", L.breakpointsQuestion("17", " $30,000 ")),
        L.address("https://api", "breakpoints", L.breakpointsQuestion("17", "")),
        L.address("https://api", "summary"),
      ]));"""
    out = subprocess.run(["node", "-e", script, str(ROOT / "loadmap_api.js")], capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == [
        "https://api/api/v1/passages?when=current&offset=0&limit=10",
        "https://api/api/v1/passages?when=all&situation=ira&family=DWS&firm=Merrill&benefit=waive_cdsc&q=Rollover&offset=20&limit=10",
        "https://api/api/v1/passages?when=current&firm=none&offset=0&limit=10",
        "https://api/api/v1/changes?offset=5&limit=5",
        "https://api/api/v1/breakpoints?table=17&amount=%2430%2C000",
        "https://api/api/v1/breakpoints?table=17",
        "https://api/api/v1/summary",
    ]
