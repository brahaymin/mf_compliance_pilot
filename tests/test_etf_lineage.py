"""MF-to-ETF tab: lineage plus confirmed ETF fees; only verified links. Synthetic rows only except published-JSON tests."""
import json
import re
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import export_etf_lineage as etf
import fee_currency_review as fee_review  # noqa: E402

ACC = "0000000000-26-000001"


def _full(status="verified", fees=None):
    return [{"series_id": "S000000001", "cik": 1, "fund_name": "Example Index Fund", "source_year": 2026,
             "classes": [{"class_id": "C000000001", "name": "Admiral Shares", "ticker": "EXAMX", "etf": False, "last_year": 2026},
                         {"class_id": "C000000002", "name": "ETF Shares", "ticker": "EXE", "etf": True, "last_year": 2026}],
             "link_status": status, "form": "497K", "filing_date": "2026-01-02", "accession": ACC,
             "filing_url": f"https://www.sec.gov/Archives/edgar/data/1/{ACC.replace('-', '')}/{ACC}-index.htm",
             "fees": fees or {"C000000002": {"total": 0.03}}}]



def _etf11_ids():
    return {r["class_id"] for r in fee_review.load_etf_fee_currency_review() if r.get("class_id")}

def test_published_json_passes_gates():
    data = json.loads((ROOT / "etf_lineage.json").read_text(encoding="utf-8"))
    assert etf.shape_errors(data) == []
    assert data["meta"]["fee_status"] == "published"


def test_incomplete_etf_fee_is_not_published():
    data = etf.build(_full(), 2026)
    assert etf.shape_errors(data) == []
    assert "0.03" not in json.dumps(data)
    etf_cls = [c for c in data["rows"][0]["classes"] if c["etf"]][0]
    assert "expense_total" not in etf_cls and "expense_net" not in etf_cls


def test_full_json_link_is_not_published_without_db_row():
    data = etf.build(_full(status="verified"), 2026)
    assert data["rows"][0]["filing"] is None and data["rows"][0]["link_status"] == "none"
    data["rows"][0]["filing"] = {"form": "497K", "date": "2026-01-02", "accession": ACC, "url": "x"}
    data["rows"][0]["link_status"] = "db"
    assert etf.shape_errors(data)


def test_etf_page_links_open_new_tab():
    js = (ROOT / "etf.js").read_text(encoding="utf-8")
    assert 'n.target = "_blank"' in js and 'n.rel = "noopener"' in js


def test_closed_series_labeled():
    f = _full()
    f[0]["classes"][1]["last_year"] = 2024
    f.append(dict(_full()[0], series_id="S000000002"))
    data = etf.build(f, 2026)
    assert etf.shape_errors(data) == []
    st = {r["series_id"]: (r["status"], r["last_seen"]) for r in data["rows"]}
    assert st == {"S000000001": ("closed", 2024), "S000000002": ("active", 2026)}
    assert data["meta"]["active_series"] == 1 and data["meta"]["closed_series"] == 1


def _quality_db(rows=None, create_table=True):
    fd, name = tempfile.mkstemp(suffix=".db")
    Path(name)  # keep path
    import os
    os.close(fd)
    path = Path(name)
    con = sqlite3.connect(path)
    if create_table:
        con.execute(
            "CREATE TABLE series_data_quality ("
            "series_id TEXT PRIMARY KEY, flag TEXT NOT NULL, source_year INTEGER, "
            "live_series_id TEXT, note TEXT, provenance TEXT NOT NULL, recorded_at TEXT NOT NULL)"
        )
        for row in rows or []:
            con.execute("INSERT INTO series_data_quality VALUES (?,?,?,?,?,?,?)", row)
        con.commit()
    con.close()
    return path


def test_missing_quality_table_hides_nothing():
    db = _quality_db(create_table=False)
    try:
        assert etf.load_hidden_series(db) == {}
        data = etf.build(_full(), 2026, hidden=etf.load_hidden_series(db))
        assert [r["series_id"] for r in data["rows"]] == ["S000000001"]
        assert data["meta"]["hidden_series"] == 0
    finally:
        db.unlink()


