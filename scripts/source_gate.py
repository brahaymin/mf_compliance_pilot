#!/usr/bin/env python3
"""Site-wide source gate: every displayed filing link, date and accession must agree with the v1 MF DB.

Per-tab adapters read the published JSON and emit triples (tab, item, link, date, accession, form, ...).
Checks run against tests/fixtures/source_dates_db.json, a fixture derived read-only from the DB
(mode=ro + PRAGMA query_only=ON) by `--refresh-fixture`. CI has no DB, so it checks the fixture; the
refresh step (and tests when the DB exists) check the fixture against the live DB.

  python scripts/source_gate.py --check            # exit 1 on any failure
  python scripts/source_gate.py --audit-out DIR    # write findings.csv / findings.md (read-only)
  python scripts/source_gate.py --refresh-fixture  # rebuild the fixture from the DB (read-only)
Failures (severity "fail"): link/accession mismatch, date != DB date, form != DB form, accession not in DB,
mixed filings on one card without a note, a "latest" item from an older year, derived-snapshot mismatch,
coverage counts/date != DB. Severity "info" is audit-only (never fails the gate).
"""
import argparse
import csv
import json
import re
import sqlite3
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FIXTURE = REPO / "tests" / "fixtures" / "source_dates_db.json"
DB_DEFAULT = Path("/workspace/mf_compliance/data/mf_compliance.db")
LINK_ACC = re.compile(r"/data/\d+/(\d{18})/")
ACC_RE = re.compile(r"^\d{10}-\d{2}-\d{6}$")


def _load(name):
    return json.loads((REPO / name).read_text(encoding="utf-8"))


def trip(tab, item, link, date, accession, form=None, **kw):
    return dict(tab=tab, item=item, link=link, date=date, accession=accession, form=form, **kw)


# ---- adapters: each returns a list of triples -------------------------------------------------
def adapt_names(root_load=_load):
    d = root_load("names_policy80.json")
    return [trip("Names", r["fund_name"], r.get("sec_filing_url"), r.get("filing_date"), r.get("accession"), r.get("form"))
            for r in d["rows"]]


def adapt_fees(root_load=_load):
    out = []
    for r in root_load("fee_changes.json")["rows"]:
        for side in ("new", "prior"):
            item = f'{r["fund_name"]} {r.get("field")} ({side})'
            for link in (r.get(f"filing_url_{side}"), r.get(f"doc_url_{side}")):
                out.append(trip("Fee Changes", item, link, r.get(f"filing_date_{side}"),
                                r.get(f"filing_accession_{side}"), r.get(f"form_{side}")))
    return out


def adapt_family(root_load=_load):
    out = []
    for fam in root_load("family_contacts.json")["families"]:
        for g in fam["groups"]:
            for e in g["entries"]:
                out.append(trip("Family contacts", f'{fam["fund_family"]} / {g["purpose"]} / {e["label"]}',
                                e.get("edgar_url"), e.get("filing_date"), e.get("accession"), e.get("form_type")))
    return out


def adapt_rules(root_load=_load):
    out = []
    for r in root_load("sample_rules.json")["rules"]:
        out.append(trip("Rules", f'legacy rule {r["rule_id"]} {r.get("ticker")}', r.get("edgar_url"),
                        r.get("filing_date"), r.get("accession"), r.get("form_type")))
    s = root_load("structured_rules_sample.json")
    for r in s["rules"]:
        out.append(trip("Rules", f'structured {r["id"]} ({r.get("status")})', r.get("edgar_url"), r.get("filing_date"),
                        r.get("accession"), r.get("form_type"), current=r.get("status") == "current"))
    for acc, f in s["filings"].items():
        out.append(trip("Rules", f"structured filing {acc}", f.get("edgar_url"), f.get("filing_date"), acc, f.get("form_type")))
    return out


def adapt_priorities(root_load=_load):
    out = []
    p = root_load("priorities_demo_stats.json")

    def walk(o, path):
        if isinstance(o, dict):
            if o.get("accession") and o.get("filing_date"):
                out.append(trip("Priorities", f"{path} {o.get('fund_family', '')}", o.get("edgar_url"), o["filing_date"],
                                o["accession"], o.get("form_type"), no_link=not o.get("edgar_url")))
            for k, v in o.items():
                walk(v, f"{path}.{k}")
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, f"{path}[{i}]")
    walk(p, "stats")
    return out


def adapt_etf(root_load=_load):
    out = []
    for r in root_load("etf_lineage.json")["rows"]:
        accs = {c["accession"] for c in r["classes"] if c.get("accession")}
        f = r.get("filing")
        grp = dict(group=r["fund_name"], group_accessions=sorted(accs), note=bool(r.get("filing_note")))
        if f:
            out.append(trip("ETF", f'{r["fund_name"]} prospectus', f["url"], f.get("date"), f["accession"], f.get("form"),
                            latest=True, closed=r["status"] == "closed", **grp))
        for c in r["classes"]:
            if c.get("accession"):
                out.append(trip("ETF", f'{r["fund_name"]} / {c["name"]}', c.get("filing_url"), c.get("filing_date"),
                                c["accession"], c.get("form"), **grp))
    return out


