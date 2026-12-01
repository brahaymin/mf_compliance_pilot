"""Fee-parser misread patterns: identical class values, 3x / band outliers.

Uses MDB's publish/fixtures/fee_parser_misreads.json (6 known cases) plus a
small synthetic pair. No PII.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import source_gate as g  # noqa: E402

FIXTURE = ROOT / "publish" / "fixtures" / "fee_parser_misreads.json"


def _ids(findings):
    return {(f["item"].split()[0], f["check"]) for f in findings}


def test_fixture_flags_all_six_known_misreads():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    cases = data["cases"]
    assert len(cases) == 6
    hits = g.fee_parser_misread_findings(cases)
    assert all(f["severity"] == "warn" for f in hits)
    flagged = {f["item"].split()[0] for f in hits}
    expected = {c["class"] for c in cases}
    assert flagged == expected, (flagged, expected)
    dfa = {"C000127650", "C000121545", "C000121546"}
    implausible = {"VSEMX", "VSIBX", "VIOG"}
    by_check = {}
    for f in hits:
        by_check.setdefault(f["check"], set()).add(f["item"].split()[0])
    assert dfa <= by_check.get("fee_parser_identical_values", set())
    assert implausible <= by_check.get("fee_parser_implausible_value", set())


def test_identical_values_need_two_classes_in_one_doc():
    cases = [
        {"class": "AAAA", "accession": "0000000000-26-000001", "shown_total": 0.20, "parsed_total": 0.20},
        {"class": "BBBB", "accession": "0000000000-26-000001", "shown_total": 0.30, "parsed_total": 0.20},
        {"class": "CCCC", "accession": "0000000000-26-000002", "shown_total": 0.40, "parsed_total": 0.20},
    ]
    hits = g.fee_parser_misread_findings(cases)
    identical = {f["item"].split()[0] for f in hits if f["check"] == "fee_parser_identical_values"}
    assert identical == {"AAAA", "BBBB"}
    assert "CCCC" not in identical


def test_three_x_and_band_and_missing_file(tmp_path):
    # 5x off → 3x rule; 30% off → band; 10% off → clean.
    cases = [
        {"class": "FAR", "accession": "0000000000-26-000003", "shown_total": 0.02, "parsed_total": 0.10},
        {"class": "NEAR", "accession": "0000000000-26-000004", "shown_total": 0.10, "parsed_total": 0.07},
        {"class": "OK", "accession": "0000000000-26-000005", "shown_total": 0.10, "parsed_total": 0.11},
    ]
    hits = g.fee_parser_misread_findings(cases)
    impl = {f["item"].split()[0] for f in hits if f["check"] == "fee_parser_implausible_value"}
    assert impl == {"FAR", "NEAR"}
    assert g.fee_parser_misread_findings(path=tmp_path / "missing.json") == []
    assert g.FEE_PARSER_RATIO_LIMIT == 3.0
    assert g.FEE_PARSER_BAND == 0.25