def test_official_file_error_series_are_omitted():
    db = _quality_db([
        ("S000000099", "official_file_error", 2024, "S000000098", "synthetic", "test", "2026-01-01"),
        ("S000000001", "other_flag", 2024, None, "keep", "test", "2026-01-01"),
    ])
    try:
        hidden = etf.load_hidden_series(db)
        assert set(hidden) == {"S000000099"}
        assert hidden["S000000099"]["flag"] == "official_file_error"
        f = _full()
        f.append(dict(_full()[0], series_id="S000000099", fund_name="Ghost Fund"))
        data = etf.build(f, 2026, hidden=hidden)
        assert etf.shape_errors(data) == []
        assert [r["series_id"] for r in data["rows"]] == ["S000000001"]
        assert data["meta"]["hidden_series"] == 1
        assert data["meta"]["series"] == 1
        assert data["meta"]["hide_source"] == etf.HIDE_SOURCE
        assert data["meta"]["fee_status"] == "published"
    finally:
        db.unlink()


def test_published_json_omits_live_official_file_error_series():
    data = json.loads((ROOT / "etf_lineage.json").read_text(encoding="utf-8"))
    assert data["meta"]["fee_status"] == "published"
    assert data["meta"]["active_series"] == 93
    assert data["meta"]["closed_series"] == 5
    assert data["meta"]["series"] == 98
    assert data["meta"]["hidden_series"] == 5
    assert data["meta"]["links_from_fee"] == 94
    assert data["meta"]["links_from_db"] == 0
    assert data["meta"]["links_none"] == 4
    assert data["meta"]["links_mixed"] == 81  # 3 cards unmixed after etf11 fee updates
    assert data["meta"]["link_source"] == etf.LINK_SOURCE
    assert sum(1 for r in data["rows"] if r["link_status"] == "fee" and r["filing"]) == 94
    assert sum(r["filing"] is None for r in data["rows"]) == 4
    if etf.DB_DEFAULT.is_file():
        hidden = etf.load_hidden_series()
        published = {r["series_id"] for r in data["rows"]}
        assert set(hidden).isdisjoint(published)
        assert data["meta"]["hidden_series"] == len(hidden)
        docs = etf.load_primary_documents()
        for r in data["rows"]:
            url = (docs.get(r["series_id"]) or {}).get("source_url") or ""
            if r["link_status"] == "fee":
                continue  # the fee filing wins over the older document map
            if url:
                assert r["link_status"] == "db" and r["filing"]["url"] == url
            else:
                assert r["filing"] is None and r["link_status"] == "none"
        for sid in hidden:
            assert not any(r["series_id"] == sid for r in data["rows"])


DOC = "c497k.htm"
DOC_URL = f"https://www.sec.gov/Archives/edgar/data/1/{ACC.replace('-', '')}/{DOC}"


def _docs_db(rows=None, create_table=True):
    fd, name = tempfile.mkstemp(suffix=".db")
    import os
    os.close(fd)
    path = Path(name)
    con = sqlite3.connect(path)
    if create_table:
        con.execute(
            "CREATE TABLE series_primary_document ("
            "series_id TEXT PRIMARY KEY, accession TEXT, primary_document TEXT, "
            "form_type TEXT, filing_date TEXT, source_url TEXT)"
        )
        for row in rows or []:
            con.execute(
                "INSERT INTO series_primary_document "
                "(series_id, accession, primary_document, form_type, filing_date, source_url) "
                "VALUES (?,?,?,?,?,?)",
                row,
            )
        con.commit()
    con.close()
    return path


def test_missing_primary_document_table_publishes_no_links():
    db = _docs_db(create_table=False)
    try:
        assert etf.load_primary_documents(db) == {}
        data = etf.build(_full(), 2026, primary_docs=etf.load_primary_documents(db))
        assert data["rows"][0]["filing"] is None
        assert data["meta"]["links_from_db"] == 0
        assert data["meta"]["links_none"] == 1
        assert etf.shape_errors(data) == []
    finally:
        db.unlink()


def test_db_primary_document_is_published_and_labeled():
    db = _docs_db([
        ("S000000001", ACC, DOC, "497K", "2026-01-02", DOC_URL),
        ("S000000002", None, None, None, None, None),
    ])
    try:
        docs = etf.load_primary_documents(db)
        assert docs["S000000001"]["source_url"] == DOC_URL
        assert docs["S000000002"]["source_url"] == ""
        data = etf.build(_full(status="mismatch"), 2026, primary_docs=docs)
        assert etf.shape_errors(data) == []
        row = data["rows"][0]
        assert row["link_status"] == "db"
        assert row["filing"] == {"form": "497K", "date": "2026-01-02", "accession": ACC, "url": DOC_URL}
        assert data["meta"]["links_from_db"] == 1
        assert data["meta"]["link_source"] == etf.LINK_SOURCE
        assert data["meta"]["fee_status"] == "published"
    finally:
        db.unlink()


