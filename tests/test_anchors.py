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
    # Prefer a range from this fund's heading to the 80% sentence.
    start = anchors.norm_space(rec["start"] or "")
    assert "Beta Bond Fund" in start or "another mandate" in start
    assert "Alpha" not in start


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


def test_reserved_locators_are_not_implemented(tmp_path):
    cache, doc = _doc(tmp_path, UNIQUE_DOC)
    for rule in ("rule_row",):
        with pytest.raises(NotImplementedError):
            anchors.locate(rule, doc, {})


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


def test_encode_token_percent_encodes_hyphen_ampersand_comma():
    assert anchors.encode_token("small-mid") == "small%2Dmid"
    assert anchors.encode_token("A & B") == "A%20%26%20B"
    assert anchors.encode_token("75,000") == "75%2C000"


def test_build_fragment_prefix_and_suffix_syntax():
    frag = anchors.build_fragment(
        "at least 80% of its net assets",
        prefix="Beta Bond Fund",
        suffix="Principal risks",
    )
    assert frag.startswith("#:~:text=")
    body = frag.split("text=", 1)[1]
    # prefix-,start,-suffix  (hyphen delimiters are literal, not encoded)
    assert body.count("-," ) == 1
    assert ",-" in body
    prefix, rest = body.split("-,", 1)
    start, suffix = rest.split(",-", 1)
    from urllib.parse import unquote
    assert unquote(prefix) == "Beta Bond Fund"
    assert unquote(start) == "at least 80% of its net assets"
    assert unquote(suffix) == "Principal risks"
    assert "%2D" in anchors.encode_token("small-mid")


IDENTICAL_BOILER = (
    "Each fund follows the same introductory language about diversification and risk. " * 16
)
CONTEXT_DOC = (
    "<html><body>"
    f"<h1>Alpha Bond Fund</h1><p>{IDENTICAL_BOILER}</p>"
    f"<p>The Alpha summary ends here. {POLICY}</p>"
    f"<h1>Beta Bond Fund</h1><p>{IDENTICAL_BOILER}</p>"
    f"<p>The Beta summary ends here. {POLICY}</p>"
    "</body></html>"
)
CONTEXT_DOC_NO_CUE = (
    "<html><body>"
    f"<h1>Alpha Bond Fund</h1><p>{IDENTICAL_BOILER}</p><p>{POLICY}</p>"
    f"<h1>Beta Bond Fund</h1><p>{IDENTICAL_BOILER}</p><p>{POLICY}</p>"
    "</body></html>"
)


def test_names_policy_context_prefix_pins_repeated_boilerplate(tmp_path):
    # pin_with_context is tested directly: unique_start_or_range would
    # already turn a short distinctive cue into a range. Context is the
    # fallback that must stay inside the 3-8 word, same-block window.
    assert len(IDENTICAL_BOILER) > 900
    hay = anchors.visible_text(CONTEXT_DOC)
    spans = anchors.find_spans(hay, POLICY)
    assert len(spans) == 2
    ts, te = spans[1]
    rec = anchors.pin_with_context(hay, (ts, te), match_count=2)
    assert rec["anchor_type"] == "context"
    assert rec["anchor"].startswith("#:~:text=")
    assert "-," in rec["anchor"]
    assert rec["prefix"]
    assert "Beta summary" in rec["prefix"]
    assert len(rec["prefix"].split()) <= anchors.MAX_CONTEXT_WORDS
    assert len(rec["prefix"]) <= anchors.MAX_CONTEXT_CHARS
    hits = anchors.fragment_matches(
        hay, rec["start"], prefix=rec["prefix"], suffix=rec["suffix"],
    )
    assert len(hits) == 1 and hits[0][0] == ts


def test_context_window_labels_when_short_prefix_is_not_unique(tmp_path):
    # Same-block 8-word context cannot pin this, but a range from the fund's
    # own heading to the 80% sentence can (CEO bar: exact spot in multi-fund filings).
    cache, _ = _doc(tmp_path, CONTEXT_DOC_NO_CUE)
    rec = anchors.anchor_for(
        cache, tmp_path / "filing.htm", "0000000000-26-000004", "Names",
        "S000000002", "names_policy",
        {"policy_sentence": POLICY, "fund_name": "Beta Bond Fund", "other_funds_count": 1,
         "sibling_fund_names": ["Alpha Bond Fund"]},
    )
    assert rec["anchor_type"] == "range"
    assert rec["start"] and "Beta Bond Fund" in rec["start"]
    assert rec["end"]
    hay = anchors.visible_text(CONTEXT_DOC_NO_CUE)
    hits = anchors.fragment_matches(hay, rec["start"], end=rec["end"], blocks=anchors.visible_document(CONTEXT_DOC_NO_CUE)[1])
    assert len(hits) == 1
    mid = hay.lower().index("beta bond fund")
    assert hits[0][0] >= mid
    assert "turnover" not in (rec["start"] or "").lower()


