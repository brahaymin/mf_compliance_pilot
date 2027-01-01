"""Fee Changes review notes: shared loader, exporter, display, and gate.

Synthetic data only (fictional funds and accessions). No real PII.
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import export_fee_changes as fees  # noqa: E402
import fee_currency_review as rev  # noqa: E402
import source_gate as g  # noqa: E402
import test_fee_changes as fee_t  # noqa: E402

SYNTHETIC = ROOT / "tests" / "fixtures" / "fee_currency_review_synthetic.json"


def _sample_fee_row(**kw):
    row = {
        "fund_name": "Example Growth Fund",
        "series_id": "S000000001",
        "field": "total",
        "field_label": "Total annual fund operating expenses",
        "old": 1.10,
        "new": 0.95,
        "filing_accession_new": "0000000000-26-000002",
        "filing_date_new": "2026-11-05",
        "filing_accession_prior": "0000000000-25-000001",
        "filing_date_prior": "2025-11-01",
        "form_new": "497K",
        "form_prior": "497K",
        "filing_url_new": fees.filing_index_url("0000000000-26-000002"),
        "filing_url_prior": fees.filing_index_url("0000000000-25-000001"),
        "fund_type": "Mutual fund",
        "ticker": "EXMPX",
        "ticker_source": "DB",
        "doc_url_new": "https://www.sec.gov/Archives/edgar/data/0/000000000026000002/ex.htm",
        "doc_url_prior": "https://www.sec.gov/Archives/edgar/data/0/000000000025000001/ex.htm",
    }
    row.update(kw)
    return row


def test_missing_review_file_is_empty_and_does_not_raise(tmp_path):
    missing = tmp_path / "no-such-review.json"
    assert not missing.exists()
    assert rev.load_fee_currency_review(missing) == []
    assert g.load_fee_currency_review(missing) == []
    rows = [_sample_fee_row()]
    assert rev.apply_fee_review_notes(rows, review_path=missing) == 0
    assert "currency_note" not in rows[0]


def test_display_note_keeps_shown_filing_date():
    rows = rev.load_fee_currency_review(SYNTHETIC)
    note = rev.display_note(rows[0], "2026-11-05")
    assert "no fee table" in note.lower()
    assert "2026-11-05" in note
    assert "0000000000-26-000099" in note
    assert "2026-11-12" in note


def test_exporter_annotates_matching_rows_and_renders_sample(tmp_path):
    feed = fee_t._feed(tmp_path, [
        fee_t._row(),
        fee_t._row(field="net"),
    ])
    # The default review file will not match these synthetic accessions.
    meta = fees.publish(feed, tmp_path, db_path=tmp_path / "no.db")
    data = json.loads((tmp_path / "fee_changes.json").read_text())
    assert meta["row_count"] == 2
    assert all("currency_note" not in r for r in data["rows"])
    assert fees.shape_errors(data) == []

    n = rev.apply_fee_review_notes(data["rows"], review_path=SYNTHETIC)
    assert n == 1
    by = {r["field"]: r for r in data["rows"]}
    note = by["total"]["currency_note"]
    assert "no fee table" in note.lower()
    assert by["total"]["filing_date_new"] in note
    assert "currency_note" not in by["net"]
    assert fees.shape_errors(data) == []

    html = rev.render_fee_row_note_html(by["total"])
    assert "currency-note" in html
    assert "Example Growth Fund" in html
    assert "no fee table" in html.lower()
    assert "2026-11-05" in html
    assert "filed 2026-11-05" in html


def test_apply_review_notes_file_round_trip(tmp_path):
    feed = fee_t._feed(tmp_path, [fee_t._row()])
    fees.publish(feed, tmp_path, db_path=tmp_path / "no.db")
    out = fees.apply_review_notes_file(tmp_path, SYNTHETIC)
    assert out["annotated"] == 1
    data = json.loads((tmp_path / "fee_changes.json").read_text())
    assert "no fee table" in data["rows"][0]["currency_note"].lower()
    assert data["rows"][0]["filing_date_new"] in data["rows"][0]["currency_note"]


def test_gate_fails_when_labeled_row_has_no_note_and_passes_when_shown():
    review = rev.load_fee_currency_review(SYNTHETIC)
    unlabeled = [_sample_fee_row()]
    load = lambda name, rows=unlabeled: {"rows": rows}  # noqa: E731
    hits = g.fee_review_note_findings(load, review=review, root=tmp_root_without_js())
    assert any(f["check"] == "fee_review_note_not_shown" and f["severity"] == "fail" for f in hits)

    labeled = [_sample_fee_row()]
    assert rev.apply_fee_review_notes(labeled, review) == 1
    load2 = lambda name, rows=labeled: {"rows": rows}  # noqa: E731
    assert g.fee_review_note_findings(load2, review=review, root=tmp_root_without_js()) == []


def tmp_root_without_js():
    """A path with no fees.js, so the render-contract check is skipped."""
    return Path("/tmp/fee-review-notes-no-js")


def test_gate_skips_when_review_file_missing(tmp_path):
    load = lambda name: {"rows": [_sample_fee_row()]}  # noqa: E731
    assert g.fee_review_note_findings(load, review=tmp_path / "missing.json", root=tmp_path) == []


def test_a_page_that_draws_the_sample_must_show_its_notes(tmp_path):
    """The gate holds a page to the notes only while it draws the sample. The Fee changes tab asks the API's
    "fee_changes" contract since 1 Jan 2027 and draws no sample row, so it is not held to them."""
    review = rev.load_fee_currency_review(SYNTHETIC)
    labeled = [_sample_fee_row()]
    assert rev.apply_fee_review_notes(labeled, review) == 1
    load = lambda name, rows=labeled: {"rows": rows}  # noqa: E731
    (tmp_path / "fees.js").write_text('window.MF_DATA.get("fee_changes", "fee changes").then(draw);', encoding="utf-8")
    hits = g.fee_review_note_findings(load, review=review, root=tmp_path)
    assert [f["check"] for f in hits] == ["fee_review_note_not_shown"] and hits[0]["item"] == "fees.js"
    (tmp_path / "fees.js").write_text('window.MF_DATA.get("fee_changes", "fee changes").then(function (d) { show(d.rows[0].currency_note); });',
                                      encoding="utf-8")
    assert g.fee_review_note_findings(load, review=review, root=tmp_path) == []
    (tmp_path / "fees.js").write_text('window.LOADMAP.ask("fee_changes", {}).then(draw);', encoding="utf-8")
    assert g.fee_review_note_findings(load, review=review, root=tmp_path) == []
    assert 'MF_DATA.get("fee_changes"' not in (ROOT / "fees.js").read_text(encoding="utf-8")


def test_live_fee_changes_rows_display_review_notes_when_file_present():
    """Against the real review file and published tab data (no PII asserted)."""
    review_rows = g.load_fee_currency_review()
    if not review_rows:
        pytest.skip("publish/fee_currency_review.json is not present")
    fee_rows = json.loads((ROOT / "fee_changes.json").read_text(encoding="utf-8"))["rows"]
    labeled = [
        r for r in review_rows
        if (r.get("tab") or "Fee Changes") == "Fee Changes"
        and (r.get("label") or r.get("result") in ("a", "b", "c"))
    ]
    assert labeled, "review file is present but has no Fee Changes labels"
    hits = g.fee_review_note_findings(g._load, review=review_rows, root=ROOT)
    assert hits == []
    annotated = sum(
        1 for r in fee_rows
        if r.get("currency_note") or r.get("note")
    )
    matched = sum(
        1 for r in fee_rows
        if rev.review_for_fee_changes_row(r, labeled)
    )
    assert annotated == matched == len([
        r for r in fee_rows if rev.review_for_fee_changes_row(r, labeled)
    ])
    assert matched == 18
    for r in fee_rows:
        if not rev.review_for_fee_changes_row(r, labeled):
            continue
        note = r.get("currency_note") or r.get("note") or ""
        assert "no fee table" in note.lower()
        assert r["filing_date_new"] in note
        assert "class_id" not in note
