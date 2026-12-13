"""The test database API (api/fund.py + mcp_server/db_queries.py).

Without a database: the switch-off answer and input checks. With MF_PG_TEST_READER_URL (a read-only
mf_reader login on a loaded test copy of the rules database): real lookups, citations, and no write access."""
import importlib.util
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("api_fund", ROOT / "api" / "fund.py")
fund = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fund)
Q = fund.Q
READER = os.environ.get("MF_PG_TEST_READER_URL")


def test_switched_off_without_a_database_login(monkeypatch):
    monkeypatch.delenv("MF_READER_DATABASE_URL", raising=False)
    status, body = fund.answer({"ticker": ["VFIAX"]})
    assert status == 503 and "not switched on" in body["error"]


def test_needs_a_question():
    assert fund.answer({}, connect=lambda: pytest.fail("no query, no connection"))[0] == 400


def test_database_trouble_is_reported_without_details():
    def broken():
        raise OSError("connection refused at secret-host:5432")
    status, body = fund.answer({"ticker": ["VFIAX"]}, connect=broken)
    assert status == 502 and "secret-host" not in body["error"]


@pytest.mark.parametrize("params", [{"series": ["12345"]}, {"ticker": ["VF1AX"]}, {"q": ["ab"]}])
def test_bad_input_is_a_400_not_a_query(params, monkeypatch):
    monkeypatch.setenv("MF_READER_DATABASE_URL", READER or "postgresql://unused")
    class Con:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, *a): pytest.fail("bad input reached the database")
    assert fund.answer(params, connect=Con)[0] == 400


needs_db = pytest.mark.skipif(not READER, reason="set MF_PG_TEST_READER_URL to a read-only login on a loaded test DB")


@needs_db
def test_ticker_lookup_returns_rules_with_citations(monkeypatch):
    monkeypatch.setenv("MF_READER_DATABASE_URL", READER)
    with Q.connect() as con:
        sid = con.execute("SELECT unnest(series_ids) s FROM rules GROUP BY 1 ORDER BY count(*) DESC LIMIT 1").fetchone()["s"]
        tick = con.execute("SELECT ticker FROM tickers WHERE series_id = %s AND current LIMIT 1", (sid,)).fetchone()
    status, body = fund.answer({"series": [sid]})
    assert status == 200 and body["fund"]["series_id"] == sid and body["rules"]
    for r in body["rules"]:
        assert r["accession"] and r["sec_filing_url"].startswith("https://www.sec.gov/") and r["quote"]
    if tick:
        assert fund.answer({"ticker": [tick["ticker"].lower()]})[1]["fund"]["series_id"] == sid


@needs_db
def test_name_search_and_unknown_fund(monkeypatch):
    monkeypatch.setenv("MF_READER_DATABASE_URL", READER)
    status, body = fund.answer({"q": ["income"]})
    assert status == 200 and 0 < len(body["funds"]) <= Q.MAX_NAME_RESULTS
    assert fund.answer({"q": ["100%_"]})[0] == 200                       # wildcards are taken literally
    assert fund.answer({"series": ["S999999999"]})[0] == 404
    assert fund.answer({"ticker": ["ZZZZZQ"]})[0] == 404


@needs_db
def test_the_login_cannot_write_or_see_private_tables(monkeypatch):
    import psycopg
    monkeypatch.setenv("MF_READER_DATABASE_URL", READER)
    with Q.connect() as con:
        with pytest.raises(psycopg.Error):
            con.execute("SELECT count(*) FROM mf.rules")
    with Q.connect() as con:
        with pytest.raises(psycopg.Error):
            con.execute("CREATE TABLE pub.should_fail (a int)")