def test_blank_primary_document_is_not_invented():
    db = _docs_db([("S000000001", None, None, None, None, None)])
    try:
        data = etf.build(_full(status="verified"), 2026, primary_docs=etf.load_primary_documents(db))
        assert data["rows"][0]["filing"] is None and data["rows"][0]["link_status"] == "none"
        assert data["meta"]["links_from_db"] == 0
        assert etf.shape_errors(data) == []
    finally:
        db.unlink()


def test_hidden_series_omitted_even_with_primary_document():
    qdb = _quality_db([
        ("S000000099", "official_file_error", 2024, "S000000098", "synthetic", "test", "2026-01-01"),
    ])
    ddb = _docs_db([
        ("S000000001", ACC, DOC, "497K", "2026-01-02", DOC_URL),
        ("S000000099", ACC, DOC, "497K", "2026-01-02", DOC_URL.replace("c497k", "other")),
    ])
    try:
        hidden = etf.load_hidden_series(qdb)
        docs = etf.load_primary_documents(ddb)
        f = _full()
        f.append(dict(_full()[0], series_id="S000000099", fund_name="Ghost Fund"))
        data = etf.build(f, 2026, hidden=hidden, primary_docs=docs)
        assert etf.shape_errors(data) == []
        assert [r["series_id"] for r in data["rows"]] == ["S000000001"]
        assert data["meta"]["hidden_series"] == 1
        assert data["rows"][0]["link_status"] == "db"
        assert all(r["series_id"] != "S000000099" for r in data["rows"])
        dumped = json.dumps(data)
        assert "Ghost Fund" not in dumped
        assert DOC_URL.replace("c497k", "other") not in dumped
    finally:
        qdb.unlink()
        ddb.unlink()


def test_complete_sister_and_etf_fees_are_published():
    fees = {
        "C000000001": {"total": 0.42, "net": 0.41, "accession": ACC, "filing_url": DOC_URL, "form": "497K",
                       "total_line": "Total Annual Fund Operating Expenses 0.42%",
                       "net_line": "Total Annual Fund Operating Expenses After Fee Waiver 0.41%",
                       "waiver_line": True, "net_defaulted": False},
        "C000000002": {"total": 0.21, "net": 0.18, "accession": ACC, "filing_url": DOC_URL, "form": "497K",
                       "total_line": "Total Annual Fund Operating Expenses 0.21%",
                       "net_line": "Total Annual Fund Operating Expenses After Fee Waiver 0.18%",
                       "waiver_line": True, "net_defaulted": False},
    }
    data = etf.build(_full(fees=fees), 2026)
    assert etf.shape_errors(data) == []
    by_id = {c["class_id"]: c for c in data["rows"][0]["classes"]}
    mf, etf_cls = by_id["C000000001"], by_id["C000000002"]
    assert mf["expense_total"] == 0.42 and mf["expense_net"] == 0.41
    assert mf["waiver_amount"] == 0.01 and mf["total_line"] and mf["net_line"]
    assert mf["source"] == etf.FEE_SOURCE
    assert mf["filing_url"] == DOC_URL
    assert etf_cls["expense_total"] == 0.21 and etf_cls["expense_net"] == 0.18
    assert etf_cls["waiver_amount"] == 0.03
    assert etf_cls["accession"] == ACC and etf_cls["filing_url"] == DOC_URL
    assert etf_cls["source"] == etf.FEE_SOURCE
    assert data["meta"]["fees_published"] == 2
    assert data["meta"]["fees_published_active"] == 2
    assert data["meta"]["fee_status"] == "published"


def test_inactive_sister_is_hidden_and_gets_no_fee():
    f = _full(fees={
        "C000000002": {"total": 0.03, "net": 0.03, "accession": ACC, "filing_url": DOC_URL, "form": "497K",
                       "total_line": "Total Annual Fund Operating Expenses 0.03%"},
        "C000000099": {"total": 0.99, "net": 0.99, "accession": ACC, "filing_url": DOC_URL, "form": "497K",
                       "total_line": "Total Annual Fund Operating Expenses 0.99%"},
    })
    f[0]["classes"].append(
        {"class_id": "C000000099", "name": "Signal Shares", "ticker": "EXSIX", "etf": False, "last_year": 2019}
    )
    data = etf.build(f, 2026)
    assert etf.shape_errors(data) == []
    names = [c["name"] for c in data["rows"][0]["classes"]]
    assert "Signal Shares" not in names
    assert "0.99" not in json.dumps(data)
    assert data["meta"]["fees_published"] == 1


