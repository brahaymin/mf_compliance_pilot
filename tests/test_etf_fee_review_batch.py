"""ETF fee-currency review batch: 3 fee changes and 34 labels on the ETF tab.

Uses the published review file and a synthetic fixture for unit cases.
No PII is asserted. Displayed fund names are left unchanged.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import export_etf_lineage as etf  # noqa: E402
import fee_currency_review as rev  # noqa: E402
import source_gate as g  # noqa: E402

REVIEW = ROOT / "publish" / "fee_currency_review_etf11.json"
CHANGES = {
    "C000276225": {"total": 0.76, "net": 0.57, "waiver": 0.19,
                   "accession": "0000754510-26-000241", "date": "2026-09-28", "form": "497K"},
    "C000127650": {"total": 0.13, "net": 0.13, "waiver": None,
                   "accession": "0000355437-26-000120", "date": "2026-02-27", "form": "485BPOS"},
    "C000121546": {"total": 0.31, "net": 0.31, "waiver": None,
                   "accession": "0000355437-26-000120", "date": "2026-02-27", "form": "485BPOS"},
}
LOCKED_NAMES = {
    "S000011850": "Thornburg Core Growth Fund",
    "S000019700": "Vanguard Mega Cap 300 Growth Index Fund",
}


def _review():
    return rev.load_etf_fee_currency_review(REVIEW)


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


def test_shared_loader_reads_both_review_files():
    rows = rev.load_fee_currency_review()
    assert any((r.get("tab") or "Fee Changes") == "Fee Changes" for r in rows)
    assert any(r.get("class_id") == "C000276225" and r.get("tab") == "ETF" for r in rows)
    assert g.load_fee_currency_review() == rows
    etf11 = _review()
    assert len(etf11) == 37
    assert all(r.get("tab") == "ETF" and r.get("shown_date") for r in etf11)


def test_display_note_for_unlabeled_confirmed_row_includes_dates():
    note = rev.display_note(
        {"result": "b", "newer_form": "497", "newer_accession": "0000000000-26-000099",
         "newer_date": "2026-11-12", "tab": "ETF"},
        "2026-04-01",
    )
    assert "confirmed" in note.lower()
    assert "0000000000-26-000099" in note
    assert "2026-11-12" in note
    assert "2026-04-01" in note


def test_batch_has_37_rows_three_changes_and_no_fragments():
    review = _review()
    assert len(review) == 37
    assert sum(1 for r in review if r.get("result") == "c") == 3
    assert sum(1 for r in review if r.get("result") in ("a", "b")) == 34
    published = _classes_by_id()
    assert etf.shape_errors(_published()) == []
    for row in review:
        rec = published[row["class_id"]]
        series, c = rec
        assert c.get("currency_note")
        date = c.get("filing_date")
        assert date
        assert date in c["currency_note"]
        if row["result"] == "a":
            assert "no fee table" in c["currency_note"].lower()
            assert row["shown_date"] in c["currency_note"]
        elif row["result"] == "c":
            assert "updated from later filing" in c["currency_note"].lower()
            assert row["newer_date"] in c["currency_note"]
            assert row["newer_accession"] in c["currency_note"]
        else:
            assert "confirmed" in c["currency_note"].lower() or "later filing" in c["currency_note"].lower()
        assert "#:~:text=" not in (c.get("filing_url") or "")
        assert "#:~:text=" not in (c.get("index_url") or "")
        assert c.get("index_url")
        assert c["accession"].replace("-", "") in c["index_url"]
        assert c["index_url"].endswith("-index.htm")
        assert c.get("link_label") == rev.LANDING_PENDING_REASON
        assert c.get("filing_url")
        assert "#:~:text=" not in ((series.get("filing") or {}).get("url") or "")
        source_year = _published()["meta"]["source_year"]
        if date[:4].isdigit() and int(date[:4]) < int(source_year):
            assert "not the current year" in (c.get("fee_not_current_note") or "")
            assert date in c["fee_not_current_note"]
        else:
            assert not c.get("fee_not_current_note")


def test_three_fee_changes_match_verified_values_and_dates():
    published = _classes_by_id()
    for cid, exp in CHANGES.items():
        series, c = published[cid]
        assert c["expense_total"] == exp["total"]
        assert c["expense_net"] == exp["net"]
        if exp["waiver"]:
            assert c["waiver_amount"] == exp["waiver"]
        else:
            assert "waiver_amount" not in c
        assert c["accession"] == exp["accession"]
        assert c["filing_date"] == exp["date"]
        assert c["form"] == exp["form"]
        assert f"{exp['total']}" in (c.get("total_line") or "")
        assert exp["date"] in c["currency_note"]
        assert exp["accession"] in c["currency_note"]
        # DFA Institutional classes have no ticker in the published data.
        if cid != "C000276225":
            assert c.get("ticker") == ""


def test_open_item_fund_names_are_unchanged():
    for r in _published()["rows"]:
        if r["series_id"] in LOCKED_NAMES:
            assert r["fund_name"] == LOCKED_NAMES[r["series_id"]]


def test_a_page_that_draws_the_sample_must_show_its_notes(tmp_path):
    """The gate holds a page to the sample's notes only while it draws the sample. The MF to ETF tab asks the API's
    "etf_classes" contract since 1 Jan 2027 and draws no sample row, so it is not held to them (changed on purpose:
    until then this test read the four tokens in etf.js itself)."""
    def on_page(script: str) -> list[str]:
        (tmp_path / "etf.js").write_text(script, encoding="utf-8")
        return [f["detail"] if "detail" in f else str(f) for f in g.etf_fee_review_note_findings(root=tmp_path)
                if f.get("item") == "etf.js"]

    draws = 'window.MF_DATA.get("etf_lineage", "the fund list").then(function (d) { show(%s); });'
    assert len(on_page(draws % "d.rows")) == 4                               # none of the four notes drawn
    assert len(on_page(draws % "c.currency_note, c.index_url")) == 2
    assert on_page(draws % 'c.currency_note, c.index_url, c.link_label, "fee-date"') == []
    assert on_page('window.LOADMAP.ask("etf_classes", {}).then(draw);') == []
    assert 'MF_DATA.get("etf_lineage"' not in (ROOT / "etf.js").read_text(encoding="utf-8")


def test_apply_is_idempotent_on_published_rows(tmp_path):
    src = json.loads((ROOT / "etf_lineage.json").read_text(encoding="utf-8"))
    once = json.loads(json.dumps(src))
    twice = json.loads(json.dumps(src))
    s1 = rev.apply_etf_fee_review(once, review_path=REVIEW)
    s2 = rev.apply_etf_fee_review(twice, review_path=REVIEW)
    assert s1["annotated"] == s2["annotated"] == 37
    assert s1["updated_fees"] == s2["updated_fees"] == 3
    assert once == twice


def test_gate_clears_batch_currency_warnings_and_rejects_fragments():
    hits = g.etf_fee_review_note_findings(root=ROOT)
    assert hits == []
    findings = g.fee_currency_findings()
    review_ids = {r["class_id"] for r in _review()}
    warn = [
        f for f in findings
        if f["check"] == "fee_source_not_current" and f["severity"] == "warn"
        and any(cid in (f.get("item") or "") for cid in review_ids)
    ]
    assert warn == []


def test_synthetic_apply_writes_plain_links_and_note(monkeypatch, tmp_path):
    import filing_cik
    monkeypatch.setattr(filing_cik, "_MAP", {"0000000000-26-000002": 7})  # synthetic test map, not the real one
    data = {
        "meta": {"source_year": 2026, "links_mixed": 0},
        "rows": [{
            "fund_name": "Example Income Fund",
            "series_id": "S000000001",
            "classes": [{
                "name": "ETF Class", "ticker": "EXMP", "etf": True, "active": True,
                "last_year": 2026, "class_id": "C000000001",
                "expense_total": 0.50, "expense_net": 0.40, "waiver_amount": 0.10,
                "accession": "0000000000-26-000001", "form": "497K", "filing_date": "2026-01-15",
                "filing_url": "https://www.sec.gov/Archives/edgar/data/1/000000000026000001/ex.htm#:~:text=Total%200.50%25",
                "source": "v1 MF DB",
                "total_line": "Total annual operating expenses 0.50%",
                "net_line": "Total annual operating expenses after fee waiver 0.40%",
            }],
        }],
    }
    review = [{
        "ticker": "EXMP", "class_id": "C000000001", "series_id": "S000000001",
        "shown": "0000000000-26-000001 2026-01-15 497K",
        "newer_form": "497K", "newer_accession": "0000000000-26-000002",
        "newer_date": "2026-06-01", "old_total": 0.50, "old_net": 0.40,
        "new_total": 0.60, "new_net": 0.40, "result": "c",
        "label": "Updated from later filing 497K 0000000000-26-000002, filed 2026-06-01",
    }]
    # Provide the later document URL as the series filing so no DB is required.
    data["rows"][0]["filing"] = {
        "form": "497K", "date": "2026-06-01", "accession": "0000000000-26-000002",
        "url": "https://www.sec.gov/Archives/edgar/data/1/000000000026000002/ex2.htm",
    }
    stats = rev.apply_etf_fee_review(data, review_rows=[rev.normalize_etf_review_row(review[0])])
    c = data["rows"][0]["classes"][0]
    assert stats["updated_fees"] == 1 and stats["annotated"] == 1
    assert c["expense_total"] == 0.60 and c["expense_net"] == 0.40 and c["waiver_amount"] == 0.20
    assert c["accession"] == "0000000000-26-000002"
    assert c["filing_date"] == "2026-06-01"
    assert "#:~:text=" not in c["filing_url"]
    assert c["filing_url"].endswith("ex2.htm")
    assert c["index_url"] == "https://www.sec.gov/Archives/edgar/data/7/000000000026000002/0000000000-26-000002-index.htm"
    assert c["link_label"] == rev.LANDING_PENDING_REASON
    assert "2026-06-01" in c["currency_note"]
    assert data["rows"][0]["fund_name"] == "Example Income Fund"
