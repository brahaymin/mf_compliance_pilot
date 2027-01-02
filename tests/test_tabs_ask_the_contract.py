"""Loadmap's four tabs and the Names rule tab ask the API's contracts and show what comes back (CEO, 31 Dec: the
website and the MCP stay in sync and derive the right answers). The tabs' scripts may draw; they may not filter,
count, name, order or date."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TABS = ("waivers.js", "breakpoints.js")
ASKING = TABS + ("names.js", "coverage.js")          # every script that asks a contract


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def code(name: str) -> str:
    """The script without its comments."""
    return re.sub(r"(?m)^\s*//.*$|(?<=[;{}\s])//[^\n]*$", "", read(name))


def test_the_page_loads_the_one_way_to_ask_before_the_tabs():
    html = read("waivers.html")
    order = [html.index(f'<script src="{name}?') for name in ("loadmap_api.js",) + TABS]
    assert order == sorted(order)


@pytest.mark.parametrize("name", ASKING)
def test_a_tab_reaches_the_database_only_through_the_contracts(name):
    js = code(name)
    assert "LOADMAP.ask(" in js
    for banned in ("fetch(", "XMLHttpRequest", "/api/", "vercel.app", "MF_DATA", ".json"):
        assert banned not in js, f"{name} must ask through loadmap_api.js, not {banned}"


def test_a_passage_card_shows_every_charge_the_api_lists_for_it():
    """A paragraph that covers two things is one passage tagged with both (passages contract 1.1): the card shows
    each label the API lists, and decides nothing about them itself."""
    js = code("waivers.js")
    assert "p.charge_labels" in js and "charges.map(" in js
    assert js.count("p.charge_label ") == 1, "the single label is only the fallback for an answer without the list"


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


# ------------------------------------------------------------ the Names rule tab (contract "names")

def test_the_names_page_loads_the_one_way_to_ask_and_no_filter_engine_or_data_set():
    html = read("index.html")
    assert html.index('<script src="loadmap_api.js?') < html.index('<script src="names.js?')
    for gone in ('src="query.js', 'src="data.js'):
        assert gone not in html, f"index.html still loads {gone}"
    assert 'id="more"' in html and "hidden>Show more rows<" in html


def test_the_names_tab_works_nothing_out_itself():
    js = code("names.js")
    assert 'LOADMAP.ask("names", window.LOADMAP.namesQuestion(' in js
    # No ordering, no picking rows out, no totals of its own, no label names of its own.
    for banned in (".sort(", ".reduce(", ".some(", ".every(", ".find(", "RegExp", ".test(", ".match(", "DatasetQuery",
                   "allRows", ".length.toLocaleString"):
        assert banned not in js, f"names.js: {banned} is the API's work (engine/loadmap.py)"
    filters = re.findall(r"\.filter\(([^)]*)\)", js)
    assert all(f == "Boolean" for f in filters), "the tab may drop empty pieces of text, nothing else"
    for word in ("liquidating", "merger", "may_deviate", "earlier_filing", "485BPOS"):
        assert word not in js.replace("label=merger&label=liquidating", ""), f"names.js names {word}; the menus come from the API"
    # The only date work is printing the answer's "last updated" time.
    assert js.count("new Date(") == 1 and "Date.now" not in js
    # Every number on the page is a field of the answer.
    for field in ("d.total", "d.all_rows", "d.offset + d.rows.length", "about.links_checked", "about.rows_checked",
                  "person.correct", "person.n"):
        assert field in js, field


@pytest.mark.skipif(not shutil.which("node"), reason="node builds the addresses the tab asks")
def test_the_names_choices_on_screen_become_the_question_asked():
    script = """
      const L = require(process.argv[1]);
      const ask = (c, o, n) => L.address("https://api", "names", L.namesQuestion(c, o, n));
      console.log(JSON.stringify([
        ask({}),
        ask({ q: "  Federated Hermes ", latest_only: true }),
        ask({ ticker: "fhesx, BOAT", label: ["merger", "liquidating"], form: "497", role: "notice",
              filed_from: "2026-10-01", filed_to: "2026-10-31", series_id: "S000045893" }, 100),
        ask({ ticker: ["FHESX", "BOAT"], latest_only: false }, 0, 20),
      ]));"""
    out = subprocess.run(["node", "-e", script, str(ROOT / "loadmap_api.js")], capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == [
        "https://api/api/v1/names?offset=0&limit=100",
        "https://api/api/v1/names?q=Federated%20Hermes&latest_only=true&offset=0&limit=100",
        "https://api/api/v1/names?ticker=fhesx%2C%20BOAT&label=merger%2Cliquidating&form=497&role=notice"
        "&filed_from=2026-10-01&filed_to=2026-10-31&series_id=S000045893&offset=100&limit=100",
        "https://api/api/v1/names?ticker=FHESX%2CBOAT&offset=0&limit=20",
    ]


PAGE_RUN = r"""
const fs = require("fs"), path = require("path");
const { JSDOM, VirtualConsole } = require("jsdom");
const ROOT = process.cwd();
const vc = new VirtualConsole(); const errors = [];
vc.on("jsdomError", e => errors.push(String(e)));
const dom = new JSDOM(fs.readFileSync(path.join(ROOT, "index.html"), "utf8"),
                      { url: "https://pilot.test/index.html" + (process.env.ADDRESS || ""), runScripts: "outside-only",
                        pretendToBeVisual: true, virtualConsole: vc });