ADAPTERS = [adapt_names, adapt_fees, adapt_family, adapt_rules, adapt_priorities, adapt_etf]


def all_triples(root_load=_load):
    return [t for a in ADAPTERS for t in a(root_load)]


# ---- DB-derived fixture ----------------------------------------------------------------------
def build_fixture(db_path=None, root_load=_load):
    path = Path(db_path or DB_DEFAULT)
    con = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    try:
        accs = sorted({t["accession"] for t in all_triples(root_load) if t.get("accession")})
        filings = {a: None for a in accs}
        for i in range(0, len(accs), 500):
            chunk = accs[i:i + 500]
            q = "SELECT accession, filing_date, form_type FROM filings WHERE accession IN (%s)" % ",".join("?" * len(chunk))
            for a, d, f in con.execute(q, chunk):
                filings[a] = {"date": d, "form": f}
        db = {
            "filings_total": con.execute("SELECT COUNT(*) FROM filings").fetchone()[0],
            "filing_date_max": con.execute("SELECT MAX(filing_date) FROM filings").fetchone()[0],
            "funds": con.execute("SELECT COUNT(*) FROM funds").fetchone()[0],
            "share_classes": con.execute("SELECT COUNT(*) FROM share_classes").fetchone()[0],
            "by_form": {f: n for f, n in con.execute("SELECT form_type, COUNT(*) FROM filings GROUP BY form_type")},
        }
    finally:
        con.close()
    return {"asof_year": int(db["filing_date_max"][:4]), "db": db, "filings": filings}


# ---- checks ------------------------------------------------------------------------------------
def F(tab, check, item, shown, expected, sev="fail"):
    return dict(tab=tab, check=check, severity=sev, item=item, shown=shown, expected=expected)


def triple_findings(triples, fx):
    out = []
    for t in triples:
        tab, item, acc = t["tab"], t["item"], t.get("accession")
        link = t.get("link") or ""
        m = LINK_ACC.search(link)
        if t.get("no_link"):  # shown as text only (no link displayed): date/accession still checked, link is not required
            out.append(F(tab, "accession_shown_without_link", item, acc, "a link to the filing", "info"))
            link = None
        if not acc or not ACC_RE.match(str(acc)):
            out.append(F(tab, "accession_format", item, acc, "NNNNNNNNNN-YY-NNNNNN")); continue
        if link is not None and (not m or f"{m.group(1)[:10]}-{m.group(1)[10:12]}-{m.group(1)[12:]}" != acc):
            out.append(F(tab, "link_accession", item, link, f"link containing {acc}"))
        rec = fx["filings"].get(acc)
        if rec is None:
            out.append(F(tab, "accession_not_in_db", item, acc, "a filings row")); continue
        if t.get("date") != rec["date"]:
            out.append(F(tab, "date_vs_db", item, t.get("date"), f'{rec["date"]} (accession {acc})'))
        if t.get("form") and t["form"] != rec["form"]:
            out.append(F(tab, "form_vs_db", item, t["form"], f'{rec["form"]} (accession {acc})'))
        old = bool(t.get("date")) and int(t["date"][:4]) < fx["asof_year"]
        if t.get("latest") and old:
            # An active card labeled "Latest prospectus" must not show an older-year filing; closed cards carry a "Closed (last seen YEAR)" badge.
            out.append(F(tab, "latest_from_older_year", item, t["date"], f"year {fx['asof_year']}", "info" if t.get("closed") else "fail"))
        elif old and tab in ("Names", "Family contacts"):
            out.append(F(tab, "older_year_shown", item, t["date"], f"year {fx['asof_year']}", "info"))
        if t.get("current") and t.get("date") and int(t["date"][:4]) < fx["asof_year"]:
            out.append(F(tab, "current_from_older_year", item, t["date"], f"year {fx['asof_year']} (rule is labeled current)", "info"))
    seen = set()
    for t in triples:
        g = t.get("group")
        if g and g not in seen:
            seen.add(g)
            if len(t["group_accessions"]) > 1 and not t["note"]:
                out.append(F(t["tab"], "mixed_sources_without_note", g, ",".join(t["group_accessions"]),
                             "one filing, or a card note naming per-class filings"))
    return out


def etf_card_findings(root_load, triples):
    """A card's prospectus accession must be one of its fee-source accessions."""
    out = []
    for r in root_load("etf_lineage.json")["rows"]:
        accs = {c["accession"] for c in r["classes"] if c.get("accession")}
        f = r.get("filing")
        if accs and (not f or f["accession"] not in accs):
            out.append(F("ETF", "prospectus_not_fee_source", r["fund_name"], f and f["accession"], ",".join(sorted(accs))))
    return out


