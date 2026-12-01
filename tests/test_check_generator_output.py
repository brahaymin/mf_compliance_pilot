"""Repo CI allow-list for Names generator output (fields + PII screen)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from check_generator_output import (  # noqa: E402
    ALLOWED,
    BASE_FIELDS,
    REQUIRED_FIELDS,
    check_data,
    check_path,
    main,
)

NAMES_JSON = ROOT / "names_policy80.json"

VALID_ROW = {
    "fund_name": "Example Growth Fund",
    "series_id": "S000000001",
    "other_funds_count": 0,
    "note": "",
    "filing_date": "2026-01-15",
    "form": "485BPOS",
    "accession": "0000000000-26-000001",
    "sec_filing_url": "https://www.sec.gov/Archives/edgar/data/1/000000000026000001/d.htm",
    "policy_sentence": "The fund has a policy of investing at least 80 percent of its assets in growth securities.",
    "status": "current",
    "formerly_named": [],
    "fund_name_source": "filing",
    "name_class": "match",
    "name_note": "",
    "sec_list_name": "Example Growth Fund",
}


def _payload(*rows):
    return {"meta": {"label": "synthetic test"}, "rows": list(rows)}


def test_pass_on_current_names_data():
    code, lines = check_path(NAMES_JSON)
    assert code == 0, "\n".join(lines)
    assert any(line.startswith("RESULT: PASS") for line in lines)


def test_fail_on_unexpected_field():
    row = dict(VALID_ROW)
    row["unexpected_internal_flag"] = "x"
    code, lines = check_data(_payload(row), "synthetic-unexpected.json")
    assert code == 1
    assert any("unexpected: unexpected_internal_flag" in line for line in lines)


def test_fail_on_synthetic_pii_like_value():
    # Synthetic only: a fake mailbox in a note, not a real person or address.
    row = dict(VALID_ROW)
    row["note"] = "Contact the pilot desk at names-gate-test@example.com if this fixture fails."
    code, lines = check_data(_payload(row), "synthetic-pii.json")
    assert code == 1
    assert any("FAIL email:" in line for line in lines)


def test_optional_name_source_is_allowed():
    row = dict(VALID_ROW)
    row["name_source"] = "filing"
    code, lines = check_data(_payload(row), "synthetic-optional.json")
    assert code == 0, "\n".join(lines)


def test_link_note_and_link_reason_are_allowed():
    """Only these two named extra fields are allowed; nothing broader."""
    row = dict(VALID_ROW)
    row["link_note"] = "No exact-spot anchor is possible; this link opens the primary document."
    row["link_reason"] = "surrounding text is not unique"
    code, lines = check_data(_payload(row), "synthetic-link-fields.json")
    assert code == 0
    assert not any("unexpected:" in line for line in lines)


def test_other_extra_fields_still_fail():
    row = dict(VALID_ROW)
    row["link_note"] = "ok"
    row["link_reason"] = "ok"
    row["link_debug"] = "should not be allowed"
    code, lines = check_data(_payload(row), "synthetic-extra.json")
    assert code == 1
    assert any("unexpected: link_debug" in line for line in lines)
    assert "link_note" not in " ".join(lines) or "unexpected: link_debug" in " ".join(lines)


def test_cli_returns_zero_on_current_names(capsys):
    assert main([str(NAMES_JSON)]) == 0
    out = capsys.readouterr().out
    assert "RESULT: PASS" in out


def test_required_set_is_ten_plus_five():
    assert len(BASE_FIELDS) == 10
    assert len(REQUIRED_FIELDS) == 15
    assert "name_source" in ALLOWED
    assert "name_source" not in REQUIRED_FIELDS
