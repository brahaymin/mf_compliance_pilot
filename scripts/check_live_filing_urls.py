#!/usr/bin/env python3
"""Live gate (R57): every displayed filing URL must pass on live sec.gov. PASS = HTTP 200 + normalized-text
match with the cached doc (or boilerplate-only difference) + every displayed anchor start text present in the
live text; index URLs pass on a 200 (see filing_text.py). Fail closed; prints counts and failing URLs only.
Usage: check_live_filing_urls.py [--site] OUT.json   (default = GFA review page; --site = the CIK-fixed filings)
Identity: sec_identity.require_identity() (never printed, logged or written). 4 requests/s, one GET per URL."""
import collections, gzip, json, sqlite3, sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import filing_text as FT  # noqa: E402
import sec_rate  # noqa: E402
import gfa_filing_urls as U  # noqa: E402

PER_SECOND = 1  # SEC fair access (rule R59, scripts/sec_rate.py)
ROOT = Path(__file__).resolve().parent.parent
MF = Path("/workspace/mf_compliance")
LIVE_CACHE = "/tmp/mf_live_bodies"  # scratch copy of live bodies for offline diagnosis; never committed


def _db():
    con = sqlite3.connect(f"file:{MF}/data/mf_compliance.db?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    return con


def _cached(con, accession, url):
    row = con.execute("SELECT local_path, edgar_url FROM filings WHERE accession=? LIMIT 1", (accession,)).fetchone()
    if row and row[0] and row[1] and url.rsplit("/", 1)[-1] == row[1].rsplit("/", 1)[-1]:
        return gzip.decompress((MF / row[0]).read_bytes())
    return None


def gfa_items():
    data = json.loads((ROOT / "gfa_review.json").read_text(encoding="utf-8"))
    con = _db()
    anchors = [FT.anchors_from_url(r["anchor_fragment"]) for g in data["groups"] for r in g["rows"] if r["anchor_fragment"]]
    return {data["index_url"]: {"cached": None, "anchors": [], "index": True},
            data["doc_url"]: {"cached": _cached(con, data["accession"], data["doc_url"]),
                              "anchors": sorted({a for l in anchors for a in l}), "index": False}}


def site_items():
    import filing_cik as F
    fixed = set(json.loads((ROOT / "cik_fix_report.json").read_text())["fixed_accessions"])
    found = collections.defaultdict(set)

    def walk(o):
        if isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
        elif isinstance(o, str) and "sec.gov/Archives/edgar/data/" in o:
            for m in F.URL_RE.finditer(o):
                if F._acc(m.group(2)) in fixed:
                    assert int(m.group(1)) == F.cik_for(F._acc(m.group(2))), m.group(0)
                    tail = o[m.end():m.end() + 4000]
                    frag = tail.split()[0] if tail.startswith("#") else ""
                    found[m.group(0)] |= set(FT.anchors_from_url(frag) if frag else [])
    for f in F.site_files():
        walk(json.loads((ROOT / f).read_text(encoding="utf-8")))
    con, items = _db(), {}
    for u, anc in sorted(found.items()):
        idx = u.endswith("-index.htm") or u.endswith("/")
        items[u] = {"cached": None if idx else _cached(con, F._acc(u.split("/")[-2]), u),
                    "anchors": sorted(anc), "index": idx}
    return items


def main():
    args = sys.argv[1:]
    site = "--site" in args
    out = [a for a in args if a != "--site"][0]
    items = site_items() if site else gfa_items()
    sys.path.insert(0, "/workspace/mf_compliance/scripts")  # read-only import of the pipeline's declared identity
    from sec_identity import require_identity
    ident = require_identity()  # never printed, logged or written
    with sec_rate.SecGate(PER_SECOND):  # one SEC script per machine
        res = FT.check_docs(items, lambda u: U.http_fetch(u, ident), per_second=PER_SECOND, save_dir=LIVE_CACHE)
    V = collections.Counter(v["verdict"] for v in res.values())
    cnt = {"urls": len(res), "http200": sum(v["status"] == 200 for v in res.values()),
           "non200": sum(v["status"] != 200 for v in res.values()),
           "index_pass": sum(1 for u, v in res.items() if items[u]["index"] and v["verdict"] == "pass"),
           "norm_equal": sum(1 for v in res.values() if v.get("norm_equal") is True),
           "boilerplate_only": V["pass_boilerplate"], "content_change": V["fail_content"],
           "anchor_missing_docs": V["fail_anchor"], "no_cached_copy": sum(1 for u, v in res.items() if not items[u]["index"] and items[u]["cached"] is None),
           "errors": sum(1 for v in res.values() if v.get("error")), "pass": V["pass"] + V["pass_boilerplate"],
           "fail": len(res) - V["pass"] - V["pass_boilerplate"]}
    Path(out).write_text(json.dumps({"counts": cnt, "docs": res}, indent=1) + "\n")
    print(cnt)
    for u, v in res.items():
        if v["verdict"] not in ("pass", "pass_boilerplate"):
            print("FAIL", v["verdict"], u, {k: v.get(k) for k in ("status", "content_regions", "anchors_missing")})
    sys.exit(1 if cnt["fail"] else 0)


if __name__ == "__main__":
    main()
