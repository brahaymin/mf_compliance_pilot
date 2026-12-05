"""SEC identifiers on the Names rows (scripts/apply_names_identifiers.py) and their shape gate.

Rule: a row gets trust, CIK, 811- number, share classes and tickers only when the identifiers run has an
entry for exactly its filing and series AND tied the fund to that series by the SEC header or an exact
SEC fund-list name. Everything else stays blank; nothing is guessed or borrowed from another filing.
"""
import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import apply_names_identifiers as A  # noqa: E402
import names_gate  # noqa: E402

ENTRY = {
    "accession": "0000000001-26-000001", "series_id": "S000000001", "series_name": "Alpha Fund",
    "registrant_cik": 1234567, "registrant_name": "Example Trust", "investment_company_file_no": "811-01234",
    "ticker_file_cik": 1234567, "cik_disagreement": False,
    "classes": [
        {"class_contract_id": "C000000011", "class_name": "Class A", "ticker": "alfax", "source": "header"},
        {"class_contract_id": "C000000012", "class_name": "Institutional", "ticker": None, "source": "header"},
        {"class_contract_id": "C000000013", "class_name": "Class I", "ticker": "ALFIX", "source": "sec_ticker_file"},
    ],
}


def row(acc, sid):
    return {"fund_name": "x", "series_id": sid, "accession": acc}


def results(tmp_path, entries, accepted, filings=None):
    """(series, status); the filings part of load() is used by the single-filer tests below."""
    d = tmp_path / "results"
    d.mkdir()
    (d / "identifiers.json").write_text(json.dumps({"filings": filings or {}, "series": entries}),
                                        encoding="utf-8")
    (d / "accepted.jsonl").write_text("".join(json.dumps(r) + "\n" for r in accepted), encoding="utf-8")
    series, status, _ = A.load(d)
    return series, status


def acc(accession, sid, status):
    return {"accession": accession, "series_id": sid, "match_status": status}


def test_matched_by_header_gets_identifiers(tmp_path):
    series, status = results(tmp_path, [ENTRY], [acc(ENTRY["accession"], "S000000001", "header")])
    out = A.identifiers_for(row(ENTRY["accession"], "S000000001"), series, status)
    assert out == {
        "trust": "Example Trust", "cik": "1234567", "file_no_811": "811-01234", "id_match": "header",
        "share_classes": [
            {"class_contract_id": "C000000011", "class_name": "Class A", "ticker": "ALFAX", "source": "header"},
            {"class_contract_id": "C000000012", "class_name": "Institutional", "ticker": "", "source": "header"},
            {"class_contract_id": "C000000013", "class_name": "Class I", "ticker": "ALFIX",
             "source": "sec_ticker_file"}],
        "tickers": ["ALFAX", "ALFIX"]}


def test_sec_list_match_is_accepted_and_labeled(tmp_path):
    series, status = results(tmp_path, [ENTRY], [acc(ENTRY["accession"], "S000000001", "sec_list")])
    assert A.identifiers_for(row(ENTRY["accession"], "S000000001"), series, status)["id_match"] == "sec_list"


@pytest.mark.parametrize("accepted,which", [
    ([], "no accepted row for this fund and filing"),
    ([acc("0000000001-26-000001", "S000000001", "unmatched")], "not tied to the series"),
    ([acc("0000000001-26-000001", "S000000001", "header"),
      acc("0000000001-26-000001", "S000000001", "sec_list")], "two different matches: ambiguous"),
])
def test_not_tied_stays_blank(tmp_path, accepted, which):
    series, status = results(tmp_path, [ENTRY], accepted)
    assert A.identifiers_for(row(ENTRY["accession"], "S000000001"), series, status) == A.blank(), which


def test_never_borrowed_from_another_filing_or_fund(tmp_path):
    series, status = results(tmp_path, [ENTRY], [acc(ENTRY["accession"], "S000000001", "header")])
    assert A.identifiers_for(row("0000000001-26-000999", "S000000001"), series, status) == A.blank()
    assert A.identifiers_for(row(ENTRY["accession"], "S000000002"), series, status) == A.blank()