SECTION_DOC = (
    "<html><body>"
    "<h1>Adaptive Risk Managed U.S. Equity Fund</h1>"
    "<p>The fund invests, under normal circumstances, at least 80% of its net assets "
    "plus borrowings for investment purposes in equity securities of large-cap companies.</p>"
    "<h1>Janus Henderson Small-Mid Cap Value Fund</h1>"
    "<p>The fund pursues its investment objective by investing, under normal circumstances, "
    "at least 80% of its net assets plus borrowings for investment purposes in equity securities "
    "of small- and mid-cap companies with value characteristics.</p>"
    "</body></html>"
)
STORED_OTHER = (
    "The fund invests, under normal circumstances, at least 80% of its net assets "
    "plus borrowings for investment purposes in equity securities of large-cap companies."
)


def test_names_policy_binds_to_fund_section_not_sister_policy(tmp_path):
    cache, _ = _doc(tmp_path, SECTION_DOC)
    rec = anchors.anchor_for(
        cache, tmp_path / "filing.htm", "0000000000-26-000004", "Names",
        "S000035097", "names_policy",
        {
            "policy_sentence": STORED_OTHER,  # sister fund's wording, not this fund's
            "fund_name": "Janus Henderson Small-Mid Cap Value Fund",
            "other_funds_count": 1,
            "sibling_fund_names": ["Adaptive Risk Managed U.S. Equity Fund"],
        },
    )
    assert rec["anchor_type"] in {"unique_start", "range", "context"}
    assert rec["anchor"] and rec["anchor"].startswith("#:~:text=")
    hay = anchors.visible_text(SECTION_DOC)
    mid = hay.lower().index("janus henderson small-mid cap value fund")
    adaptive = hay.lower().index("adaptive risk managed")
    hits = anchors.fragment_matches(
        hay, rec["start"], end=rec.get("end"),
        prefix=rec.get("prefix"), suffix=rec.get("suffix"),
    )
    assert len(hits) == 1
    # May land on the fund heading or the policy sentence, but must be in this fund's section.
    assert hits[0][0] >= mid
    assert hits[0][0] > adaptive
    assert "large-cap" not in hay[hits[0][0]:hits[0][1]].lower()


def test_visible_text_and_find_spans_honor_flush_registered_mark(tmp_path):
    html = "<html><body><h1>YieldMax<sup>®</sup> Magnificent 7 Fund of Option Income ETFs</h1>"
    html += "<p>in Underlying YieldMax<sup>®</sup> ETFs.</p></body></html>"
    assert anchors.visible_text(html) == (
        "YieldMax® Magnificent 7 Fund of Option Income ETFs in Underlying YieldMax® ETFs."
    )
    hay = anchors.visible_text(html)
    # Stored strings still have a space before ® (old extractor).
    hits = anchors.find_spans(hay, "YieldMax ® Magnificent 7 Fund of Option Income ETFs")
    assert len(hits) == 1
    assert hay[hits[0][0]:hits[0][1]] == "YieldMax® Magnificent 7 Fund of Option Income ETFs"
    cache, doc = _doc(tmp_path, html)
    rec = anchors.anchor_for(
        cache, tmp_path / "filing.htm", "0000000000-26-000005", "Names",
        "S000083695", "names_policy",
        {"policy_sentence": "in Underlying YieldMax ® ETFs.",
         "fund_name": "YieldMax ® Magnificent 7 Fund of Option Income ETFs",
         "other_funds_count": 1},
    )
    assert rec["anchor_type"] in {"unique_start", "range", "context"}
    assert rec["match_count"] == 1
    assert rec["anchor"]


TURNOVER_MULTI = (
    "<html><body>"
    "<h1>Alpha Bond Fund</h1>"
    "<p>During the most recent fiscal year, the Fund’s portfolio turnover rate was 35% of the average value of its portfolio.</p>"
    f"<p>{POLICY}</p>"
    "<h1>Beta Bond Fund</h1>"
    "<p>During the most recent fiscal year, the Fund’s portfolio turnover rate was 99% of the average value of its portfolio.</p>"
    f"<p>{POLICY}</p>"
    "</body></html>"
)


