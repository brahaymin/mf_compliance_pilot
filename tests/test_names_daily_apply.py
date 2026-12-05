"""Names daily update, website side (scripts/apply_names_daily.py): new rows only when every check passes,
history labels redone for the funds touched, failures to the review list, and a rerun changes nothing.

The private repository's quote_check / sec_identifiers are replaced by small stand-ins so this runs anywhere."""
import copy
import gzip
import json
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import apply_names_daily as A  # noqa: E402
import names_gate  # noqa: E402
import names_labels as L  # noqa: E402

POLICY = "Under normal circumstances, the Fund invests at least 80% of its net assets in growth stocks."
OTHER = "The Fund invests at least 80% of its assets in income securities."
ACC_OLD, ACC_NEW, ACC_TWO = "0000000001-26-000001", "0000000001-26-000007", "0000000001-26-000008"


def url(acc, doc):
    return f"https://www.sec.gov/Archives/edgar/data/1111111/{acc.replace('-', '')}/{doc}"


def stand_ins(monkeypatch):
    qc = types.ModuleType("quote_check")
    qc.normalize = lambda s: " ".join((s or "").replace("’", "'").split())

    class FilingText:
        def __init__(self, text):
            self.text = text

        @classmethod
        def from_html(cls, html):
            import re
            return cls(qc.normalize(re.sub(r"<[^>]+>", " ", html)))
    qc.FilingText = FilingText
    si = types.ModuleType("sec_identifiers")
    si.normalize_name = lambda n: " ".join((n or "").lower().replace(" fund", "").split())
    monkeypatch.setitem(sys.modules, "quote_check", qc)
    monkeypatch.setitem(sys.modules, "sec_identifiers", si)


def base_row(**kw):
    r = {"fund_name": "Alpha Growth Fund", "series_id": "S000000001", "other_funds_count": 0, "note": "",
         "filing_date": "2026-10-01", "form": "485BPOS", "accession": ACC_OLD,
         "sec_filing_url": url(ACC_OLD, "old.htm") + "#:~:text=Under%20normal", "policy_sentence": POLICY,
         "status": "pilot", "sec_list_name": "Alpha Growth Fund", "fund_name_source": "filing_text",
         "name_class": "same", "name_note": "", "formerly_named": [], "row_role": "policy", "labels": [],
         "status_note": "", "trust": "Alpha Trust", "cik": "1111111", "file_no_811": "811-01234",
         "share_classes": [], "tickers": [], "id_match": "header_filer"}
    r.update(kw)
    return r