def test_bad_values_stop_the_run(tmp_path):
    bad = copy.deepcopy(ENTRY)
    bad["classes"][0]["ticker"] = "AL-FAX"
    series, status = results(tmp_path, [bad], [acc(ENTRY["accession"], "S000000001", "header")])
    with pytest.raises(A.IdentifierError, match="unexpected ticker"):
        A.identifiers_for(row(ENTRY["accession"], "S000000001"), series, status)


def test_suffixed_811_number_is_valid(tmp_path):
    e = dict(ENTRY, investment_company_file_no="811-02968-99")
    series, status = results(tmp_path, [e], [acc(ENTRY["accession"], "S000000001", "header")])
    assert A.identifiers_for(row(ENTRY["accession"], "S000000001"), series, status)["file_no_811"] == "811-02968-99"


def test_one_ticker_on_two_funds_stops_the_run(tmp_path):
    other = dict(copy.deepcopy(ENTRY), series_id="S000000002")
    series, status = results(tmp_path, [ENTRY, other], [acc(ENTRY["accession"], "S000000001", "header"),
                                                        acc(ENTRY["accession"], "S000000002", "header")])
    data = {"meta": {}, "rows": [row(ENTRY["accession"], "S000000001"), row(ENTRY["accession"], "S000000002")]}
    with pytest.raises(A.IdentifierError, match="on two funds"):
        A.apply(data, series, status)


# ------------------------------------------------------------------ way 2: the filing's single filer

ONE_FILER = {"0000000002-26-000002": {"filers": [{"cik": 7654321, "name": "Solo Trust", "file_no_811": None}],
                                      "header_series": ["S000000005", "S000000006"]},
             "0000000003-26-000003": {"filers": [{"cik": 1, "name": "Trust One", "file_no_811": "811-00001"},
                                                 {"cik": 2, "name": "Trust Two", "file_no_811": "811-00002"}],
                                      "header_series": ["S000000005"]}}


def test_single_filer_gives_trust_and_cik_only():
    out = A.identifiers_for(row("0000000002-26-000002", "S000000005"), {}, {}, ONE_FILER)
    assert out == dict(A.blank(), trust="Solo Trust", cik="7654321", id_match="header_filer")


@pytest.mark.parametrize("accession,sid,which", [
    ("0000000003-26-000003", "S000000005", "filed jointly by two trusts: which one owns the fund is not known"),
    ("0000000002-26-000002", "S000000009", "series not listed in this filing's header"),
    ("0000000009-26-000009", "S000000005", "filing not in the identifiers run"),
])
def test_single_filer_rule_never_guesses(accession, sid, which):
    assert A.identifiers_for(row(accession, sid), {}, {}, ONE_FILER) == A.blank(), which


def test_fund_level_match_wins_over_single_filer(tmp_path):
    e = dict(ENTRY, accession="0000000002-26-000002", series_id="S000000005")
    series, status = results(tmp_path, [e], [acc("0000000002-26-000002", "S000000005", "header")])
    out = A.identifiers_for(row("0000000002-26-000002", "S000000005"), series, status, ONE_FILER)
    assert out["id_match"] == "header" and out["tickers"] == ["ALFAX", "ALFIX"]


def test_one_fund_two_ciks_stops_the_run():
    filings = {"0000000002-26-000002": ONE_FILER["0000000002-26-000002"],
               "0000000004-26-000004": {"filers": [{"cik": 99, "name": "Other Trust", "file_no_811": None}],
                                        "header_series": ["S000000005"]}}
    data = {"meta": {}, "rows": [row("0000000002-26-000002", "S000000005"),
                                 row("0000000004-26-000004", "S000000005")]}
    with pytest.raises(A.IdentifierError, match="two CIKs"):
        A.apply(data, {}, {}, filings)


# ------------------------------------------------------------------ the published file

DATA = json.loads((ROOT / "names_policy80.json").read_text(encoding="utf-8"))


