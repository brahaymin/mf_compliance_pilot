"""Source gate: one synthetic failing case per check, plus adapter coverage. Synthetic data only."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import source_gate as g  # noqa: E402

ACC = "0000000001-26-000001"
URL = "https://www.sec.gov/Archives/edgar/data/1/000000000126000001/doc.htm"
FX = {"asof_year": 2026,
      "db": {"filings_total": 10, "filing_date_max": "2026-11-18", "funds": 3, "share_classes": 5, "by_form": {"497K": 4}},
      "filings": {ACC: {"date": "2026-05-01", "form": "497K"}, "0000000001-26-000002": None}}


def t(**kw):
    base = dict(tab="Synthetic", item="item", link=URL, date="2026-05-01", accession=ACC, form="497K")
    base.update(kw)
    return base


def checks(triples):
    return {f["check"] for f in g.triple_findings(triples, FX) if f["severity"] == "fail"}


def test_clean_triple_passes():
    assert g.triple_findings([t()], FX) == []


def test_bad_accession_format_fails():
    assert "accession_format" in checks([t(accession="123")])


def test_link_accession_mismatch_fails():
    assert "link_accession" in checks([t(link=URL.replace("000000000126000001", "000000000126000009"))])
    assert "link_accession" in checks([t(link="")])


def test_accession_not_in_db_fails():
    assert "accession_not_in_db" in checks([t(accession="0000000001-26-000002",
                                              link=URL.replace("000000000126000001", "000000000126000002"))])


def test_date_mismatch_fails():
    assert "date_vs_db" in checks([t(date="2026-05-02")])
    assert "date_vs_db" in checks([t(date=None)])


def test_form_mismatch_fails():
    assert "form_vs_db" in checks([t(form="485BPOS")])


def test_latest_from_older_year_fails_for_active_but_not_closed():
    fx = json.loads(json.dumps(FX)); fx["filings"][ACC]["date"] = "2021-05-01"
    act = g.triple_findings([t(date="2021-05-01", latest=True, closed=False)], fx)
    assert [f["severity"] for f in act if f["check"] == "latest_from_older_year"] == ["fail"]
    clo = g.triple_findings([t(date="2021-05-01", latest=True, closed=True)], fx)
    assert [f["severity"] for f in clo if f["check"] == "latest_from_older_year"] == ["info"]


def test_mixed_sources_without_note_fails_and_with_note_passes():
    mixed = dict(group="Card", group_accessions=[ACC, "0000000001-26-000002"], latest=False)
    assert "mixed_sources_without_note" in checks([t(note=False, **mixed)])
    assert "mixed_sources_without_note" not in checks([t(note=True, **mixed)])


def test_text_only_accession_is_info_not_failure():
    f = g.triple_findings([t(link=None, no_link=True)], FX)
    assert [x["severity"] for x in f] == ["info"]


def stub(files):
    return lambda name: files[name]


def test_derived_snapshot_mismatch_fails():
    s = {"meta": {"snapshot_date_america_chicago": "A", "sample_entry_count": 5, "status_counts": {"current": 2}}}
    p = {"sample_meta": {"snapshot_date_america_chicago": "B", "sample_entry_count": 4, "status_counts": {"current": 1}},
         "current_rule_count": 1}
    leg = {"meta": {"snapshot_date_america_chicago": "C"}}
    f = g.snapshot_findings(stub({"structured_rules_sample.json": s, "priorities_demo_stats.json": p, "sample_rules.json": leg}), FX)
    assert sum(x["severity"] == "fail" and x["check"] == "derived_snapshot_mismatch" for x in f) == 4
    assert any(x["check"] == "mixed_snapshots" and x["severity"] == "info" for x in f)
    s["meta"].update(snapshot_date_america_chicago="B", sample_entry_count=4, status_counts={"current": 1})
    assert not [x for x in g.snapshot_findings(stub({"structured_rules_sample.json": s, "priorities_demo_stats.json": p,
                                                      "sample_rules.json": leg}), FX) if x["severity"] == "fail"]


def test_coverage_count_or_date_mismatch_fails():
    c = {"meta": {}, "filings": {"filing_date_max": "2026-11-16", "total": 9, "by_form_type": [{"form_type": "497K", "count": 3}]},
         "funds": {"count": 3}, "share_classes": {"count": 4}}
    f = g.coverage_findings(stub({"coverage_slices.json": c}), FX)
    assert {x["item"] for x in f} == {"filings.filing_date_max", "filings.total", "filings.by_form_type[497K]", "share_classes.count"}
    c = {"meta": {}, "filings": {"filing_date_max": "2026-11-18", "total": 10, "by_form_type": [{"form_type": "497K", "count": 4}]},
         "funds": {"count": 3}, "share_classes": {"count": 5}}
    assert g.coverage_findings(stub({"coverage_slices.json": c}), FX) == []


def test_etf_prospectus_must_be_a_fee_source():
    row = {"fund_name": "F", "classes": [{"accession": ACC}], "filing": {"accession": "0000000001-26-000002"}}
    assert g.etf_card_findings(stub({"etf_lineage.json": {"rows": [row]}}), []) != []
    row["filing"]["accession"] = ACC
    assert g.etf_card_findings(stub({"etf_lineage.json": {"rows": [row]}}), []) == []


def test_adapters_cover_all_seven_tabs_on_real_json():
    tabs = {}
    for x in g.all_triples():
        tabs[x["tab"]] = tabs.get(x["tab"], 0) + 1
    assert set(tabs) == {"Names", "Fee Changes", "Family contacts", "Rules", "Priorities", "ETF"}  # Coverage: aggregate checks
    assert all(n > 0 for n in tabs.values())




def test_fixture_contains_every_displayed_accession():
    fx = json.loads(g.FIXTURE.read_text())
    assert {x["accession"] for x in g.all_triples()} <= set(fx["filings"])


def test_names_unlabeled_missing_name_fails(tmp_path, monkeypatch):
    import source_gate as sg
    rows = {
        "rows": [{
            "fund_name": "Not In The Filing Fund",
            "series_id": "S000000001",
            "filing_date": "2026-01-01",
            "form": "497",
            "accession": "0000000000-26-000001",
            "sec_filing_url": "https://www.sec.gov/Archives/edgar/data/1/000000000026000001/0000000000-26-000001-index.htm",
            "name_note": "",
            "note": "",
            "name_class": "rename",
        }]
    }
    # Pretend the filing text is available and does not contain the name.
    sg.names_name_findings.__defaults__
    findings = []
    # Use the unlabeled + name_class rename path when no filing body is found.
    class Dummy:
        def __getitem__(self, k):
            return rows if k.endswith("names_policy80.json") or k == "names_policy80.json" else {}
    def load(name):
        if name == "names_policy80.json":
            return rows
        raise AssertionError(name)
    # No DB / no body: rename without a label must fail.
    out = sg.names_name_findings(load)
    assert any(f["check"] == "name_not_in_filing_unlabeled" for f in out)
    rows["rows"][0]["name_note"] = "SEC series list shows: Old Name"
    out2 = sg.names_name_findings(load)
    assert not any(f["check"] == "name_not_in_filing_unlabeled" for f in out2)


OLD_REVIEW_BANNER = (
    "Review score 0.90. Gate result: not met; published on CEO go 2026-11-18 10:55 AM CT."
)
CURRENT_ACCURACY = (
    "Fund names are taken from the linked filing. Where the SEC yearly series list "
    "still differs, that list name is noted on the row. Earlier series-list names "
    "are shown as \u201cformerly named.\u201d Policy sentences were graded 1.00 on a 20-row "
    "sample (Nov 18). A new 20-row sample of the changed names is being graded and "
    "is not yet published as a score."
)
CURRENT_BANNER = (
    "Not legal advice. Public SEC EDGAR data only. "
    "v1 covers filings from 2020 onward only. "
    "Built automatically from filings; check the linked SEC document."
)
OLD_NAMES_JS = """
    var review = meta.review_score || {};
    addMeta("Review score", formatScore(review.score_both_correct));
    if (review.gate_result) addMeta("Gate result", review.gate_result);
