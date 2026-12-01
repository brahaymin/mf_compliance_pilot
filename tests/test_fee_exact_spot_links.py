"""Exact-spot anchors on the Fee Changes tab (18 fee tables + waiver lines)."""
from __future__ import annotations

import json
from collections import OrderedDict
from pathlib import Path
from urllib.parse import unquote

import export_fee_changes as fees
import source_gate as g

ROOT = Path(__file__).resolve().parents[1]
FEES = json.loads((ROOT / "fee_changes.json").read_text(encoding="utf-8"))
FX = json.loads((ROOT / "tests" / "fixtures" / "fee_link_anchors.json").read_text(encoding="utf-8"))
DOCS = json.loads((ROOT / "fee_filing_docs.json").read_text(encoding="utf-8"))


def _groups():
    out = OrderedDict()
    for r in FEES["rows"]:
        out.setdefault(r["series_id"], []).append(r)
    return out


def _fx_index():
    return {
        (r["key"]["accession"], r["key"]["data_point_id"], r["key"]["rule_type"]): r
        for r in FX["rows"]
    }


def test_eighteen_fee_schedule_anchors_are_exact_spots_or_labeled_with_reason():
    groups = _groups()
    assert len(groups) == 9
    idx = _fx_index()
    seen = []
    for series, rows in groups.items():
        r0 = rows[0]
        for side in ("new", "prior"):
            acc = r0[f"filing_accession_{side}"]
            url = r0[f"doc_url_{side}"]
            rec = idx[(acc, series, "fee_schedule")]
            base, _, frag = url.partition("#")
            assert base == DOCS[acc]
            if rec["anchor_type"] == "labeled":
                assert not frag
                assert rec["anchor"] is None
                assert rec.get("reason")
                assert r0.get(f"doc_link_note_{side}")
                assert "No exact-spot anchor is possible" in r0[f"doc_link_note_{side}"]
                assert r0.get(f"doc_link_reason_{side}")
            else:
                assert frag.startswith(":~:text=")
                assert rec["anchor"] == "#" + frag
                assert rec["match_count"] >= 1
                if rec["anchor_type"] == "unique_start":
                    assert rec["match_count"] == 1
                token = unquote(frag.removeprefix(":~:text=")).split(",")[0]
                assert token != "Annual Fund Operating Expenses"
                start = rec.get("start") or unquote(token)
                # Weak or short starts must not ship unlabeled.
                assert len(start) >= 3
            seen.append((acc, series))
    assert len(seen) == 18


def test_waiver_anchors_when_card_shows_waiver_or_net():
    idx = _fx_index()
    waiver_cards = 0
    for series, rows in _groups().items():
        need = any(r["field"] in ("waiver", "net") for r in rows)
        r0 = rows[0]
        for side in ("new", "prior"):
            url = r0.get(f"waiver_url_{side}")
            if need:
                waiver_cards += 1
                acc = r0[f"filing_accession_{side}"]
                rec = idx[(acc, series, "waiver")]
                base, _, frag = (url or "").partition("#")
                assert base == DOCS[acc]
                if rec["anchor_type"] == "labeled":
                    assert not frag
                    assert rec.get("reason")
                    assert r0.get(f"waiver_link_note_{side}")
                else:
                    assert frag.startswith(":~:text=")
                    assert rec["anchor"] == "#" + frag
                    token = unquote(frag.removeprefix(":~:text="))
                    # Heading-to-line ranges may start at the fund name; the end
                    # (or a unique start) must still mention the waiver line.
                    blob = (rec.get("start") or "") + " " + (rec.get("end") or "") + " " + token
                    assert "waiver" in blob.lower() or "reimbursement" in blob.lower()
            else:
                assert url is None
    # 6 of 9 cards have waiver/net, two sides each.
    assert waiver_cards == 12
    assert sum(1 for r in FX["rows"] if r["key"]["rule_type"] == "waiver") == 12
    assert sum(1 for r in FX["rows"] if r["key"]["rule_type"] == "fee_schedule") == 18


def test_shape_still_valid_with_fragments_and_waiver_urls():
    assert fees.shape_errors(FEES) == []


def test_gate_enforces_fee_changes_with_zero_failures():
    findings = g.exact_spot_findings(g.adapt_fees(), g.load_anchor_index())
    fails = [f for f in findings if f["severity"] == "fail"]
    assert fails == [], fails[:3]
    trips = g.adapt_fees()
    fee = [t for t in trips if t.get("rule_type") == "fee_schedule" and not t.get("index_companion")]
    wav = [t for t in trips if t.get("rule_type") == "waiver"]
    idx = [t for t in trips if t.get("index_companion")]
    assert len(fee) == 18 and len(wav) == 12 and len(idx) == 18
    assert all(t.get("labeled") for t in idx)


def test_unlabeled_fee_anchors_have_landed_when_checked():
    """Every exact-spot row that has a landing record must have landed."""
    unlabeled = [r for r in FX["rows"] if r.get("anchor_type") != "labeled"]
    checked = [r for r in unlabeled if r.get("landing") is not None]
    failed = [r for r in checked if not (r.get("landing") or {}).get("landed")]
    assert failed == [], failed[:3]
