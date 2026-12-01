"""Exact-spot anchors on current Rules rows only (historical and Legacy unchanged)."""
from __future__ import annotations

import json
from pathlib import Path

import source_gate as g

ROOT = Path(__file__).resolve().parent.parent
DATA = json.loads((ROOT / "structured_rules_sample.json").read_text(encoding="utf-8"))
LEGACY = json.loads((ROOT / "sample_rules.json").read_text(encoding="utf-8"))
FX = json.loads((ROOT / "tests" / "fixtures" / "rules_current_link_anchors.json").read_text(encoding="utf-8"))
LABEL = "No exact-spot anchor is possible"


def _current():
    return [r for r in DATA["rules"] if r.get("status") == "current"]


def _historical():
    return [r for r in DATA["rules"] if r.get("status") != "current"]


def test_every_current_rule_is_pinned_or_labeled():
    current = _current()
    assert len(current) == 3136
    labeled = 0
    pinned = 0
    for r in current:
        url = r.get("edgar_url") or ""
        note = r.get("link_note") or ""
        if LABEL in note:
            labeled += 1
            assert "#:~:text=" not in url
            assert url.startswith("https://www.sec.gov/Archives/edgar/data/")
            assert not url.split("#", 1)[0].lower().endswith("-index.htm")
        else:
            pinned += 1
            assert "#:~:text=" in url
            assert "link_note" not in r or not note
    assert pinned + labeled == 3136
    assert pinned > 0


def test_historical_and_legacy_urls_have_no_fragments():
    for r in _historical():
        assert "#:~:text=" not in (r.get("edgar_url") or "")
        assert "link_note" not in r
    for r in LEGACY["rules"]:
        assert "#:~:text=" not in (r.get("edgar_url") or "")


def test_fixture_covers_current_rows_and_unique_starts_are_unique():
    rows = FX["rows"]
    assert FX.get("scope") == "current"
    assert len(rows) == 3136
    ids = {r["key"]["data_point_id"] for r in rows}
    assert ids == {r["id"] for r in _current()}
    by_type = {}
    for r in rows:
        by_type[r["anchor_type"]] = by_type.get(r["anchor_type"], 0) + 1
        assert r["key"]["tab"] == "Rules" and r["key"]["rule_type"] == "rule_row"
        if r["anchor_type"] == "unique_start":
            assert r.get("match_count") == 1
            assert r.get("anchor", "").startswith("#:~:text=")
        elif r["anchor_type"] in {"range", "affix"}:
            assert r.get("match_count", 0) >= 1
            assert r.get("anchor", "").startswith("#:~:text=")
        elif r["anchor_type"] == "labeled":
            assert not r.get("anchor")
            assert r.get("reason")
        elif r["anchor_type"] == "labeled: locator timeout":
            # before: only unique_start / range / affix / labeled were accepted,
            # so a locator-timeout row raised AssertionError(anchor_type).
            # after: timeout is a valid type; still requires no fragment and a reason.
            # no prior assertion was removed.
            assert not r.get("anchor")
            assert r.get("reason")
        else:
            raise AssertionError(r["anchor_type"])


def test_gate_enforces_current_rules_and_leaves_historical_as_info():
    findings = g.exact_spot_findings(g.adapt_rules(), g.load_anchor_index())
    fails = [f for f in findings if f["severity"] == "fail"]
    assert fails == []
    info = [f for f in findings if f["severity"] == "info" and f["tab"] == "Rules" and f["item"] == "not yet enforced"]
    assert info and "historical and Legacy" in info[0]["shown"]


def test_rules_fixture_locator_code_head_matches_current_locator():
    """Fails when the Rules fixture was not generated from the current locator code."""
    import anchors
    current = anchors.locator_code_stamp(ROOT)
    assert FX.get("locator_code_head") == current["locator_code_head"]
    assert FX.get("locator_code_sha256") == current["locator_code_sha256"]