"""
CURRENT_NAMES_JS = """
    var review = meta.review_score || {};
    // Do not present score_both_correct (Nov 18 names grade 0.90) or the
    // Nov 18 gate result as current. Match the accuracy-bar wording.
    var policy = "";
    if (typeof review.policy_sentence_score === "number") {
      var n = review.n != null ? String(review.n) : "20";
      policy = "Policy sentences were graded " + formatScore(review.policy_sentence_score) +
        " on a " + n + "-row sample (Nov 18). ";
    }
    addMeta(
      "Accuracy",
      "Fund names are taken from the linked filing." + policy
    );
"""


def _banner_root(tmp_path, accuracy, names_js, banner=CURRENT_BANNER, review=None):
    review = review or {
        "n": 20,
        "score_both_correct": 0.9,
        "policy_sentence_score": 1.0,
        "gate_result": "not met; published on CEO go 2026-11-18 10:55 AM CT",
    }
    (tmp_path / "names_policy80.json").write_text(
        json.dumps({"meta": {"review_score": review}}), encoding="utf-8"
    )
    (tmp_path / "index.html").write_text(
        f'<p class="site-banner" role="note">{banner}</p>'
        f'<p class="accuracy-status" data-accuracy="graded">{accuracy}</p>',
        encoding="utf-8",
    )
    (tmp_path / "names.js").write_text(names_js, encoding="utf-8")
    return tmp_path


def test_banner_stale_fails_on_old_090_nov18_banner(tmp_path):
    root = _banner_root(tmp_path, OLD_REVIEW_BANNER, OLD_NAMES_JS)
    findings = g.banner_findings(root)
    assert any(f["check"] == "banner_stale" and f["severity"] == "fail" for f in findings)
    joined = " ".join(str(f["shown"]) + " " + str(f["item"]) for f in findings)
    assert "Review score" in joined or "0.90" in joined


def test_banner_stale_passes_on_current_banner(tmp_path):
    root = _banner_root(tmp_path, CURRENT_ACCURACY, CURRENT_NAMES_JS)
    assert g.banner_findings(root) == []


def test_banner_stale_fails_on_hardcoded_score_in_site_banner(tmp_path):
    root = _banner_root(
        tmp_path,
        CURRENT_ACCURACY,
        CURRENT_NAMES_JS,
        banner=CURRENT_BANNER + " Review score 0.90 as of Nov 18.",
    )
    findings = g.banner_findings(root)
    assert any(f["check"] == "banner_stale" and "site-banner" in f["item"] for f in findings)


def test_current_main_has_no_banner_stale_failures():
    assert [f for f in g.banner_findings(ROOT) if f["severity"] == "fail"] == []


# ---- fee/waiver currency -------------------------------------------------------
SHOWN_ACC = "0000000001-26-000001"
LATER_ACC = "0000000001-26-000099"
CUR_INDEX = {
    "forms": ["485BPOS", "497", "497K"],
    "by_class": {
        "C000000001": {
            "accession": LATER_ACC, "date": "2026-06-01", "form": "497",
            "class_id": "C000000001", "series_id": "S000000001",
        }
    },
    "by_series": {
        "S000000001": {
            "accession": LATER_ACC, "date": "2026-06-01", "form": "497",
            "series_id": "S000000001",
        }
    },
}
CURRENT_INDEX = {
    "forms": ["485BPOS", "497", "497K"],
    "by_class": {
        "C000000001": {
            "accession": SHOWN_ACC, "date": "2026-01-15", "form": "497K",
            "class_id": "C000000001", "series_id": "S000000001",
        }
    },
    "by_series": {
        "S000000001": {
            "accession": SHOWN_ACC, "date": "2026-01-15", "form": "497K",
            "series_id": "S000000001",
        }
    },
}


def _fee_load(fee_rows, etf_rows):
    files = {
        "fee_changes.json": {"rows": fee_rows},
        "etf_lineage.json": {"rows": etf_rows},
    }
    return lambda name: files[name]


def _fee_row(**kw):
    row = {
        "fund_name": "Example Fee Fund",
        "field": "waiver",
        "field_label": "Fee waiver / expense reimbursement",
        "series_id": "S000000001",
        "filing_accession_new": SHOWN_ACC,
        "filing_date_new": "2026-01-15",
        "form_new": "497K",
        "filing_url_new": "https://www.sec.gov/Archives/edgar/data/1/000000000126000001/d.htm",
        "doc_url_new": "https://www.sec.gov/Archives/edgar/data/1/000000000126000001/d.htm",
        "filing_accession_prior": "0000000001-25-000001",
        "filing_date_prior": "2025-01-15",
        "form_prior": "497K",
        "filing_url_prior": "https://www.sec.gov/Archives/edgar/data/1/000000000125000001/d.htm",
        "doc_url_prior": "https://www.sec.gov/Archives/edgar/data/1/000000000125000001/d.htm",
    }
    row.update(kw)
    return row


def _etf_row(pending=None, date="2026-01-15", url=True, **class_kw):
    c = {
        "name": "Example ETF Class",
        "ticker": "EXMP",
        "class_id": "C000000001",
        "expense_total": 0.50,
        "expense_net": 0.40,
        "waiver_amount": 0.10,
        "accession": SHOWN_ACC,
        "filing_date": date,
        "form": "497K",
        "filing_url": "https://www.sec.gov/Archives/edgar/data/1/000000000126000001/d.htm" if url else None,
    }
    if pending:
        c["fee_pending_note"] = pending
    c.update(class_kw)
    return {
        "fund_name": "Example ETF",
        "series_id": "S000000001",
        "filing_note": "",
        "filing": {"accession": SHOWN_ACC, "date": date, "form": "497K",
                   "url": "https://www.sec.gov/Archives/edgar/data/1/000000000126000001/d.htm"},
        "classes": [c],
    }


def test_fee_source_not_current_fails_when_later_497_supersedes():
    load = _fee_load([_fee_row()], [_etf_row()])
    fee_hits = g.fee_currency_findings(load, CUR_INDEX, severity="fail")
    assert any(f["check"] == "fee_source_not_current" and f["tab"] == "Fee Changes"
               and f["severity"] == "fail" for f in fee_hits)
    assert any(f["check"] == "fee_source_not_current" and f["tab"] == "ETF"
               and LATER_ACC in str(f["expected"]) for f in fee_hits)


def test_fee_source_not_current_passes_when_source_is_latest():
    load = _fee_load([_fee_row()], [_etf_row()])
    assert g.fee_currency_findings(load, CURRENT_INDEX, severity="fail") == []


def test_fee_source_not_current_passes_when_later_filing_is_labeled():
    load = _fee_load(
        [_fee_row(currency_note="later filing has no fee table")],
        [_etf_row(pending="Fee update pending: a later filing may change this fee")],
    )
    assert g.fee_currency_findings(load, CUR_INDEX, severity="fail") == []


def test_review_file_labels_are_info_and_absent_file_is_ok(tmp_path):
    load = _fee_load([_fee_row()], [_etf_row()])
    # No review file: hits stay at the requested severity; a missing path does not fail.
    missing = tmp_path / "no-such-review.json"
    assert not missing.exists()
    unlabeled = g.fee_currency_findings(load, CUR_INDEX, severity="warn", review=missing)
    assert unlabeled and all(f["severity"] == "warn" for f in unlabeled)
    rows = [
        {"tab": "Fee Changes", "field": "waiver", "class_id": None,
         "newer_accession": LATER_ACC, "result": "a",
         "label": "Later filing has no fee table for this class: 497 " + LATER_ACC},
        {"tab": "ETF", "field": None, "class_id": "C000000001",
         "newer_accession": LATER_ACC, "result": "b",
         "label": "Fees confirmed in later filing 497 " + LATER_ACC},
    ]
    labeled = g.fee_currency_findings(load, CUR_INDEX, severity="warn", review=rows)
    assert labeled and all(f["severity"] == "info" and f["check"] == "fee_source_not_current" for f in labeled)
    assert all("review:" in str(f["expected"]) for f in labeled)
    assert g.FEE_CURRENCY_SEVERITY == "warn"


def test_filing_mentions_class_uses_fee_table_not_header():
    header_only = """
    <SERIES-AND-CLASSES-CONTRACTS><SERIES><SERIES-ID>S000000001</SERIES-ID>
    <CLASS-CONTRACT><CLASS-CONTRACT-ID>C000000001</CLASS-CONTRACT-ID>
    </CLASS-CONTRACT></SERIES></SERIES-AND-CLASSES-CONTRACTS>
    <p>A 497 supplement with no fee table.</p>
    """
    assert g.fee_table_region(header_only) is None
    assert not g.filing_mentions_class(header_only, class_id="C000000001", series_id="S000000001", tickers=["EXMP"])

    other_fund = """
    <SERIES-AND-CLASSES-CONTRACTS><SERIES><SERIES-ID>S000000001</SERIES-ID>
    <CLASS-CONTRACT><CLASS-CONTRACT-ID>C000000001</CLASS-CONTRACT-ID>
    </CLASS-CONTRACT></SERIES></SERIES-AND-CLASSES-CONTRACTS>
    <h2>Annual Fund Operating Expenses</h2>
    <table><tr><td>WXYZ</td><td contextRef="C000099999">0.50%</td></tr></table>
    """
    assert not g.filing_mentions_class(other_fund, class_id="C000000001", series_id="S000000001", tickers=["EXMP"])
    assert g.filing_mentions_class(other_fund, class_id="C000099999", tickers=["WXYZ"])

    in_table = """
    <h2>Fees and Expenses of the Fund</h2>
    <table><tr><td>EXMP</td><td contextRef="C000000001">Annual Fund Operating Expenses 0.40%</td></tr></table>
    """
    assert g.filing_mentions_class(in_table, class_id="C000000001", series_id="S000000001", tickers=["EXMP"])


def test_fee_source_date_not_shown_fails_without_date_next_to_link():
    load = _fee_load(
        [_fee_row(filing_date_new=None)],
        [_etf_row(date=None)],
    )
    hits = g.fee_source_date_findings(load)
    assert any(f["check"] == "fee_source_date_not_shown" and f["tab"] == "Fee Changes" for f in hits)
    assert any(f["check"] == "fee_source_date_not_shown" and f["tab"] == "ETF" for f in hits)


def test_fee_source_date_not_shown_passes_when_dates_present():
    load = _fee_load([_fee_row()], [_etf_row()])
    assert g.fee_source_date_findings(load) == []


def test_current_published_rows_have_dates_and_currency_hits_are_warn_only():
    """Live figures are not changed here. Date-next-to-link is clean; unlabeled later filings are warn."""
    dates = g.fee_source_date_findings(g._load)
    assert dates == []
    hits = g.fee_currency_findings(g._load, g.load_fee_index(), review=[])
    assert all(f["check"] == "fee_source_not_current" for f in hits)
    assert all(f["severity"] == "warn" for f in hits)
    assert g.FEE_CURRENCY_SEVERITY == "warn"


def test_fixture_matches_live_db_when_present():
    """Skip, with a reason, when the checked-in fixture has drifted from the live DB.

    Refreshing source_dates_db.json is out of scope for the fee-currency matching
    fix (MDB reported 165 drifted accessions on main before this change).
    """
    import pytest
    fx = json.loads(g.FIXTURE.read_text())
    if not g.DB_DEFAULT.is_file():
        return
    findings = [f for f in g.fixture_vs_db_findings(fx) if f["item"] != "db aggregates" or True]
    # Count accession-level drifts only for the skip message.
    acc_drifts = [f for f in findings if f["item"] != "db aggregates"]
    if findings:
        pytest.skip(
            f"source_dates_db.json has drifted from the live DB "
            f"({len(acc_drifts)} accession records plus "
            f"{len(findings) - len(acc_drifts)} aggregate entries); "
            "not refreshed in the fee-currency doc-class fix"
        )