def test_blank_reason_attached_for_known_class():
    f = _full(fees={})
    f[0]["classes"][1]["class_id"] = "C000275281"
    data = etf.build(f, 2026)
    assert etf.shape_errors(data) == []
    etf_cls = [c for c in data["rows"][0]["classes"] if c["etf"]][0]
    assert etf_cls["reason"] == "not yet effective, no final prospectus"
    assert "expense_total" not in etf_cls and "expense_net" not in etf_cls
    assert data["meta"]["fees_blank"] == 1


def test_published_json_has_confirmed_allclass_fees():
    data = json.loads((ROOT / "etf_lineage.json").read_text(encoding="utf-8"))
    assert etf.shape_errors(data) == []
    assert data["meta"]["fee_status"] == "published"
    assert data["meta"]["fees_published"] == 289
    assert data["meta"]["fees_blank"] == 13
    assert data["meta"]["fees_published_active"] == 288
    assert data["meta"]["fees_blank_active"] == 2
    assert data["meta"]["fees_capped"] == 7
    assert data["meta"]["fees_capped_active"] == 7
    assert data["meta"]["active_series"] == 93
    assert data["meta"]["fee_source"] == etf.FEE_SOURCE_META
    published = blank = etf_fees = sister_fees = waivers = inactive = 0
    reasons = {}
    for row in data["rows"]:
        for c in row["classes"]:
            if c.get("active") is False and not c.get("etf"):
                inactive += 1
                assert "expense_total" not in c
            if "expense_total" in c:
                published += 1
                if c.get("etf"):
                    etf_fees += 1
                else:
                    sister_fees += 1
                    assert c.get("active") is True
                assert isinstance(c["expense_total"], (int, float))
                assert isinstance(c["expense_net"], (int, float))
                assert "reason" not in c
                assert c["source"] == etf.FEE_SOURCE
                assert c["filing_url"].startswith("https://www.sec.gov/Archives/edgar/data/")
                assert c["accession"].replace("-", "") in c["filing_url"]
                if c.get("class_id") in _etf11_ids():
                    assert "#:~:text=" not in c["filing_url"]
                    assert c.get("index_url")
                    assert c.get("link_label") == fee_review.LANDING_PENDING_REASON
                elif c.get("link_label") == fee_review.LANDING_PENDING_REASON:
                    # Precedent: main's live #47 rows already publish plain links labeled
                    # 'exact-spot link pending verified landing check' with no text fragment.
                    # These 42 class links have that label and no index_url.
                    assert "#:~:text=" not in c["filing_url"]
                    assert c.get("link_label") == fee_review.LANDING_PENDING_REASON
                else:
                    assert "#:~:text=" in c["filing_url"]
                assert not c["filing_url"].split("#", 1)[0].lower().endswith("-index.htm")
                assert c["total_line"]
                w = c.get("waiver_amount")
                if w is not None:
                    assert w > 0
                    assert w == round(c["expense_total"] - c["expense_net"], 2)
                    assert c.get("net_line")
                    waivers += 1
                else:
                    assert round(c["expense_total"] - c["expense_net"], 2) == 0
                    # Shared tables may still include an after-waiver line when this class's
                    # net equals its total; never invent a waiver amount in that case.
            elif c.get("fee_basis") == "cap" or "expense_net_cap" in c:
                assert c["fee_basis"] == "cap"
                assert "expense_total" not in c and "expense_net" not in c
                assert "reason" not in c and "waiver_amount" not in c
                assert isinstance(c["expense_net_cap"], (int, float))
                assert c["fee_label"] == "net capped at {:.2f}% from 1 Nov 2026".format(c["expense_net_cap"])
                assert c["source"] == etf.FEE_SOURCE
                assert c["filing_url"].startswith("https://www.sec.gov/Archives/edgar/data/")
                assert c["accession"].replace("-", "") in c["filing_url"]
                if (c.get("link_label") or "").strip() == fee_review.LANDING_PENDING_REASON:
                    # Precedent: main's live #47 rows already publish plain links labeled
                    # 'exact-spot link pending verified landing check' with no text fragment.
                    # The accepted cap-check exemption applies the same rule to labeled cap links.
                    assert (c.get("link_label") or "").strip() == fee_review.LANDING_PENDING_REASON
                    assert "#:~:text=" not in c["filing_url"]
                else:
                    assert "#:~:text=" in c["filing_url"]
                assert c.get("cap_line")
            elif c.get("reason"):
                blank += 1
                if c["reason"] == etf.DEFAULT_BLANK_REASON:
                    assert not c.get("etf")
                    assert c.get("active") is False
                else:
                    assert c.get("etf")
                    assert c["reason"] in etf.BLANK_REASONS.values()
                assert "expense_total" not in c and "expense_net" not in c and "waiver_amount" not in c
                reasons[c["class_id"]] = c["reason"]
            else:
                raise AssertionError(f"class {c.get('class_id')} has no fee, cap, or reason")
    assert published == 289 and blank == 13
    assert sum(1 for r in reasons.values() if r == etf.DEFAULT_BLANK_REASON) == 7
    assert etf_fees == 85 and sister_fees == 204
    assert data["meta"]["fees_published_active"] == 84 + 204
    assert data["meta"]["fees_capped"] == 7
    assert reasons["C000275281"] == "not yet effective, no final prospectus"
    assert reasons["C000275282"] == "not yet effective, no final prospectus"
    for cid in ("C000092028", "C000092030", "C000092032", "C000109507"):
        assert reasons[cid] == "older class, no usable fee table in filings"
    by_frag = {}
    for row in data["rows"]:
        for c in row["classes"]:
            url = c.get("filing_url") or ""
            if "#:~:text=" not in url:
                continue
            key = (c["accession"], url.split("#", 1)[1])
            by_frag.setdefault(key, []).append(c)
    for _, group in by_frag.items():
        assert len({re.sub(r"\s*[\d.]+%$", "", c.get("total_line") or c.get("cap_line") or "") for c in group}) == 1
    etf_frags = [(c["accession"], c["filing_url"].split("#", 1)[1])
                 for row in data["rows"] for c in row["classes"]
                 if c.get("etf") and "#:~:text=" in (c.get("filing_url") or "")]
    assert len(etf_frags) == len(set(etf_frags))
    # Every class filing link has a landing-verified fragment XOR the
    # pending label, never both and never neither.
    for row in data["rows"]:
        for c in row["classes"]:
            url = c.get("filing_url") or ""
            if not url:
                continue
            labeled = (c.get("link_label") or "").strip() == fee_review.LANDING_PENDING_REASON
            has_frag = "#:~:text=" in url
            assert has_frag != labeled, (c.get("class_id"), labeled, has_frag)
    assert len(etf_frags) == 75


