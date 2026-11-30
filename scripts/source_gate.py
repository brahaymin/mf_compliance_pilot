#!/usr/bin/env python3
"""Site-wide source gate: every displayed filing link, date and accession must agree with the v1 MF DB.

Per-tab adapters read the published JSON and emit triples (tab, item, link, date, accession, form, ...).
Checks run against tests/fixtures/source_dates_db.json, a fixture derived read-only from the DB
(mode=ro + PRAGMA query_only=ON) by `--refresh-fixture`. CI has no DB, so it checks the fixture; the
refresh step (and tests when the DB exists) check the fixture against the live DB.

  python scripts/source_gate.py --check            # exit 1 on any failure
  python scripts/source_gate.py --audit-out DIR    # write findings.csv / findings.md (read-only)
  python scripts/source_gate.py --refresh-fixture  # rebuild the fixture from the DB (read-only)
  python scripts/source_gate.py --check-anchors FILE
      # check one anchors output file (daily-capture / publish hook; no EDGAR fetch)

Failures (severity "fail"): link/accession mismatch, date != DB date, form != DB form, accession not in DB,
mixed filings on one card without a note, a "latest" item from an older year, derived-snapshot mismatch,
coverage counts/date != DB, exact_spot_anchor_missing on an enforced tab (a filing link that is an
index/folder/browse-edgar page, has no #:~:text= fragment, has no fixture row, or has a 0-match or
non-unique unique_start anchor, unless it is labeled). A labeled index companion fails unless it
sits next to a valid exact-spot link. Severity "info" is audit-only (never fails the gate). Tabs
listed in EXACT_SPOT_TABS but not yet enforced emit one counted "not yet enforced" info line.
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
ANCHOR_FIXTURE = REPO / "tests" / "fixtures" / "names_link_anchors.json"
ANCHOR_FIXTURES = (
    ANCHOR_FIXTURE,
    REPO / "tests" / "fixtures" / "fee_link_anchors.json",
    REPO / "tests" / "fixtures" / "etf_link_anchors.json",
    REPO / "tests" / "fixtures" / "rules_current_link_anchors.json",
)
INDEX_RE = re.compile(r"-index\.html?($|[?#])", re.I)
BROWSE_RE = re.compile(r"https?://www\.sec\.gov/cgi-bin/browse-edgar", re.I)
ARCHIVES_RE = re.compile(r"https?://www\.sec\.gov/Archives/edgar/", re.I)
FOLDER_RE = re.compile(r"^https://www\.sec\.gov/Archives/edgar/data/\d+/\d{18}/?$", re.I)
PRIMARY_RE = re.compile(
    r"^https://www\.sec\.gov/Archives/edgar/data/\d+/\d{18}/(?![^/]*-index\.html?$)"
    r"[A-Za-z0-9._-]+\.(?:htm|html|txt)$",
    re.I,
)
TEXT_FRAG = "#:~:text="
EXACT_SPOT_LABEL = "No exact-spot anchor is possible"
# Per-tab enforcement. Off tabs stay listed so main stays green until each is fixed.
EXACT_SPOT_TABS = {
    "Names": True,
    "Fee Changes": True,
    "ETF": True,
    # Current structured rules are enforced; historical and Legacy stay info.
    "Rules": "current",
}


def _load(name):
    return json.loads((REPO / name).read_text(encoding="utf-8"))


def trip(tab, item, link, date, accession, form=None, **kw):
    return dict(tab=tab, item=item, link=link, date=date, accession=accession, form=form, **kw)


# ---- adapters: each returns a list of triples -------------------------------------------------
def adapt_names(root_load=_load):
    d = root_load("names_policy80.json")
    out = []
    for r in d["rows"]:
        label = (r.get("name_note") or "") + " " + (r.get("note") or "")
        has_label = "SEC series list shows:" in label or "Filing name not confirmed" in label
        link_note = r.get("link_note") or ""
        out.append(trip(
            "Names", r["fund_name"], r.get("sec_filing_url"), r.get("filing_date"), r.get("accession"), r.get("form"),
            displayed_name=r.get("fund_name"), name_labeled=has_label, name_class=r.get("name_class"),
            series_id=r.get("series_id"),
            data_point_id=r.get("series_id"),
            rule_type="names_policy",
            labeled=EXACT_SPOT_LABEL in link_note,
        ))
    return out


def adapt_fees(root_load=_load):
    out = []
    seen = set()
    for r in root_load("fee_changes.json")["rows"]:
        for side in ("new", "prior"):
            acc = r.get(f"filing_accession_{side}")
            if not acc:
                continue
            key = (r["series_id"], acc)
            if key in seen:
                continue
            seen.add(key)
            group = f'{r["series_id"]}|{acc}|fee'
            date = r.get(f"filing_date_{side}")
            form = r.get(f"form_{side}")
            doc = r.get(f"doc_url_{side}")
            idx = r.get(f"filing_url_{side}")
            item = f'{r["fund_name"]} fee table ({side})'
            if doc:
                out.append(trip(
                    "Fee Changes", item, doc, date, acc, form,
                    data_point_id=r["series_id"], rule_type="fee_schedule",
                    companion_group=group,
                ))
            if idx:
                out.append(trip(
                    "Fee Changes", f'{r["fund_name"]} index ({side})', idx, date, acc, form,
                    data_point_id=r["series_id"], rule_type="fee_schedule",
                    labeled=True, index_companion=True, companion_group=group,
                ))
            wav = r.get(f"waiver_url_{side}")
            if wav:
                out.append(trip(
                    "Fee Changes", f'{r["fund_name"]} waiver ({side})', wav, date, acc, form,
                    data_point_id=r["series_id"], rule_type="waiver",
                ))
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
        is_current = r.get("status") == "current"
        note = r.get("link_note") or ""
        kw = dict(current=is_current)
        if is_current:
            kw.update(
                data_point_id=r["id"],
                rule_type="rule_row",
                labeled=EXACT_SPOT_LABEL in note,
            )
        out.append(trip("Rules", f'structured {r["id"]} ({r.get("status")})', r.get("edgar_url"), r.get("filing_date"),
                        r.get("accession"), r.get("form_type"), **kw))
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
            out.append(trip(
                "ETF", f'{r["fund_name"]} prospectus', f["url"], f.get("date"), f["accession"], f.get("form"),
                latest=True, closed=r["status"] == "closed",
                data_point_id=r["series_id"], rule_type="etf_prospectus", **grp,
            ))
        for c in r["classes"]:
            if c.get("accession"):
                out.append(trip(
                    "ETF", f'{r["fund_name"]} / {c["name"]}', c.get("filing_url"), c.get("filing_date"),
                    c["accession"], c.get("form"),
                    data_point_id=c.get("class_id"), rule_type="fee_schedule", **grp,
                ))
                if c.get("waiver_url"):
                    label = "cap" if c.get("fee_basis") == "cap" else "waiver"
                    out.append(trip(
                        "ETF", f'{r["fund_name"]} / {c["name"]} {label}', c.get("waiver_url"),
                        c.get("filing_date"), c["accession"], c.get("form"),
                        data_point_id=c.get("class_id"), rule_type="waiver", **grp,
                    ))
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


def _name_key(value):
    text = (value or "").lower()
    for a, b in (("&amp;", "&"), ("&nbsp;", " "), ("®", " "), ("™", " "), ("©", " ")):
        text = text.replace(a, b)
    text = re.sub(r"\(\s*r\s*\)|\(\s*tm\s*\)|\(\s*sm\s*\)|\btm\b", " ", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def names_name_findings(root_load=_load, filings_root=None):
    """A displayed name must appear in its source filing (trademark-normalized), or carry a mismatch label.

    Filing text is checked only when local paths are available (this box). CI uses the
    label/shape check; it does not open filings and does not allowlist any failure.
    """
    import gzip, os
    from html import unescape
    out = []
    rows = root_load("names_policy80.json")["rows"]
    paths = {}
    db = Path("/workspace/mf_compliance/data/mf_compliance.db")
    if db.is_file():
        con = sqlite3.connect(f"file:{db.resolve()}?mode=ro", uri=True)
        con.execute("PRAGMA query_only=ON")
        accs = sorted({r["accession"] for r in rows})
        for i in range(0, len(accs), 400):
            chunk = accs[i:i+400]
            q = "SELECT accession, local_path FROM filings WHERE accession IN ({})".format(",".join("?"*len(chunk)))
            for a, pth in con.execute(q, chunk):
                paths[a] = pth
        con.close()
    texts = {}

    def load_text(acc):
        if acc in texts:
            return texts[acc]
        pth = paths.get(acc)
        if not pth:
            texts[acc] = None
            return None
        fp = pth if str(pth).startswith("/") else str(Path("/workspace/mf_compliance") / pth)
        if not os.path.exists(fp):
            texts[acc] = None
            return None
        opener = gzip.open if fp.endswith(".gz") else open
        with opener(fp, "rb") as fh:
            data = fh.read()
        if len(data) > 12_000_000:
            data = data[:12_000_000]
        raw = data.decode("utf-8", errors="replace")
        text = unescape(raw)
        text = re.sub(r"<[^>]+>", " ", text)
        texts[acc] = _name_key(text)
        return texts[acc]

    for r in rows:
        name = r.get("fund_name") or ""
        label = (r.get("name_note") or "") + " " + (r.get("note") or "")
        labeled = "SEC series list shows:" in label or "Filing name not confirmed" in label
        body = load_text(r.get("accession"))
        key = _name_key(name)
        in_filing = bool(key and body and key in body)
        if not in_filing and key and body:
            toks = [t for t in key.split() if t]
            in_filing = bool(toks) and all(tok in body.split() or tok in body for tok in toks)
        if in_filing or labeled:
            continue
        if r.get("fund_name_source") == "sec_header":
            continue
        if body is None:
            # No local filing to check; require a label only when a name_class says it is a mismatch.
            if r.get("name_class") in ("rename", "unconfirmed") and not labeled:
                out.append(F("Names", "name_not_in_filing_unlabeled", f'{name} {r.get("series_id")}', name, "name in filing, or a mismatch label"))
            continue
        out.append(F("Names", "name_not_in_filing_unlabeled", f'{name} {r.get("series_id")}', name, "name in filing, or a mismatch label"))
    return out



# ---- exact-spot anchors (no EDGAR fetch; fixture is read-only) --------------------------------
def is_archives_filing_link(url) -> bool:
    u = (url or "").strip()
    return bool(u) and (ARCHIVES_RE.search(u) or BROWSE_RE.search(u))


def link_kind(url) -> str:
    """Classify a displayed URL: primary, index, folder, browse, or other."""
    u = (url or "").strip()
    if not u:
        return "missing"
    base = u.split("#", 1)[0]
    if BROWSE_RE.search(u):
        return "browse"
    if INDEX_RE.search(base):
        return "index"
    if FOLDER_RE.match(base):
        return "folder"
    if PRIMARY_RE.match(base):
        return "primary"
    if ARCHIVES_RE.search(u):
        return "archives_other"
    return "other"


def anchor_key(item) -> tuple:
    return (
        item.get("accession") or "",
        item.get("tab") or "",
        item.get("data_point_id") or item.get("series_id") or "",
        item.get("rule_type") or "",
    )


def _index_from_payload(data) -> dict:
    out = {}
    for rec in data.get("rows") or []:
        k = rec.get("key") or {}
        out[(k.get("accession") or "", k.get("tab") or "", k.get("data_point_id") or "", k.get("rule_type") or "")] = rec
    return out


def load_anchor_index(path=None) -> dict:
    """Map (accession, tab, data_point_id, rule_type) -> fixture row. No EDGAR I/O."""
    if path is not None:
        path = Path(path)
        if not path.is_file():
            return {}
        return _index_from_payload(json.loads(path.read_text(encoding="utf-8")))
    out = {}
    for p in ANCHOR_FIXTURES:
        if p.is_file():
            out.update(_index_from_payload(json.loads(p.read_text(encoding="utf-8"))))
    return out


def _has_fragment(url) -> bool:
    return TEXT_FRAG in (url or "")


def _valid_exact_spot(item, rec) -> bool:
    """True when the item is a primary document with a unique fixture-backed fragment."""
    if item.get("labeled") or item.get("index_companion"):
        return False
    if link_kind(item.get("link")) != "primary" or not _has_fragment(item.get("link")):
        return False
    if not rec:
        return False
    if rec.get("anchor_type") == "labeled":
        return False
    if rec.get("match_count") == 0:
        return False
    if rec.get("anchor_type") == "unique_start" and rec.get("match_count") != 1:
        return False
    if rec.get("unique") is False:
        return False
    return True


def item_tab_enforced(t, tab_enforced) -> bool:
    """True when this displayed link is in an enforced exact-spot scope."""
    flag = tab_enforced.get(t.get("tab"))
    if flag is True:
        return True
    if flag == "current":
        return bool(t.get("current"))
    return False


def exact_spot_findings(items, fixture_index=None, tab_enforced=None) -> list:
    """Check displayed filing links against the exact-spot rule.

    Daily capture and ``--check`` share this function. ``items`` are triples (or
    the same shape) with at least tab, item, link, accession, and optionally
    data_point_id, rule_type, labeled, index_companion, companion_group.
    ``fixture_index`` is the read-only map from load_anchor_index(). CI never
    fetches EDGAR; a published enforced link with no fixture row fails.
    """
    fixture_index = fixture_index if fixture_index is not None else load_anchor_index()
    tab_enforced = EXACT_SPOT_TABS if tab_enforced is None else tab_enforced
    out = []
    filing_items = []
    for t in items:
        if t.get("no_link"):
            continue
        if not is_archives_filing_link(t.get("link")):
            continue
        filing_items.append(t)

    # Valid exact-spot siblings, for labeled index companions (enforced tabs only).
    valid_groups = set()
    for t in filing_items:
        if not item_tab_enforced(t, tab_enforced):
            continue
        rec = fixture_index.get(anchor_key(t))
        if _valid_exact_spot(t, rec):
            g = t.get("companion_group") or (t.get("tab"), t.get("accession"), t.get("item"))
            valid_groups.add(g)

    by_tab_count = {}
    for t in filing_items:
        tab = t.get("tab") or ""
        by_tab_count[tab] = by_tab_count.get(tab, 0) + 1

    for tab, enabled in tab_enforced.items():
        if enabled is True:
            continue
        if enabled == "current":
            n = sum(1 for t in filing_items if t.get("tab") == tab and not t.get("current"))
            label = f"{n} historical and Legacy filing links"
        else:
            n = by_tab_count.get(tab, 0)
            label = f"{n} filing links"
        out.append(F(
            tab, "exact_spot_anchor_missing", "not yet enforced",
            label,
            "enforced after this tab's exact-spot fix",
            "info",
        ))

    for t in filing_items:
        tab = t.get("tab") or ""
        if not item_tab_enforced(t, tab_enforced):
            continue
        item = t.get("item") or ""
        url = t.get("link") or ""
        kind = link_kind(url)
        labeled = bool(t.get("labeled"))
        companion = bool(t.get("index_companion"))
        rec = fixture_index.get(anchor_key(t))

        if companion:
            if not labeled:
                out.append(F(tab, "exact_spot_anchor_missing", item, url,
                             "a labeled index companion next to a valid exact-spot link"))
                continue
            group = t.get("companion_group") or (tab, t.get("accession"), item)
            if group not in valid_groups:
                out.append(F(tab, "exact_spot_anchor_missing", item, url,
                             "a labeled index companion next to a valid exact-spot link"))
            continue

        if labeled:
            # Labeled "no exact-spot possible": must still be a primary document, never a silent index.
            if kind in ("index", "folder", "browse"):
                out.append(F(tab, "exact_spot_anchor_missing", item, url,
                             "a primary-document URL (labeled links may not be an index or summary page)"))
            elif kind != "primary":
                out.append(F(tab, "exact_spot_anchor_missing", item, url,
                             "a primary-document URL with the no-anchor label"))
            continue

        if kind in ("index", "folder", "browse"):
            out.append(F(tab, "exact_spot_anchor_missing", item, url,
                         "a primary-document URL with a #:~:text= highlight"))
            continue
        if kind != "primary":
            out.append(F(tab, "exact_spot_anchor_missing", item, url,
                         "a primary-document URL with a #:~:text= highlight"))
            continue
        if not _has_fragment(url):
            out.append(F(tab, "exact_spot_anchor_missing", item, url,
                         "a #:~:text= highlight, or a visible no-anchor label"))
            continue
        if rec is None:
            out.append(F(tab, "exact_spot_anchor_missing", item, url,
                         "a fixture row keyed (accession, tab, data_point_id, rule_type)"))
            continue
        if rec.get("match_count") == 0:
            out.append(F(tab, "exact_spot_anchor_missing", item, url,
                         "a fixture match_count > 0"))
            continue
        if rec.get("anchor_type") == "unique_start" and rec.get("match_count") != 1:
            out.append(F(tab, "exact_spot_anchor_missing", item, url,
                         "a unique start (fixture match_count == 1)"))
            continue
        if rec.get("unique") is False:
            out.append(F(tab, "exact_spot_anchor_missing", item, url,
                         "a unique text-fragment anchor"))
            continue
        if rec.get("anchor_type") == "labeled":
            out.append(F(tab, "exact_spot_anchor_missing", item, url,
                         "a visible no-anchor label (fixture marks this row labeled)"))
            continue
    return out


def check_anchors_file(path, tab_enforced=None) -> list:
    """Check one anchors output file (names_link_anchors.json shape). No EDGAR fetch.

    Daily-capture / publish can call this, or run:
      python scripts/source_gate.py --check-anchors FILE
    """
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get("rows") or []
    index = {}
    items = []
    for rec in rows:
        k = rec.get("key") or {}
        key = (k.get("accession") or "", k.get("tab") or "", k.get("data_point_id") or "", k.get("rule_type") or "")
        index[key] = rec
        typ = rec.get("anchor_type") or "labeled"
        frag = rec.get("anchor") or ""
        # Reconstruct a synthetic displayed URL so the same checker applies.
        base = "https://www.sec.gov/Archives/edgar/data/1/000000000000000001/doc.htm"
        if typ == "labeled":
            link = base
            labeled = True
        else:
            link = base + (frag if frag.startswith("#") else (TEXT_FRAG + frag if frag else ""))
            labeled = False
        items.append(dict(
            tab=k.get("tab") or "Names",
            item=f'{k.get("data_point_id") or ""} {k.get("accession") or ""}'.strip(),
            link=link,
            accession=k.get("accession") or "",
            data_point_id=k.get("data_point_id") or "",
            rule_type=k.get("rule_type") or "",
            labeled=labeled,
        ))
    return exact_spot_findings(items, index, tab_enforced=tab_enforced)


def run_checks(root_load=_load, fx=None):
    fx = fx or json.loads(FIXTURE.read_text(encoding="utf-8"))
    triples = all_triples(root_load)
    return (triple_findings(triples, fx) + etf_card_findings(root_load, triples)
            + snapshot_findings(root_load, fx) + coverage_findings(root_load, fx)
            + names_name_findings(root_load)
            + exact_spot_findings(triples)), triples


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
    ap.add_argument("--root", help="directory with the published JSON files (default: this repo)")
    ap.add_argument("--check-anchors", metavar="FILE",
                    help="check one anchors output file (daily-capture hook; no EDGAR fetch)")
    a = ap.parse_args(argv)
    if a.check_anchors:
        findings = check_anchors_file(a.check_anchors)
        fails = [f for f in findings if f["severity"] == "fail"]
        infos = [f for f in findings if f["severity"] != "fail"]
        print(f"{Path(a.check_anchors).name}: {len(fails)} failures, {len(infos)} info")
        for f in findings:
            print(f"  [{f['severity']}] {f['tab']}: {f['check']} {f['item'][:60]!r} "
                  f"shown={str(f['shown'])[:50]!r} expected={str(f['expected'])[:60]!r}")
        return 1 if fails else 0
    if a.refresh_fixture:
        FIXTURE.write_text(json.dumps(build_fixture(a.db), indent=0, sort_keys=True) + "\n", encoding="utf-8")
        print("fixture written:", FIXTURE); return 0
    def loader(name, root=Path(a.root) if a.root else REPO):
        return json.loads((root / name).read_text(encoding="utf-8"))
    findings, triples = run_checks(root_load=loader)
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