def test_published_rows_all_carry_the_fields_and_pass_the_gate():
    for r in DATA["rows"]:
        assert set(A.FIELDS) <= set(r)
        assert names_gate.identifier_errors(r) == [], r["accession"]
    meta = DATA["meta"]["identifiers"]
    assert meta["rows_matched"] == sum(1 for r in DATA["rows"] if r["id_match"])
    assert meta["rows_with_tickers"] == sum(1 for r in DATA["rows"] if r["tickers"])
    assert meta["rows_trust_only"] == sum(1 for r in DATA["rows"] if r["id_match"] == "header_filer")


def test_a_ticker_belongs_to_one_fund():
    owner = {}
    for r in DATA["rows"]:
        for t in r["tickers"]:
            assert owner.setdefault(t, r["series_id"]) == r["series_id"], t


@pytest.mark.parametrize("change,msg", [
    ({"id_match": "guess"}, "bad id_match"),
    ({"id_match": "", "trust": "Example Trust"}, "identifiers present but id_match is blank"),
    ({"cik": "12a"}, "bad cik"),
    ({"file_no_811": "812-1"}, "bad file_no_811"),
    ({"tickers": ["ALFAX"]}, "tickers do not match the share classes"),
    ({"id_match": "header_filer"}, "header_filer row has share classes or tickers"),
    ({"id_match": "header_filer", "share_classes": [], "tickers": [], "cik": ""},
     "header_filer row is missing trust or cik"),
])
def test_gate_rejects_bad_identifiers(change, msg):
    good = dict(A.blank(), id_match="header", trust="Example Trust", cik="1", file_no_811="811-01234",
                share_classes=[{"class_contract_id": "C000000011", "class_name": "A", "ticker": "ALFAX",
                                "source": "header"},
                               {"class_contract_id": "C000000013", "class_name": "I", "ticker": "ALFIX",
                                "source": "header"}],
                tickers=["ALFAX", "ALFIX"])
    assert names_gate.identifier_errors(good) == []
    assert msg in names_gate.identifier_errors(dict(good, **change))


# ------------------------------------------------------------------ way 3: classes listed under the series ID

import apply_names_header_classes as H  # noqa: E402

HEADER = {"series": [
    {"series_id": "S000000005", "classes": [
        {"class_contract_id": "C000000051", "class_name": "Investor", "ticker": "solox"},
        {"class_contract_id": "C000000052", "class_name": "Institutional", "ticker": None}]},
    {"series_id": "S000000006", "classes": [
        {"class_contract_id": "C000000061", "class_name": "Investor", "ticker": "OTHRX"}]}]}


def trust_only(sid="S000000005"):
    return {**row("0000000002-26-000002", sid), **A.blank(), "trust": "Solo Trust", "cik": "7654321",
            "id_match": "header_filer"}


def test_classes_listed_under_the_series_id_are_added():
    r = trust_only()
    assert H.upgrade(r, HEADER)
    assert r["id_match"] == "header_series" and r["tickers"] == ["SOLOX"]
    assert [c["class_contract_id"] for c in r["share_classes"]] == ["C000000051", "C000000052"]
    assert (r["trust"], r["cik"]) == ("Solo Trust", "7654321")          # unchanged
    assert names_gate.identifier_errors(r) == []


@pytest.mark.parametrize("r,which", [
    (trust_only("S000000009"), "series not listed in the header"),
    (dict(trust_only(), id_match="header"), "only trust-only rows are upgraded"),
    (dict(trust_only(), id_match=""), "a row with nothing tied stays blank"),
])
def test_header_classes_never_guess(r, which):
    before = copy.deepcopy(r)
    assert not H.upgrade(r, HEADER), which
    assert r == before


def test_header_series_gate():
    r = trust_only()
    H.upgrade(r, HEADER)
    assert "header_series row needs share classes from the header" in names_gate.identifier_errors(
        dict(r, share_classes=[], tickers=[]))
    assert "header_series row is missing trust or cik" in names_gate.identifier_errors(dict(r, cik=""))


def test_header_url_is_in_the_filing_folder():
    r = {"accession": "0001193125-26-443751",
         "sec_filing_url": "https://www.sec.gov/Archives/edgar/data/1605941/000119312526443751/d170728d497.htm#:~:text=x"}
    assert H.header_url(r) == ("https://www.sec.gov/Archives/edgar/data/1605941/000119312526443751/"
                               "0001193125-26-443751.hdr.sgml")
