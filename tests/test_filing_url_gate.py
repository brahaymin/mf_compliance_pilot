import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import gfa_filing_urls as U  # noqa: E402

ACC = "0000051931-26-001095"  # accession prefix 51931 is the filer agent, NOT the fund
GOOD = b"synthetic prospectus body"


def _db(fund_cik=44201, url_cik=44201):
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE funds (fund_id INTEGER, cik TEXT, series_id TEXT)")
    con.execute("CREATE TABLE filings (accession TEXT, edgar_url TEXT)")
    con.execute("INSERT INTO funds VALUES (1, ?, 'S000009228')", (str(fund_cik),))
    con.execute("INSERT INTO filings VALUES (?, ?)", (ACC, f"https://www.sec.gov/Archives/edgar/data/{url_cik}/000005193126001095/ck0000044201-20261030.htm"))
    return con


def test_builder_uses_fund_cik_not_accession_prefix():
    index, doc = U.fund_urls(_db(), "S000009228", ACC)
    assert "/data/44201/" in index and "/data/44201/" in doc
    assert "/data/51931/" not in index + doc
    assert doc == "https://www.sec.gov/Archives/edgar/data/44201/000005193126001095/ck0000044201-20261030.htm"


def test_builder_fails_closed_on_db_disagreement_or_missing():
    with pytest.raises(ValueError):
        U.fund_urls(_db(fund_cik=44201, url_cik=51931), "S000009228", ACC)
    with pytest.raises(ValueError):
        U.fund_urls(_db(), "S999999999", ACC)


def _fetch(table):
    def f(url):
        v = table[url]
        if isinstance(v, Exception):
            raise v
        return v
    return f


def test_gate_passes_on_200_and_matching_hash():
    u = "https://www.sec.gov/Archives/edgar/data/44201/x.htm"
    r = U.check_urls({u: U.sha256(GOOD)}, _fetch({u: (200, GOOD)}), sleep=lambda s: None)
    assert r[u]["ok"]


def test_gate_fails_on_404_the_51931_case():
    bad = "https://www.sec.gov/Archives/edgar/data/51931/x.htm"
    r = U.check_urls({bad: U.sha256(GOOD)}, _fetch({bad: (404, b"")}), sleep=lambda s: None)
    assert not r[bad]["ok"] and r[bad]["status"] == 404


def test_gate_fails_on_hash_mismatch_and_network_error_and_rate_limits():
    a, b = "https://www.sec.gov/a", "https://www.sec.gov/b"
    sleeps = []
    r = U.check_urls({a: U.sha256(GOOD), b: None}, _fetch({a: (200, GOOD + b" "), b: OSError("down")}), sleep=sleeps.append)
    assert not r[a]["ok"] and "hash mismatch" in r[a]["reason"]
    assert not r[b]["ok"] and r[b]["reason"].startswith("error")
    assert sleeps == [1.0]                    # 1 request per second (sec_rate, rule R59)


def test_no_identity_or_email_hardcoded_and_rate_cap():
    src = (Path(__file__).resolve().parent.parent / "scripts")
    text = (src / "gfa_filing_urls.py").read_text() + (src / "check_live_filing_urls.py").read_text()
    assert "@" not in text.replace("brahaymin@users", "")  # no email-style identity in code
    assert "USER_AGENT" not in text and "PER_SECOND = 1 " in text
