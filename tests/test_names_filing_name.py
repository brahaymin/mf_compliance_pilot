"""Filing-first Names tab: real JSON examples and invariants from the pre-fix file."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JSDOM = ROOT / "tests" / ".jsdom"

DATA = json.loads((ROOT / "names_policy80.json").read_text(encoding="utf-8"))
INV = json.loads((ROOT / "tests" / "fixtures" / "names_pre_filing_invariants.json").read_text(encoding="utf-8"))


def _rows_by_sid(sid: str):
    return [r for r in DATA["rows"] if r["series_id"] == sid]


def test_three_known_renames_use_filing_names():
    krane = _rows_by_sid("S000106178")
    northern = _rows_by_sid("S000107709")
    roundhill = _rows_by_sid("S000102868")
    assert krane and all("Photonic and Optical ETF" in r["fund_name"] for r in krane)
    assert all(r["name_class"] == "rename" for r in krane)
    assert all("Optical AI Infrastructure ETF" in r["name_note"] for r in krane)
    assert northern and all("INTERMEDIATE TAX" in r["fund_name"].upper().replace("‑", "-") for r in northern)
    assert all(r["name_class"] == "rename" for r in northern)
    assert all("TAX-EXEMPT BOND ETF" in r["name_note"] and "INTERMEDIATE" not in r["name_note"] for r in northern)
    assert roundhill and all(r["fund_name"] == "Roundhill Dow Target 75,000 2030 ETF" for r in roundhill)
    assert all("Dow 75,000 Target" in r["name_note"] for r in roundhill)


def test_typography_case_has_filing_marks_and_no_rename_note():
    rows = _rows_by_sid("S000006986")
    assert rows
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
    now = {(r["accession"], r["series_id"]): r for r in DATA["rows"]}
    assert len(now) == len(INV) == 1397
    for old in INV:
        key = (old["accession"], old["series_id"])
        assert key in now
        row = now[key]
        for field in ("policy_sentence", "filing_date", "form", "other_funds_count", "note"):
            assert row[field] == old[field], field
        # View links were restaged to the primary document (plus a highlight when unique).
        assert old["accession"].replace("-", "") in row["sec_filing_url"]
        assert "-index.htm" not in row["sec_filing_url"].split("#", 1)[0].lower()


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
        ["npm", "install", "jsdom@25", "--prefix", str(JSDOM), "--no-audit", "--no-fund"],
        cwd=ROOT,
    )


def test_jsdom_renders_rename_typography_and_formerly_labels():
    _ensure_jsdom()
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
    window.fetch = (url) => {
      const file = path.join(ROOT, path.basename(String(url).split("?")[0]));
      const text = fs.readFileSync(file, "utf8");
      return Promise.resolve({ ok: true, status: 200, json: async () => JSON.parse(text), text: async () => text });
    };
    window.eval(fs.readFileSync(path.join(ROOT, "names.js"), "utf8"));
    const wait = (ms) => new Promise((r) => setTimeout(r, ms));
    (async () => {
      await wait(300);
      const body = window.document.body.textContent || "";
      const checks = [
        ["photonic", /Photonic and Optical ETF/],
        ["list note", /SEC series list shows:\s*KraneShares Optical AI Infrastructure ETF/],
        ["northern", /NORTHERN TRUST NEW YORK INTERMEDIATE TAX/],
        ["roundhill", /Roundhill Dow Target 75,000 2030 ETF/],
        ["typography marks", /State Street\s*®\s*SPDR/],
        ["formerly", /Formerly named:[\s\S]*QuantShares/],
        ["formerly years", /2018–2022|2018-2022/],
        ["honest accuracy", /not yet published as a score/],
      ];
      const missing = checks.filter(([, re]) => !re.test(body)).map(([n]) => n);
      const metaText = (window.document.getElementById("names-meta") && window.document.getElementById("names-meta").textContent) || "";
      if (/Review score/.test(metaText) || /\b0\.90\b/.test(metaText) || /Gate result/.test(metaText)) {
        missing.push("stale banner score");
      }
      if (!/Policy sentences were graded 1\.00/.test(metaText) || !/not yet published as a score/.test(metaText)) {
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
