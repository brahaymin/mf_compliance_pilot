"""Yearly SEC series-class cache loader: header offsets and nonzero year counts."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from apply_names_filing_names import (  # noqa: E402
    CACHE_DEFAULT,
    EXPECTED_SERIES_CLASS_YEARS,
    MissingSeriesClassYear,
    assert_expected_series_class_years,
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


def _write_year_csv(directory: Path, year: int, *, preamble: bool = False, rows: bool = True) -> Path:
    """Synthetic yearly file; preamble=True matches the 2012/2015/2017 shape."""
    path = directory / f"series_class_{year}.csv"
    lines = []
    if preamble:
        lines.append("Request for Series & Class Report with Address Data,,,,,,,,,,,,,")
        if year == 2012:
            # 2012 also has a dash underline row after the header
            header = (
                "Reporting File Number,CIK Number,Name of Registered Investment Company ,"
                "Entity Org Type,Series ID,Series Name,Class ID,Class Name,Class Ticker,"
                "Address_1,Address_2,City,State ,Zip Code"
            )
            lines.append(header)
            lines.append("-------------------------,----------,----,---------------,----------,"
                         "------------------------,----------,----------------,------------,----,----,----,----,--------")
        else:
            lines.append(
                "Reporting File Number,CIK,Name of Registrant,Org Type,Series ID,Series Name,"
                "Class ID,Class Name,Class Ticker, Address_1,Address_2,City,State,Zip Code"
            )
    else:
        lines.append(
            "Reporting File Number,CIK,Name of Registrant,Org Type,Series ID,Series Name,"
            "Class ID,Class Name,Class Ticker,Address_1,Address_2,City,State,Zip Code"
        )
    if rows:
        lines.append(
            f"811-00001,0000000001,Example Trust,30,S000000001,Example Alpha Fund {year},"
            "C000000001,Class A,NULL,1 MAIN,,NEW YORK,NY,10001"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_loader_raises_if_expected_year_is_missing(tmp_path):
    # A complete 2010-2026 set minus 2011 must fail the hard assert.
    for year in EXPECTED_SERIES_CLASS_YEARS:
        if year == 2011:
            continue
        _write_year_csv(tmp_path, year, preamble=year in (2012, 2015, 2017))
    with pytest.raises(MissingSeriesClassYear, match="2011"):
        load_cache(tmp_path, require_expected_years=True)
    # Partial fixture directories still load when the flag is off.
    cache = load_cache(tmp_path)
    assert 2010 in cache["S000000001"]
    assert 2011 not in cache["S000000001"]


def test_loader_raises_if_expected_year_file_is_skipped(tmp_path):
    # 2015 has the preamble+header shape but no valid series rows, so it loads zero.
    for year in EXPECTED_SERIES_CLASS_YEARS:
        _write_year_csv(tmp_path, year, preamble=year in (2012, 2015, 2017), rows=(year != 2015))
    with pytest.raises(MissingSeriesClassYear, match="2015"):
        load_cache(tmp_path, require_expected_years=True)


def test_loader_accepts_full_2010_2026_set_with_preamble_years(tmp_path):
    for year in EXPECTED_SERIES_CLASS_YEARS:
        _write_year_csv(tmp_path, year, preamble=year in (2012, 2015, 2017))
    cache = load_cache(tmp_path, require_expected_years=True)
    assert set(EXPECTED_SERIES_CLASS_YEARS) == {2010 + i for i in range(17)}
    for year in EXPECTED_SERIES_CLASS_YEARS:
        assert cache["S000000001"][year] == f"Example Alpha Fund {year}"


def test_real_loader_loads_all_17_years():
    if not CACHE_DEFAULT.is_dir():
        pytest.skip(
            f"series-class cache not present locally at {CACHE_DEFAULT}"
        )
    files = sorted(CACHE_DEFAULT.glob("series_class_*.csv"))
    if not files:
        pytest.skip(
            f"series-class cache directory is empty at {CACHE_DEFAULT}"
        )
    counts = cache_year_row_counts(CACHE_DEFAULT)
    assert_expected_series_class_years(counts)
    cache = load_cache(CACHE_DEFAULT, require_expected_years=True)
    assert len(EXPECTED_SERIES_CLASS_YEARS) == 17
    for year in EXPECTED_SERIES_CLASS_YEARS:
        assert counts.get(year, 0) > 0, f"{year} loaded 0 series"
        assert any(year in hist for hist in cache.values()), year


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
