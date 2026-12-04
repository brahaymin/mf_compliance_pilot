#!/usr/bin/env python3
"""Resolve the data/<CIK>/ for the CIK-fixed filings (R57), fail closed. For each fixed accession test the
candidate CIKs {funds.cik, filings.edgar_url CIK, main's CIK (= accession prefix)} LIVE on every displayed URL
(200 + normalized text + anchors; filing_text.py), pick with filing_cik.decide, log every choice, then rewrite
the data, the names fixture and filing_cik_map.json. Any pending/failed row -> log only, exit 1, nothing applied.
Run in the identity subshell (see check_live_filing_urls.py). 4 req/s, one GET per distinct URL.
Usage: resolve_filing_ciks.py LOG.json"""
import collections, json, re, sys
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import filing_cik as F, filing_text as FT, check_live_filing_urls as C, gfa_filing_urls as U  # noqa: E402
import sec_rate  # noqa: E402

FIXTURE = "tests/fixtures/names_pre_filing_invariants.json"


def main():
    items = C.site_items()  # current (fund-CIK) displayed URLs of the fixed accessions
    con = F._db()
    edgar = collections.defaultdict(set)
    for a, u in con.execute("SELECT accession, edgar_url FROM filings"):
        m = re.search(r"/data/(\d+)/", u or "")
        if m:
            edgar[a].add(int(m.group(1)))
    by_acc = collections.defaultdict(list)
    for u in items:
        by_acc[F._acc(u.split("/")[-2])].append(u)
    plan, probe = {}, {}
    for a, urls in by_acc.items():
        f = F.cik_for(a)
        main_cik = int(a[:10])
        cands = {f, main_cik} | edgar[a]
        plan[a] = (f, main_cik, sorted(cands), urls)
        for u in urls:
            for c in cands:
                v = u.replace(f"/data/{f}/", f"/data/{c}/")
                probe[v] = items[u]
    sys.path.insert(0, "/workspace/mf_compliance/scripts")
    from sec_identity import require_identity
    ident = require_identity()  # never printed, logged or written
    with sec_rate.SecGate():  # SEC fair access: 1 request per second, one SEC script per machine (R59)
        res = FT.check_docs(probe, lambda u: U.http_fetch(u, ident), per_second=sec_rate.MAX_PER_SECOND)
    log, red, changes = [], [], {}
    for a, (f, main_cik, cands, urls) in sorted(plan.items()):
        passing = {c for c in cands if all(res[u.replace(f"/data/{f}/", f"/data/{c}/")]["verdict"] in ("pass", "pass_boilerplate") for u in urls)}
        chosen, reason = F.decide(f, edgar[a], main_cik, passing)
        log.append({"accession": a, "fund_cik": f, "edgar_url_ciks": sorted(edgar[a]), "main_cik": main_cik, "candidates": cands,
                    "passing": sorted(passing), "chosen": chosen, "reason": reason, "urls": len(urls)})
        if chosen is None:
            red.append(a)
        elif chosen != f:
            changes[a] = (f, chosen)
    # regression: a rewritten (non-main) CIK that fails while main's passes must never be chosen
    reg_fail = [e["accession"] for e in log if e["chosen"] not in (None, e["main_cik"]) and e["chosen"] not in e["passing"] and e["main_cik"] in e["passing"]]
    rewritten = [e for e in log if e["chosen"] not in (None, e["main_cik"])]
    # accessions elsewhere on the site where the DB fund CIK and edgar_url disagree: keep edgar_url CIK (main's URL), not rewritten
    kept = {}
    for a, f in json.loads(F.MAP_PATH.read_text()).items():
        if a not in plan and edgar[a] and f not in edgar[a] and len(edgar[a]) == 1:
            kept[a] = next(iter(edgar[a]))
    counts = collections.Counter(e["reason"] for e in log)
    summary = {"accessions": len(log), "by_reason": dict(counts), "pending": len(red), "rewritten_away_from_main": len(rewritten),
               "rewritten_that_fail_while_main_passes": len(reg_fail), "probe_urls": len(probe),
               "other_disagree_main_kept_unverified_live": len(kept)}
    Path(sys.argv[1]).write_text(json.dumps({"summary": summary, "log": log, "other_disagree_main_kept": kept}, indent=1) + "\n")
    print(summary)
    if red or reg_fail:
        print("PENDING/RED", red, reg_fail)
        sys.exit(1)
    cmap = json.loads(F.MAP_PATH.read_text())
    for a, (_, new) in changes.items():
        cmap[a] = new
    cmap.update(kept)
    F.MAP_PATH.write_text(json.dumps(cmap, indent=0, sort_keys=True) + "\n")
    n = 0
    for f in F.site_files() + [FIXTURE]:
        p = F.ROOT / f
        t = p.read_text(encoding="utf-8")
        def fn(m):
            a = F._acc(m.group(2))
            if a in changes and int(m.group(1)) == changes[a][0]:
                return m.group(0).replace(f"/data/{m.group(1)}/", f"/data/{changes[a][1]}/", 1)
            return m.group(0)
        t2 = F.URL_RE.sub(fn, t)
        if t2 != t:
            p.write_text(t2, encoding="utf-8")
            n += 1
    print({"data_files_rewritten": n, "map_changed": len(changes) + len(kept)})


if __name__ == "__main__":
    main()
