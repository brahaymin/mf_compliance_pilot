"""Exact-spot anchors on the Fee Changes tab (18 landing spots + waiver lines)."""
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


def test_eighteen_fee_schedule_anchors_are_exact_spots():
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
            assert frag.startswith(":~:text=")
            assert rec["anchor"] == "#" + frag
            assert rec["anchor_type"] != "labeled"
            assert rec["match_count"] >= 1
            if rec["anchor_type"] == "unique_start":
                assert rec["match_count"] == 1
            # Not the generic heading alone.
            token = unquote(frag.removeprefix(":~:text=")).split(",")[0]
            assert token != "Annual Fund Operating Expenses"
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
                base, _, frag = url.partition("#")
                assert base == DOCS[acc]
                assert frag.startswith(":~:text=")
                assert rec["anchor"] == "#" + frag
                assert rec["anchor_type"] != "labeled"
                token = unquote(frag.removeprefix(":~:text=")).split(",")[0].lower()
                assert "waiver" in token or "reimbursement" in token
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
    assert fails == []
    trips = g.adapt_fees()
    fee = [t for t in trips if t.get("rule_type") == "fee_schedule" and not t.get("index_companion")]
    wav = [t for t in trips if t.get("rule_type") == "waiver"]
    idx = [t for t in trips if t.get("index_companion")]
    assert len(fee) == 18 and len(wav) == 12 and len(idx) == 18
    assert all(t.get("labeled") for t in idx)
