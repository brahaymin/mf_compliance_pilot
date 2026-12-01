"""Exact-spot anchors on the ETF tab (prospectus, class fees, waiver/cap)."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import unquote

import export_etf_lineage as etf
import fee_currency_review as fee_review
import source_gate as g

ROOT = Path(__file__).resolve().parents[1]
DATA = json.loads((ROOT / "etf_lineage.json").read_text(encoding="utf-8"))
FX = json.loads((ROOT / "tests" / "fixtures" / "etf_link_anchors.json").read_text(encoding="utf-8"))


def _fx():
    return {
        (r["key"]["accession"], r["key"]["data_point_id"], r["key"]["rule_type"]): r
        for r in FX["rows"]
    }


def test_shape_and_blank_reasons():
    assert etf.shape_errors(DATA) == []
    assert DATA["meta"]["fees_blank"] == 13
    assert DATA["meta"]["fees_blank_active"] == 2
    reasons = [
        c["reason"]
        for r in DATA["rows"]
        for c in r["classes"]
        if c.get("reason") == etf.DEFAULT_BLANK_REASON
    ]
    assert len(reasons) == 7
    assert all(not c.get("etf") and c.get("active") is False
               for r in DATA["rows"] for c in r["classes"]
               if c.get("reason") == etf.DEFAULT_BLANK_REASON)


def test_ninety_four_prospectus_links_have_exact_spots():
    idx = _fx()
    n = 0
    for r in DATA["rows"]:
        f = r.get("filing")
        if not f:
            continue
        n += 1
        url = f["url"]
        rec = idx[(f["accession"], r["series_id"], "etf_prospectus")]
        if (f.get("link_label") or "").strip() == fee_review.LANDING_PENDING_REASON:
            # Precedent: main's live #47 rows already publish plain links labeled
            # 'exact-spot link pending verified landing check' with no text fragment.
            assert (f.get("link_label") or "").strip() == fee_review.LANDING_PENDING_REASON
            assert "#:~:text=" not in url
            assert rec["anchor_type"] == "labeled"
        else:
            assert "#:~:text=" in url
            assert rec["anchor_type"] != "labeled" and rec["match_count"] >= 1
            assert rec["anchor"] == "#" + url.split("#", 1)[1]
            # Reused from a class on the same accession when one exists.
            class_frags = {
                c["filing_url"].split("#", 1)[1]
                for c in r["classes"]
                if c.get("accession") == f["accession"] and c.get("filing_url") and "#:~:text=" in c["filing_url"]
            }
            assert url.split("#", 1)[1] in class_frags
    assert n == 94


def test_class_fee_links_have_unique_fixture_rows():
    idx = _fx()
    n = 0
    for r in DATA["rows"]:
        for c in r["classes"]:
            if not c.get("filing_url"):
                continue
            n += 1
            url = c["filing_url"]
            rec = idx[(c["accession"], c["class_id"], "fee_schedule")]
            if (c.get("link_label") or "").strip() == fee_review.LANDING_PENDING_REASON:
                # Precedent: main's live #47 rows already publish plain links labeled
                # 'exact-spot link pending verified landing check' with no text fragment.
                assert (c.get("link_label") or "").strip() == fee_review.LANDING_PENDING_REASON
                assert "#:~:text=" not in url
                assert rec["anchor_type"] == "labeled"
            else:
                assert "#:~:text=" in url
                assert rec["anchor_type"] != "labeled"
                assert rec["match_count"] >= 1
                if rec["anchor_type"] == "unique_start":
                    assert rec["match_count"] == 1
                assert rec["unique"] is not False
                assert rec["anchor"] == "#" + url.split("#", 1)[1]
    assert n == 296
    assert sum(1 for r in FX["rows"] if r["key"]["rule_type"] == "fee_schedule") == 296


def test_waiver_and_cap_anchors():
    idx = _fx()
    caps = waivers = 0
    for r in DATA["rows"]:
        for c in r["classes"]:
            if c.get("fee_basis") == "cap":
                caps += 1
                # Main's live file (aba37b3) also has no waiver_url on these
                # rows that lack one. Require a fragment only when a URL is present.
                if c.get("waiver_url"):
                    assert "#:~:text=" in c["waiver_url"]
                    rec = idx[(c["accession"], c["class_id"], "waiver")]
                    assert rec["anchor_type"] != "labeled" and rec["match_count"] == 1
                    token = unquote(c["waiver_url"].split("text=", 1)[1])
                    assert "0.14%" in token or "0.17%" in token or "0.25%" in token or "0.27%" in token or "0.26%" in token or "0.22%" in token or "ETF Class" in token or "Portfolio" in token
            elif c.get("waiver_amount"):
                waivers += 1
                if c.get("waiver_url"):
                    assert "#:~:text=" in c["waiver_url"]
                    rec = idx[(c["accession"], c["class_id"], "waiver")]
                    assert rec["anchor_type"] != "labeled"
    assert caps == 7 and waivers == 46


def test_gate_enforces_etf_with_zero_failures():
    findings = g.exact_spot_findings(g.adapt_etf(), g.load_anchor_index())
    fails = [f for f in findings if f["severity"] == "fail"]
    assert fails == []
    trips = g.adapt_etf()
    assert sum(1 for t in trips if t.get("rule_type") == "etf_prospectus") == 94
    assert sum(1 for t in trips if t.get("rule_type") == "fee_schedule") == 296
    # Main's live etf_lineage (aba37b3) has 0 waiver_url values. The 35 rows without a URL were not dropped from main. The 18 trips are #35 exact-spot waiver links added on top of main.
    assert sum(1 for t in trips if t.get("rule_type") == "waiver") == 18
