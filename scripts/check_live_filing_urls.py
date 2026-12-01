#!/usr/bin/env python3
"""Gate: every filing URL displayed on the GFA review page must return 200 on live sec.gov and its
body sha256 must equal the cached doc used for anchor landing. Fail closed; prints counts and
failing URLs/row IDs only. Usage: check_live_filing_urls.py OUT.json"""
import gzip, json, sqlite3, sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import gfa_filing_urls as U  # noqa: E402

sys.path.insert(0, "/workspace/mf_compliance/scripts")  # read-only import of the pipeline's declared identity
from sec_identity import require_identity  # noqa: E402

PER_SECOND = 4  # another job may also be using sec.gov; the Director cap is 5/s

ROOT = Path(__file__).resolve().parent.parent
MF = Path("/workspace/mf_compliance")


def main():
    data = json.loads((ROOT / "gfa_review.json").read_text(encoding="utf-8"))
    con = sqlite3.connect(f"file:{MF}/data/mf_compliance.db?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    local = con.execute("SELECT local_path FROM filings WHERE accession=?", (data["accession"],)).fetchone()[0]
    want = U.sha256(gzip.decompress((MF / local).read_bytes()))
    rows_by_url = {}
    for g in data["groups"]:
        for r in g["rows"]:
            if r["anchor_fragment"]:
                rows_by_url.setdefault(data["doc_url"], []).append(r["row"])
    expected = {data["index_url"]: None, data["doc_url"]: want}
    ident = require_identity()  # never printed, logged or written
    res = U.check_urls(expected, lambda u: U.http_fetch(u, ident), per_second=PER_SECOND)
    for v in res.values():
        if v["reason"] and ident in v["reason"]:
            v["reason"] = "error (redacted)"
    bad = {u: v for u, v in res.items() if not v["ok"]}
    cnt = {"urls": len(res), "http200": sum(1 for v in res.values() if v["status"] == 200),
           "http404": sum(1 for v in res.values() if v["status"] == 404),
           "hash_ok": sum(1 for u, v in res.items() if v["ok"] and expected[u]),
           "hash_mismatch": sum(1 for v in res.values() if v["reason"] and "hash" in v["reason"]),
           "failed": len(bad)}
    Path(sys.argv[1]).write_text(json.dumps({"counts": cnt, "results": res, "doc_sha256_cached": want,
                                             "rows_using_doc_url": sorted(rows_by_url.get(data["doc_url"], []))}, indent=1) + "\n")
    print(cnt)
    for u, v in bad.items():
        print("FAIL", u, v["reason"], "rows:", rows_by_url.get(u, "all-links" if u == data["doc_url"] else "-"))
    sys.exit(1 if bad else 0)


if "--site" in sys.argv:  # site-wide fund-CIK gate (R57)
    sys.argv.remove("--site")
    import check_site_filing_urls as S
    S.main()
else:
    main()
