"""Regression tests for fund-name cleanup and multi-fund section binding.

Examples are taken from the 212-name drift between the live Names tab
(original #27 extract) and a later --no-fetch generator run.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from apply_names_filing_names import (  # noqa: E402
    clean_fund_name,
    extract_for_row,
    heading_overlap_ok,
    pick_series_heading,
    surface_form,
)


def test_clean_strips_ticker_and_share_class_tails():
    assert (
        clean_fund_name(
            "Artisan Emerging Markets Debt Opportunities Fund "
            "Investor: APFOX | Advisor: APDOX | Institutional: APHOX"
        )
        == "Artisan Emerging Markets Debt Opportunities Fund"
    )
    assert (
        clean_fund_name(
            "ISHARES INTERNATIONAL EQUITY FACTOR ROTATION ACTIVE ETF "
            "Ticker: IDYN Stock Exchange"
        )
        == "ISHARES INTERNATIONAL EQUITY FACTOR ROTATION ACTIVE ETF"
    )
    assert (
        clean_fund_name(
            "iSHARES DISCIPLINED VOLATILITY EQUITY ACTIVE ETF "
            "Ticker: BDVL Stock Exchange: The Nasdaq Stock Market LLC"
        )
        == "iSHARES DISCIPLINED VOLATILITY EQUITY ACTIVE ETF"
    )
    assert (
        clean_fund_name("KURV YIELD PREMIUM STRATEGY AMAZON (AMZN) ETF (TICKER: AMZP)")
        == "KURV YIELD PREMIUM STRATEGY AMAZON (AMZN) ETF"
    )
    # Underlying ticker in the strategy name must stay.
    assert (
        clean_fund_name("KURV YIELD PREMIUM STRATEGY AMAZON (AMZN) ETF")
        == "KURV YIELD PREMIUM STRATEGY AMAZON (AMZN) ETF"
    )
    assert (
        clean_fund_name(
            "Goldman Sachs Core Plus Bond ETF—Summary Ticker: GCPB Stock Exchange: NYSE Arca, Inc."
        )
        == "Goldman Sachs Core Plus Bond ETF"
    )
    assert (
        clean_fund_name("First Trust Flexible Municipal High Income ETF (MFLX)")
        == "First Trust Flexible Municipal High Income ETF"
    )
    assert (
        clean_fund_name("Artisan Global Equity Fund ETF Shares: APHX")
        == "Artisan Global Equity Fund"
    )
    assert (
        clean_fund_name("iSHARES ® 1-5 YEAR INVESTMENT GRADE CORPORATE BOND ETF IGSB |")
        == "iSHARES ® 1-5 YEAR INVESTMENT GRADE CORPORATE BOND ETF"
    )


def test_clean_strips_supplement_and_overview_prefixes():
    assert (
        clean_fund_name("Supplement November 1, 2026 Large Cap Focus Fund")
        == "Large Cap Focus Fund"
    )
    assert (
        clean_fund_name("Supplement October 14, 2026 Large Cap Focus Fund")
        == "Large Cap Focus Fund"
    )
    assert (
        clean_fund_name(
            "Fund Overview Key Facts About BlackRock New York Municipal Opportunities Fund"
        )
        == "BlackRock New York Municipal Opportunities Fund"
    )
    assert (
        clean_fund_name("MFS Active Short Muni Bond ETF Summary of Key Information")
        == "MFS Active Short Muni Bond ETF"
    )
    assert clean_fund_name("OF THE IMS CAPITAL VALUE FUND") == "THE IMS CAPITAL VALUE FUND"
    assert clean_fund_name("OF M3SIXTY SMALL CAP GROWTH FUND") == "M3SIXTY SMALL CAP GROWTH FUND"
    assert clean_fund_name("of Columbia EM Core ex-China ETF") == "Columbia EM Core ex-China ETF"
    assert (
        clean_fund_name('Polar Capital International Small Company Fund (the “Fund”)')
        == "Polar Capital International Small Company Fund"
    )
    assert (
        clean_fund_name("Western Asset SMASh Series TF Fund (“SMASh Series TF Fund”)")
        == "Western Asset SMASh Series TF Fund"
    )


def test_clean_keeps_existing_formerly_and_exchange_cases():
    assert clean_fund_name("Sit Mid Cap Growth Fund (formerly Sit Mid Cap Stock)") == "Sit Mid Cap Growth Fund"
    assert (
        clean_fund_name("AB Government Money Market Portfolio Ticker / Exchange: AIAXX / NYSE")
        == "AB Government Money Market Portfolio"
    )
    assert clean_fund_name("SUMMARY INFORMATION Example Value Fund") == "Example Value Fund"
    assert clean_fund_name("KURV SPACEX ENHANCED INCOME ETF (") == "KURV SPACEX ENHANCED INCOME ETF"
    assert (
        clean_fund_name(
            'Gabelli Global Technology Leaders ETF (formerly, Gabelli Automation ETF) '
            '(the “Global Technology Leaders Fund” or the “Fund”)'
        )
        == "Gabelli Global Technology Leaders ETF"
    )


def test_heading_overlap_rejects_sibling_fund():
    list_name = "State Street(R) SPDR(R) Portfolio S&P 500(R) ETF"
    sibling = "State Street® S&P 500® Index Fund - Institutional Shares"
    own = "State Street(R) SPDR(R) Portfolio S&P 500(R) ETF"
    assert heading_overlap_ok(list_name, own)
    assert not heading_overlap_ok(list_name, sibling)
    assert pick_series_heading(list_name, [sibling, own], unique={own}) == own


def test_extract_binds_name_to_own_series_in_multifund_filing():
    list_name = "State Street(R) SPDR(R) Portfolio S&P 500(R) ETF"
    raw = """
    <xbrli:context id="c_etf"><xbrli:entity><xbrli:identifier>S000006983</xbrli:identifier></xbrli:entity></xbrli:context>
    <xbrli:context id="c_idx"><xbrli:entity><xbrli:identifier>S000009999</xbrli:identifier></xbrli:entity></xbrli:context>
    <ix:nonNumeric name="oef:RiskReturnHeading" contextRef="c_etf">State Street(R) SPDR(R) Portfolio S&amp;P 500(R) ETF</ix:nonNumeric>
    <ix:nonNumeric name="oef:RiskReturnHeading" contextRef="c_idx">State Street® S&amp;P 500® Index Fund - Institutional Shares</ix:nonNumeric>
    <ix:nonNumeric name="oef:RiskReturnHeading" contextRef="c_etf">State Street® S&amp;P 500® Index Fund - Institutional Shares</ix:nonNumeric>
    <p>State Street(R) SPDR(R) Portfolio S&amp;P 500(R) ETF is described below.</p>
    """
    name, source = extract_for_row(
        {"series_id": "S000006983", "fund_name": list_name}, raw, []
    )
    assert name == list_name
    assert source == "filing_ixbrl"
    other, other_src = extract_for_row(
        {
            "series_id": "S000009999",
            "fund_name": "State Street® S&P 500® Index Fund",
        },
        raw,
        [],
    )
    assert "Index Fund" in other
    assert "Portfolio" not in other
    assert other_src == "filing_ixbrl"


def test_extract_keeps_family_prefix_when_section_heading_is_short():
    raw = """
    <xbrli:context id="c1"><xbrli:entity><xbrli:identifier>S000000001</xbrli:identifier></xbrli:entity></xbrli:context>
    <ix:nonNumeric name="oef:RiskReturnHeading" contextRef="c1">Investment Income Builder Fund</ix:nonNumeric>
    <p>Thornburg Investment Income Builder Fund — summary</p>
    """
    name, source = extract_for_row(
        {"series_id": "S000000001", "fund_name": "Thornburg Investment Income Builder Fund"},
        raw,
        [],
    )
    assert name == "Thornburg Investment Income Builder Fund"
    assert source == "filing_text"


def test_extract_keeps_rename_with_low_token_overlap():
    """A unique series heading is kept even when it shares few tokens with the list name."""
    raw = """
    <xbrli:context id="c1"><xbrli:entity><xbrli:identifier>S000106178</xbrli:identifier></xbrli:entity></xbrli:context>
    <ix:nonNumeric name="oef:RiskReturnHeading" contextRef="c1">KraneShares Photonic and Optical ETF</ix:nonNumeric>
    """
    name, source = extract_for_row(
        {"series_id": "S000106178", "fund_name": "KraneShares Optical AI Infrastructure ETF"},
        raw,
        [],
    )
    assert name == "KraneShares Photonic and Optical ETF"
    assert source == "filing_ixbrl"


def test_surface_form_keeps_sandp_and_registered_marks():
    html = (
        "<p>State Street SPDR Portfolio S&amp;P 500 ETF</p>"
        "<p>State Street(R) SPDR(R) Portfolio S&amp;P 500(R) ETF</p>"
    )
    assert (
        surface_form(html, "State Street(R) SPDR(R) Portfolio S&P 500(R) ETF")
        == "State Street(R) SPDR(R) Portfolio S&P 500(R) ETF"
    )
    # A sibling Index Fund heading must not replace the Portfolio ETF name.
    raw = """
    <xbrli:context id="c_etf"><xbrli:entity><xbrli:identifier>S000006983</xbrli:identifier></xbrli:entity></xbrli:context>
    <ix:nonNumeric name="oef:RiskReturnHeading" contextRef="c_etf">State Street® S&amp;P 500® Index Fund</ix:nonNumeric>
    <p>State Street(R) SPDR(R) Portfolio S&amp;P 500(R) ETF is described below.</p>
    """
    name, source = extract_for_row(
        {"series_id": "S000006983", "fund_name": "State Street(R) SPDR(R) Portfolio S&P 500(R) ETF"},
        raw,
        [],
    )
    assert name == "State Street(R) SPDR(R) Portfolio S&P 500(R) ETF"
    assert "Index Fund" not in name
    assert source == "filing_text"