FIMU_DOC = "https://www.sec.gov/Archives/edgar/data/215829/000021582926000051/filing12344.htm"
SHARED_DIM = "0000355437-26-000120"
SHARED_N1A = "0002109839-26-000013"
DIM_CLASSES = [
    "C000268961", "C000268962", "C000268969", "C000268970", "C000268971",
]


def _published_etf_classes():
    data = json.loads((ROOT / "etf_lineage.json").read_text(encoding="utf-8"))
    out = {}
    for row in data["rows"]:
        for c in row["classes"]:
            if c.get("etf"):
                out[c["class_id"]] = c
    return data, out


def test_published_json_keeps_run9_figures_and_adds_lines():
    data, by = _published_etf_classes()
    assert etf.shape_errors(data) == []
    # NUDG waiver example
    nudg = by["C000275829"]
    assert nudg["expense_total"] == 0.75 and nudg["expense_net"] == 0.61
    assert nudg["waiver_amount"] == 0.14
    assert nudg["total_line"].startswith("Total Annual Fund Operating Expenses")
    assert "0.75%" in nudg["total_line"]
    assert "After Fee Waivers" in nudg["net_line"] and "0.61%" in nudg["net_line"]
    # no-waiver example: Dimensional N-1A/A 0.12
    core = by["C000276005"]
    assert core["expense_total"] == 0.12 and core["expense_net"] == 0.12
    assert "waiver_amount" not in core and "net_line" not in core
    assert "0.12%" in core["total_line"]


def test_fimu_points_at_stored_document_not_index():
    _, by = _published_etf_classes()
    fimu = by["C000276224"]
    assert fimu["expense_total"] == 0.31 and fimu["expense_net"] == 0.3
    assert fimu["filing_url"].startswith(FIMU_DOC)
    assert "#:~:text=" in fimu["filing_url"]
    assert "index.htm" not in fimu["filing_url"]
    assert "0.31%" in fimu["total_line"] and "0.30%" in fimu["net_line"]


