"""The MF to ETF tab (1 Jan 2027): it asks the API's "etf_classes" contract and draws what comes back. Only the
first few funds show on landing (CEO: not everything popping up), every figure is the answer's own link to its row
of the fee table, and the page works nothing out: it ranks and compares nothing. What the tab draws from a locked
answer is checked in tests/render_tabs.js; here: what it asks, and what it shows for each kind of answer."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
JSDOM = ROOT / "tests" / ".jsdom" / "node_modules"
ANSWER = ROOT / "tests" / "fixtures" / "etf_classes_contract_answer.json"
API = "https://mf-api-ochre.vercel.app/api/v1/etf_classes"

PAGE = r"""
const fs = require("fs"), path = require("path");
const { JSDOM } = require("jsdom");
const ROOT = process.argv[1], at = process.argv[2], mode = process.argv[3];
const answer = JSON.parse(fs.readFileSync(path.join(ROOT, "tests", "fixtures", "etf_classes_contract_answer.json"), "utf8"));
const asked = [];
function reply(url) {
  asked.push(String(url));
  if (mode === "refused") return Promise.resolve({ ok: false, status: 400, json: async () => ({ error: "type up to 200 characters" }) });
  const q = new URL(String(url)).searchParams;
  let a = answer;
  if (mode === "made-up") {
    // A made-up note, a made-up small figure and a class with no ticker and no net figure, to see each drawn;
    // none of it is real data.
    a = JSON.parse(JSON.stringify(answer));
    const c = a.funds[0].classes[0];
    c.note = "MADE-UP NOTE: the filing tags this figure 100 times the figure it prints; the printed figure is used";
    c.total.value = 0.005; c.total.printed = "0.005%"; c.ticker = null; c.net = null;
  }
  if (mode === "pages") {
    const off = Number(q.get("offset")), n = Number(q.get("limit"));
    a = Object.assign({}, answer, { funds: answer.funds.slice(off, off + Math.min(n, 2)) });
  }
  if (mode === "nothing-fits") a = Object.assign({}, answer, { total: 0, funds: [] });
  if (mode === "empty") a = Object.assign({}, answer, { total: 0, all_funds: 0, all_classes: 0, all_etf_classes: 0, funds: [],
    about: Object.assign({}, answer.about, { read_through: null }) });
  return Promise.resolve({ ok: true, status: 200, json: async () => a });
}
(async () => {
  const dom = new JSDOM(fs.readFileSync(path.join(ROOT, "etf.html"), "utf8"),
    { url: "https://pilot.test/etf.html" + at, runScripts: "outside-only", pretendToBeVisual: true });
  const w = dom.window, d = w.document;
  w.fetch = reply;
  ["loadmap_api.js", "etf.js"].forEach((f) => w.eval(fs.readFileSync(path.join(ROOT, f), "utf8")));
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  await wait(120);
  const look = () => ({
    cards: d.querySelectorAll("#etf .fund-card").length, rows: d.querySelectorAll("#etf tbody tr").length,
    status: d.getElementById("status").textContent, kind: d.getElementById("status").className,
    more: !d.getElementById("etfMore").hidden, clear: !d.getElementById("etfClear").hidden,
    q: d.getElementById("etfQ").value, address: w.location.search, on_file: d.getElementById("etfOnFile").textContent,
    note: d.getElementById("etfNote").textContent,
  });
  const out = { first: look(), asked_first: asked.slice() };
  if (mode === "made-up") {
    const tr = d.querySelector("#etf tbody tr");
    out.cells = Array.prototype.map.call(tr.querySelectorAll("td"), (n) => n.textContent);
    out.notes = Array.prototype.map.call(tr.querySelectorAll(".fee-note"), (n) => n.textContent);
    out.title = tr.querySelector("a").title;
    out.links = tr.querySelectorAll("a").length;
  }
  if (mode === "pages") {
    d.getElementById("etfMore").click(); await wait(120);
    out.second = look();
    d.getElementById("etfMore").click(); await wait(120);
    out.third = look();
  }
  if (mode === "type") {
    d.getElementById("etfQ").value = "  total bond ";
    d.getElementById("etfQ").dispatchEvent(new w.Event("input")); await wait(600);
    out.second = look();
    d.getElementById("etfClear").click(); await wait(120);
    out.third = look();
  }
  out.asked = asked;
  console.log(JSON.stringify(out));
})();
"""

QUESTION = r"""
const L = require(process.argv[1]);
const ask = (c, o, n) => L.address("https://api", "etf_classes", L.etfClassesQuestion(c, o, n));
console.log(JSON.stringify([ask(), ask({}), ask({ q: "  Total Bond " }, 25), ask({ q: "S&P 500 caf\u00e9" }, 0, 10),
  ask({ ticker: "BND", series_id: "S000002564", cik: 794105 }, 0, 100), ask({ q: "", ticker: "", series_id: null })]));
