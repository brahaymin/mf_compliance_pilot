"""The Fee changes tab (1 Jan 2027): it asks the API's "fee_changes" contract and draws what comes back. Nothing
shows until something is chosen (CEO: not everything popping up on landing), every figure is the answer's own link
to its row of the fee table, and the page works nothing out. What the tab draws from a locked answer is checked in
tests/render_tabs.js; here: what it asks, and what it shows before and after a choice."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
JSDOM = ROOT / "tests" / ".jsdom" / "node_modules"
ANSWER = ROOT / "tests" / "fixtures" / "fee_changes_contract_answer.json"

PAGE = r"""
const fs = require("fs"), path = require("path");
const { JSDOM } = require("jsdom");
const ROOT = process.argv[1], at = process.argv[2], mode = process.argv[3];
const answer = JSON.parse(fs.readFileSync(path.join(ROOT, "tests", "fixtures", "fee_changes_contract_answer.json"), "utf8"));
const asked = [];
function reply(url) {
  asked.push(String(url));
  if (mode === "refused") return Promise.resolve({ ok: false, status: 400, json: async () => ({ error: "min_change is a number, 0 or more" }) });
  const q = new URL(String(url)).searchParams;
  let a = answer;
  if (mode === "made-up-note") {
    // A made-up note and a made-up small figure, to see both drawn; neither is real data.
    a = JSON.parse(JSON.stringify(answer));
    a.rows[0].note = "MADE-UP NOTE: the later filing tags this figure 100 times the figure it prints; the printed figure is used";
    a.rows[0].new_filing.value = 0.005; a.rows[0].change = -1.235; a.rows[0].direction = "down";
    a.rows[1].change = 0.5; a.rows[1].direction = "up";
  }
  if (mode === "pages") {
    const off = Number(q.get("offset")), n = Number(q.get("limit"));
    a = Object.assign({}, answer, { rows: answer.rows.slice(off, off + Math.min(n, 10)) });
  }
  return Promise.resolve({ ok: true, status: 200, json: async () => a });
}
(async () => {
  const dom = new JSDOM(fs.readFileSync(path.join(ROOT, "fees.html"), "utf8"),
    { url: "https://pilot.test/fees.html" + at, runScripts: "outside-only", pretendToBeVisual: true });
  const w = dom.window, d = w.document;
  w.fetch = reply;
  ["loadmap_api.js", "fees.js"].forEach((f) => w.eval(fs.readFileSync(path.join(ROOT, f), "utf8")));
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));
  await wait(120);
  const look = () => ({
    cards: d.querySelectorAll("#fees .fund-card").length, rows: d.querySelectorAll("#fees tbody tr").length,
    status: d.getElementById("status").textContent, kind: d.getElementById("status").className,
    more: !d.getElementById("feeMore").hidden, clear: !d.getElementById("feeClear").hidden,
    field: d.getElementById("feeField").value, direction: d.getElementById("feeDirection").value,
    size: d.getElementById("feeSize").value, q: d.getElementById("feeQ").value, address: w.location.search,
  });
  const out = { first: look(), asked_first: asked.slice() };
  if (mode === "made-up-note") {
    const tr = d.querySelectorAll("#fees tbody tr");
    out.note = tr[0].querySelector(".fee-note").textContent;
    out.cells = Array.prototype.map.call(tr[0].querySelectorAll("td"), (n) => n.textContent);
    out.change_up = tr[1].querySelector(".delta").textContent + "|" + tr[1].querySelector(".delta").className;
    out.change_down = tr[0].querySelector(".delta").className;
    out.title = tr[0].querySelector("a").title;
  }
  if (mode === "pages") {
    d.getElementById("feeMore").click(); await wait(120);
    out.second = look();
  }
  if (mode === "choose") {
    d.getElementById("feeField").value = "total";
    d.getElementById("feeField").dispatchEvent(new w.Event("change")); await wait(120);
    out.second = look();
    d.getElementById("feeClear").click(); await wait(120);
    out.third = look();
  }
  out.asked = asked;
  console.log(JSON.stringify(out));
})();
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
    assert a["contract"] == "fee_changes" and a["version"].startswith("1.")
    assert a["total"] == len(a["rows"]) == 18 and a["all_rows"] == 94
    for r in a["rows"]:
        for side in ("old_filing", "new_filing"):
            assert r[side]["link"].startswith("https://www.sec.gov/Archives/edgar/data/") and "#:~:text=" in r[side]["link"]
            assert r[side]["accession"] and r[side]["form"] == "485BPOS"


def test_nothing_shows_until_something_is_chosen():
    got = page()
    assert got["first"]["cards"] == 0 and got["first"]["rows"] == 0
    assert got["first"]["status"] == "Type a fund, trust or ticker, or pick a fee line, to see its changes."
    assert not got["first"]["more"] and not got["first"]["clear"]
    # one question, for the counts, the date and the menus; it asks for a single row and draws none
    assert got["asked"] == ["https://mf-api-ochre.vercel.app/api/v1/fee_changes?offset=0&limit=1"]


