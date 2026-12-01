"""R57 regression: data/<CIK>/ is the fund CIK from the DB (via filing_cik_map.json), never the accession prefix."""
import json
import pytest
import filing_cik as F
import export_fee_changes as fees
import fee_currency_review as rev

CASE_ACC = "0000051931-26-001095"  # GFA: filer-agent prefix 51931 (404) vs fund CIK 44201 (200)


def test_every_displayed_url_cik_matches_the_db_fund_cik_when_it_equals_the_accession_prefix():
    cmap = json.loads(F.MAP_PATH.read_text())
    bad = []
    for f in F.site_files():
        text = (F.ROOT / f).read_text(encoding="utf-8")
        for m in F.URL_RE.finditer(text):
            acc = F._acc(m.group(2))
            if int(m.group(1)) == int(acc[:10]) and cmap.get(acc) != int(m.group(1)):
                bad.append((f, acc))
    assert not bad, f"{len(bad)} URLs use the accession-prefix CIK without the DB fund CIK saying so: {bad[:5]}"


def test_builders_use_the_fund_cik_not_the_accession_prefix(monkeypatch):
    monkeypatch.setattr(F, "_MAP", {CASE_ACC: 44201})
    want = "https://www.sec.gov/Archives/edgar/data/44201/000005193126001095/0000051931-26-001095-index.htm"
    assert F.index_url(CASE_ACC) == want
    assert fees.filing_index_url(CASE_ACC) == want
    assert rev.filing_index_url(CASE_ACC) == want
    assert "/data/51931/" not in want


def test_missing_accession_yields_none_pending(monkeypatch):
    monkeypatch.setattr(F, "_MAP", {})
    assert F.index_url(CASE_ACC) is None
    assert fees.filing_index_url(CASE_ACC) is None
    assert rev.filing_index_url(CASE_ACC) is None


def test_mismatch_finder_flags_prefix_cik_and_ignores_correct_urls():
    bad = "x https://www.sec.gov/Archives/edgar/data/51931/000005193126001095/a.htm"
    good = "x https://www.sec.gov/Archives/edgar/data/44201/000005193126001095/a.htm"
    assert len(F.mismatches(bad, {CASE_ACC: 44201})) == 1
    assert F.mismatches(good, {CASE_ACC: 44201}) == []
    assert F.mismatches(bad, {CASE_ACC: 51931}) == []  # a self-filer: DB says the prefix is the fund CIK