"""


def page(at: str = "", mode: str = "plain") -> dict:
    if not shutil.which("node") or not (JSDOM / "jsdom").exists():
        pytest.skip("node and jsdom draw the page (tests/test_render_tabs.py installs jsdom)")
    out = subprocess.run(["node", "-e", PAGE, "--", str(ROOT), at, mode], capture_output=True, text=True, timeout=120,
                         env=dict(os.environ, NODE_PATH=str(JSDOM)))
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout)


def answer() -> dict:
    return json.loads(ANSWER.read_text(encoding="utf-8"))


def test_the_stand_in_answer_is_the_apis_contract():
    a = answer()
    assert a["contract"] == "etf_classes" and a["version"].startswith("1.")
    assert a["total"] == len(a["funds"]) == a["all_funds"] == 5 and a["all_classes"] == 17 and a["all_etf_classes"] == 5
    for f in a["funds"]:
        kinds = [c["etf"] for c in f["classes"]]
        assert kinds[0] is True and False in kinds                     # an ETF class first, beside another class
        for c in f["classes"]:
            assert c["filing"]["form"] == "485BPOS" and c["filing"]["accession"]
            for g in (c["total"], c["net"]):
                if g:
                    folder = c["filing"]["accession"].replace("-", "")
                    assert g["link"].startswith("https://www.sec.gov/Archives/edgar/data/") and folder in g["link"]
                    assert "#:~:text=" in g["link"] and g["printed"]


def test_landing_asks_for_the_first_ten_funds_and_draws_them():
    got, a = page(), answer()
    assert got["asked"] == [f"{API}?offset=0&limit=10"]
    assert got["first"]["cards"] == 5 and got["first"]["rows"] == 17
    assert got["first"]["status"] == "Showing 5 of 5 funds. Check each against the SEC filing."
    assert got["first"]["on_file"] == ("5 funds on file with 17 share classes, 5 of them ETF classes, "
                                       "from prospectus updates filed through Dec 30, 2026.")
    assert got["first"]["note"] == a["about"]["note"]
    assert not got["first"]["more"] and not got["first"]["clear"] and got["first"]["address"] == ""


def test_words_in_the_address_become_the_question():
    got = page("?q=S%26P%20500")
    assert got["asked"] == [f"{API}?q=S%26P%20500&offset=0&limit=25"]
    assert got["first"]["q"] == "S&P 500" and got["first"]["clear"]
    assert got["first"]["status"] == "Showing 5 of 5 funds that fit. Check each against the SEC filing."


def test_typing_asks_again_and_clear_goes_back_to_the_first_funds():
    got = page("", "type")
    # Clear asks the landing question again; the asking script answers it from what it was told a moment ago.
    assert got["asked"] == [f"{API}?offset=0&limit=10", f"{API}?q=total%20bond&offset=0&limit=25"]
    assert got["second"]["address"] == "?q=total%20bond" and got["second"]["clear"] and got["second"]["cards"] == 5
    assert got["third"]["address"] == "" and got["third"]["q"] == "" and not got["third"]["clear"] and got["third"]["cards"] == 5


def test_show_more_asks_for_the_next_funds_and_adds_them():
    got = page("", "pages")
    assert got["first"]["cards"] == 2 and got["first"]["more"] and got["first"]["status"].startswith("Showing 2 of 5 funds.")
    assert got["asked"][1] == f"{API}?offset=2&limit=25"
    assert got["second"]["cards"] == 4 and got["second"]["more"] and got["second"]["status"].startswith("Showing 4 of 5 funds.")
    assert got["asked"][2] == f"{API}?offset=4&limit=25"
    assert got["third"]["cards"] == 5 and not got["third"]["more"] and got["third"]["status"].startswith("Showing 5 of 5 funds.")


def test_a_note_a_small_figure_a_missing_ticker_and_a_missing_net_figure_are_drawn_as_given():
    got = page("", "made-up")
    name, ticker, total, net, source = got["cells"]
    assert ticker == "no ticker on file" and total == "0.005%" and net == "none printed" and got["links"] == 1
    assert got["notes"][-1].startswith("MADE-UP NOTE: the filing tags this figure 100 times")
    assert source.startswith("Form 485BPOS filed ") and "accession " in source
    assert got["title"].startswith("Total: form 485BPOS, filed ") and "Printed in the filing: 0.005%" in got["title"]


def test_a_question_the_api_refuses_shows_the_apis_sentence():
    got = page("?q=x", "refused")
    assert got["first"]["status"] == "type up to 200 characters" and "warn" in got["first"]["kind"]
    assert got["first"]["cards"] == 0


def test_words_that_fit_nothing_and_an_empty_list_say_so():
    got = page("?q=zzzz", "nothing-fits")
    assert got["first"]["status"] == "No fund fits. Try fewer words, or a ticker." and got["first"]["cards"] == 0
    assert not got["first"]["more"]
    got = page("", "empty")
    assert got["first"]["status"] == "No funds are on file yet."
    assert got["first"]["on_file"] == "0 funds on file with 0 share classes, 0 of them ETF classes."


@pytest.mark.skipif(not shutil.which("node"), reason="node builds the address the tab asks")
def test_the_question_leaves_out_what_was_not_chosen():
    out = subprocess.run(["node", "-e", QUESTION, "--", str(ROOT / "loadmap_api.js")], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    assert json.loads(out.stdout) == [
        "https://api/api/v1/etf_classes?offset=0&limit=25",
        "https://api/api/v1/etf_classes?offset=0&limit=25",
        "https://api/api/v1/etf_classes?q=Total%20Bond&offset=25&limit=25",
        "https://api/api/v1/etf_classes?q=S%26P%20500%20caf%C3%A9&offset=0&limit=10",
        "https://api/api/v1/etf_classes?ticker=BND&series_id=S000002564&cik=794105&offset=0&limit=100",
        "https://api/api/v1/etf_classes?offset=0&limit=25",
    ]


def test_the_page_has_the_shared_look_and_no_data_of_its_own():
    html = (ROOT / "etf.html").read_text(encoding="utf-8")
    js = (ROOT / "etf.js").read_text(encoding="utf-8")
    css = (ROOT / "etf.css").read_text(encoding="utf-8")
    assert 'href="theme.css' in html and "<!-- site-chrome:header -->" in html and "<!-- site-chrome:footer -->" in html
    assert "data.js" not in html and "etf_lineage" not in html + js and "MF_DATA" not in js
    assert html.index("loadmap_api.js") < html.index('src="etf.js')
    assert "<style" not in html and 'style="' not in html
    assert "#" not in "".join(line for line in css.splitlines() if ":" in line and not line.strip().startswith(("/*", "@import")) and "{" not in line), "no color of its own"
    for word in ("cheapest", "cheaper", "savings", "best", "recommend"):
        assert word not in (html + js).lower()
    assert "Nothing is ranked or compared." in html