const w = dom.window, asked = [];
// The test stands in for the API: it remembers each address asked and answers with a locked answer of the
// contract, saying that 969 of 1,211 rows fit so that there is more to show.
const answer = JSON.parse(fs.readFileSync(path.join(ROOT, "tests", "fixtures", "names_contract_answer.json"), "utf8"));
w.fetch = (url) => {
  asked.push(String(url));
  if (process.env.REFUSE && asked.length === 1)
    return Promise.resolve({ ok: false, status: 400, json: () => Promise.resolve({ error: "label is one or more of: liquidating, merger" }) });
  const offset = Number(new URL(String(url)).searchParams.get("offset"));
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(Object.assign({}, answer, { total: 969, all_rows: 1211, offset: offset })) });
};
for (const s of ["loadmap_api.js", "names.js"]) w.eval(fs.readFileSync(path.join(ROOT, s), "utf8"));
const state = () => ({ rows: w.document.querySelectorAll("#names tbody tr").length,
                       title: (w.document.querySelector("#names .card-title") || {}).textContent,
                       more_hidden: w.document.getElementById("more").hidden,
                       status: w.document.getElementById("status").textContent });
setTimeout(() => {
  const first = state();
  const label = w.document.getElementById("namesFilter-label"), tick = w.document.getElementById("namesFilter-latest_only");
  const controls = { label: label && label.value, latest_only: tick && tick.checked, q: w.document.getElementById("namesSearch").value,
                     ticker: (w.document.getElementById("namesFilter-ticker") || {}).value };
  w.document.getElementById("more").click();
  setTimeout(() => { console.log(JSON.stringify({ asked, first, controls, after_more: state(), errors })); }, 150);
}, 300);
"""


def run_page(address: str, refuse: bool = False) -> dict:
    jsdom = ROOT / "tests" / ".jsdom"
    if not (jsdom / "node_modules" / "jsdom").exists():
        jsdom.mkdir(parents=True, exist_ok=True)
        subprocess.check_call([shutil.which("npm") or "npm", "install", "jsdom@25", "--prefix", str(jsdom), "--no-audit", "--no-fund"],
                              cwd=ROOT)
    import os
    env = {**os.environ, "NODE_PATH": str(jsdom / "node_modules"), "ADDRESS": address, **({"REFUSE": "1"} if refuse else {})}
    out = subprocess.run(["node", "-e", PAGE_RUN], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120, check=True)
    return json.loads(out.stdout)


API = "https://mf-api-ochre.vercel.app/api/v1/names?"


@pytest.mark.skipif(not shutil.which("node"), reason="node runs the page")
@pytest.mark.parametrize("address, question", [
    ("", ""),
    ("?label=liquidating", "label=liquidating&"),
    ("?q=federated&latest_only=1", "q=federated&latest_only=true&"),
    ("?form=497&filed_from=2026-10-01", "form=497&filed_from=2026-10-01&"),
    # several values of one choice in the address
    ("?label=policy_change_pending&label=merger&filed_to=2026-11-30", "label=policy_change_pending%2Cmerger&filed_to=2026-11-30&"),
    ("?ticker=FHESX&ticker=BOAT&latest_only=1", "ticker=FHESX%2C%20BOAT&latest_only=true&"),
    ("?series_id=S000045893", "series_id=S000045893&"),
])
def test_a_names_page_with_choices_in_its_address_asks_that_question_and_shows_the_answer(address, question):
    r = run_page(address)
    assert not r["errors"], r["errors"]
    # The first question is the address's choices; "Show more rows" asks the same question from where the rows end.
    assert r["asked"] == [API + question + "offset=0&limit=100", API + question + "offset=20&limit=100"]
    assert r["first"] == {"rows": 20, "title": "Showing 20 of 969 rows that fit (1,211 rows in all)", "more_hidden": False,
                          "status": "Pilot data, not legal advice"}
    assert r["after_more"]["rows"] == 40 and r["after_more"]["title"].startswith("Showing 40 of 969 rows")


@pytest.mark.skipif(not shutil.which("node"), reason="node runs the page")
def test_the_names_page_sets_its_controls_from_the_address_and_says_why_a_choice_was_refused():
    r = run_page("?label=liquidating&latest_only=1&q=federated&ticker=fhesx&ticker=boat")
    assert r["controls"] == {"label": "liquidating", "latest_only": True, "q": "federated", "ticker": "fhesx, boat"}
    refused = run_page("?label=nonsense", refuse=True)
    assert not refused["errors"], refused["errors"]
    # The API's own sentence is shown, and every row is asked for instead.
    assert refused["asked"][:2] == [API + "label=nonsense&offset=0&limit=100", API + "offset=0&limit=100"]
    assert refused["first"]["status"] == "That choice could not be used: label is one or more of: liquidating, merger."
    assert refused["first"]["rows"] == 20


# ------------------------------------------------------------ the Coverage tab (contract "coverage")

def test_the_coverage_page_loads_the_one_way_to_ask_and_no_data_set():
    html = read("coverage.html")
    assert html.index('<script src="loadmap_api.js?') < html.index('<script src="coverage.js?')
    assert 'src="data.js' not in html and 'src="query.js' not in html


def test_the_coverage_tab_counts_nothing_itself():
    js = code("coverage.js")
    assert 'LOADMAP.ask("coverage")' in js and "MF_DATA" not in js
    for banned in (".sort(", ".reduce(", ".filter(", ".some(", ".every(", ".find(", ".length", "Date(", "Math.", " + 1", "RegExp",
                   ".test(", ".match("):
        assert banned not in js, f"coverage.js: {banned} is the API's work (engine/loadmap.py)"
    # It names no kind of thing itself: what the site shows, and what each is called, come from the answer.
    for word in ("Waiver passages", "Names rule rows", "Sales charge tables", "names_policy", "sales_charge_table", "rules on this site"):
        assert word not in js, f"coverage.js names {word}; the answer's `shown` does"
    for field in ("answer.shown", "answer.families", "answer.note", "lib.by_year", "lib.by_form_type", "lib.filings", "lib.counted_at_utc"):
        assert field in js, field