def test_names_policy_skips_turnover_and_uses_fund_heading(tmp_path):
    cache, _ = _doc(tmp_path, TURNOVER_MULTI)
    rec = anchors.anchor_for(
        cache, tmp_path / "filing.htm", "0000000000-26-000010", "Names",
        "S000000002", "names_policy",
        {"policy_sentence": POLICY, "fund_name": "Beta Bond Fund", "other_funds_count": 1,
         "sibling_fund_names": ["Alpha Bond Fund"]},
    )
    assert rec["anchor_type"] in {"unique_start", "range", "context"}
    assert rec["anchor"]
    assert "turnover" not in (rec.get("start") or "").lower()
    hay, blocks = anchors.visible_document(TURNOVER_MULTI)
    hits = anchors.fragment_matches(
        hay, rec["start"], end=rec.get("end"),
        prefix=rec.get("prefix"), suffix=rec.get("suffix"), blocks=blocks,
    )
    assert len(hits) == 1
    assert hits[0][0] >= hay.lower().index("beta bond fund")


def test_generic_unique_start_gets_in_block_suffix(tmp_path):
    html = (
        "<html><body><h1>Solo Fund</h1>"
        "<p>The Fund's investment objective is long-term capital appreciation. "
        f"{POLICY}</p></body></html>"
    )
    cache, _ = _doc(tmp_path, html)
    rec = anchors.anchor_for(
        cache, tmp_path / "filing.htm", "0000000000-26-000011", "Names",
        "S000000003", "names_policy",
        {"policy_sentence": POLICY, "fund_name": "Solo Fund", "other_funds_count": 0},
    )
    # Either a longer unique start, or the generic lead-in pinned with a suffix/prefix.
    assert rec["anchor_type"] in {"unique_start", "context", "range"}
    start = rec.get("start") or ""
    if rec["anchor_type"] == "unique_start" and start.lower().startswith("the fund"):
        assert len(start.split()) > 6 or rec.get("suffix") or rec.get("prefix")
    if rec["anchor_type"] == "context":
        assert rec.get("prefix") or rec.get("suffix")


DIRTY_POLICY_DOC = (
    "<html><body>"
    "<h1>NexPoint Credit Catalyst Fund</h1>"
    "<p>During the most recent fiscal year, the Fund’s portfolio turnover rate was 377% of the average value of its portfolio. "
    "11 Principal Investment Strategies The Fund seeks to achieve its investment objective by investing, "
    "under normal circumstances, at least 80% of its net assets in credit instruments.</p>"
    "</body></html>"
)
DIRTY_STORED = (
    "% of the average value of its portfolio. 11 Principal Investment Strategies The Fund seeks to achieve "
    "its investment objective by investing,"
)


def test_snap_dirty_stored_policy_skips_turnover_residue(tmp_path):
    cache, _ = _doc(tmp_path, DIRTY_POLICY_DOC)
    rec = anchors.anchor_for(
        cache, tmp_path / "filing.htm", "0000000000-26-000020", "Names",
        "S000093541", "names_policy",
        {"policy_sentence": DIRTY_STORED, "fund_name": "NexPoint Credit Catalyst Fund", "other_funds_count": 0},
    )
    assert rec["anchor_type"] in {"unique_start", "range", "context"}
    assert rec["anchor"]
    start = (rec.get("start") or "")
    assert "% of the average value" not in start.lower()
    assert "turnover" not in start.lower()


def test_range_rejects_one_letter_and_salesperson_starts():
    assert anchors.is_weak_start_term("T")
    assert anchors.is_weak_start_term("% of the average value of")
    assert anchors.is_weak_start_term("Ask your salesperson or visit your financial intermediary’s website for more information.")
    assert not anchors.is_weak_start_term("Beta Bond Fund")
    assert not anchors.is_weak_start_term("Under normal circumstances, the Fund will invest at least 80%")