def snapshot_findings(root_load, fx):
    out = []
    s, p = root_load("structured_rules_sample.json")["meta"], root_load("priorities_demo_stats.json")
    pm = p["sample_meta"]
    for k in ("snapshot_date_america_chicago", "sample_entry_count"):
        if pm.get(k) != s.get(k):
            out.append(F("Priorities", "derived_snapshot_mismatch", f"sample_meta.{k}", pm.get(k), f"{s.get(k)} (Rules structured sample)"))
    if pm.get("status_counts", {}).get("current") != s.get("status_counts", {}).get("current"):
        out.append(F("Priorities", "derived_snapshot_mismatch", "current rule count", pm["status_counts"]["current"],
                     f'{s["status_counts"]["current"]} (Rules structured sample)'))
    if p.get("current_rule_count") != s["status_counts"]["current"]:
        out.append(F("Priorities", "derived_snapshot_mismatch", "current_rule_count", p.get("current_rule_count"), s["status_counts"]["current"]))
    legacy = root_load("sample_rules.json")["meta"]
    if legacy.get("snapshot_date_america_chicago") != s.get("snapshot_date_america_chicago"):
        out.append(F("Rules", "mixed_snapshots", "legacy sample vs structured sample", legacy.get("snapshot_date_america_chicago"),
                     f'{s.get("snapshot_date_america_chicago")} (structured)', "info"))
    return out


def coverage_findings(root_load, fx):
    c, db = root_load("coverage_slices.json"), fx["db"]
    out = []
    fl = c["filings"]
    pairs = [("filings.filing_date_max", fl.get("filing_date_max") or c["meta"].get("filing_date_max"), db["filing_date_max"]),
             ("funds.count", c["funds"]["count"], db["funds"]),
             ("share_classes.count", c["share_classes"]["count"], db["share_classes"])]
    if "total" in fl or "count" in fl:
        pairs.append(("filings.total", fl.get("total", fl.get("count")), db["filings_total"]))
    for row in fl.get("by_form_type", []):
        pairs.append((f'filings.by_form_type[{row["form_type"]}]', row["count"], db["by_form"].get(row["form_type"])))
    for name, shown, exp in pairs:
        if shown != exp:
            out.append(F("Coverage", "count_or_date_vs_db", name, shown, exp))
    return out


def run_checks(root_load=_load, fx=None):
    fx = fx or json.loads(FIXTURE.read_text(encoding="utf-8"))
    triples = all_triples(root_load)
    return (triple_findings(triples, fx) + etf_card_findings(root_load, triples)
            + snapshot_findings(root_load, fx) + coverage_findings(root_load, fx)), triples


def fixture_vs_db_findings(fx, db_path=None):
    """The fixture must still equal the live DB (run where the DB exists)."""
    live = build_fixture(db_path)
    out = []
    for a, rec in fx["filings"].items():
        if live["filings"].get(a) != rec:
            out.append(F("fixture", "fixture_vs_db", a, rec, live["filings"].get(a)))
    if live["db"] != fx["db"]:
        out.append(F("fixture", "fixture_vs_db", "db aggregates", fx["db"], live["db"]))
    return out


def write_audit(findings, triples, outdir):
    outdir = Path(outdir); outdir.mkdir(parents=True, exist_ok=True)
    with open(outdir / "findings.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["tab", "check", "severity", "item", "shown", "expected"]); w.writeheader()
        w.writerows(findings)
    return outdir


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--audit-out")
    ap.add_argument("--refresh-fixture", action="store_true")
    ap.add_argument("--verify-db", action="store_true", help="also check the fixture against the live DB (read-only)")
    ap.add_argument("--db", default=str(DB_DEFAULT))
    a = ap.parse_args(argv)
    if a.refresh_fixture:
        FIXTURE.write_text(json.dumps(build_fixture(a.db), indent=0, sort_keys=True) + "\n", encoding="utf-8")
        print("fixture written:", FIXTURE); return 0
    findings, triples = run_checks()
    if a.verify_db:
        findings += fixture_vs_db_findings(json.loads(FIXTURE.read_text(encoding="utf-8")), a.db)
    if a.audit_out:
        write_audit(findings, triples, a.audit_out)
    fails = [f for f in findings if f["severity"] == "fail"]
    by = {}
    for f in findings:
        by.setdefault((f["tab"], f["check"], f["severity"]), []).append(f)
    print(f"{len(triples)} displayed (item, link, date, accession) triples; {len(fails)} failures, {len(findings) - len(fails)} info")
    for (tab, chk, sev), v in sorted(by.items()):
        print(f"  [{sev}] {tab}: {chk} x{len(v)} e.g. {v[0]['item'][:60]!r} shown={str(v[0]['shown'])[:50]!r} expected={str(v[0]['expected'])[:60]!r}")
    return 1 if (a.check and fails) else 0


if __name__ == "__main__":
    sys.exit(main())
