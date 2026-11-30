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


def test_fixture_matches_live_db_when_present():
    fx = json.loads(g.FIXTURE.read_text())
    if g.DB_DEFAULT.is_file():
        assert g.fixture_vs_db_findings(fx) == []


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