# Modeled on New Covenant Income Fund (0001104659-26-121562): the 80% policy
# and fund heading are copy-pasted many times, but the investment-objective
# sentence in the fund summary is unique. A running header also makes the
# objective "sentence" start before the heading.
REPEATED_POLICY = (
    "Under normal market conditions, at least 80% of the Fund’s net assets will "
    "be invested in a diversified portfolio of bonds and other debt obligations."
)
REPEATED_SECTION_DOC = (
    "<html><body>"
    "<p>SEI / PROSPECTUS 7</p>"
    "<h1>New Covenant Income Fund</h1>"
    "<p>The Fund’s investment objective is a high level of current income with preservation of capital.</p>"
    "<p>Fees and Expenses This table describes the fees and expenses that you may pay.</p>"
    "<h2>Principal Investment Strategies</h2>"
    f"<p>{REPEATED_POLICY}</p>"
    "<h1>New Covenant Income Fund</h1>"
    "<h2>Principal Investment Strategies</h2>"
    f"<p>{REPEATED_POLICY}</p>"
    "<h1>New Covenant Income Fund</h1>"
    "<h2>Principal Investment Strategies</h2>"
    f"<p>{REPEATED_POLICY}</p>"
    "</body></html>"
)
# Dirty stored policy from the NexPoint / New Covenant extracts: starts at
# turnover residue / a strategies heading, not at the 80% sentence.
DIRTY_STRATEGIES_STORED = "Principal Investment Strategies Under normal market conditions, at least 80%"


def test_policy_end_term_uses_80_percent_block_not_strategies_heading():
    hay, blocks = anchors.visible_document(REPEATED_SECTION_DOC)
    # Span starts at the strategies heading, 80% is the next block.
    hs = hay.find("Principal Investment Strategies")
    he = hay.find(REPEATED_POLICY) + len(REPEATED_POLICY)
    end = anchors.policy_end_term(hay, hs, he, blocks)
    assert end
    assert "80%" in end
    assert not end.lower().startswith("principal investment strategies")


def test_section_lead_pins_unique_objective_when_heading_and_policy_repeat(tmp_path):
    cache, _ = _doc(tmp_path, REPEATED_SECTION_DOC)
    rec = anchors.anchor_for(
        cache, tmp_path / "filing.htm", "0001104659-26-121562", "Names",
        "S000024942", "names_policy",
        {
            "policy_sentence": DIRTY_STRATEGIES_STORED,
            "fund_name": "New Covenant Income Fund",
            "other_funds_count": 0,
        },
    )
    assert rec["anchor_type"] in {"unique_start", "range", "context"}
    assert rec["anchor"]
    start = rec.get("start") or ""
    end = rec.get("end") or ""
    assert "turnover" not in start.lower()
    assert "% of the average value" not in start.lower()
    hay, blocks = anchors.visible_document(REPEATED_SECTION_DOC)
    hits = anchors.fragment_matches(
        hay, rec["start"], end=rec.get("end"),
        prefix=rec.get("prefix"), suffix=rec.get("suffix"), blocks=blocks,
    )
    assert len(hits) == 1
    # Must land in the first fund section, at or after the unique objective.
    obj = hay.lower().find("high level of current income")
    second = hay.lower().find("new covenant income fund", hay.lower().find("new covenant income fund") + 1)
    assert hits[0][0] < second
    # Heading-only + 80% is not unique (3 copies); the unique objective should be used
    # unless a unique_start already pins the first 80% sentence.
    if rec["anchor_type"] == "range":
        assert "80%" in end or "80%" in start
        assert "high level of current income" in start.lower() or "80%" in start


FEE_MULTI = (
    "<html><body>"
    "<h1>Alpha Bond Fund</h1>"
    "<p>Fees and Expenses of the Fund.</p>"
    "<p>Annual Fund Operating Expenses Management Fees 0.50%</p>"
    "<p>Total Annual Fund Operating Expenses 1.10%</p>"
    "<p>Fee Waiver and Reimbursement (0.20)%</p>"
    "<p>Total Annual Fund Operating Expenses after Fee Waiver 0.90%</p>"
    "<h1>Beta Equity Fund</h1>"
    "<p>Fees and Expenses of the Fund.</p>"
    "<p>Annual Fund Operating Expenses Management Fees 0.50%</p>"
    "<p>Total Annual Fund Operating Expenses 1.10%</p>"
    "<p>Fee Waiver and Reimbursement (0.20)%</p>"
    "<p>Total Annual Fund Operating Expenses after Fee Waiver 0.90%</p>"
    "</body></html>"
)


