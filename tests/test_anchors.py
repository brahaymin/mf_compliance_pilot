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


def test_reserved_locators_are_not_implemented(tmp_path):
    cache, doc = _doc(tmp_path, UNIQUE_DOC)
    for rule in ("fee_schedule", "waiver", "rule_row", "etf_prospectus"):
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
    cache, _ = _doc(tmp_path, CONTEXT_DOC_NO_CUE)
    rec = anchors.anchor_for(
        cache, tmp_path / "filing.htm", "0000000000-26-000004", "Names",
        "S000000002", "names_policy",
        {"policy_sentence": POLICY, "fund_name": "Beta Bond Fund", "other_funds_count": 1,
         "sibling_fund_names": ["Alpha Bond Fund"]},
    )
    assert rec["anchor_type"] == "labeled"
    assert rec["reason"]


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
