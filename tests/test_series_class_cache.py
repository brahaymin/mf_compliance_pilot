"""Yearly SEC series-class cache loader: header offsets and nonzero year counts."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from apply_names_filing_names import (  # noqa: E402
    CACHE_DEFAULT,
    cache_year_row_counts,
    clean_fund_name,
    find_csv_header_index,
    follow_ix_continuation,
    geography_or_name_tiebreak,
    ixbrl_series_names,
    load_cache,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "series_class_samples"


def test_fixture_files_find_the_header_row():
    expected = {
        "series_class_2010.csv": 0,
        "series_class_2012.csv": 1,
        "series_class_2015.csv": 1,
        "series_class_2017.csv": 1,
        "series_class_2018.csv": 0,
    }
    for name, idx in expected.items():
        assert find_csv_header_index(FIXTURES / name) == idx, name


def test_fixture_years_each_load_with_nonzero_rows():
    counts = cache_year_row_counts(FIXTURES)
    assert set(counts) == {2010, 2012, 2015, 2017, 2018}
    for year, n in counts.items():
        assert n > 0, year
    cache = load_cache(FIXTURES)
    # 2012/2015/2017 used to be skipped when the header was not on line 1
    assert 2012 in cache["S000000001"]
    assert 2015 in cache["S000000001"]
    assert 2017 in cache["S000000001"]
    assert cache["S000000003"][2012] == "Example Gamma Fund"


def test_every_yearly_series_class_file_loads_with_nonzero_rows():
    if not CACHE_DEFAULT.is_dir():
        pytest.skip("series-class cache not present")
    counts = cache_year_row_counts(CACHE_DEFAULT)
    files = sorted(CACHE_DEFAULT.glob("series_class_*.csv"))
    assert files, "cache directory has no yearly files"
    years = set(counts)
    file_years = set()
    for path in files:
        import re

        m = re.search(r"(20\d{2})", path.name)
        if m:
            file_years.add(int(m.group(1)))
    assert years == file_years
    for year, n in counts.items():
        assert n > 0, f"{year} loaded 0 series"
    # The three preamble years that previously dropped out
    for year in (2012, 2015, 2017):
        if year in file_years:
            assert counts[year] > 0


def test_clean_fund_name_strips_formerly_paren_and_exchange_tail():
    assert clean_fund_name("Sit Mid Cap Growth Fund (formerly Sit Mid Cap Stock)") == "Sit Mid Cap Growth Fund"
    assert clean_fund_name(
        "AB Government Money Market Portfolio Ticker / Exchange: AIAXX / NYSE"
    ) == "AB Government Money Market Portfolio"
    assert clean_fund_name("SUMMARY INFORMATION Example Value Fund") == "Example Value Fund"


def test_ixbrl_heading_follows_continuation():
    raw = (
        '<ix:nonNumeric name="oef:RiskReturnHeading" contextRef="S000011990" continuedAt="c1">'
        "AB Government Money Market</ix:nonNumeric>"
        '<ix:continuation id="c1"> Portfolio</ix:continuation>'
    )
    assert "Portfolio" in follow_ix_continuation(
        raw, 'name="oef:RiskReturnHeading" contextRef="S000011990" continuedAt="c1"',
        "AB Government Money Market",
    )
    assert ixbrl_series_names(raw)["S000011990"] == "AB Government Money Market Portfolio"


def test_geography_tiebreak_picks_unique_state_series():
    name = geography_or_name_tiebreak(
        "NORTHERN TRUST NEW YORK TAX-EXEMPT BOND ETF",
        [
            "NORTHERN TRUST CALIFORNIA INTERMEDIATE TAX-EXEMPT BOND ETF",
            "NORTHERN TRUST NEW YORK INTERMEDIATE TAX-EXEMPT BOND ETF",
        ],
    )
    assert name == "NORTHERN TRUST NEW YORK INTERMEDIATE TAX-EXEMPT BOND ETF"