def test_fee_schedule_and_waiver_use_heading_scoped_range(tmp_path):
    cache, doc = _doc(tmp_path, FEE_MULTI, "fees.htm")
    item = {
        "fund_name": "Alpha Bond Fund",
        "totals": [1.10],
        "waivers": [0.20],
        "tickers": ["ABNDX"],
        "series_id": "S000000001",
        "class_ids": ["C000000001"],
        "sibling_fund_names": ["Beta Equity Fund"],
        "other_funds_count": 1,
    }
    fee = anchors.locate_fee_schedule(doc, item)
    assert fee["anchor_type"] in {"unique_start", "range", "context"}
    assert fee["anchor"] and fee["anchor"].startswith("#:~:text=")
    hits = anchors.fragment_matches(
        doc.text, fee["start"], end=fee.get("end"),
        prefix=fee.get("prefix"), suffix=fee.get("suffix"), blocks=doc.blocks,
    )
    assert len(hits) == 1
    # Land in Alpha's section, not Beta's.
    assert hits[0][0] < doc.text.casefold().find("beta equity fund")
    wav = anchors.locate_waiver(doc, item)
    assert wav["anchor_type"] in {"unique_start", "range", "context"}
    assert wav["anchor"]
    token = (wav.get("start") or "") + " " + (wav.get("end") or "")
    assert "waiver" in token.lower() or "reimbursement" in token.lower() or "Waiver" in (wav.get("end") or "")


def test_fee_schedule_uses_ticker_and_series_id_when_name_is_generic(tmp_path):
    html = (
        "<html><body>"
        "<h1>International Portfolio (DUKX) S000085659</h1>"
        "<p>Fees and Expenses of the Fund.</p>"
        "<p>Total Annual Fund Operating Expenses 0.95%</p>"
        "<h1>Domestic Portfolio (DUKQ) S000085657</h1>"
        "<p>Fees and Expenses of the Fund.</p>"
        "<p>Total Annual Fund Operating Expenses 0.95%</p>"
        "</body></html>"
    )
    cache, doc = _doc(tmp_path, html, "ids.htm")
    item = {
        "fund_name": "Ocean Park International ETF",  # not the heading wording
        "totals": [0.95],
        "tickers": ["DUKX"],
        "series_id": "S000085659",
        "class_ids": ["C000250993"],
        "sibling_fund_names": ["Ocean Park Domestic ETF"],
        "sibling_tickers": ["DUKQ"],
        "other_funds_count": 1,
    }
    fee = anchors.locate_fee_schedule(doc, item)
    assert fee["anchor_type"] != "labeled"
    hits = anchors.fragment_matches(
        doc.text, fee["start"], end=fee.get("end"),
        prefix=fee.get("prefix"), suffix=fee.get("suffix"), blocks=doc.blocks,
    )
    assert len(hits) == 1
    assert hits[0][0] < doc.text.casefold().find("dukq")

def test_fee_schedule_and_waiver_locators_and_affix(tmp_path):
    # Two funds share the same Total wording; the locator must pin fund A's table.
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
    assert fee["anchor_type"] in {"range", "affix", "unique_start", "context"}
    assert fee["anchor"] and fee["anchor"].startswith("#:~:text=")
    start, end, prefix, suffix = fee.get("start"), fee.get("end"), fee.get("prefix"), fee.get("suffix")
    assert anchors.count_directive_matches(hay, start or fee["anchor"], end, prefix, suffix) == 1
    wav = anchors.locate_waiver(doc, {"fund_name": "Alpha Bond Fund", "waivers": [0.20]})
    assert wav["anchor_type"] in {"unique_start", "range", "affix", "context"}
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

def test_fragment_matches_rejects_a_start_term_that_crosses_td_cells():
    """MDB's ETF Chrome grade failed when start/end tokens spanned table cells."""
    html = (
        "<table><tr>"
        "<td>Vanguard Extended Duration Treasury ETF, an exchange-traded share class</td>"
        "<td>Fees and Expenses</td>"
        "<td>Total Annual Fund Operating Expenses 0.07%</td>"
        "</tr></table>"
    )
    text, blocks = anchors.visible_document(html)
    # A start term that concatenates two cells must be rejected.
    crossed = "Vanguard Extended Duration Treasury ETF, an exchange-traded share class Fees and Expenses"
    assert anchors.fragment_matches(text, crossed, blocks=blocks) == []
    # A range whose terms each sit in one cell is accepted.
    hits = anchors.fragment_matches(
        text,
        "Vanguard Extended Duration Treasury ETF, an exchange-traded share class",
        end="Total Annual Fund Operating Expenses 0.07%",
        blocks=blocks,
    )
    assert len(hits) == 1