def test_shared_document_rows_have_distinct_deep_links():
    _, by = _published_etf_classes()
    for acc, ids in ((SHARED_DIM, DIM_CLASSES), (SHARED_N1A, ["C000276005", "C000276007"])):
        frags = []
        for cid in ids:
            url = by[cid]["filing_url"]
            assert acc.replace("-", "") in url
            if (by[cid].get("link_label") or "") == fee_review.LANDING_PENDING_REASON:
                # Precedent: main's live #47 rows already publish plain links labeled
                # 'exact-spot link pending verified landing check' with no text fragment.
                assert "#:~:text=" not in url
                assert by[cid].get("link_label") == fee_review.LANDING_PENDING_REASON
            else:
                assert "#:~:text=" in url
                frag = url.split("#", 1)[1]
                frags.append(frag)
        assert len(set(frags)) == len(frags)


def _published_classes():
    data = json.loads((ROOT / "etf_lineage.json").read_text(encoding="utf-8"))
    out = {}
    for row in data["rows"]:
        for c in row["classes"]:
            if c.get("class_id"):
                out[c["class_id"]] = (row, c)
    return data, out


def test_published_json_sister_waiver_and_no_waiver_and_fallback():
    _, by = _published_classes()
    # Waiver sister: FLTMX
    fltmx = by["C000019665"][1]
    assert fltmx["etf"] is False and fltmx["active"] is True
    assert fltmx["expense_total"] == 0.39 and fltmx["expense_net"] == 0.37
    assert fltmx["waiver_amount"] == 0.02 and fltmx["net_line"]
    # Review batch: plain document + index, no unverified text fragment.
    assert "#:~:text=" not in fltmx["filing_url"]
    assert fltmx.get("index_url") and fltmx.get("link_label") == fee_review.LANDING_PENDING_REASON
    # No-waiver sister: FSHBX
    fshbx = by["C000019128"][1]
    assert fshbx["expense_total"] == 0.3 and fshbx["expense_net"] == 0.3
    assert "waiver_amount" not in fshbx and "net_line" not in fshbx
    # Stored-filing fallback: FRIFX (class-primary 497 had no table)
    frifx = by["C000019680"][1]
    assert frifx["expense_total"] == 0.65 and frifx["expense_net"] == 0.65
    assert frifx["accession"] == "0000754510-26-000241"
    assert "#:~:text=" in frifx["filing_url"]
    # First American R6 fallback
    fgiwx = by["C000171406"][1]
    assert fgiwx["expense_total"] == 1.0 and fgiwx["expense_net"] == 0.88
    assert fgiwx["waiver_amount"] == 0.12 and fgiwx["accession"] == "0001193125-26-193816"
    # Blank ETF still blank, no numbers or fee link
    blank = by["C000275281"][1]
    assert blank["etf"] is True
    assert blank["reason"] == "not yet effective, no final prospectus"
    assert "expense_total" not in blank and "filing_url" not in blank


def _fee_classes(data):
    for r in data["rows"]:
        for c in r["classes"]:
            if "expense_total" in c:
                yield r, c


def test_every_prospectus_link_is_a_fee_source_accession():
    data = json.loads((ROOT / "etf_lineage.json").read_text(encoding="utf-8"))
    assert etf.shape_errors(data) == []
    checked = mixed = 0
    for r in data["rows"]:
        accs = {c["accession"] for c in r["classes"] if c.get("accession")}
        if not accs:
            assert r["link_status"] == "none" and r["filing"] is None and "filing_note" not in r
            continue
        assert r["link_status"] == "fee"
        assert r["filing"]["accession"] in accs, r["fund_name"]
        assert r["filing"]["accession"].replace("-", "") in r["filing"]["url"]
        assert ("filing_note" in r) == (len(accs) > 1), r["fund_name"]
        checked += 1
        mixed += "filing_note" in r
        if "filing_note" in r:
            assert r["filing_note"] == etf.MIXED_NOTE
    assert (checked, mixed) == (94, 81)  # 3 cards unmixed after etf11 fee updates


def test_source_lines_show_only_the_class_own_figure():
    data = json.loads((ROOT / "etf_lineage.json").read_text(encoding="utf-8"))
    for _, c in _fee_classes(data):
        for key, val in (("total_line", "expense_total"), ("net_line", "expense_net")):
            if key in c:
                figs = etf.FIG.findall(c[key])
                assert len(figs) == 1, c[key]
                assert abs(float(figs[0][:-1]) - c[val]) < 1e-9, c[key]
    assert etf.own_figure_line("Total annual operating expenses 0.91% 1.66% 0.61% 0.66%", 0.61) == \
        "Total annual operating expenses 0.61%"
    assert etf.own_figure_line("Total Annual Fund Operating Expenses 0.025% 0.02%", 0.02) == \
        "Total Annual Fund Operating Expenses 0.02%"
    assert etf.own_figure_line("Total X 0.5%", 0.5) == "Total X 0.5%"
    assert etf.own_figure_line("Total X 0.5% 0.6%", 0.9) == "Total X 0.5% 0.6%"  # never invent a figure
    long_rows = [c for _, c in _fee_classes(data) if c.get("accession") and len(etf.FIG.findall(c["total_line"])) > 1]
    assert long_rows == []


