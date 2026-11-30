"""Unit tests for scripts/anchors.py (no database, synthetic filings)."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import anchors  # noqa: E402


POLICY = (
    "Under normal circumstances, the Fund will invest at least 80% of its net assets "
    "plus borrowings for investment purposes in equity securities of BDCs."
)
UNIQUE_DOC = (
    "<html><body><h1>Sterling Capital Hedged BDC Income ETF</h1>"
    f"<p>{POLICY}</p></body></html>"
)
MULTI_DOC = (
    "<html><body>"
    "<h1>Alpha Bond Fund</h1><p>The fund is a bond fund. It has a distinct mandate.</p>"
    f"<p>{POLICY}</p>"
    "<h1>Beta Bond Fund</h1><p>The fund is a different fund with another mandate.</p>"
    f"<p>{POLICY}</p>"
    "</body></html>"
)


def _doc(tmp_path, html, name="filing.htm"):
    path = tmp_path / name
    path.write_text(html, encoding="utf-8")
    cache = anchors.DocumentCache()
    return cache, cache.get(path)


def test_names_policy_unique_start(tmp_path):
    cache, doc = _doc(tmp_path, UNIQUE_DOC)
    rec = anchors.anchor_for(
        cache, tmp_path / "filing.htm", "0001398344-26-020219", "Names",
        "S000111289", "names_policy",
        {"policy_sentence": POLICY, "fund_name": "Sterling Capital Hedged BDC Income ETF",
         "other_funds_count": 0},
    )
    assert rec["anchor_type"] == "unique_start"
    assert rec["match_count"] == 1
    assert rec["anchor"] and rec["anchor"].startswith("#:~:text=")
    assert "," not in rec["anchor"].split("text=", 1)[1] or "%2C" in rec["anchor"]
    assert rec["key"] == {
        "accession": "0001398344-26-020219",
        "tab": "Names",
        "data_point_id": "S000111289",
        "rule_type": "names_policy",
    }
    assert rec["doc_sha256"] == doc.sha256
    assert len(rec["doc_sha256"]) == 64


def test_names_policy_range_when_sentence_repeats(tmp_path):
    cache, _ = _doc(tmp_path, MULTI_DOC)
    rec = anchors.anchor_for(
        cache, tmp_path / "filing.htm", "0000000000-26-000001", "Names",
        "S000000001", "names_policy",
        {"policy_sentence": POLICY, "fund_name": "Beta Bond Fund", "other_funds_count": 1},
    )
    assert rec["match_count"] == 2
    assert rec["anchor_type"] == "range"
    assert rec["anchor"].startswith("#:~:text=")
    assert "," in rec["anchor"]  # start,end (end may be percent-encoded)
    # start context should point at Beta, not Alpha
    assert "another mandate" in anchors.norm_space(
        __import__("urllib.parse").parse.unquote(rec["anchor"].split("text=", 1)[1].split(",", 1)[0])
    )


def test_names_policy_labeled_when_sentence_missing(tmp_path):
    cache, _ = _doc(tmp_path, "<html><body><p>No policy here.</p></body></html>")
    rec = anchors.anchor_for(
        cache, tmp_path / "filing.htm", "0000000000-26-000002", "Names",
        "S000000002", "names_policy",
        {"policy_sentence": POLICY, "fund_name": "Missing Fund", "other_funds_count": 0},
    )
    assert rec["anchor_type"] == "labeled"
    assert rec["anchor"] is None
    assert rec["match_count"] == 0
    assert rec["reason"]


def test_rule_row_locator_pins_snippet_and_uses_range_when_shared(tmp_path):
    html = (
        "<p>Fund A Investment Objective Fees and Expenses</p>"
        "<p>The Advisor has contractually agreed to waive fees for Fund A through 2027.</p>"
        "<p>Fund B Investment Objective Fees and Expenses</p>"
        "<p>The Advisor has contractually agreed to waive fees for Fund B through 2027.</p>"
    )
    _cache, doc = _doc(tmp_path, html)
    loc = anchors.locate_rule_row(doc, {
        "source_snippet": "The Advisor has contractually agreed to waive fees for Fund A through 2027.",
        "tickers": ["FUNDAX"],
    })
    assert loc["anchor_type"] in {"unique_start", "range", "affix"}
    assert loc.get("anchor", "").startswith("#:~:text=")
    assert anchors.fragment_matches(
        doc.text, loc["start"], loc.get("end"), loc.get("prefix"), loc.get("suffix")
    ) == 1
    # Shared wording still pins uniquely via nearby context.
    loc2 = anchors.locate_rule_row(doc, {
        "source_snippet": "The Advisor has contractually agreed to waive fees for Fund B through 2027.",
    })
    assert loc2["anchor_type"] in {"unique_start", "range", "affix"}
    assert loc2.get("anchor") and loc2.get("anchor") != loc.get("anchor")



def test_rule_row_terms_stay_inside_one_cell(tmp_path):
    html = (
        "<table><tr>"
        "<td>Total Annual Fund Operating Expenses</td>"
        "<td>0.05%</td>"
        "</tr><tr>"
        "<td>Total Annual Fund Operating Expenses</td>"
        "<td>0.12%</td>"
        "</tr></table>"
    )
    _cache, doc = _doc(tmp_path, html)
    loc = anchors.locate_rule_row(doc, {
        "source_snippet": "Total Annual Fund Operating Expenses 0.05%",
    })
    assert loc.get("anchor", "").startswith("#:~:text=")
    for term in (loc.get("start"), loc.get("end"), loc.get("prefix"), loc.get("suffix")):
        if not term:
            continue
        assert not (
            "Total Annual Fund Operating Expenses" in term and "0.05%" in term
        ), term
    assert loc["anchor_type"] in {"range", "affix"}
    assert "Operating Expenses" in (loc.get("start") or "")
    assert "0.05%" in ((loc.get("end") or "") + (loc.get("suffix") or ""))


def test_reserved_locators_are_not_implemented(tmp_path):

    assert anchors.RESERVED_RULE_TYPES == frozenset()
    assert "rule_row" in anchors.IMPLEMENTED_RULE_TYPES
    assert "rule_row" in anchors.LOCATORS


def test_document_cache_parses_once_and_records_timing(tmp_path):
    path = tmp_path / "filing.htm"
    path.write_text(UNIQUE_DOC, encoding="utf-8")
    cache = anchors.DocumentCache()
    a = cache.get(path)
    b = cache.get(path)
    assert a is b
    timing = cache.timing()
    assert timing["docs"] == 1
    assert timing["parse_seconds_max"] >= timing["parse_seconds_median"] >= 0


def test_fee_schedule_and_waiver_locators_and_affix(tmp_path):
    # Two funds share the same Total wording; prefix-/suffix pins fund A's table.
    hay = (
        "Alpha Bond Fund Fees and Expenses of the Fund. "
        "Annual Fund Operating Expenses Management Fees 0.50% "
        "Total Annual Fund Operating Expenses 1.10% "
        "Fee Waiver and Reimbursement (0.20)% "
        "Total Annual Fund Operating Expenses after Fee Waiver 0.90% "
        "Beta Equity Fund Fees and Expenses of the Fund. "
        "Annual Fund Operating Expenses Management Fees 0.50% "
        "Total Annual Fund Operating Expenses 1.10% "
        "Fee Waiver and Reimbursement (0.20)% "
        "Total Annual Fund Operating Expenses after Fee Waiver 0.90%"
    )
    doc = anchors.CachedDocument(path="x", sha256="0", text=hay, parse_seconds=0, nbytes=len(hay))
    fee = anchors.locate_fee_schedule(doc, {"fund_name": "Alpha Bond Fund", "totals": [1.10]})
    assert fee["anchor_type"] in {"range", "affix"}
    assert fee["anchor"] and fee["anchor"].startswith("#:~:text=")
    # The constructed directive uniquely identifies one Total line.
    start, end, prefix, suffix = fee.get("start"), fee.get("end"), fee.get("prefix"), fee.get("suffix")
    if fee["anchor_type"] == "affix":
        assert anchors.count_directive_matches(hay, start, end, prefix, suffix) == 1
    wav = anchors.locate_waiver(doc, {"fund_name": "Alpha Bond Fund", "waivers": [0.20]})
    assert wav["anchor_type"] in {"unique_start", "range", "affix"}
    assert wav["anchor"]


def test_visible_text_inline_tags_do_not_add_spaces():
    # Chrome innerText keeps Reimbursement<sup>(2)</sup> flush; only block tags and <br> add space.
    assert anchors.visible_text("Fee Waiver and Reimbursement<sup>(2)</sup> (4.25)%") == (
        "Fee Waiver and Reimbursement(2) (4.25)%"
    )
    assert anchors.visible_text("Reimbursement<span>s</span> 2") == "Reimbursements 2"
    assert anchors.visible_text("A<b>B</b><i>C</i><font>D</font><a href='x'>E</a>") == "ABCDE"
    assert anchors.visible_text("0.09<span>%</span>") == "0.09%"
    assert anchors.visible_text("foo</p><p>bar") == "foo bar"
    assert anchors.visible_text("Fee Waiver and Reimbursement<br>(2)") == "Fee Waiver and Reimbursement (2)"
