"""Keep-live weekly names and the name_stability guard."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from apply_names_filing_names import keep_live_status, index_graded_rows, row_identity  # noqa: E402
from check_name_stability import check, main as stability_main  # noqa: E402


def _row(sid, acc, name, class_id=""):
    r = {"series_id": sid, "accession": acc, "fund_name": name}
    if class_id:
        r["class_id"] = class_id
    return r


def test_keep_live_status_graded_new_and_changed():
    graded = index_graded_rows([_row("S000000001", "000-1", "Graded Live Fund")])
    assert keep_live_status(_row("S000000001", "000-1", "List Name"), graded) == "graded_live"
    assert keep_live_status(_row("S000000001", "000-2", "List Name"), graded) == "changed_clean"
    assert keep_live_status(_row("S000000002", "000-1", "New Fund"), graded) == "new_clean"
    assert keep_live_status(_row("S000000002", "000-1", "New Fund"), {}) == "new_clean"


def test_row_identity_includes_class_id_when_present():
    assert row_identity(_row("S000000001", "000-1", "A")) == ("S000000001",)
    assert row_identity(_row("S000000001", "000-1", "A", "C000000001")) == ("S000000001", "C000000001")


def test_name_stability_pass_when_graded_names_unchanged(tmp_path):
    live = {"rows": [_row("S000000001", "000-1", "Graded Live Fund")]}
    out = {"rows": [_row("S000000001", "000-1", "Graded Live Fund")]}
    assert check(live, out, []) == []
    graded = tmp_path / "graded.json"
    new = tmp_path / "out.json"
    approved = tmp_path / "approved_name_changes.json"
    graded.write_text(json.dumps(live))
    new.write_text(json.dumps(out))
    approved.write_text(json.dumps({"changes": []}))
    assert stability_main(["--graded", str(graded), "--out", str(new), "--approved", str(approved)]) == 0


def test_name_stability_fail_when_graded_name_changes_unapproved(tmp_path):
    live = {"rows": [_row("S000000001", "000-1", "Graded Live Fund")]}
    out = {"rows": [_row("S000000001", "000-1", "Wrong New Name")]}
    violations = check(live, out, [])
    assert len(violations) == 1
    assert violations[0]["from"] == "Graded Live Fund"
    assert violations[0]["to"] == "Wrong New Name"
    graded = tmp_path / "graded.json"
    new = tmp_path / "out.json"
    approved = tmp_path / "approved_name_changes.json"
    graded.write_text(json.dumps(live))
    new.write_text(json.dumps(out))
    approved.write_text(json.dumps({"changes": []}))
    assert stability_main(["--graded", str(graded), "--out", str(new), "--approved", str(approved)]) == 1


def test_name_stability_pass_when_change_is_approved(tmp_path):
    live = {"rows": [_row("S000000001", "000-1", "Old Name")]}
    out = {"rows": [_row("S000000001", "000-1", "Approved New Name")]}
    approved = [{"series_id": "S000000001", "from": "Old Name", "to": "Approved New Name"}]
    assert check(live, out, approved) == []
    g = tmp_path / "graded.json"
    n = tmp_path / "out.json"
    a = tmp_path / "approved_name_changes.json"
    g.write_text(json.dumps(live))
    n.write_text(json.dumps(out))
    a.write_text(json.dumps({"changes": approved}))
    assert stability_main(["--graded", str(g), "--out", str(n), "--approved", str(a)]) == 0


def test_name_stability_ignores_sibling_accession():
    """Two filings for one series are separate graded rows; typography may differ."""
    live = {"rows": [
        _row("S000000001", "000-1", "GRADED NAME"),
        _row("S000000001", "000-2", "Graded Name"),
    ]}
    out = {"rows": [
        _row("S000000001", "000-1", "GRADED NAME"),
        _row("S000000001", "000-2", "Graded Name"),
    ]}
    assert check(live, out, []) == []
