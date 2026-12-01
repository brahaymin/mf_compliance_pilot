#!/usr/bin/env python3
"""Fund/registrant CIK for EDGAR Archives URLs (R57). data/<CIK>/ is the fund CIK from the DB funds
table, NEVER the first 10 digits of the accession (the filer agent). Builders read filing_cik_map.json
({accession: cik}, generated read-only from the DB); an accession missing from the map gets no link
(None = pending, fail closed).
Usage: filing_cik.py build|rewrite|sweep   (build/rewrite/sweep open the DB mode=ro + query_only)"""
import collections, json, re, sqlite3, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAP_PATH = ROOT / "filing_cik_map.json"
DB = "/workspace/mf_compliance/data/mf_compliance.db"
URL_RE = re.compile(r"https://www\.sec\.gov/Archives/edgar/data/(\d+)/(\d{18})/[^\s\"'#<>\\]*")
EDGAR = "https://www.sec.gov/Archives/edgar/data/"
_MAP = None


def _acc(flat):
    return f"{flat[:10]}-{flat[10:12]}-{flat[12:]}"


def cik_for(accession):
    global _MAP
    if _MAP is None:
        _MAP = json.loads(MAP_PATH.read_text(encoding="utf-8")) if MAP_PATH.exists() else {}
    return _MAP.get(accession)


def index_url(accession):
    cik = cik_for(accession)
    if not cik:
        return None
    return f"{EDGAR}{int(cik)}/{accession.replace('-', '')}/{accession}-index.htm"


def decide(fund_cik, edgar_ciks, main_cik, passing):
    """Fail-closed CIK choice for one accession. passing = CIKs whose displayed URLs ALL pass live
    (200 + normalized text + anchors). Returns (chosen_or_None, reason).
    agree (fund CIK in filings.edgar_url CIKs): fund CIK if it passes, else main's CIK if it passes (no
    regression), else pending. disagree: exactly one of {fund, edgar_url CIK} passing -> it; both
    passing -> main's CIK (kept, never regressed) if it is one of them, else pending; neither -> main's
    CIK if it passes, else pending."""
    edgar = set(edgar_ciks)
    if fund_cik in edgar:
        if fund_cik in passing:
            return fund_cik, "agree"
        return (main_cik, "agree_but_fund_cik_fails_main_kept") if main_cik in passing else (None, "agree_but_fails_live_pending")
    cands = {fund_cik} | edgar
    ok = sorted(cands & set(passing))
    if len(ok) == 1:
        return ok[0], "disagree_one_passes"
    if len(ok) > 1:
        return (main_cik, "disagree_both_pass_main_kept") if main_cik in ok else (None, "disagree_both_pass_ambiguous_pending")
    return (main_cik, "disagree_none_pass_main_kept") if main_cik in passing else (None, "disagree_none_pass_pending")


def site_files():
    out = []
    for f in subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True).split("\n"):
        if f and not f.startswith(("tests/", "scripts/")) and f.endswith(".json") and f != "filing_cik_map.json":
            out.append(f)
    return out


def _db():
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    return con


def db_map():
    con = _db()
    m = collections.defaultdict(set)
    for a, c in con.execute("SELECT f.accession, u.cik FROM filings f JOIN funds u USING(fund_id) WHERE u.cik IS NOT NULL"):
        m[a].add(int(c))
    return {a: next(iter(v)) for a, v in m.items() if len(v) == 1}, {a for a, v in m.items() if len(v) > 1}


def mismatches(text, cmap):
    """URLs whose CIK segment is the accession prefix (filer agent) but not the DB fund CIK."""
    return [m for m in URL_RE.finditer(text)
            if int(m.group(1)) == int(m.group(2)[:10]) and cmap.get(_acc(m.group(2))) not in (None, int(m.group(1)))]


def main(cmd):
    cmap, multi = db_map()
    used = set()
    for f in site_files():
        used |= {_acc(m.group(2)) for m in URL_RE.finditer((ROOT / f).read_text(encoding="utf-8"))}
    sub = {a: cmap[a] for a in sorted(used) if a in cmap}
    if cmd == "build":
        MAP_PATH.write_text(json.dumps(sub, indent=0, sort_keys=True) + "\n")
        print({"map_accessions": len(sub), "used_accessions": len(used), "not_in_db": sorted(used - set(cmap) - multi), "multi_cik": sorted(multi & used)})
    elif cmd == "rewrite":
        fixed_urls, fixed_acc, per = set(), set(), {}
        for f in site_files():
            p = ROOT / f
            t = p.read_text(encoding="utf-8")
            def sub_fn(m):
                a = _acc(m.group(2))
                if int(m.group(1)) == int(a[:10]) and cmap.get(a) not in (None, int(m.group(1))):
                    new = m.group(0).replace(f"/data/{m.group(1)}/", f"/data/{cmap[a]}/", 1)
                    fixed_urls.add(new.split("#")[0]); fixed_acc.add(a)
                    return new
                return m.group(0)
            t2 = URL_RE.sub(sub_fn, t)
            if t2 != t:
                p.write_text(t2, encoding="utf-8"); per[f] = 1
        (ROOT / "cik_fix_report.json").write_text(json.dumps({"fixed_distinct_urls": len(fixed_urls), "fixed_filings": len(fixed_acc), "files": sorted(per), "fixed_accessions": sorted(fixed_acc)}, indent=1) + "\n")
        print({"fixed_distinct_urls": len(fixed_urls), "fixed_filings": len(fixed_acc), "files": sorted(per)})
    else:
        bad = collections.Counter()
        for f in site_files():
            for m in mismatches((ROOT / f).read_text(encoding="utf-8"), cmap):
                bad[f] += 1
        print({"prefix_cik_mismatches": sum(bad.values()), "by_file": dict(bad)})
        sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main(sys.argv[1])
