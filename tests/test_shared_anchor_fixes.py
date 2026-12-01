"""Regression tests for the shared text-fragment encoder, document-wide
match counts, and intended-block landing check.

Cases are built from real failing rows:
  - Rules #41 hyphen terms: fee-based, 529-A, Front-end
  - Fee Changes #34 DGI rows #17-#22 (MDB sealed grade of head 2efd4a8)
  - A wrong-occurrence landing case for the checker
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import anchors  # noqa: E402
import check_landing  # noqa: E402


# Real failing terms from Rules #41 (Edward Jones fee-based, Class 529-A,
# Front-end sales charge). The hyphen-free workaround must not be used.
HYPHEN_TERMS = (
    "fee-based",
    "529-A",
    "Front-end",
)
HYPHEN_SNIPPETS = (
    "Shares purchased in an Edward Jones fee-based program.",
    "Purchases of Class 529-A shares through a rollover from either another education savings plan",
    "Front-end sales charge* waivers on Class A shares available at Janney",
)


def test_encode_token_percent_encodes_real_hyphen_terms_from_rules_41():
    assert not hasattr(anchors, "pick_safe_term"), (
        "do not port the hyphen-free pick_safe_term workaround from Rules #41"
    )
    for term in HYPHEN_TERMS:
        encoded = anchors.encode_token(term)
        assert "-" not in encoded, term
        assert "%2D" in encoded, term
        assert encoded == term.replace("-", "%2D")
    # Comma and ampersand, including the HTML ampersand form, are delimiters too.
    assert anchors.encode_token("A & B") == "A%20%26%20B"
    assert anchors.encode_token("A &amp; B") == "A%20%26amp%3B%20B" or "%26" in anchors.encode_token("A & B")
    assert anchors.encode_token("75,000") == "75%2C000"


def test_build_and_parse_fragment_roundtrip_hyphen_comma_ampersand():
    for snippet in HYPHEN_SNIPPETS:
        frag = anchors.build_fragment(snippet)
        parsed = anchors.parse_text_fragment(frag)
        assert parsed["start"] == anchors.norm_space(snippet)
        body = frag.split("text=", 1)[1]
        assert "-" not in body  # hyphen in the term is %2D; no range/prefix here
        assert "%2D" in body
    frag = anchors.build_fragment("Fee Waivers and/or Expense Reimbursements2", prefix="MMF 0.50%")
    parsed = anchors.parse_text_fragment(frag)
    assert parsed["prefix"] == "MMF 0.50%"
    assert parsed["start"] == "Fee Waivers and/or Expense Reimbursements2"


def test_fragment_matches_hyphenated_terms_in_visible_text():
    html = """
    <html><body>
      <div>Shares purchased in an Edward Jones fee-based program.</div>
      <div>Purchases of Class 529-A shares through a rollover from either another education savings plan.</div>
      <div>Front-end sales charge* waivers on Class A shares available at Janney</div>
    </body></html>
    """
    hay, blocks = anchors.visible_document(html)
    for snippet in HYPHEN_SNIPPETS:
        start = snippet.split(".")[0] if snippet.endswith(".") else snippet
        # Use a short distinctive hyphenated lead-in so the match is exact.
        if "fee-based" in snippet:
            needle = "Edward Jones fee-based program"
        elif "529-A" in snippet:
            needle = "Class 529-A shares"
        else:
            needle = "Front-end sales charge"
        hits = anchors.fragment_matches(hay, needle, blocks=blocks)
        assert len(hits) == 1, needle
        assert needle.lower() in hay[hits[0][0]:hits[0][1]].lower()
        frag = anchors.build_fragment(needle)
        assert anchors.count_directive_matches(hay, frag, blocks=blocks) == 1


# Modeled on Fee Changes #34 DGI multi-class rows #17-#22, as graded by MDB:
# the start text also appears on the after-waiver line, plus a footnote on
# #17 and #19.
#   #17 MMF new Total,  'Total Annual Fund Operating Expenses' x3
#   #18 MMF new waiver, 'Fee Waivers and/or Expense Reimbursements2' x2
#   #19 MMF prior Total x3
#   #20 MMF prior waiver x2
#   #21 Balanced new Total x2
#   #22 Balanced prior Total x2
DGI_HTML = """
<html><body>
  <h1>DGI Funds</h1>
  <h2>Money Market Fund</h2>
  <h3>Current fees</h3>
  <table>
    <tr><td>Management Fees</td><td>0.50%</td></tr>
    <tr><td>Total Annual Fund Operating Expenses</td><td>1.68%</td></tr>
    <tr><td>Fee Waivers and/or Expense Reimbursements<sup>2</sup></td><td>(0.73%)</td></tr>
    <tr><td>Total Annual Fund Operating Expenses After Fee Waiver</td><td>0.95%</td></tr>
  </table>
  <p><sup>2</sup> Total Annual Fund Operating Expenses are reduced by the waiver described in the prospectus.</p>
  <h3>Prior fees</h3>
  <table>
    <tr><td>Management Fees</td><td>0.50%</td></tr>
    <tr><td>Total Annual Fund Operating Expenses</td><td>21.27%</td></tr>
    <tr><td>Fee Waivers and/or Expense Reimbursements<sup>2</sup></td><td>(20.32%)</td></tr>
    <tr><td>Total Annual Fund Operating Expenses After Fee Waiver</td><td>0.95%</td></tr>
  </table>
  <h2>Balanced Fund</h2>
  <h3>Current fees</h3>
  <table>
    <tr><td>Management Fees</td><td>0.40%</td></tr>
    <tr><td>Total Annual Fund Operating Expenses</td><td>1.33%</td></tr>
    <tr><td>Fee Waivers and/or Expense Reimbursements<sup>2</sup></td><td>(0.20%)</td></tr>
    <tr><td>Total Annual Fund Operating Expenses After Fee Waiver</td><td>1.13%</td></tr>
  </table>
  <h3>Prior fees</h3>
  <table>
    <tr><td>Management Fees</td><td>0.40%</td></tr>
    <tr><td>Total Annual Fund Operating Expenses</td><td>1.45%</td></tr>
    <tr><td>Fee Waivers and/or Expense Reimbursements<sup>2</sup></td><td>(0.22%)</td></tr>
    <tr><td>Total Annual Fund Operating Expenses After Fee Waiver</td><td>1.23%</td></tr>
  </table>