NEWER_VANGUARD = {
    "C000055215": (0.05, 0.05, "0001193125-26-032831", "2026-02-02"), "C000055216": (0.05, 0.05, "0001193125-26-032831", "2026-02-02"),
    "C000055209": (0.05, 0.05, "0000052848-26-000628", "2026-06-30"), "C000055210": (0.05, 0.05, "0000052848-26-000628", "2026-06-30"),
    "C000055212": (0.05, 0.05, "0000052848-26-000628", "2026-06-30"), "C000055213": (0.05, 0.05, "0000052848-26-000628", "2026-06-30"),
    "C000007802": (0.19, 0.19, "0000036405-26-000181", "2026-04-28"), "C000007803": (0.05, 0.05, "0000036405-26-000181", "2026-04-28"),
    "C000007804": (0.05, 0.05, "0000036405-26-000181", "2026-04-28"), "C000105305": (0.07, 0.07, "0000036405-26-000181", "2026-04-28"),
    "C000051981": (0.05, 0.05, "0000052848-26-000628", "2026-06-30"),  # EDV
    "C000007786": (0.03, 0.03, "0000036405-26-000198", "2026-04-28"),  # VUG
    "C000007790": (0.03, 0.03, "0000036405-26-000195", "2026-04-28"),  # VV
    "C000034428": (0.05, 0.05, "0000036405-26-000200", "2026-04-28"),  # VOT
    "C000034430": (0.05, 0.05, "0000036405-26-000196", "2026-04-28"),  # VOE
    "C000007778": (0.03, 0.03, "0000036405-26-000203", "2026-04-28"),  # VTV
}


MEGA_CAP_497 = {"C000055215", "C000055216", "C000055209", "C000055210", "C000055212", "C000055213"}

# EDV from the Jun 30 497 already used by its sisters; the other five from their own Apr 28 497Ks
# (same totals as the Feb 2 497 0001193125-26-032833, which first cut the fees).
VANGUARD6 = {
    "C000051981": "Total Annual Fund Operating Expenses 0.05%",
    "C000007786": "Total Annual Fund Operating Expenses 1 0.03%",
    "C000007790": "Total Annual Fund Operating Expenses 1 0.03%",
    "C000034428": "Total Annual Fund Operating Expenses 1 0.05%",
    "C000034430": "Total Annual Fund Operating Expenses 1 0.05%",
    "C000007778": "Total Annual Fund Operating Expenses 1 0.03%",
}



PENDING_NOTE = "Fee update pending: a later filing may change this fee; not yet tied to this share class by ID or ticker."
DIMENSIONAL15_PENDING = {"C000268962", "C000002730", "C000002731", "C000182415",
                         "C000002722", "C000002738", "C000002721", "C000002733"}
DIMENSIONAL15_CAP = {  # ticker-tied in 0000355437-26-000248 Section II; cap from Section VI
    "C000268972": (0.17, "DUHP"), "C000268964": (0.25, "DFAS"), "C000268968": (0.27, "DFSV"),
    "C000268963": (0.26, "DFAT"), "C000268967": (0.22, "DXUV"),
    "C000268965": (0.14, "DCOR"), "C000268966": (0.17, "DFAC"),
}
DIMENSIONAL15 = DIMENSIONAL15_PENDING | set(DIMENSIONAL15_CAP)


def test_dimensional15_caps_ticker_tied_and_rest_pending():
    before = json.loads((ROOT / "tests" / "fixtures" / "etf_fees_before_fix.json").read_text())
    data = json.loads((ROOT / "etf_lineage.json").read_text(encoding="utf-8"))
    assert etf.shape_errors(data) == []
    now = {c["class_id"]: c for r in data["rows"] for c in r["classes"] if c.get("class_id")}
    for cid in DIMENSIONAL15_PENDING:
        c = now[cid]
        assert c["fee_pending_note"] == PENDING_NOTE
        assert "fee_basis" not in c and "fee_label" not in c and "expense_net_cap" not in c
        # Optional currency_note is a review/gate field, not a visible cap/pending swap.
        # Exact-spot fragments on filing_url / waiver_url are allowed to change.
        for k, v in before[cid].items():  # February figures and date unchanged
            if k in ("filing_url", "waiver_url"):
                continue
            assert c.get(k) == v, (cid, k)
    for cid, (cap, ticker) in DIMENSIONAL15_CAP.items():
        c = now[cid]
        assert c["ticker"] == ticker and c["expense_net_cap"] == cap
        assert "expense_total" not in c and "expense_net" not in c and "fee_pending_note" not in c
        assert c["accession"] == "0000355437-26-000248" and c["filing_date"] == "2026-09-25"
        assert c["fee_label"] == "net capped at {:.2f}% from 1 Nov 2026".format(cap)
        assert not (c.get("currency_note") and "net capped at" in str(c.get("currency_note")))
    assert "pro forma" not in json.dumps(data) and "reorganization" not in json.dumps(data).lower()


