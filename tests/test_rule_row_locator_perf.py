"""Performance-only guards for the Rules locator: identical output, hang ceiling."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import pytest

import anchors

DB = Path("/workspace/mf_compliance/data/mf_compliance.db")
MF_ROOT = Path("/workspace/mf_compliance")
FIRST_ACC = "0001193125-26-331721"
CEILING_SEC = 60.0

# Small multi-block fixture: unique starts, a two-cell range, and a shared sentence.
SMALL_HTML = """
<html><body>
<p>Alpha Bond Fund</p>
<p>The Advisor has contractually agreed to waive fees for Alpha through 2027.</p>
<p>Beta Bond Fund</p>
<p>The Advisor has contractually agreed to waive fees for Beta through 2027.</p>
<table>
<tr><td>Total Annual Fund Operating Expenses</td><td>0.05%</td></tr>
<tr><td>Total Annual Fund Operating Expenses</td><td>0.12%</td></tr>
</table>
</body></html>
"""

ITEMS = [
    {
        "source_snippet": "The Advisor has contractually agreed to waive fees for Alpha through 2027.",
        "fund_names": ["Alpha Bond Fund"],
        "other_fund_names": ["Beta Bond Fund"],
        "tickers": ["ALFAX"],
    },
    {
        "source_snippet": "The Advisor has contractually agreed to waive fees for Beta through 2027.",
        "fund_names": ["Beta Bond Fund"],
        "other_fund_names": ["Alpha Bond Fund"],
        "tickers": ["BETAX"],
    },
    {
        "source_snippet": "Total Annual Fund Operating Expenses 0.05%",
    },
    {
        "source_snippet": "Total Annual Fund Operating Expenses 0.12%",
    },
]


def _dump(loc: dict) -> str:
    keys = ("anchor_type", "anchor", "start", "end", "prefix", "suffix", "match_count", "reason")
    slim = {k: loc.get(k) for k in keys}
    return json.dumps(slim, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _doc(tmp_path, html):
    path = tmp_path / "filing.htm"
    path.write_text(html, encoding="utf-8")
    return anchors.DocumentCache().get(path)


def test_cached_locator_matches_uncached_byte_identical(tmp_path):
    """Time limit off. Cached and uncached paths must emit identical anchors."""
    anchors.set_accession_deadline(None)
    doc = _doc(tmp_path, SMALL_HTML)
    out_uncached = []
    anchors.set_match_cache(False)
    anchors.clear_parse_caches()
    for item in ITEMS:
        out_uncached.append(_dump(anchors.locate_rule_row(doc, item)))
    out_cached = []
    anchors.set_match_cache(True)
    anchors.clear_parse_caches()
    for item in ITEMS:
        out_cached.append(_dump(anchors.locate_rule_row(doc, item)))
    anchors.set_match_cache(True)
    assert "\n".join(out_cached).encode("utf-8") == "\n".join(out_uncached).encode("utf-8")
    # Sanity: the fixture actually produces pins, so the identity is meaningful.
    assert any("unique_start" in row or "range" in row or "affix" in row for row in out_cached)


def test_first_filing_0001193125_26_331721_runtime_ceiling():
    """Regression for the 62-row hang on 0001193125-26-331721. Skip if the cached filing is absent."""
    if not DB.is_file():
        pytest.skip("v1 DB not present")
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    row = con.execute(
        "SELECT local_path FROM filings WHERE accession = ?", (FIRST_ACC,)
    ).fetchone()
    con.close()
    if not row or not row[0]:
        pytest.skip("filing path missing from DB")
    path = MF_ROOT / row[0]
    if not path.is_file():
        pytest.skip("cached filing not on disk")
    rules = json.loads((Path(__file__).resolve().parent.parent / "structured_rules_sample.json").read_text())
    items = [r for r in rules["rules"] if r.get("status") == "current" and r.get("accession") == FIRST_ACC]
    assert len(items) == 62
    anchors.set_accession_deadline(None)
    anchors.set_match_cache(True)
    anchors.clear_parse_caches()
    cache = anchors.DocumentCache()
    doc = cache.get(path)
    t0 = time.perf_counter()
    for item in items:
        anchors.locate_rule_row(doc, item)
    elapsed = time.perf_counter() - t0
    anchors.clear_parse_caches()
    assert elapsed < CEILING_SEC, f"first filing 62 rows took {elapsed:.2f}s; ceiling is {CEILING_SEC}s"
