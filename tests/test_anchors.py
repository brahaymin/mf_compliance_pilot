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


def _terms(loc):
    return [t for t in (loc.get("start"), loc.get("end"), loc.get("prefix"), loc.get("suffix")) if t]


def test_parse_text_fragment_alias_matches_parse_fragment():
    frag = "#:~:text=Shares%20purchased%20in%20an%20Edward%20Jones"
    assert anchors.parse_text_fragment(frag)["start"] == anchors.parse_fragment(frag)["start"]
    assert anchors.parse_text_fragment("") == {"start": "", "end": None, "prefix": None, "suffix": None}


def test_pick_safe_term_drops_ascii_hyphen_from_real_failing_rows():
    # Real headless-Chrome failures from 0001193125-26-331721: terms containing
    # ASCII hyphen-minus (fee-based, 529-A, Front-end) did not land. Hyphen-free
    # slices of the same blocks do.
    hay = (
        "Sales Charge Waivers: Shares purchased in an Edward Jones fee-based program. "
        "Purchases of Class 529-A shares through a rollover from either another education "
        "savings plan or a security used for qualified distributions. "
        "Front-end sales charge* waivers on Class A shares available at Janney"
    )
    ej = anchors.pick_safe_term(hay, "Shares purchased in an Edward Jones fee-based program.")
    assert ej and "-" not in ej
    assert "Edward Jones" in ej
    roll = anchors.pick_safe_term(
        hay,
        "Purchases of Class 529-A shares through a rollover from either another education "
        "savings plan or a security used for qualified distributions.",
    )
    assert roll and "-" not in roll
    assert "rollover" in roll
    janney = anchors.pick_safe_term(
        hay, "Front-end sales charge* waivers on Class A shares available at Janney"
    )
    assert janney and "-" not in janney
    assert "Janney" in janney
    assert anchors.unique_in(hay, ej)
    assert anchors.unique_in(hay, roll)
    assert anchors.unique_in(hay, janney)


def test_rule_row_avoids_ascii_hyphen_on_real_chrome_failures(tmp_path):
    # HTML shape copied from the Guggenheim 497 that failed the first landing run:
    # floated bullet lines, a Class 529-A sentence split across font tags, and a
    # Front-end heading that includes an ASCII hyphen and a literal asterisk.
    html = """
    <div>
      <div style="float:left;width:3.51pt;"><font>&#8226;</font></div>
      <div style="float:left;width:504.00pt;"><font>Shares purchased in an Edward Jones fee-based program.</font></div>
    </div>
    <div>
      <div style="float:left;width:3.51pt;"><font>&#8226;</font></div>
      <div style="float:left;width:504.00pt;"><font>Purchases of Class 529-A shares through a rollover from either another education
      savings plan or a security used </font><font>for qualified distributions.</font></div>
    </div>
    <div style="margin-top:12pt;"><font style="font-weight:bold;">Front-end sales charge* waivers on Class A shares available at Janney</font></div>
    <div>
      <div style="float:left;width:3.51pt;"><font>&#8226;</font></div>
      <div style="float:left;width:504.00pt;"><font>Shares exchanged into the same share class of a different Fund.</font></div>
    </div>
    """
    _cache, doc = _doc(tmp_path, html)
    cases = [
        "Shares purchased in an Edward Jones fee-based program.",
        "Purchases of Class 529-A shares through a rollover from either another education savings plan or a security used for qualified distributions.",
        "Front-end sales charge* waivers on Class A shares available at Janney",
    ]
    for snippet in cases:
        loc = anchors.locate_rule_row(doc, {"source_snippet": snippet})
        assert loc.get("anchor", "").startswith("#:~:text="), loc
        assert loc["anchor_type"] in {"unique_start", "range", "affix"}
        assert loc.get("match_count") == 1
        for term in _terms(loc):
            assert "-" not in term, term
            assert any(
                anchors.typography_fold(term).casefold() in anchors.typography_fold(b).casefold()
                for b in doc.blocks
            )


def test_rule_row_scopes_repeated_wording_to_fund_heading(tmp_path):
    html = (
        "<h1>Alpha Bond Fund</h1>"
        "<p>The Advisor has contractually agreed to waive fees through August 2027.</p>"
        "<h1>Beta Bond Fund</h1>"
        "<p>The Advisor has contractually agreed to waive fees through August 2027.</p>"
    )
    _cache, doc = _doc(tmp_path, html)
    snippet = "The Advisor has contractually agreed to waive fees through August 2027."
    loc_a = anchors.locate_rule_row(doc, {
        "source_snippet": snippet,
        "fund_names": ["Alpha Bond Fund"],
        "other_fund_names": ["Beta Bond Fund"],
        "tickers": ["ALFAX"],
    })
    loc_b = anchors.locate_rule_row(doc, {
        "source_snippet": snippet,
        "fund_names": ["Beta Bond Fund"],
        "other_fund_names": ["Alpha Bond Fund"],
        "tickers": ["BETAX"],
    })
    assert loc_a.get("anchor", "").startswith("#:~:text=")
    assert loc_b.get("anchor", "").startswith("#:~:text=")
    assert loc_a["anchor"] != loc_b["anchor"]
    joined_a = " ".join(_terms(loc_a))
    joined_b = " ".join(_terms(loc_b))
    assert "Alpha" in joined_a
    assert "Beta" in joined_b
    assert loc_a.get("match_count") == 1
    assert loc_b.get("match_count") == 1
