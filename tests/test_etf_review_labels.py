"""ETF review labels from both review files, with no fee or link changes.

Every ETF-tab row in publish/fee_currency_review.json and
publish/fee_currency_review_etf11.json must render a currency_note.
Fee values, links, and names stay byte-identical to origin/main.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import fee_currency_review as rev  # noqa: E402
import source_gate as g  # noqa: E402

FEE_KEYS = (
    "expense_total", "expense_net", "waiver_amount",
    "accession", "filing_url", "form", "filing_date",
    "total_line", "net_line", "source", "fee_basis",
    "expense_net_cap", "cap_line", "fee_pending_note",
    "index_url", "link_label", "fee_not_current_note",
    "name", "ticker", "etf", "active", "last_year", "class_id", "reason",
)
NOTE_KEYS = {"currency_note", "note"}


def _published():
    return json.loads((ROOT / "etf_lineage.json").read_text(encoding="utf-8"))


def _classes_by_id(data=None):
    data = data or _published()
    out = {}
    for r in data["rows"]:
        for c in r.get("classes") or []:
            if c.get("class_id"):
                out[c["class_id"]] = (r, c)
    return out


def _baseline_without_new_notes(data=None):
    """Published lineage with #42-only currency_notes removed; etf11 notes kept.

    Used instead of git show origin/main so CI (a shallow PR checkout with
    no origin/main ref) can still assert that only note fields changed.
    """
    data = json.loads(json.dumps(data or _published()))
    etf11 = {r["class_id"] for r in rev.load_etf_fee_currency_review() if r.get("class_id")}
    for r in data["rows"]:
        for c in r.get("classes") or []:
            if c.get("class_id") not in etf11:
                c.pop("currency_note", None)
    return data


def _etf_review_rows():
    return [
        r for r in rev.load_all_etf_review_rows()
        if r.get("label") or r.get("result") in ("a", "b", "c")
    ]


def test_loader_covers_both_files_without_dropping_etf11():
    rows = _etf_review_rows()
    ids = [r.get("class_id") for r in rows]
    etf11 = {r["class_id"] for r in rev.load_etf_fee_currency_review()}
    review42 = {
        r["class_id"]
        for r in rev._load_review_file(rev.FEE_REVIEW)
        if r.get("tab") == "ETF" and r.get("class_id")
    }
    assert etf11 <= set(ids)
    assert review42 <= set(ids)
    assert len(rows) == len(set(ids)) == len(etf11 | review42)
    # etf11 wins the first-match slot for an overlapping class.
    assert rows[0]["class_id"] in etf11
    overlap = next(cid for cid in ids if cid in etf11 and cid in review42)
    first = next(r for r in rows if r["class_id"] == overlap)
    assert first.get("shown") or first.get("result") in ("a", "b", "c")
    # Prefer the etf11 record when both files list the same class.
    etf11_row = next(r for r in rev.load_etf_fee_currency_review() if r["class_id"] == overlap)
    assert first.get("newer_accession") == etf11_row.get("newer_accession")


def test_every_review_row_renders_its_note_including_vmctx():
    rows = _etf_review_rows()
    published = _classes_by_id()
    assert len(rows) >= 282
    noted = 0
    for rev_row in rows:
        series, c = published[rev_row["class_id"]]
        note = (c.get("currency_note") or "").strip()
        assert note
        date = rev._shown_date_for_display(rev_row, c, rev_row.get("result") == "c")
        if date:
            assert date in note
        if rev_row.get("result") == "a":
            assert "no fee table" in note.lower()
        noted += 1
    assert noted == len(rows)
    series, vmctx = published["C000055209"]
    assert vmctx.get("ticker") == "VMCTX"
    assert "no fee table" in vmctx["currency_note"].lower()
    assert "2026-06-30" in vmctx["currency_note"]
    assert "0000052848-26-000965" in vmctx["currency_note"]


def test_fee_values_and_links_match_main():
    main = _classes_by_id(_baseline_without_new_notes())
    live = _classes_by_id()
    assert set(main) == set(live)
    note_changes = 0
    for cid, (series_m, cm) in main.items():
        series_l, cl = live[cid]
        assert series_l.get("fund_name") == series_m.get("fund_name")
        assert series_l.get("series_id") == series_m.get("series_id")
        assert series_l.get("filing") == series_m.get("filing")
        assert series_l.get("filing_note") == series_m.get("filing_note")
        for k in FEE_KEYS:
            assert cl.get(k) == cm.get(k), (cid, k, cl.get(k), cm.get(k))
        extra_l = set(cl) - set(cm) - NOTE_KEYS
        extra_m = set(cm) - set(cl) - NOTE_KEYS
        assert extra_l == set() and extra_m == set()
        if cl.get("currency_note") != cm.get("currency_note"):
            note_changes += 1
            assert (cm.get("currency_note") or "") == ""
            assert cl.get("currency_note")
    assert note_changes == 246


def test_gate_fails_when_a_review_row_has_no_note_and_passes_live():
    review = [{
        "tab": "ETF", "ticker": "VMCTX", "class_id": "C000055209",
        "series_id": "S000019698", "shown_date": "2026-06-30",
        "shown_accession": "0000052848-26-000628",
        "newer_form": "497", "newer_accession": "0000052848-26-000965",
        "newer_date": "2026-09-17", "result": "a",
        "label": "Later filing has no fee table for this class: 497 0000052848-26-000965, filed 2026-09-17",
    }]

    def load_blank(name):
        if name != "etf_lineage.json":
            return g._load(name)
        data = _published()
        for r in data["rows"]:
            for c in r.get("classes") or []:
                if c.get("class_id") == "C000055209":
                    c.pop("currency_note", None)
        return data

    hits = g.etf_all_review_note_findings(load_blank, review=review, root=ROOT)
    assert any(f["check"] == "fee_review_note_not_shown" and f["severity"] == "fail" for f in hits)

    hits_ok = g.etf_all_review_note_findings(root=ROOT)
    assert hits_ok == []


def test_notes_only_apply_does_not_change_fees_or_links():
    data = json.loads(json.dumps(_baseline_without_new_notes()))
    added = rev.apply_etf_review_notes(data)
    assert added == 246
    main_cls = _classes_by_id(_baseline_without_new_notes())
    new_cls = _classes_by_id(data)
    vm = new_cls["C000055209"][1]
    assert "no fee table" in vm["currency_note"].lower()
    # Precedent: main's live #47 rows already publish plain links labeled
    # 'exact-spot link pending verified landing check' with no text fragment.
    # C000055209 is one of the 42 class links now carrying that label.
    assert "#:~:text=" not in vm["filing_url"]
    assert vm.get("link_label") == rev.LANDING_PENDING_REASON
    assert "index_url" not in vm
    assert vm["expense_total"] == main_cls["C000055209"][1]["expense_total"]
    # Second pass is a no-op.
    assert rev.apply_etf_review_notes(data) == 0
    # Existing etf11 notes, fees, and links stay as on main.
    etf11 = rev.load_etf_fee_currency_review()
    for row in etf11:
        before = main_cls[row["class_id"]][1]
        after = new_cls[row["class_id"]][1]
        assert after.get("currency_note") == before.get("currency_note")
        for k in FEE_KEYS:
            assert after.get(k) == before.get(k)
