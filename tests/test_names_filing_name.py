"""Filing-first Names tab: real JSON examples and invariants from the pre-fix file."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JSDOM = ROOT / "tests" / ".jsdom"

DATA = json.loads((ROOT / "names_policy80.json").read_text(encoding="utf-8"))
INV = json.loads((ROOT / "tests" / "fixtures" / "names_pre_filing_invariants.json").read_text(encoding="utf-8"))


REVIEW_PATH = ROOT / "publish" / "names_review_2026-12.json"
REVIEW = json.loads(REVIEW_PATH.read_text(encoding="utf-8")) if REVIEW_PATH.exists() else {"rows": []}
REVIEWED = {r["series_id"] for r in REVIEW["rows"]}


def _rows_by_sid(sid: str):
    return [r for r in DATA["rows"] if r["series_id"] == sid]


def _on_page_or_reviewed(sid: str):
    """Rows for sid on the page; a series left off the page must be listed for review instead."""
    rows = _rows_by_sid(sid)
    assert rows or sid in REVIEWED, sid
    return rows


def test_three_known_renames_use_filing_names():
    krane = _on_page_or_reviewed("S000106178")
    northern = _on_page_or_reviewed("S000107709")
    roundhill = _on_page_or_reviewed("S000102868")
    assert krane or northern or roundhill
    assert all("Photonic and Optical ETF" in r["fund_name"] for r in krane)
    assert all(r["name_class"] == "rename" for r in krane)
    assert all("Optical AI Infrastructure ETF" in r["name_note"] for r in krane)
    assert all("INTERMEDIATE TAX" in r["fund_name"].upper().replace("‑", "-") for r in northern)
    assert all(r["name_class"] == "rename" for r in northern)
    assert all("TAX-EXEMPT BOND ETF" in r["name_note"] and "INTERMEDIATE" not in r["name_note"] for r in northern)
    assert all(r["fund_name"] == "Roundhill Dow Target 75,000 2030 ETF" for r in roundhill)
    assert all("Dow 75,000 Target" in r["name_note"] for r in roundhill)


def test_typography_case_has_filing_marks_and_no_rename_note():
    rows = _on_page_or_reviewed("S000006986")
    for r in rows:
        assert r["name_class"] == "typography"
        assert r["name_note"] == ""
        assert "®" in r["fund_name"] or "™" in r["fund_name"]
        assert "State Street" in r["fund_name"]
        assert "Mid Cap" in r["fund_name"]


def test_formerly_named_example_shows_old_names_and_years():
    rows = _rows_by_sid("S000033013")
    assert rows
    former = rows[0]["formerly_named"]
    names = {item["name"] for item in former}
    years = {item["name"]: item["years"] for item in former}
    assert any("QuantShares" in n for n in names)
    assert any("AGFiQ" in n for n in names)
    assert any("2011" in y for y in years.values())
    assert any("2018" in y for y in years.values())
    assert rows[0]["fund_name"].startswith("AGF")


def test_policy_sentences_and_other_row_fields_unchanged():
    """Every row is one of the 1,397 pre-fix rows, with its filing fields unchanged. Since the
    2 Dec 2026 rebuild the policy sentence and link come from the quote-checked extraction, and
    every pre-fix row is either on the page or listed for review."""
    # rows added later by the daily update (scripts/apply_names_daily.py) are recorded in meta.daily_updates
    daily = {(acc, sid) for u in DATA["meta"].get("daily_updates", []) for sid, acc in u.get("rows", [])}
    now = {(r["accession"], r["series_id"]): r for r in DATA["rows"] if (r["accession"], r["series_id"]) not in daily}
    assert len(daily) == len(DATA["rows"]) - len(now)
    assert len(INV) == 1397
    old_by_key = {(o["accession"], o["series_id"]): o for o in INV}
    assert set(now) <= set(old_by_key)
    reviewed = {(r["accession"], r["series_id"]) for r in REVIEW["rows"]}
    assert set(old_by_key) == set(now) | (reviewed & set(old_by_key))
    rebuilt = isinstance(DATA["meta"].get("verification"), dict)
    fields = ("filing_date", "form", "other_funds_count", "note") if rebuilt else \
        ("policy_sentence", "filing_date", "form", "sec_filing_url", "other_funds_count", "note")
    for key, row in now.items():
        for field in fields:
            assert row[field] == old_by_key[key][field], field


def test_renames_carry_list_note_and_every_row_has_a_filing_date():
    for r in DATA["rows"]:
        assert r.get("filing_date")
        if r.get("name_class") == "rename":
            assert r.get("name_note", "").startswith("SEC series list shows:")
            assert r["fund_name"] != r.get("sec_list_name")


def _ensure_jsdom() -> None:
    if (JSDOM / "node_modules" / "jsdom").exists():
        return
    JSDOM.mkdir(parents=True, exist_ok=True)
    subprocess.check_call(
        [shutil.which("npm") or "npm", "install", "jsdom@25", "--prefix", str(JSDOM), "--no-audit", "--no-fund"],
        cwd=ROOT,
    )


def test_jsdom_renders_rename_typography_and_formerly_labels(tmp_path):
    _ensure_jsdom()
    JSON_TMP = tmp_path
    script = r"""
    const fs = require("fs");
    const path = require("path");
    const { JSDOM, VirtualConsole } = require("jsdom");
    const ROOT = process.cwd();
    const html = fs.readFileSync(path.join(ROOT, "index.html"), "utf8");
    const errors = [];
    const virtualConsole = new VirtualConsole();
    virtualConsole.on("jsdomError", (e) => errors.push(String(e)));
    const dom = new JSDOM(html, { url: "https://pilot.test/index.html", runScripts: "outside-only", pretendToBeVisual: true, virtualConsole });
    const { window } = dom;
    // The page asks the API's "names" contract (loadmap_api.js); the test stands in for the API with the rows of
    // the example funds, shaped as the contract hands them over (tests/helpers.py, names_contract_answer).
    const answer = fs.readFileSync(process.env.NAMES_ANSWER, "utf8");
    window.fetch = (url) => {
      if (!/\/api\/v1\/names\?/.test(String(url))) return Promise.resolve({ ok: false, status: 404, json: async () => ({}) });
      return Promise.resolve({ ok: true, status: 200, json: async () => JSON.parse(answer), text: async () => answer });
    };
    window.eval(fs.readFileSync(path.join(ROOT, "loadmap_api.js"), "utf8"));
    window.eval(fs.readFileSync(path.join(ROOT, "names.js"), "utf8"));
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));
    (async () => {
      await wait(300);
      const body = window.document.body.textContent || "";
      const present = new Set(process.env.PRESENT_SIDS.split(","));
      const rebuilt = process.env.REBUILT === "1";
      const checks = [
        ["photonic", /Photonic and Optical ETF/, "S000106178"],
        ["list note", /SEC series list shows:\s*KraneShares Optical AI Infrastructure ETF/, "S000106178"],
        ["northern", /NORTHERN TRUST NEW YORK INTERMEDIATE TAX/, "S000107709"],
        ["roundhill", /Roundhill Dow Target 75,000 2030 ETF/, "S000102868"],
        ["typography marks", /State Street\s*®\s*SPDR/, "S000006986"],
        ["formerly", /Formerly named:[\s\S]*QuantShares/, "S000033013"],
        ["formerly years", /2018–2022|2018-2022/, "S000033013"],
        ["honest accuracy", /not yet published as a score|of 20 correct/, null],
      ].filter(([, , sid]) => sid === null || present.has(sid));
      const missing = checks.filter(([, re]) => !re.test(body)).map(([n]) => n);
      const metaText = (window.document.getElementById("names-meta") && window.document.getElementById("names-meta").textContent) || "";
      if (/Review score/.test(metaText) || /\b0\.90\b/.test(metaText) || /Gate result/.test(metaText)) {
        missing.push("stale banner score");
      }
      const graded = rebuilt ? /checked word for word against its filing/ : /Policy sentences were graded 1\.00/;
      if (!graded.test(metaText) || !/not yet published as a score|of 20 correct/.test(metaText)) {
        missing.push("honest banner wording");
      }
      if (errors.length) missing.push("jsdom " + errors.join("; "));
      if (missing.length) {
        console.error("MISSING " + missing.join(", "));
        process.exit(1);
      }
      const rows = window.document.querySelectorAll("#names tbody tr").length;
      if (rows < 1) { console.error("no table rows"); process.exit(1); }
      console.log("ok rows=" + rows);
    })();
    """
    env = os.environ.copy()
    env["NODE_PATH"] = str(JSDOM / "node_modules")
    # Example rows checked only while their series is on the page (left-off rows are on the review list).
    env["PRESENT_SIDS"] = ",".join(sorted({r["series_id"] for r in DATA["rows"]}))
    env["REBUILT"] = "1" if isinstance(DATA["meta"].get("verification"), dict) else "0"
    # The rows of the example funds, as the API's contract would hand them to the page.
    from helpers import names_contract_answer
    examples = ("S000106178", "S000107709", "S000102868", "S000006986", "S000033013")
    shown = [r for r in DATA["rows"] if r["series_id"] in examples] + DATA["rows"][:20]
    answer = JSON_TMP / "names_answer.json"
    answer.write_text(json.dumps(names_contract_answer(DATA, shown)), encoding="utf-8")
    env["NAMES_ANSWER"] = str(answer)
    proc = subprocess.run(
        ["node", "-e", script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if proc.returncode != 0:
        raise AssertionError(proc.stdout + "\n" + proc.stderr)
