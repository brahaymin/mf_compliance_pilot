#!/usr/bin/env python3
"""Live gate (R57 exception): every displayed filing URL of the CIK-fixed filings returns 200 on sec.gov
and, for primary-doc URLs, its body hash equals the cached doc. One GET per unique URL, <=4 req/s,
declared identity via sec_identity. Prints counts and failing URLs only. Usage: OUT.json"""
import gzip, json, re, sqlite3, sys
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import filing_cik as F, gfa_filing_urls as U  # noqa: E402

MF = Path("/workspace/mf_compliance")


def main():
    fixed = set(json.loads((F.ROOT / "cik_fix_report.json").read_text())["fixed_accessions"])
    urls = {}
    for f in F.site_files():
        for m in F.URL_RE.finditer((F.ROOT / f).read_text(encoding="utf-8")):
            a = F._acc(m.group(2))
            if a in fixed:
                urls[m.group(0)] = a
    con = F._db()
    expected, na = {}, 0
    for u, a in sorted(urls.items()):
        want = None
        row = con.execute("SELECT local_path, edgar_url FROM filings WHERE accession=? LIMIT 1", (a,)).fetchone()
        if row and row[0] and row[1] and not u.endswith("-index.htm") and u.rsplit("/", 1)[-1] == row[1].rsplit("/", 1)[-1]:
            want = U.sha256(gzip.decompress((MF / row[0]).read_bytes()))
        else:
            na += 1
        expected[u] = want
        assert int(re.search(r"/data/(\d+)/", u).group(1)) == F.cik_for(a), u
    from sec_identity import require_identity  # path set by check_live_filing_urls (read-only import)
    ident = require_identity()  # never printed, logged or written
    res = U.check_urls(expected, lambda u: U.http_fetch(u, ident), per_second=4)
    bad = {u: v for u, v in res.items() if not v["ok"]}
    cnt = {"urls": len(res), "http200": sum(v["status"] == 200 for v in res.values()),
           "non200": sum(v["status"] != 200 for v in res.values()),
           "hash_ok": sum(1 for u, v in res.items() if v["ok"] and expected[u]),
           "hash_mismatch": sum(1 for v in res.values() if v["reason"] and "hash" in v["reason"]),
           "status_only_no_cached_hash": na, "failed": len(bad)}
    Path(sys.argv[1]).write_text(json.dumps({"counts": cnt, "failing": {u: v["reason"] for u, v in bad.items()}}, indent=1) + "\n")
    print(cnt)
    for u, v in bad.items():
        print("FAIL", u, v["reason"])
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