def test_fix_changes_no_figure_and_no_fee_link():
    before = json.loads((ROOT / "tests" / "fixtures" / "etf_fees_before_fix.json").read_text())
    data = json.loads((ROOT / "etf_lineage.json").read_text(encoding="utf-8"))
    now = {c["class_id"]: c for r in data["rows"] for c in r["classes"] if c.get("class_id")}
    assert set(before) == set(now)
    changes = 0
    for cid, b in before.items():
        if cid in NEWER_VANGUARD or cid in DIMENSIONAL15 or cid in _etf11_ids():
            continue
        for k, v in b.items():
            if k in ("filing_url", "waiver_url"):
                continue
            if now[cid].get(k) != v:
                changes += 1
    assert changes == 0
    # Only the 16 Vanguard classes and the 15 Dimensional classes moved; each is checked individually.
    for cid, (tot, net, acc, date) in NEWER_VANGUARD.items():
        c = now[cid]
        assert (c["expense_total"], c["expense_net"], c["accession"], c["filing_date"]) == (tot, net, acc, date), cid
        assert before[cid]["accession"] != acc
        if cid in MEGA_CAP_497:  # the six Mega Cap rows must not come out as before
            assert (before[cid]["expense_total"], before[cid]["accession"]) != (c["expense_total"], c["accession"])
            assert c["expense_total"] == 0.05 and c["total_line"] == "Total Annual Fund Operating Expenses 1 0.05%"
            assert c["expense_net"] == c["expense_total"] and "net_line" not in c and "waiver_amount" not in c
            assert c["filing_url"].split("#")[0].count(acc.replace("-", "")) == 1
        if cid in VANGUARD6:
            assert (before[cid]["expense_total"], before[cid]["accession"]) != (c["expense_total"], c["accession"])
            assert c["total_line"] == VANGUARD6[cid]
            assert c["expense_net"] == c["expense_total"] and "net_line" not in c and "waiver_amount" not in c
            assert c["filing_url"].split("#")[0].count(acc.replace("-", "")) == 1
    # A waiver line still gets its own net figure; net is never defaulted to total.
    for _, c in _fee_classes(data):
        if c.get("waiver_amount"):
            assert "net_line" in c and c["expense_net"] < c["expense_total"]


def test_every_displayed_filing_date_matches_the_db_date():
    fx = json.loads((ROOT / "tests" / "fixtures" / "etf_filing_dates_db.json").read_text())
    data = json.loads((ROOT / "etf_lineage.json").read_text(encoding="utf-8"))
    n = 0
    for r in data["rows"]:
        if r["filing"]:
            assert r["filing"]["date"] == fx[r["filing"]["accession"]], r["fund_name"]
            n += 1
        for _, c in [(r, c) for c in r["classes"] if c.get("accession") and ("expense_total" in c or c.get("fee_basis") == "cap")]:
            assert c["filing_date"] == fx[c["accession"]], c["name"]
            n += 1
    assert n == 94 + 296
    if etf.DB_DEFAULT.is_file():
        live = etf.load_filing_dates()
        assert all(live.get(a) == d for a, d in fx.items())


def test_unlabeled_plain_cap_link_still_fails_shape():
    """A cap row without the landing-pending label must still have a text fragment."""
    import copy
    data = copy.deepcopy(json.loads((ROOT / "etf_lineage.json").read_text(encoding="utf-8")))
    found = False
    for r in data["rows"]:
        for c in r["classes"]:
            if c.get("class_id") == "C000268964":
                c.pop("link_label", None)
                url = c.get("filing_url") or ""
                assert "#:~:text=" not in url
                found = True
    assert found, "C000268964 missing from etf_lineage.json"
    errs = etf.shape_errors(data)
    assert any(e == "row 20 cap filing link" for e in errs), errs