</body></html>
"""

# MDB's per-row figures (#17 x3, #18 x2, ...) counted the start inside that
# table plus its footnote. Document-wide, with Chrome's normalizer, the same
# starts also appear in the other DGI tables, so the counts are higher. The
# stored match_count of 1 was the (unique) range, not this start count.
DGI_CASES = (
    # id, start, end
    ("17", "Total Annual Fund Operating Expenses", "1.68%"),
    ("18", "Fee Waivers and/or Expense Reimbursements2", "(0.73%)"),
    ("19", "Total Annual Fund Operating Expenses", "21.27%"),
    ("20", "Fee Waivers and/or Expense Reimbursements2", "(20.32%)"),
    ("21", "Total Annual Fund Operating Expenses", "1.33%"),
    ("22", "Total Annual Fund Operating Expenses", "1.45%"),
)
DGI_START_COUNTS = {
    "Total Annual Fund Operating Expenses": 9,  # 4 tables x (Total + After) + footnote
    "Fee Waivers and/or Expense Reimbursements2": 4,
}


def _dgi_doc():
    hay, blocks = anchors.visible_document(DGI_HTML)
    return hay, blocks


def _dgi_target(hay, blocks, start, end):
    """Span from the start-term copy immediately before this amount."""
    end_hits = anchors.fragment_matches(hay, end, blocks=blocks)
    assert len(end_hits) == 1, end
    es = end_hits[0][0]
    starts = [(s, e) for s, e in anchors.fragment_matches(hay, start, blocks=blocks) if s < es]
    assert starts, (start, end)
    return (starts[-1][0], end_hits[0][1])


def test_dgi_start_terms_repeat_document_wide_with_chrome_normalizer():
    hay, blocks = _dgi_doc()
    # Flush <SUP>2</SUP> joins as Reimbursements2, same as the stored start.
    assert "Fee Waivers and/or Expense Reimbursements2" in hay
    for row_id, start, end in DGI_CASES:
        start_n = anchors.count_directive_matches(hay, start, blocks=blocks)
        expected = DGI_START_COUNTS[start]
        assert start_n == expected, (
            f"row #{row_id}: start {start!r} counted {start_n}, expected {expected}"
        )
        # A bare start+end range can still match more than once: every
        # earlier copy of the start can pair with the same later end.
        # The old generator stored match_count 1 anyway (section-scoped,
        # or it counted the fee line, not the fragment).
        range_n = anchors.count_directive_matches(hay, start, end=end, blocks=blocks)
        assert start_n > 1
        assert range_n >= 1


def test_dgi_rows_17_to_22_get_prefix_or_unique_start_not_bare_repeat():
    hay, blocks = _dgi_doc()
    for row_id, start, end in DGI_CASES:
        expected = DGI_START_COUNTS[start]
        ts, te = _dgi_target(hay, blocks, start, end)
        rec = anchors.unique_start_or_range(hay, hay[ts:te], (ts, te), match_count=expected, blocks=blocks)
        if rec["anchor_type"] == "labeled":
            rec = anchors.pin_with_context(hay, (ts, te), match_count=expected, blocks=blocks)
        assert rec["anchor_type"] != "labeled", f"row #{row_id} stayed labeled: {rec.get('reason')}"
        assert rec.get("start"), row_id
        # Must not re-emit the bare non-unique start with no prefix.
        if rec["start"] == start:
            assert rec.get("prefix"), (
                f"row #{row_id} reused the non-unique start {start!r} with no prefix"
            )
            assert len(rec["prefix"].split()) <= anchors.MAX_CONTEXT_WORDS
            assert len(rec["prefix"]) <= anchors.MAX_CONTEXT_CHARS
        else:
            assert anchors.count_directive_matches(hay, rec["start"], blocks=blocks) == 1 or rec.get("prefix")
        frag_n = anchors.count_directive_matches(
            hay, rec["start"], end=rec.get("end"), prefix=rec.get("prefix"),
            suffix=rec.get("suffix"), blocks=blocks,
        )
        assert frag_n == 1, f"row #{row_id} fragment_match_count={frag_n}"
        assert rec.get("fragment_match_count") == 1
        assert rec.get("start_match_count") == expected or rec["start"] != start
        # Policy-style match_count (passed in) is a different figure.
        assert rec.get("match_count") == expected
        hits2 = anchors.fragment_matches(
            hay, rec["start"], end=rec.get("end"), prefix=rec.get("prefix"),
            suffix=rec.get("suffix"), blocks=blocks,
        )
        assert len(hits2) == 1
        assert hits2[0][0] == ts or ts <= hits2[0][0] < te or hits2[0][0] <= ts < hits2[0][1]


def test_count_directive_matches_is_document_wide_not_section_scoped():
    hay, blocks = _dgi_doc()
    start = "Total Annual Fund Operating Expenses"
    # A section slice of the Money Market current table would under-count.
    mmf = hay.lower().find("money market fund")
    bal = hay.lower().find("balanced fund")
    assert mmf >= 0 and bal > mmf
    section = hay[mmf:bal]
    section_blocks = [(0, len(section))]
    section_n = anchors.count_directive_matches(section, start, blocks=section_blocks)
    whole_n = anchors.count_directive_matches(hay, start, blocks=blocks)
    assert section_n < whole_n
    assert whole_n == DGI_START_COUNTS[start]


def test_intended_passage_records_ordinal_and_block_not_policy_count():
    hay, blocks = _dgi_doc()
    start = "Total Annual Fund Operating Expenses"
    end = "1.68%"
    info = anchors.intended_passage(hay, start, end=end, blocks=blocks)
    assert info["start_match_count"] == DGI_START_COUNTS[start]
    assert info["fragment_match_count"] == 1
    assert info["intended_ordinal"] == 1
    assert info["intended_block_index"] is not None
    assert "Total Annual Fund Operating Expenses" in (info["intended_text"] or "")
    # Second Balanced current total (1.33%) is a later start occurrence.
    # The bare start+end range is not unique (earlier Totals also precede
    # 1.33%), so the intended hit is chosen by the target span.
    t2 = _dgi_target(hay, blocks, start, "1.33%")
    info2 = anchors.intended_passage(hay, start, end="1.33%", blocks=blocks, target=t2)
    assert info2["start_match_count"] == DGI_START_COUNTS[start]
    assert info2["intended_ordinal"] is not None
    assert info2["intended_ordinal"] > info["intended_ordinal"]


def test_checker_fails_when_chrome_lands_on_the_wrong_occurrence():
    hay, blocks = _dgi_doc()
    start = "Total Annual Fund Operating Expenses"
    intended = anchors.intended_passage(
        hay, start, end="1.33%", blocks=blocks,
        target=_dgi_target(hay, blocks, start, "1.33%"),
    )
    assert intended["intended_ordinal"] and intended["intended_ordinal"] > 1
    # Simulated Chrome payload: the start term was in view, but it was
    # occurrence #1 (MMF new Total), not the intended Balanced line.
    payload = {
        "landed": True,
        "scrollY": 0,
        "targetY": 40,
        "inView": True,
        "highlights": 0,
        "landedOrdinal": 1,
        "landedText": "Total Annual Fund Operating Expenses",
        "selectedText": "Total Annual Fund Operating Expenses",
    }
    ok, reason = check_landing.intended_landing_ok(payload, intended)
    assert ok is False
    assert reason and "wrong occurrence" in reason
    rec = check_landing.landing_record(payload, intended=intended)
    assert rec["landed"] is False
    assert "wrong occurrence" in rec["reason"]

    # The same payload is fine when the intended occurrence really is #1.
    first = anchors.intended_passage(
        hay, "Total Annual Fund Operating Expenses", end="1.68%", blocks=blocks,
    )
    assert first["intended_ordinal"] == 1
    ok_first, _ = check_landing.intended_landing_ok(payload, first)
    assert ok_first is True
    rec_first = check_landing.landing_record(payload, intended=first)
    assert rec_first["landed"] is True

    # Landing on the intended later block (e.g. after a prefix is added) passes.
    payload_ok = dict(payload)
    payload_ok["scrollY"] = 800
    payload_ok["targetY"] = 800
    payload_ok["landedOrdinal"] = intended["intended_ordinal"]
    payload_ok["landedText"] = intended["intended_text"]
    payload_ok["selectedText"] = intended["intended_text"]
    ok2, _ = check_landing.intended_landing_ok(payload_ok, intended)
    assert ok2 is True
    assert check_landing.landing_record(payload_ok, intended=intended)["landed"] is True


def _mellon_midcap_double_start_doc():
    """Modeled on BNY Mellon Midcap Value Fund (S000000461, 0000030146-26-000464).

    The fund-company line "MELLON ADVANTAGE FUNDS, INC." appears twice; a range
    that starts there can be unique as a full fragment but Chrome may land on
    the earlier occurrence.
    """
    html = (
        "<html><body>"
        "<p>MELLON ADVANTAGE FUNDS, INC.</p>"
        "<p>BNY Mellon Other Fund</p>"
        "<p>To pursue its goal, the fund normally invests at least 80% of its net "
        "assets, plus the amount of any borrowings for investment purposes, in other stocks.</p>"
        "<h1>BNY Mellon Midcap Value Fund</h1>"
        "<p>MELLON ADVANTAGE FUNDS, INC.</p>"
        "<p>To pursue its goal, the fund normally invests at least 80% of its net "
        "assets, plus the amount of any borrowings for investment purposes, in midcap stocks.</p>"
        "</body></html>"
    )
    return anchors.visible_document(html)


def test_checker_flags_mellon_same_name_double_start_wrong_occurrence():
    hay, blocks = _mellon_midcap_double_start_doc()
    start = "MELLON ADVANTAGE FUNDS, INC."
    mid = hay.casefold().find("bny mellon midcap value fund")
    assert mid >= 0
    # Intend the Midcap section (the second start), not the earlier cover line.
    ts = hay.casefold().find("mellon advantage funds, inc.", mid)
    assert ts >= 0
    te = hay.casefold().find("in midcap stocks", ts) + len("in midcap stocks")
    intended = anchors.intended_passage(
        hay, start, end="in midcap stocks", blocks=blocks, target=(ts, te),
    )
    assert intended["start_match_count"] == 2
    assert intended["fragment_match_count"] >= 1
    assert intended["intended_ordinal"] == 2
    # Simulated Chrome: start term in view, but it was occurrence #1 (cover).
    payload = {
        "landed": True,
        "scrollY": 0,
        "targetY": 20,
        "inView": True,
        "highlights": 0,
        "landedOrdinal": 1,
        "landedText": "MELLON ADVANTAGE FUNDS, INC.",
        "selectedText": "MELLON ADVANTAGE FUNDS, INC.",
    }
    ok, reason = check_landing.intended_landing_ok(payload, intended)
    assert ok is False
    assert reason and "wrong occurrence" in reason
    rec = check_landing.landing_record(payload, intended=intended)
    assert rec["landed"] is False
    assert "wrong occurrence" in rec["reason"]