def test_the_words_typed_become_the_question_and_every_row_of_the_answer_is_drawn():
    got, a = page("?q=Class%20C"), answer()
    assert got["asked"] == ["https://mf-api-ochre.vercel.app/api/v1/fee_changes?q=Class%20C&offset=0&limit=50"]
    assert got["first"]["rows"] == len(a["rows"]) and got["first"]["q"] == "Class C"
    assert got["first"]["status"] == "Showing 18 of 18 changes that fit. Check each against the SEC filing."
    assert got["first"]["clear"] and not got["first"]["more"]


def test_choices_in_the_address_are_asked_before_the_menus_are_filled():
    got = page("?q=ocean&field=net&direction=down&min_change=0.05")
    assert got["asked"] == ["https://mf-api-ochre.vercel.app/api/v1/fee_changes?q=ocean&field=net&direction=down&min_change=0.05&offset=0&limit=50"]
    assert (got["first"]["field"], got["first"]["direction"], got["first"]["size"]) == ("net", "down", "0.05")


def test_a_choice_asks_again_and_clear_goes_back_to_nothing():
    got = page("?q=Class%20C", "choose")
    assert got["asked"][1] == "https://mf-api-ochre.vercel.app/api/v1/fee_changes?q=Class%20C&field=total&offset=0&limit=50"
    assert got["second"]["rows"] == 18 and got["second"]["address"] == "?q=Class%20C&field=total"
    assert got["asked"][2] == "https://mf-api-ochre.vercel.app/api/v1/fee_changes?offset=0&limit=1"
    assert got["third"]["rows"] == 0 and got["third"]["cards"] == 0 and not got["third"]["clear"]
    assert got["third"]["address"] == "" and got["third"]["field"] == "" and got["third"]["q"] == ""


def test_show_more_asks_for_the_next_rows_and_adds_them():
    got = page("?q=Class%20C", "pages")
    assert got["first"]["rows"] == 10 and got["first"]["more"]
    assert got["first"]["status"].startswith("Showing 10 of 18 changes")
    assert got["asked"][1] == "https://mf-api-ochre.vercel.app/api/v1/fee_changes?q=Class%20C&offset=10&limit=50"
    assert got["second"]["rows"] == 18 and not got["second"]["more"]
    assert got["second"]["status"].startswith("Showing 18 of 18 changes")


def test_a_note_and_a_small_figure_are_drawn_as_given():
    got = page("?q=Class%20C", "made-up-note")
    assert got["note"].startswith("MADE-UP NOTE: the later filing tags this figure 100 times")
    assert "0.005%" in got["cells"][3]                      # not rounded away to 0.01 or 0.00
    assert got["cells"][4] == "\u22121.235 pts" and "down" in got["change_down"]
    assert got["change_up"] == "+0.50 pts|num delta up"
    assert "accession" in got["title"] and "Printed in the filing:" in got["title"]


def test_a_refused_question_shows_the_apis_own_sentence():
    got = page("?min_change=0.05", "refused")
    assert got["first"]["status"] == "min_change is a number, 0 or more" and "warn" in got["first"]["kind"]
    assert got["first"]["rows"] == 0


def test_the_page_carries_the_shared_look_and_no_data_file():
    html = (ROOT / "fees.html").read_text(encoding="utf-8")
    assert "data.js" not in html and ".json" not in html
    assert html.index('src="loadmap_api.js?') < html.index('src="fees.js?')
    assert 'href="theme.css?' in html and 'id="feeClear"' in html and 'id="feeMore"' in html
    assert "confirmed by hand" not in html and "Supervised pilot" not in html
    css = (ROOT / "fees.css").read_text(encoding="utf-8")
    assert "#" not in "".join(line for line in css.splitlines() if "color" in line and "var(" not in line)


@pytest.mark.skipif(not shutil.which("node"), reason="node builds the address the tab asks")
def test_the_question_leaves_out_what_was_not_chosen():
    script = """
      const L = require(process.argv[1]);
      const ask = (c, o, n) => L.address("https://api", "fee_changes", L.feeChangesQuestion(c, o, n));
      console.log(JSON.stringify([ask({}), ask({ q: "  Balanced " }, 50), ask({ field: "total", direction: "up", min_change: "0.25" }, 0, 1),
                                  ask({ series_id: "S000071589", accession: "0001580642-26-007191" })]));"""
    out = subprocess.run(["node", "-e", script, str(ROOT / "loadmap_api.js")], capture_output=True, text=True, check=True)
    assert json.loads(out.stdout) == [
        "https://api/api/v1/fee_changes?offset=0&limit=50",
        "https://api/api/v1/fee_changes?q=Balanced&offset=50&limit=50",
        "https://api/api/v1/fee_changes?field=total&direction=up&min_change=0.25&offset=0&limit=1",
        "https://api/api/v1/fee_changes?series_id=S000071589&accession=0001580642-26-007191&offset=0&limit=50",
    ]