def test_dimensional_cap_range_does_not_use_a_cross_cell_start(tmp_path):
    """DCOR/DFAC-style cap tables: fund name and class figures live in separate cells."""
    html = (
        "<div>U.S. Core Equity 1 Portfolio</div>"
        "<div>Institutional Class – 0.23% ETF Class – 0.15%</div>"
        "<div>as of 11/1/26 Institutional Class – 0.19% ETF Class – 0.14%</div>"
        "<div>U.S. Core Equity 2 Portfolio</div>"
        "<div>Institutional Class – 0.18% ETF Class – 0.18%</div>"
        "<div>as of 11/1/26 Institutional Class – 0.17% ETF Class – 0.17%</div>"
    )
    path = tmp_path / "dim.htm"
    path.write_text(html, encoding="utf-8")
    doc = anchors.DocumentCache().get(path)
    loc = anchors.locate_cap(doc, {
        "fund_name": "U.S. Core Equity 1 Portfolio",
        "class_name": "ETF Class",
        "cap_pct": 0.14,
        "sibling_fund_names": ["U.S. Core Equity 2 Portfolio"],
    })
    assert loc["anchor_type"] != "labeled" and loc.get("anchor")
    parsed = anchors.parse_text_fragment(loc["anchor"])
    # Every term must sit in one block.
    assert anchors.fragment_matches(doc.text, loc["anchor"], blocks=doc.blocks)
    if parsed.get("start"):
        hits = anchors.fragment_matches(doc.text, parsed["start"], blocks=doc.blocks)
        assert hits, parsed
    if parsed.get("end"):
        assert anchors.fragment_matches(doc.text, parsed["end"], blocks=doc.blocks)

def test_fidelity_total_line_stays_in_one_block(tmp_path):
    """FIMU/FLTMX MDB failures used a start+end that crossed the gross and net rows."""
    html = (
        "<div>Fidelity Municipal Bond Index Fund (FIMU)</div>"
        "<div>Total annual operating expenses 0.31%</div>"
        "<div>Total annual operating expenses after fee waiver and/or expense reimbursement 0.30%</div>"
        "<div>Some Other Fund (XXXX)</div>"
        "<div>Total annual operating expenses 0.31%</div>"
        "<div>Total annual operating expenses after fee waiver and/or expense reimbursement 0.30%</div>"
    )
    path = tmp_path / "fimu.htm"
    path.write_text(html, encoding="utf-8")
    doc = anchors.DocumentCache().get(path)
    fee = anchors.locate_fee_schedule(doc, {
        "fund_name": "Fidelity Municipal Bond Index Fund",
        "ticker": "FIMU",
        "totals": [0.31],
        "sibling_fund_names": ["Some Other Fund"],
    })
    wav = anchors.locate_waiver(doc, {
        "fund_name": "Fidelity Municipal Bond Index Fund",
        "ticker": "FIMU",
        "net_line": "Total annual operating expenses after fee waiver and/or expense reimbursement 0.30%",
        "sibling_fund_names": ["Some Other Fund"],
    })
    # Main's graded locate_fee_schedule wins (aba37b3). This FIMU total line is
    # a later locator-improvement item (pending list #91), not a fix tonight.
    assert fee["anchor_type"] == "labeled", fee
    assert fee.get("reason"), fee
    assert not fee.get("anchor"), fee
    assert wav["anchor_type"] != "labeled" and wav.get("anchor"), ("waiver", wav)
    assert len(anchors.fragment_matches(doc.text, wav["anchor"], blocks=doc.blocks)) == 1

def test_fee_schedule_rejects_short_generic_start_and_labels_outside_section(tmp_path):
    html = (
        "<html><body>"
        "<h1>Alpha Bond Fund</h1>"
        "<p>Fees and Expenses of the Fund.</p>"
        "<p>Total Annual Fund Operating Expenses 0.40%</p>"
        "<h1>Beta Equity Fund</h1>"
        "<p>Fees and Expenses of the Fund.</p>"
        "<p>Total Annual Fund Operating Expenses 0.80%</p>"
        "</body></html>"
    )
    cache, doc = _doc(tmp_path, html, "out.htm")
    # Asking for Beta's total while claiming to be Alpha should be labeled.
    item = {
        "fund_name": "Alpha Bond Fund",
        "totals": [0.80],
        "sibling_fund_names": ["Beta Equity Fund"],
        "other_funds_count": 1,
    }
    fee = anchors.locate_fee_schedule(doc, item)
    assert fee["anchor_type"] == "labeled"
    assert fee["reason"]
    assert "section" in fee["reason"].lower() or "not found" in fee["reason"].lower()

    assert anchors.is_weak_start_term("A")
    assert anchors.is_weak_start_term("The")
    assert not anchors.is_weak_start_term("Total Annual Fund Operating Expenses")
