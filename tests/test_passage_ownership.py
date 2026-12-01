"""Regression tests for check_passage_ownership (MDB Names #32 sealed-grade rows)."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import anchors  # noqa: E402

FIXTURE = ROOT / "tests/fixtures/passage_ownership_cases.json"
CASES = json.loads(FIXTURE.read_text())


def _run(case):
    return anchors.check_passage_ownership(
        case["hay"],
        passage=case.get("passage"),
        fund_name=case["fund_name"],
        self_names=case.get("self_names"),
        other_names=case.get("other_names"),
        policy_sentence=case.get("policy_sentence"),
        start=case.get("start"),
        end=case.get("end"),
        fragment=case.get("fragment"),
        intended_ordinal=case.get("intended_ordinal"),
    )


@pytest.mark.parametrize("case", CASES["fail"], ids=lambda c: c["series_id"])
def test_mdb_fail_rows_fail_the_gate(case):
    out = _run(case)
    assert out["ok"] is False
    assert out["reason"] == case["expect_reason"]
    assert out["reason"] in anchors.PASSAGE_OWNERSHIP_REASONS


@pytest.mark.parametrize("case", CASES["pass"], ids=lambda c: c["series_id"])
def test_mdb_pass_rows_pass_the_gate(case):
    out = _run(case)
    assert out["ok"] is True
    assert out["reason"] is None


def test_fixture_covers_all_eight_fails_and_includes_s000000016():
    fail_ids = {c["series_id"] for c in CASES["fail"]}
    pass_ids = {c["series_id"] for c in CASES["pass"]}
    assert len(CASES["fail"]) == 8
    assert "S000000016" in pass_ids
    assert not fail_ids & pass_ids


def test_ownership_undetermined_when_no_fund_heading():
    hay = (
        "A prospectus preface with no fund title. "
        "Under normal circumstances, the Fund will invest at least 80% of its "
        "net assets in equity securities of U.S. companies."
    )
    start = (
        "Under normal circumstances, the Fund will invest at least 80% of its "
        "net assets in equity securities of U.S. companies."
    )
    out = anchors.check_passage_ownership(
        hay, fund_name="Alpha Growth Fund", start=start, policy_sentence=start
    )
    assert out == {"ok": False, "reason": "ownership_undetermined"}


def test_wrong_fund_when_nearest_heading_is_another_fund():
    hay = (
        "Alpha Bond Fund seeks current income. "
        "Under normal circumstances, the Fund will invest at least 80% of its "
        "net assets in bonds. "
        "Beta Bond Fund seeks total return. "
        "Under normal circumstances, the Fund will invest at least 80% of its "
        "net assets in credit securities."
    )
    start = (
        "Under normal circumstances, the Fund will invest at least 80% of its "
        "net assets in bonds."
    )
    out = anchors.check_passage_ownership(
        hay,
        fund_name="Beta Bond Fund",
        self_names=["Beta Bond Fund"],
        other_names=["Alpha Bond Fund"],
        start=start,
        policy_sentence=start,
    )
    assert out == {"ok": False, "reason": "wrong_fund"}


def test_policy_sentence_incomplete_when_range_ends_before_80_percent():
    hay = (
        "High Yield Fund seeks income. "
        "Actual rate for the prior fiscal year was 0.23%. "
        "Investments, Risks, and Performance. "
        "The fund normally invests at least 80% of its net assets in high yield bonds."
    )
    policy = (
        "The fund normally invests at least 80% of its net assets in high yield bonds."
    )
    out = anchors.check_passage_ownership(
        hay,
        fund_name="High Yield Fund",
        start="Actual rate for the prior fiscal year was 0.23%.",
        end="Investments, Risks, and Performance",
        policy_sentence=policy,
    )
    assert out == {"ok": False, "reason": "policy_sentence_incomplete"}


def test_cover_or_toc_start_fails():
    hay = (
        "Table of Contents "
        "State Street Multi-Asset Real Return ETF (RLY) "
        "State Street Ultra Short Term Bond ETF (ULST) "
        "Prospectus. "
        "Senior Loan ETF seeks income. The Fund's Principal Investment Strategy "
        "The Fund will invest at least 80% of its net assets in senior loans. "
        "State Street Multi-Asset Real Return ETF (RLY) seeks real return. "
        "The Fund will invest at least 80% of its net assets in real-return ETPs."
    )
    out = anchors.check_passage_ownership(
        hay,
        fund_name="State Street Multi-Asset Real Return ETF",
        start="State Street Multi-Asset Real Return ETF (RLY)",
        end="The Fund's Principal Investment Strategy",
        policy_sentence=(
            "The Fund will invest at least 80% of its net assets in real-return ETPs."
        ),
    )
    assert out == {"ok": False, "reason": "cover_or_toc"}


def test_restrictions_section_start_fails():
    hay = (
        "Quality Large Cap Fund seeks long-term capital appreciation. "
        "Under normal market conditions, the Fund invests at least 80% of its "
        "net assets in equity securities of large-cap companies. "
        "Non-Fundamental Investment Restrictions "
        "These restrictions can be changed by the Board of Trustees, but the "
        "change will only be effective after prior written notice is given to "
        "shareholders of the applicable Fund. "
        "2.make any change in its investment policy."
    )
    out = anchors.check_passage_ownership(
        hay,
        fund_name="Quality Large Cap Fund",
        start=(
            "These restrictions can be changed by the Board of Trustees, but the "
            "change will only be effective after prior written notice is given to "
            "shareholders of the applicable Fund."
        ),
        end="2.make any change in its",
        policy_sentence=(
            "Under normal market conditions, the Fund invests at least 80% of its "
            "net assets in equity securities of large-cap companies."
        ),
    )
    assert out == {"ok": False, "reason": "restrictions_section"}


def test_range_ending_on_policy_prefix_still_passes():
    hay = (
        "California Municipal Bond Fund seeks tax-exempt income. "
        "These costs, which are not reflected in annual fund operating expenses "
        "or in the Example, affect the fund's performance. "
        "To pursue its goal, the fund normally invests at least 80% of its net "
        "assets, plus any borrowings for investment purposes, in municipal bonds "
        "that provide income exempt from federal and California state personal "
        "income taxes."
    )
    policy = (
        "To pursue its goal, the fund normally invests at least 80% of its net "
        "assets, plus any borrowings for investment purposes, in municipal bonds "
        "that provide income exempt from federal and California state personal "
        "income taxes."
    )
    out = anchors.check_passage_ownership(
        hay,
        fund_name="California Municipal Bond Fund",
        start=(
            "These costs, which are not reflected in annual fund operating expenses "
            "or in the Example, affect the fund's performance."
        ),
        end="To pursue its goal, the fund normally invests at least 80% of its net assets, plus",
        policy_sentence=policy,
    )
    assert out == {"ok": True, "reason": None}


def test_gate_heading_scan_skips_toc_block_entries():
    """A Contents line plus dot-leader / page-number lines is a TOC block.

    Fund titles listed there must not count as section headings. The locator's
    heading_positions is not what this test covers.
    """
    hay = (
        "Prospectus dated January 1, 2026.\n"
        "Table of Contents\n"
        "Alpha Bond Fund ........ 3\n"
        "Beta Bond Fund ........ 5\n"
        "Fund Summaries\n"
        "Alpha Bond Fund seeks current income. "
        "Under normal circumstances, the Fund will invest at least 80% of its "
        "net assets in bonds. "
        "Beta Bond Fund seeks total return. "
        "Under normal circumstances, the Fund will invest at least 80% of its "
        "net assets in credit securities."
    )
    ranges = anchors.toc_block_ranges(hay)
    assert ranges, "expected a detected TOC block"
    # The page-number / dot-leader fund listings sit inside the block.
    alpha_toc = hay.index("Alpha Bond Fund ........ 3")
    assert any(s <= alpha_toc < e for s, e in ranges)
    out = anchors.check_passage_ownership(
        hay,
        fund_name="Alpha Bond Fund",
        self_names=["Alpha Bond Fund"],
        other_names=["Beta Bond Fund"],
        start=(
            "Under normal circumstances, the Fund will invest at least 80% of its "
            "net assets in bonds."
        ),
        policy_sentence=(
            "Under normal circumstances, the Fund will invest at least 80% of its "
            "net assets in bonds."
        ),
    )
    assert out == {"ok": True, "reason": None}



def test_freedom_i_not_forced_pass():
    """MDB marked PASS; the stored span sits under All-Sector, not Freedom I.

    Expected FAIL. MDB is re-checking its PASS. No forced PASS.
    """
    rows = [c for c in CASES.get("recheck") or [] if c["series_id"] == "S000017651"]
    assert rows, "Freedom I fixture should be in CASES['recheck']"
    out = _run(rows[0])
    assert out["ok"] is False
    assert out["reason"] in ("wrong_fund", "ownership_undetermined")


def test_trp_and_blackrock_still_fail_policy_incomplete():
    by = {c["series_id"]: c for c in CASES["fail"]}
    for sid in ("S000002132", "S000002344"):
        out = _run(by[sid])
        assert out == {"ok": False, "reason": "policy_sentence_incomplete"}, sid


def test_criminal_offense_contents_fund_is_not_an_other_heading():
    """BNY-style boilerplate must not become an 'other' fund heading."""
    hay = (
        "BNY Mellon California AMT-Free Municipal Bond Fund seeks tax-exempt income. "
        "Any representation to the contrary is a criminal offense. Contents Fund "
        "Summary Fund Summary 1 Fund Details Goal and Approach 6 Investment Risks 7 "
        "These costs, which are not reflected in annual fund operating expenses "
        "or in the Example, affect the fund's performance. "
        "To pursue its goal, the fund normally invests at least 80% of its net "
        "assets, plus any borrowings for investment purposes, in municipal bonds."
    )
    # The flattened TOC after Contents should be detected.
    ranges = anchors.toc_block_ranges(hay)
    contents = hay.index("Contents")
    assert any(s <= contents < e for s, e in ranges)
    out = anchors.check_passage_ownership(
        hay,
        fund_name="BNY Mellon California AMT-Free Municipal Bond Fund",
        start=(
            "These costs, which are not reflected in annual fund operating expenses "
            "or in the Example, affect the fund's performance."
        ),
        end="To pursue its goal, the fund normally invests at least 80% of its net assets, plus",
        policy_sentence=(
            "To pursue its goal, the fund normally invests at least 80% of its net "
            "assets, plus any borrowings for investment purposes, in municipal bonds."
        ),
    )
    assert out == {"ok": True, "reason": None}


def test_section_title_ending_the_fund_is_not_an_other_heading():
    hay = (
        "Polen International Equity ETF (the “Fund”) seeks to achieve long-term "
        "capital appreciation. "
        "The Fund is newly organized, and therefore, does not have any "
        "portfolio turnover history. "
        "Summary of Principal Investment Strategies The Fund seeks to achieve "
        "its investment objective by investing in equity securities. "
        "Under normal market conditions, the Fund invests at least 80% of its net "
        "assets, at the initial time of purchase, in non-U.S. equity securities."
    )
    out = anchors.check_passage_ownership(
        hay,
        fund_name="Polen International Equity ETF",
        start="The Fund is newly organized, and therefore, does not have any",
        end="Under normal market conditions, the Fund invests at least 80% of its net",
        policy_sentence=(
            "Under normal market conditions, the Fund invests at least 80% of its net "
            "assets, at the initial time of purchase, in non-U.S. equity securities."
        ),
    )
    assert out == {"ok": True, "reason": None}


def test_unique_start_prefix_of_same_sentence_80_percent_passes():
    hay = (
        "Putnam U.S. Research Fund Investment Goal The fund seeks long-term "
        "capital appreciation. "
        "Under normal circumstances, the fund will invest at least 80% of its "
        "net assets plus the amount of borrowings for investment purposes, if any) "
        "in equity securities of companies located in the United States."
    )
    # Stored policy is a different fund's extract and is not in the span.
    stored = (
        "of sustainable environmental, social and economic development impact, "
        "and invests at least 80% of the value of its net assets in securities "
        "that meet the Investment Manager’s sustainability criteria."
    )
    out = anchors.check_passage_ownership(
        hay,
        fund_name="Putnam U.S. Research Fund",
        start="Under normal circumstances, the fund will",
        policy_sentence=stored,
    )
    assert out == {"ok": True, "reason": None}


def test_rbc_style_wrong_stored_policy_uses_landed_sentence():
    hay = (
        "A different bond fund seeks income. The Fund seeks to achieve its "
        "investment objective by investing, under normal circumstances, at least "
        "80% of its assets in fixed income securities. "
        "RBC China Equity Fund. The Fund seeks to achieve its investment "
        "objective by investing, under normal circumstances, at least 80% of "
        "its assets in equity investments in issuers economically tied to China."
    )
    stored = (
        "The Fund seeks to achieve its investment objective by investing, under "
        "normal circumstances, at least 80% of its assets in fixed income securities."
    )
    out = anchors.check_passage_ownership(
        hay,
        fund_name="RBC China Equity Fund",
        start="The Fund seeks to achieve",
        passage=(
            "RBC China Equity Fund. The Fund seeks to achieve its investment "
            "objective by investing, under normal circumstances, at least 80% of "
            "its assets in equity investments in issuers economically tied to China."
        ),
        policy_sentence=stored,
        intended_ordinal=2,
    )
    assert out == {"ok": True, "reason": None}


def test_vip_registered_alias_is_self_and_iii_is_other():
    hay = (
        "VIP Freedom Lifetime Income® III Portfolio seeks high total return. "
        "VIP Freedom Lifetime Income® I Portfolio seeks high total return. "
        "Normally investing at least 80% of assets in equity securities of this portfolio."
    )
    # I is self; III is a different portfolio and must remain other.
    # A passage under III would fail for the I fund.
    out_iii = anchors.check_passage_ownership(
        hay,
        fund_name="Freedom Lifetime Income I Portfolio",
        start="VIP Freedom Lifetime Income® III Portfolio seeks high total return.",
        policy_sentence=None,
        require_policy=False,
    )
    assert out_iii == {"ok": False, "reason": "wrong_fund"}
    out_i = anchors.check_passage_ownership(
        hay,
        fund_name="Freedom Lifetime Income I Portfolio",
        start="Normally investing at least 80% of assets in equity securities of this portfolio.",
    )
    assert out_i == {"ok": True, "reason": None}


def test_us_abbreviation_still_a_usable_fund_title():
    assert anchors._usable_gate_title("Vanguard U.S. Growth Fund") is True
    assert anchors._usable_gate_title(
        "Any representation to the contrary is a criminal offense. Contents Fund"
    ) is False
    assert anchors._usable_gate_title(
        "Summary of Principal Investment Strategies The Fund"
    ) is False



# Real formerly_named shape from names_policy80.json, S000030601
# (Voya Multi-Manager International Equity Fund, 0000895430-26-000043).
_VOYA_FORMERLY_NAMED = [
    {"name": "International Growth Fund", "years": "2011"},
    {"name": "ING International Growth Fund", "years": "2012–2013"},
    {"name": "ING Multi-Manager International Equity Fund", "years": "2014"},
]


def test_formerly_named_list_of_dicts_does_not_crash():
    """A list of {name, years} dicts must not raise; names are extracted."""
    names = anchors._clean_names(
        ["Voya Multi-Manager International Equity Fund", *_VOYA_FORMERLY_NAMED]
    )
    assert "Voya Multi-Manager International Equity Fund" in names
    assert "International Growth Fund" in names
    assert "ING International Growth Fund" in names
    assert "ING Multi-Manager International Equity Fund" in names
    # years are not names
    assert not any(n == "2011" or n.startswith("2012") for n in names)

    extracted = anchors.name_strings(_VOYA_FORMERLY_NAMED)
    assert extracted == [
        "International Growth Fund",
        "ING International Growth Fund",
        "ING Multi-Manager International Equity Fund",
    ]
    # Bare dict of the same shape.
    assert anchors.name_strings(_VOYA_FORMERLY_NAMED[0]) == ["International Growth Fund"]
    # Unparsable dict is skipped, not raised (fail closed).
    assert anchors.name_strings({"years": "2011"}) == []
    assert anchors._clean_names([{"years": "2011"}, 123, None]) == []

    hay = (
        "Voya Multi-Manager International Equity Fund seeks long-term capital "
        "appreciation. "
        "Under normal circumstances, the Fund will invest at least 80% of its "
        "net assets in equity securities of issuers located outside the U.S."
    )
    start = (
        "Under normal circumstances, the Fund will invest at least 80% of its "
        "net assets in equity securities of issuers located outside the U.S."
    )
    # Passing the raw dict list as self_names must not raise.
    out = anchors.check_passage_ownership(
        hay,
        fund_name="Voya Multi-Manager International Equity Fund",
        self_names=["Voya Multi-Manager International Equity Fund", *_VOYA_FORMERLY_NAMED],
        formerly_named=_VOYA_FORMERLY_NAMED,
        start=start,
        policy_sentence=start,
    )
    assert out["ok"] is True
    assert out["reason"] is None