@pytest.fixture
def site(tmp_path, monkeypatch):
    stand_ins(monkeypatch)
    names = {"meta": {"row_count": 1, "verification": {"rows": 1, "quote_checked": 1, "highlight_checked": 1},
                      "identifiers": {}, "review_score": {"score_both_correct": 1}},
             "rows": [base_row()]}
    for name, obj in (("names.json", names), ("review.json", {"counts": {}, "rows": []}),
                      ("fixture.json", {"counts": {}, "rows": []})):
        (tmp_path / name).write_text(json.dumps(obj), encoding="utf-8")
    monkeypatch.setattr(A, "NAMES", tmp_path / "names.json")
    monkeypatch.setattr(A, "REVIEW", tmp_path / "review.json")
    monkeypatch.setattr(A, "FIXTURE", tmp_path / "fixture.json")
    monkeypatch.setattr(A, "NEW_ROWS", tmp_path / "new_rows.json")
    (tmp_path / "cik_map.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(A, "CIK_MAP", tmp_path / "cik_map.json")
    monkeypatch.setattr(A, "SEC_DAILY", tmp_path / "sec_daily.json")
    return tmp_path


def run_folder(tmp, accepted, manifest, rejected=(), left_off=()):
    res, docs = tmp / "run" / "daily-2026-12-01-2026-12-03", tmp / "docs"
    res.mkdir(parents=True)
    docs.mkdir(exist_ok=True)
    for f in manifest:
        html = (f"<html><body><p>Alpha Growth Fund</p><p>{POLICY}</p><p>Alpha Income Fund</p><p>{OTHER}</p>"
                f"<p>Other text.</p></body></html>")
        (docs / f"{f['accession'].replace('-', '')}__new.htm.gz").write_bytes(gzip.compress(html.encode()))
    lines = lambda rows: "".join(json.dumps(r) + "\n" for r in rows)  # noqa: E731
    (res / "manifest.jsonl").write_text(lines(manifest))
    (res / "accepted.jsonl").write_text(lines(accepted))
    (res / "rejected.jsonl").write_text(lines(rejected))
    (res / "left_off.jsonl").write_text(lines(left_off))
    (res / "identifiers.json").write_text(json.dumps({
        "filings": {f["accession"]: {"filers": [{"cik": 1111111, "name": "Alpha Trust", "file_no_811": "811-01234"}],
                                     "header_series": ["S000000001", "S000000002"]} for f in manifest},
        "series": [{"accession": f["accession"], "series_id": "S000000001", "registrant_cik": 1111111,
                    "registrant_name": "Alpha Trust", "investment_company_file_no": "811-01234",
                    "classes": [{"class_contract_id": "C000000011", "class_name": "Class A", "ticker": "ALGFX",
                                 "source": "header"}]} for f in manifest]}))
    (res / "cost.json").write_text(json.dumps({"measured_usd": 0.05}))
    return res, docs


def accepted(acc, quote=POLICY, sid="S000000001", status="header"):
    return {"accession": acc, "series_id": sid, "match_status": status, "quote": quote,
            "series_name": "Alpha Growth Fund", "fund_name": "Alpha Growth Fund",
            "document_url": url(acc, "new.htm"), "char_start": None, "_location": "unique"}


def filing(acc, sids=("S000000001",)):
    return {"accession": acc, "form_type": "497", "filing_date": "2026-12-02", "series_ids": list(sids),
            "document": "new.htm", "cik": 1111111}


def run(res, docs):
    return A.main(["--results", str(res), "--docs", str(docs), "--mf-scripts", ".", "--today", "2026-12-04"])


def load(site):
    return (json.loads((site / "names.json").read_text(encoding="utf-8")),
            json.loads((site / "review.json").read_text(encoding="utf-8")),
            json.loads((site / "fixture.json").read_text(encoding="utf-8")))


def test_new_filing_becomes_the_latest_row_and_history_is_redone(site):
    res, docs = run_folder(site, [accepted(ACC_NEW)], [filing(ACC_NEW)])
    assert run(res, docs) == 0
    data, review, fixture = load(site)
    new, old = data["rows"]
    assert (new["accession"], old["accession"]) == (ACC_NEW, ACC_OLD)
    assert new["policy_sentence"] == POLICY and new["sec_filing_url"].startswith(url(ACC_NEW, "new.htm") + "#:~:text=")
    assert new["labels"] == ["same_text_as_earlier"] and "Same policy text as the 2026-10-01 485BPOS" in new["status_note"]
    assert old["labels"] == ["earlier_filing"] and "A later filing (2026-12-02 497)" in old["status_note"]
    assert new["id_match"] == "header" and new["tickers"] == ["ALGFX"] and new["trust"] == "Alpha Trust"
    assert new["fund_name"] == "Alpha Growth Fund" and new["fund_name_source"] == "filing_text"   # same fund name
    assert new["other_funds_count"] == 1
    assert names_gate.shape_errors(data) == []
    assert data["meta"]["row_count"] == 2 and data["meta"]["verification"]["quote_checked"] == 2
    assert data["meta"]["identifiers"]["rows_with_tickers"] == 1
    assert data["meta"]["daily_updates"][-1]["rows_added"] == 1
    assert [r["key"]["data_point_id"] for r in fixture["rows"]] == ["S000000001"]
    assert review["rows"] == []
    assert json.loads((site / "cik_map.json").read_text()) == {ACC_NEW: 1111111}
    assert json.loads((site / "sec_daily.json").read_text())["filings"][ACC_NEW]["date"] == "2026-12-02"
    assert data["meta"]["daily_updates"][-1]["rows"] == [["S000000001", ACC_NEW]]


def test_a_link_not_in_the_trusts_folder_goes_to_review(site):
    row = accepted(ACC_NEW)
    row["document_url"] = row["document_url"].replace("/data/1111111/", "/data/9999999/")
    res, docs = run_folder(site, [row], [filing(ACC_NEW)])
    run(res, docs)
    data, review, _ = load(site)
    assert [r["accession"] for r in data["rows"]] == [ACC_OLD]
    assert [r["reason"] for r in review["rows"]] == ["link_cik_not_the_trust"]


def test_rerun_changes_nothing(site):
    res, docs = run_folder(site, [accepted(ACC_NEW)], [filing(ACC_NEW)])
    run(res, docs)
    before = load(site)
    run(res, docs)
    after = load(site)
    assert after[0]["rows"] == before[0]["rows"] and after[1] == before[1] and after[2] == before[2]


@pytest.mark.parametrize("acc_rows,extra,reason", [
    ([accepted(ACC_TWO, quote=OTHER), accepted(ACC_TWO, quote="The Fund invests at least 80% in bonds.")], {},
     "several_policy_sentences"),
    ([accepted(ACC_TWO, status="unmatched")], {}, "no_policy_for_this_fund"),
    ([], {"rejected": [{"accession": ACC_TWO}]}, "quote_check_failed"),
    ([], {"left_off": [{"accession": ACC_TWO, "reason": "no_answer:succeeded/max_tokens"}]},
     "no_answer:succeeded/max_tokens"),
    ([accepted(ACC_TWO, quote="A sentence that is not in the document at all.")], {}, "sentence_not_in_visible_text"),
])
def test_anything_that_fails_goes_to_review_not_the_page(site, acc_rows, extra, reason):
    res, docs = run_folder(site, acc_rows, [filing(ACC_TWO)], **extra)
    run(res, docs)
    data, review, fixture = load(site)
    assert [r["accession"] for r in data["rows"]] == [ACC_OLD]
    assert data["rows"][0]["labels"] == []                         # untouched
    assert [(r["series_id"], r["reason"]) for r in review["rows"]] == [("S000000001", reason)]
    assert fixture["rows"] == []


def test_several_sentences_keeps_the_one_equal_to_the_current_row():
    norm = lambda s: s.lower()  # noqa: E731
    pick, why = A.choose_sentence([{"quote": OTHER}, {"quote": POLICY}], POLICY, norm)
    assert why is None and pick["quote"] == POLICY


def test_renamed_fund_uses_the_header_name_labeled(site):
    row = accepted(ACC_NEW)
    row["series_name"] = "Alpha Value Fund"
    res, docs = run_folder(site, [row], [filing(ACC_NEW)])
    run(res, docs)
    new = load(site)[0]["rows"]
    new = next(r for r in new if r["accession"] == ACC_NEW)
    assert (new["fund_name"], new["fund_name_source"], new["name_note"]) == (
        "Alpha Value Fund", "sec_header", "Name from the SEC filing header.")


def test_a_ticker_already_on_another_fund_stops_the_run(site):
    data = json.loads((site / "names.json").read_text())
    data["rows"].append(base_row(series_id="S000000005", accession="0000000005-26-000005", id_match="header",
                                 share_classes=[{"class_contract_id": "C000000099", "class_name": "A",
                                                 "ticker": "ALGFX", "source": "header"}], tickers=["ALGFX"]))
    (site / "names.json").write_text(json.dumps(data))
    res, docs = run_folder(site, [accepted(ACC_NEW)], [filing(ACC_NEW)])
    with pytest.raises(SystemExit, match="ticker ALGFX on two funds"):
        run(res, docs)


# ------------------------------------------------------------------ names_labels helpers

def test_pending_change_rolls_to_in_effect_after_its_date():
    from datetime import date
    r = base_row(labels=["policy_change_pending"],
                 status_note="Policy change announced 2026-11-01, effective about 2026-12-11.")
    assert not L.roll_pending(copy.deepcopy(r), date(2026, 12, 10))
    assert L.roll_pending(r, date(2026, 12, 11))
    assert r["labels"] == ["policy_change_effective"]
    assert r["status_note"] == "Policy change announced 2026-11-01, effective 2026-12-11."


def test_history_redo_reproduces_the_published_labels():
    rows = json.loads((ROOT / "names_policy80.json").read_text(encoding="utf-8"))["rows"]
    redo = copy.deepcopy(rows)
    for r in redo:
        r["labels"], r["_notes"] = L.without_history(r)
    L.add_history(redo)
    for r, o in zip(redo, rows):
        assert (r["labels"], " ".join(r["_notes"])) == (o["labels"], o["status_note"]), o["accession"]
