"""Filing URL builder (fund/registrant CIK from the DB) and the live-URL gate core.

The EDGAR path segment data/<CIK>/ is the REGISTRANT (fund) CIK. The first 10 digits of an
accession number are the filer agent's CIK and must never be used for it.
"""
import hashlib
import time
import urllib.error
import urllib.request

MF_SCRIPTS = "/workspace/mf_compliance/scripts"


def user_agent():
    """Declared pipeline identity via sec_identity.py (read-only import); never printed or stored."""
    import sys
    if MF_SCRIPTS not in sys.path:
        sys.path.insert(0, MF_SCRIPTS)
    import sec_identity
    return sec_identity.require_identity()


def fund_urls(con, series_id, accession):
    """(index_url, doc_url) from the funds table CIK, cross-checked with filings.edgar_url."""
    ciks = {int(r[0]) for r in con.execute("SELECT cik FROM funds WHERE series_id=?", (series_id,)) if r[0]}
    if len(ciks) != 1:
        raise ValueError(f"series {series_id}: expected exactly one fund CIK in the DB, found {sorted(ciks)}")
    cik = ciks.pop()
    row = con.execute("SELECT edgar_url FROM filings WHERE accession=?", (accession,)).fetchone()
    if not row or not row[0]:
        raise ValueError(f"no filings.edgar_url for {accession}")
    parts = row[0].strip().split("/")
    if int(parts[parts.index("data") + 1]) != cik:
        raise ValueError(f"DB disagrees: funds.cik={cik} vs filings.edgar_url {row[0]}")
    index = f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession.replace('-', '')}/"
    return index, index + parts[-1]


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def http_fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": user_agent()})
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


def check_urls(expected, fetch=http_fetch, per_second=5, sleep=time.sleep):
    """expected: {url: sha256 hex of the cached body, or None for status only}. Fails closed.

    Returns {url: {"ok", "status", "reason"}}; rate limited; each URL fetched once."""
    out = {}
    for i, (url, want) in enumerate(expected.items()):
        if i:
            sleep(1.0 / per_second)
        try:
            status, body = fetch(url)
        except Exception as exc:  # network error = fail
            out[url] = {"ok": False, "status": None, "reason": f"error: {exc}"}
            continue
        if status != 200:
            out[url] = {"ok": False, "status": status, "reason": f"HTTP {status}"}
        elif want is not None and sha256(body) != want:
            out[url] = {"ok": False, "status": status, "reason": "hash mismatch vs cached doc"}
        else:
            out[url] = {"ok": True, "status": status, "reason": None}
    return out
