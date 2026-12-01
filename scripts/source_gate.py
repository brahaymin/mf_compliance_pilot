#!/usr/bin/env python3
"""Site-wide source gate: every displayed filing link, date and accession must agree with the v1 MF DB.

Per-tab adapters read the published JSON and emit triples (tab, item, link, date, accession, form, ...).
Checks run against tests/fixtures/source_dates_db.json, a fixture derived read-only from the DB
(mode=ro + PRAGMA query_only=ON) by `--refresh-fixture`. CI has no DB, so it checks the fixture; the
refresh step (and tests when the DB exists) check the fixture against the live DB.

  python scripts/source_gate.py --check            # exit 1 on any failure
  python scripts/source_gate.py --audit-out DIR    # write findings.csv / findings.md (read-only)
  python scripts/source_gate.py --refresh-fixture  # rebuild the fixture from the DB (read-only)
  python scripts/source_gate.py --refresh-fee-index  # latest 485BPOS/497/497K per class, document-matched (read-only)
Failures (severity "fail"): link/accession mismatch, date != DB date, form != DB form, accession not in DB,
mixed filings on one card without a note, a "latest" item from an older year, derived-snapshot mismatch,
coverage counts/date != DB, a banner or accuracy line that hardcodes a score/date or presents the stale
Names Review score / Gate result (score_both_correct) as current, a fee/waiver/cap source link with no
filing date. fee_source_not_current is warn-only (FEE_CURRENCY_SEVERITY = "warn") and does not fail
--check until flipped to "fail". A row labeled in publish/fee_currency_review.json or
publish/fee_currency_review_etf11.json (if present; the shared loader reads both)
is reported as info, not warn, unless the on-page note already covers it; the gate still
runs if a file is absent. fee_review_note_not_shown fails when a Fee Changes or ETF
review label has no matching on-page currency_note that includes the shown filing date.
Every ETF-tab row in publish/fee_currency_review.json and
publish/fee_currency_review_etf11.json must render that note, whether or not
the fee-currency gate still flags the row.
etf_review_unverified_fragment fails when a labeled etf11 review class still has a
#:~:text= filing link.
fee_parser_identical_values and fee_parser_implausible_value are warn-only
(known misread patterns from publish/fixtures/fee_parser_misreads.json).
Severity "info" or
"warn" is audit-only (never fails the gate).
exact_spot_anchor_missing on an enforced tab (a filing link that is an
index/folder/browse-edgar page, has no #:~:text= fragment, has no fixture row,
or has a 0-match or non-unique unique_start anchor, unless it is labeled) is a
failure. Tabs listed in EXACT_SPOT_TABS but not yet enforced emit one counted
"not yet enforced" info line. Current Rules are enforced; historical and Legacy
stay info. After merge-main-in, Fee Changes and ETF exact-spot stay off until
those lanes land.
  python scripts/source_gate.py --check-anchors FILE
      # check one anchors output file (daily-capture hook; no EDGAR fetch)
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
FEE_INDEX = REPO / "tests" / "fixtures" / "fee_filings_index.json"
FEE_REVIEW = REPO / "publish" / "fee_currency_review.json"
FEE_PARSER_MISREADS = REPO / "publish" / "fixtures" / "fee_parser_misreads.json"
# Relative deviation vs the shown expense outside this band is a parser-misread warning,
# as is a parsed/shown ratio above FEE_PARSER_RATIO_LIMIT (more than 3x off).
FEE_PARSER_RATIO_LIMIT = 3.0
FEE_PARSER_BAND = 0.25
FILINGS_ROOT = Path("/workspace/mf_compliance")
CURRENCY_FORMS = ("485BPOS", "497", "497K")
# Unlabeled later filings in current published data are reported as warn until
# a publish go decides whether to update the figures or add a row label.
# Do not flip this to "fail" in this change.
FEE_CURRENCY_SEVERITY = "warn"
CURRENCY_LABEL_RE = re.compile(
    r"later filing has no fee table|later filing|fee update pending|fee-update-pending",
    re.I,
)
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
# Per-tab enforcement. Off tabs stay listed so the tree stays green until each is fixed.
# Fee Changes and ETF display files came from main (live); their exact-spot lanes are separate.
EXACT_SPOT_TABS = {
    "Names": True,
    "Fee Changes": False,
    "ETF": False,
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
        out.append(trip(
            "Names", r["fund_name"], r.get("sec_filing_url"), r.get("filing_date"), r.get("accession"), r.get("form"),
            displayed_name=r.get("fund_name"), name_labeled=has_label, name_class=r.get("name_class"),
            series_id=r.get("series_id"),
        ))
    return out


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



_SCORE_LIT = re.compile(r"\b\d\.\d{2}\b")
_BANNER_DATE = re.compile(
    r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|"
    r"Dec(?:ember)?)\s+\d{1,2}\b|\b\d{4}-\d{2}-\d{2}\b",
    re.I,
)
_JS_COMMENT = re.compile(r"//.*?$|/\*.*?\*/", re.S | re.M)
_ADD_META_REVIEW = re.compile(r"""addMeta\(\s*['"]Review score['"]""", re.I)
_ADD_META_GATE = re.compile(r"""addMeta\(\s*['"]Gate result['"]""", re.I)
_BANNER_TAG = re.compile(r'<p class="site-banner"[^>]*>(.*?)</p>', re.S | re.I)
_ACCURACY_TAG = re.compile(r'<p class="accuracy-status"[^>]*>(.*?)</p>', re.S | re.I)


def _fmt_score(value):
    return f"{value:.2f}" if isinstance(value, (int, float)) else None


def _plain(markup):
    text = re.sub(r"<[^>]+>", " ", markup or "")
    return re.sub(r"\s+", " ", text).strip()


def _load_site_chrome():
    try:
        import site_chrome
    except ImportError:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import site_chrome
    return site_chrome


def banner_findings(root=None, root_load=None):
    """Fail if a page banner or status line shows a stale or hardcoded score/date.

    The shared site-banner may not contain a score or calendar-date literal.
    Names accuracy and the Names hero meta may only present values injected from
    names_policy80.json, and must not show meta.review_score.score_both_correct
    or gate_result as the current Review score / Gate result (the Nov 18 0.90
    banner that PR #31 removed by hand). The Names accuracy HTML must match
    the generator output from the shipped JSON. This does not police fee-note
    month-years on other tabs, and it does not prove the JSON grade is fresh.
    """
    root = Path(root) if root else REPO
    out = []
    review = {}
    names_data = None
    try:
        if root_load is not None:
            names_data = root_load("names_policy80.json")
        else:
            names_data = json.loads((root / "names_policy80.json").read_text(encoding="utf-8"))
        review = (names_data.get("meta") or {}).get("review_score") or {}
    except (OSError, json.JSONDecodeError, KeyError, TypeError):
        review = {}
    stale_score = _fmt_score(review.get("score_both_correct"))
    published_score = _fmt_score(review.get("policy_sentence_score"))

    def add(item, shown, expected="values injected from current names_policy80.json; no hardcoded score/date"):
        out.append(F("Names", "banner_stale", item, shown, expected))

    for path in sorted(root.glob("*.html")):
        raw = path.read_text(encoding="utf-8")
        for banner in _BANNER_TAG.findall(raw):
            text = _plain(banner)
            hit = _SCORE_LIT.search(text) or _BANNER_DATE.search(text)
            if hit:
                add(f"{path.name} site-banner", text)
        for acc in _ACCURACY_TAG.findall(raw):
            text = _plain(acc)
            low = text.lower()
            if "review score" in low or "gate result" in low:
                add(f"{path.name} accuracy-status", text)
            elif stale_score and stale_score != published_score and stale_score in text:
                add(f"{path.name} accuracy-status", text,
                    f"do not present score_both_correct ({stale_score}) as current")
        if path.name == "index.html":
            blocks = _ACCURACY_TAG.findall(raw)
            if blocks:
                try:
                    expected = _load_site_chrome().names_accuracy(root / "names_policy80.json")
                except Exception as exc:  # noqa: BLE001 — surface a missing/invalid score as a gate fail
                    add("index.html accuracy-status", f"generator error: {exc}",
                        "meta.review_score.score_both_correct and policy_sentence_score present")
                else:
                    shown = _plain(blocks[0])
                    if shown != expected:
                        add("index.html accuracy-status", shown, expected)

    js_path = root / "names.js"
    if js_path.is_file():
        js = _JS_COMMENT.sub("", js_path.read_text(encoding="utf-8"))
        if _ADD_META_REVIEW.search(js) or _ADD_META_GATE.search(js):
            snippet = "addMeta(Review score / Gate result) in names.js"
            if _ADD_META_REVIEW.search(js):
                snippet = _ADD_META_REVIEW.search(js).group(0)
            elif _ADD_META_GATE.search(js):
                snippet = _ADD_META_GATE.search(js).group(0)
            add("names.js", snippet,
                "Accuracy wording from current data; do not addMeta Review score or Gate result")
    return out


def _currency_labeled(*parts):
    return bool(CURRENCY_LABEL_RE.search(" ".join(p for p in parts if p)))


def _displayed_fee(c):
    """True when the row shows a fee, waiver, or expense cap figure."""
    return (
        c.get("expense_total") is not None
        or c.get("expense_net") is not None
        or c.get("expense_net_cap") is not None
        or c.get("fee_basis") == "cap"
        or c.get("waiver_amount") is not None
    )


def _later_than(latest, accession, date):
    """Return the index record if it is a newer 485BPOS/497/497K than accession/date."""
    if not latest or not accession or not date:
        return None
    if latest.get("accession") == accession:
        return None
    if (latest.get("date") or "", latest.get("accession") or "") > (date, accession):
        return latest
    return None


def _latest_from_index(index, series_id=None, class_id=None):
    if not index:
        return None
    if class_id and (index.get("by_class") or {}).get(class_id):
        return index["by_class"][class_id]
    if series_id and (index.get("by_series") or {}).get(series_id):
        return index["by_series"][series_id]
    return None


def load_fee_index(path=None):
    p = Path(path) if path else FEE_INDEX
    if not p.is_file():
        return {"by_class": {}, "by_series": {}, "forms": list(CURRENCY_FORMS)}
    return json.loads(p.read_text(encoding="utf-8"))


def _strip_series_header(raw):
    """Drop the SEC cover series/class contract list so header IDs are not matches."""
    return re.sub(
        r"(?is)<SERIES-AND-CLASSES-CONTRACTS>.*?</SERIES-AND-CLASSES-CONTRACTS>",
        " ",
        raw or "",
    )


_FEE_TABLE_MARK = re.compile(
    r"(?is)(?:Annual\s+Fund\s+Operating\s+Expenses|Fees\s+and\s+Expenses(?:\s+of\s+the\s+Fund)?"
    r"|Shareholder\s+Fees|Total\s+Annual\s+Fund\s+Operating\s+Expenses)"
)


def fee_table_region(raw):
    """Return the document's fee-table HTML, or None if no fee table is present.

    Looks only at the body (cover series/class list removed). The span runs from
    the first fee-table heading to the last heading plus a window that covers
    the table body and nearby XBRL contextRef values.
    """
    body = _strip_series_header(raw or "")
    marks = list(_FEE_TABLE_MARK.finditer(body))
    if not marks:
        return None
    start = marks[0].start()
    tbl = body.rfind("<table", max(0, start - 20000), start)
    if tbl != -1:
        start = tbl
    end = min(len(body), marks[-1].end() + 80000)
    return body[start:end]


def _load_local_filing(local_path, filings_root=None):
    """Read a stored filing. Never fetches EDGAR. Missing files return None."""
    import gzip
    import os
    if not local_path:
        return None
    root = Path(filings_root) if filings_root else FILINGS_ROOT
    fp = local_path if str(local_path).startswith("/") else str(root / local_path)
    if not os.path.exists(fp):
        return None
    opener = gzip.open if fp.endswith(".gz") else open
    with opener(fp, "rb") as fh:
        data = fh.read()
    if len(data) > 12_000_000:
        data = data[:12_000_000]
    return data.decode("utf-8", errors="replace")


def filing_mentions_class(raw, class_id=None, series_id=None, tickers=None):
    """True if the class/series ID or a ticker appears in the document's fee table.

    A filing with no fee table does not count for any class. IDs are matched in
    the fee-table HTML (so XBRL contextRef values count); tickers are matched as
    whole words in the visible text of that same region.
    """
    region = fee_table_region(raw)
    if not region:
        return False
    if class_id and class_id in region:
        return True
    if series_id and series_id in region:
        return True
    if tickers:
        from html import unescape
        vis = unescape(re.sub(r"<[^>]+>", " ", region))
        for ticker in tickers:
            if ticker and re.search(r"\b" + re.escape(str(ticker)) + r"\b", vis):
                return True
    return False


def load_fee_currency_review(path=None):
    """Load publish/fee_currency_review.json if present. Missing file → no labels.

    Shared implementation: scripts/fee_currency_review.py (also used by the exporter).
    """
    import fee_currency_review as fee_review

    # path=None loads both review files via the shared loader.
    return fee_review.load_fee_currency_review(path)


def _review_index(rows):
    """Key labels on class_id + newer_accession + tab + field, as specified."""
    out = {}
    for r in rows or []:
        key = (r.get("class_id") or None, r.get("newer_accession"), r.get("tab"), r.get("field"))
        out.setdefault(key, []).append(r)
    return out


def _review_row_ok(r, tab):
    if not (r.get("label") or r.get("result") in ("a", "b", "c")):
        return False
    if r.get("tab") and tab and r["tab"] != tab:
        return False
    return True


def _review_for(index, tab, class_id, field, newer_accession):
    """Find a labeled review row. Prefer an exact key, then class_id + tab."""
    index = index or {}
    keys = []
    for t in (tab, None):
        for f in (field, None):
            key = (class_id or None, newer_accession, t, f)
            if key not in keys:
                keys.append(key)
    for key in keys:
        for r in index.get(key) or []:
            if _review_row_ok(r, tab):
                return r
    if class_id:
        for key, rows in index.items():
            if key[0] != class_id:
                continue
            for r in rows:
                if _review_row_ok(r, tab):
                    return r
    return None


def build_fee_filings_index(db_path=None, root_load=_load, filings_root=None):
    """Latest 485BPOS/497/497K per series and class for published Fee Changes and ETF rows.

    Read-only (mode=ro, PRAGMA query_only=ON). Candidate filings still come from
    filing_classes and the funds→filings join, but a filing counts for a class
    or series only when that class or series ID, or one of its tickers, appears
    in the stored document's fee table. Uses cached local_path files only (no
    EDGAR). Only identifiers that appear in the published JSON, plus share
    classes of those series, are queried.
    """
    import os
    from collections import defaultdict

    path = Path(db_path or DB_DEFAULT)
    fees = root_load("fee_changes.json")
    etf = root_load("etf_lineage.json")
    series_ids = sorted({r["series_id"] for r in fees["rows"] if r.get("series_id")}
                        | {r["series_id"] for r in etf["rows"] if r.get("series_id")})
    class_ids = {c["class_id"] for r in etf["rows"] for c in r.get("classes") or [] if c.get("class_id")}
    tickers_by_class = {}
    tickers_by_series = defaultdict(set)
    for r in fees["rows"]:
        if r.get("series_id") and r.get("ticker"):
            tickers_by_series[r["series_id"]].add(r["ticker"])
    for r in etf["rows"]:
        sid = r.get("series_id")
        for c in r.get("classes") or []:
            if c.get("class_id") and c.get("ticker"):
                tickers_by_class[c["class_id"]] = c["ticker"]
                if sid:
                    tickers_by_series[sid].add(c["ticker"])
    con = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    try:
        if series_ids:
            ph = ",".join("?" * len(series_ids))
            for sid, cid, ticker in con.execute(
                f"""SELECT fu.series_id, sc.class_contract_id, sc.ticker
                    FROM funds fu
                    JOIN share_classes sc ON sc.fund_id = fu.fund_id
                    WHERE fu.series_id IN ({ph})""",
                series_ids,
            ):
                if cid:
                    class_ids.add(cid)
                    if ticker:
                        tickers_by_class.setdefault(cid, ticker)
                        if sid:
                            tickers_by_series[sid].add(ticker)
        class_cands, series_cands = defaultdict(list), defaultdict(list)
        paths = {}

        def add_cand(sid, cid, acc, date, form, local_path):
            rec = {"accession": acc, "date": date, "form": form}
            if sid:
                rec["series_id"] = sid
            if cid:
                rec["class_id"] = cid
            if local_path:
                paths[acc] = local_path
            if cid:
                class_cands[cid].append(rec)
            if sid:
                series_cands[sid].append(rec)

        cids = sorted(class_ids)
        for i in range(0, len(cids), 200):
            chunk = cids[i:i + 200]
            ph = ",".join("?" * len(chunk))
            q = f"""
                SELECT fc.series_id, fc.class_contract_id, f.accession, f.filing_date, f.form_type, f.local_path
                FROM filing_classes fc
                JOIN filings f ON f.filing_id = fc.filing_id
                WHERE fc.class_contract_id IN ({ph})
                  AND f.form_type IN ({",".join("?" * len(CURRENCY_FORMS))})
                  AND f.accession IS NOT NULL AND f.filing_date IS NOT NULL
            """
            for sid, cid, acc, date, form, local_path in con.execute(q, (*chunk, *CURRENCY_FORMS)):
                add_cand(sid, cid, acc, date, form, local_path)
        if series_ids:
            ph = ",".join("?" * len(series_ids))
            q = f"""
                SELECT fu.series_id, sc.class_contract_id, f.accession, f.filing_date, f.form_type, f.local_path
                FROM funds fu
                JOIN filings f ON f.fund_id = fu.fund_id
                LEFT JOIN share_classes sc ON sc.class_id = f.class_id
                WHERE fu.series_id IN ({ph})
                  AND f.form_type IN ({",".join("?" * len(CURRENCY_FORMS))})
                  AND f.accession IS NOT NULL AND f.filing_date IS NOT NULL
            """
            for sid, cid, acc, date, form, local_path in con.execute(q, (*series_ids, *CURRENCY_FORMS)):
                add_cand(sid, cid, acc, date, form, local_path)
    finally:
        con.close()

    regions = {}

    def region_for(acc):
        if acc in regions:
            return regions[acc]
        raw = _load_local_filing(paths.get(acc), filings_root)
        regions[acc] = fee_table_region(raw) if raw else None
        # Store a flag: None means no file or no table. Keep raw only if needed
        # for mention checks — mention uses region, so store region (or False).
        return regions[acc]

    def mentions(rec, cid=None, sid=None, tickers=None):
        region = region_for(rec["accession"])
        if not region:
            return False
        # Reuse filing_mentions_class on the already-sliced region by wrapping
        # it as if it were a whole document that already is the fee table.
        return filing_mentions_class(region, class_id=cid, series_id=sid, tickers=tickers)

    def latest_of(cands, cid=None, sid=None, tickers=None):
        seen = set()
        ordered = sorted(cands, key=lambda r: (r.get("date") or "", r.get("accession") or ""), reverse=True)
        for rec in ordered:
            acc = rec.get("accession")
            if acc in seen:
                continue
            seen.add(acc)
            if mentions(rec, cid=cid, sid=sid, tickers=tickers):
                out = {"accession": rec["accession"], "date": rec["date"], "form": rec["form"]}
                if rec.get("series_id"):
                    out["series_id"] = rec["series_id"]
                if rec.get("class_id"):
                    out["class_id"] = rec["class_id"]
                return out
        return None

    sys.stderr.write(
        f"fee index: {len(class_cands)} classes, {len(series_cands)} series, "
        f"{len(paths)} stored accessions to consider\n"
    )
    sys.stderr.flush()
    by_class, by_series = {}, {}
    for cid, cands in class_cands.items():
        sid = next((c.get("series_id") for c in cands if c.get("series_id")), None)
        ticks = [t for t in (tickers_by_class.get(cid),) if t]
        picked = latest_of(cands, cid=cid, sid=sid, tickers=ticks)
        if picked:
            by_class[cid] = picked
    for sid, cands in series_cands.items():
        ticks = sorted(tickers_by_series.get(sid) or [])
        picked = latest_of(cands, cid=None, sid=sid, tickers=ticks)
        if picked:
            by_series[sid] = picked
    sys.stderr.write(
        f"fee index: kept {len(by_class)} classes, {len(by_series)} series; "
        f"opened {len(regions)} documents\n"
    )
    sys.stderr.flush()
    return {
        "forms": list(CURRENCY_FORMS),
        "match": "fee_table",
        "by_class": dict(sorted(by_class.items())),
        "by_series": dict(sorted(by_series.items())),
    }


def fee_currency_findings(root_load=_load, index=None, severity=None, review=None):
    """Flag a displayed fee/waiver/cap sourced from a filing that a newer stored filing replaces.

    A later 485BPOS/497/497K for the same class (or series, when no class id is
    on the row) in the stored filings index is a hit, unless the row is
    explicitly labeled on the page (for example 'later filing has no fee table'
    or a fee-update-pending note) or in the shared review loader (Fee Changes
    and ETF etf11 files). A labeled review row is info, not warn. The review
    files are optional. Fee
    Changes are checked on the 'new' side only; the prior figure is historical
    by design. Dimensional rows are included.
    """
    index = index if index is not None else load_fee_index()
    if review is None:
        review_rows = load_fee_currency_review()
    elif isinstance(review, (str, Path)):
        review_rows = load_fee_currency_review(review)
    else:
        review_rows = review
    labels = _review_index(review_rows)
    sev = severity or FEE_CURRENCY_SEVERITY
    out = []

    def hit(tab, item, shown, expected, class_id, field, latest, page_labeled):
        reviewed = _review_for(labels, tab, class_id, field, (latest or {}).get("accession"))
        this_sev = "info" if reviewed else sev
        if reviewed and reviewed.get("label"):
            expected = f"{expected}; review: {reviewed['label']}"
        out.append(F(tab, "fee_source_not_current", item, shown, expected, this_sev))
        return reviewed

    for r in root_load("fee_changes.json")["rows"]:
        acc, date = r.get("filing_accession_new"), r.get("filing_date_new")
        latest = _later_than(_latest_from_index(index, r.get("series_id"), r.get("class_id")), acc, date)
        label = " ".join(filter(None, [r.get("note"), r.get("currency_note"), r.get("field_label")]))
        if latest and not _currency_labeled(label):
            item = f'{r.get("fund_name")} {r.get("field")} (new) {r.get("series_id")}'
            shown = f'{acc} {date} {r.get("form_new") or ""}'.strip()
            expected = (
                f'current filing, or a label; later {latest["form"]} {latest["accession"]} '
                f'filed {latest["date"]} is in the stored index'
            )
            hit("Fee Changes", item, shown, expected, r.get("class_id"), r.get("field"), latest, True)

    for r in root_load("etf_lineage.json")["rows"]:
        for c in r.get("classes") or []:
            if not _displayed_fee(c):
                continue
            acc, date = c.get("accession"), c.get("filing_date")
            latest = _later_than(
                _latest_from_index(index, r.get("series_id"), c.get("class_id")), acc, date
            )
            if latest and not _currency_labeled(
                c.get("fee_pending_note"), c.get("reason"), r.get("filing_note"), c.get("fee_label"),
                c.get("currency_note"), c.get("note"), c.get("fee_not_current_note"), c.get("link_label"),
            ):
                item = f'{r.get("fund_name")} / {c.get("ticker") or c.get("name")} {c.get("class_id") or ""}'.strip()
                shown = f'{acc} {date} {c.get("form") or ""}'.strip()
                expected = (
                    f'current filing, or a label; later {latest["form"]} {latest["accession"]} '
                    f'filed {latest["date"]} is in the stored index'
                )
                hit("ETF", item, shown, expected, c.get("class_id"), c.get("field"), latest, True)
    return out


def fee_source_date_findings(root_load=_load):
    """Fail when a fee or prospectus source link is shown without its filing date."""
    out = []

    def miss(tab, item, shown):
        out.append(F(tab, "fee_source_date_not_shown", item, shown,
                     "filing date next to the source link"))

    for r in root_load("fee_changes.json")["rows"]:
        for side, label in (("new", "New fee appeared in"), ("prior", "Compared against prior")):
            link = r.get(f"filing_url_{side}") or r.get(f"doc_url_{side}")
            date = r.get(f"filing_date_{side}")
            acc = r.get(f"filing_accession_{side}")
            if link and not date:
                miss("Fee Changes",
                     f'{r.get("fund_name")} {r.get("field")} ({side}) {label}',
                     acc or link)

    for r in root_load("etf_lineage.json")["rows"]:
        f = r.get("filing") or {}
        if f.get("url") and not f.get("date"):
            miss("ETF", f'{r.get("fund_name")} prospectus', f.get("accession") or f.get("url"))
        for c in r.get("classes") or []:
            if (c.get("filing_url") or c.get("index_url")) and not c.get("filing_date"):
                miss("ETF",
                     f'{r.get("fund_name")} / {c.get("ticker") or c.get("name")} fee source',
                     c.get("accession") or c.get("filing_url") or c.get("index_url"))
    return out


def fee_review_note_findings(root_load=_load, review=None, root=None):
    """Fail when a labeled Fee Changes review row does not display its note.

    The review file is optional: a missing file is a no-op. A labeled row must
    have a matching published Fee Changes row whose currency_note or note
    includes the reviewed 'no fee table' (or other) label language and the
    shown filing date. fees.js must render currency_note when the repo copy
    is being checked and any Fee Changes review labels are present.
    """
    import fee_currency_review as fee_review

    if review is None:
        review_rows = load_fee_currency_review()
    elif isinstance(review, (str, Path)):
        review_rows = load_fee_currency_review(review)
    else:
        review_rows = list(review or [])
    labeled = [
        r for r in review_rows
        if (r.get("tab") or "Fee Changes") == "Fee Changes"
        and (r.get("label") or r.get("result") in ("a", "b", "c"))
    ]
    out = []
    if not labeled:
        return out
    fee_rows = (root_load("fee_changes.json") or {}).get("rows") or []
    root = Path(root) if root else REPO
    js_path = root / "fees.js"
    if js_path.is_file():
        js = js_path.read_text(encoding="utf-8")
        if "currency_note" not in js:
            out.append(F(
                "Fee Changes", "fee_review_note_not_shown", "fees.js",
                "currency_note not rendered",
                "fees.js must render each row's currency_note or note",
            ))
    for rev in labeled:
        matches = [r for r in fee_rows if fee_review.fee_changes_row_matches_review(r, rev)]
        item = (
            f'{(rev.get("ticker") or rev.get("series_id") or "")} '
            f'{rev.get("field") or ""} {rev.get("shown_accession") or ""}'
        ).strip()
        shown_date = None
        if matches:
            shown_date = matches[0].get("filing_date_new") or rev.get("shown_date")
        else:
            shown_date = rev.get("shown_date")
        expected_note = fee_review.display_note(rev, shown_date)
        if not matches:
            out.append(F(
                "Fee Changes", "fee_review_note_not_shown", item,
                "no matching published row",
                f"published Fee Changes row displaying: {expected_note}",
            ))
            continue
        for r in matches:
            displayed = " ".join(filter(None, [r.get("note"), r.get("currency_note")]))
            date = r.get("filing_date_new") or rev.get("shown_date")
            ok = bool(displayed) and (not date or date in displayed)
            if expected_note and "no fee table" in expected_note.lower():
                ok = ok and "no fee table" in displayed.lower()
            elif expected_note:
                # Confirmed / other labels: require a substantial overlap with the review label.
                label = (rev.get("label") or "").strip()
                ok = ok and (label[:40].lower() in displayed.lower() if label else True)
            if not ok:
                out.append(F(
                    "Fee Changes", "fee_review_note_not_shown",
                    f'{r.get("fund_name")} {r.get("ticker") or ""} {r.get("field")}'.strip(),
                    displayed or "(no note)",
                    expected_note or "currency_note including the shown filing date",
                ))
    return out


def etf_fee_review_note_findings(root_load=_load, review=None, root=None):
    """Fail when a labeled ETF review row does not display its note, or still
    has an unverified text-fragment link.

    The etf11 review file is optional: a missing file is a no-op. A labeled
    ETF row must have a matching published class whose currency_note includes
    the shown filing date (the fee source date). etf.js must render
    currency_note, index_url, and link_label. Filing links on this batch must
    not contain #:~:text=.
    """
    import fee_currency_review as fee_review

    if review is None:
        labeled = fee_review.load_etf_fee_currency_review()
    elif isinstance(review, (str, Path)):
        labeled = [
            r for r in load_fee_currency_review(review)
            if (r.get("tab") or "ETF") == "ETF"
            and (r.get("label") or r.get("result") in ("a", "b", "c"))
        ]
    else:
        labeled = [
            r for r in (review or [])
            if (r.get("tab") or "ETF") == "ETF"
            and (r.get("label") or r.get("result") in ("a", "b", "c"))
        ]
    out = []
    if not labeled:
        return out
    etf = root_load("etf_lineage.json") or {}
    root = Path(root) if root else REPO
    js_path = root / "etf.js"
    if js_path.is_file():
        js = js_path.read_text(encoding="utf-8")
        for token, why in (
            ("currency_note", "etf.js must render each class currency_note"),
            ("index_url", "etf.js must render the EDGAR index link"),
            ("link_label", "etf.js must render the landing-pending reason"),
            ("fee-date", "etf.js must show the filing date next to each link"),
        ):
            if token not in js:
                out.append(F(
                    "ETF", "fee_review_note_not_shown", "etf.js",
                    f"{token} not rendered", why,
                ))
    source_year = (etf.get("meta") or {}).get("source_year")
    for rev in labeled:
        matches = []
        for r in etf.get("rows") or []:
            for c in r.get("classes") or []:
                if fee_review.etf_class_matches_review(r, c, rev):
                    matches.append((r, c))
        item = (rev.get("ticker") or rev.get("class_id") or rev.get("series_id") or "").strip()
        if not matches:
            out.append(F(
                "ETF", "fee_review_note_not_shown", item,
                "no matching published class",
                "published ETF class displaying the review note",
            ))
            continue
        for r, c in matches:
            displayed = " ".join(filter(None, [c.get("note"), c.get("currency_note")]))
            shown_date = fee_review._shown_date_for_display(rev, c, rev.get("result") == "c")
            expected_note = fee_review.display_note(rev, shown_date)
            date = shown_date or c.get("filing_date") or rev.get("shown_date")
            ok = bool(displayed) and (not date or date in displayed)
            if expected_note and "no fee table" in expected_note.lower():
                ok = ok and "no fee table" in displayed.lower()
            elif expected_note:
                label = (rev.get("label") or "").strip()
                ok = ok and (label[:40].lower() in displayed.lower() if label else True)
            if not ok:
                out.append(F(
                    "ETF", "fee_review_note_not_shown",
                    f'{r.get("fund_name")} {c.get("ticker") or c.get("class_id") or ""}'.strip(),
                    displayed or "(no note)",
                    expected_note or "currency_note including the shown filing date",
                ))
            for url, kind in ((c.get("filing_url"), "filing_url"), (c.get("index_url"), "index_url"),
                              ((r.get("filing") or {}).get("url"), "prospectus")):
                if url and "#:~:text=" in str(url):
                    out.append(F(
                        "ETF", "etf_review_unverified_fragment",
                        f'{r.get("fund_name")} {c.get("ticker") or c.get("class_id") or ""} {kind}'.strip(),
                        url,
                        "plain document + EDGAR index; no #:~:text= fragment",
                    ))
            if (c.get("link_label") or "") != fee_review.LANDING_PENDING_REASON:
                out.append(F(
                    "ETF", "etf_review_unverified_fragment",
                    f'{r.get("fund_name")} {c.get("ticker") or c.get("class_id") or ""}'.strip(),
                    c.get("link_label") or "(no link_label)",
                    fee_review.LANDING_PENDING_REASON,
                ))
            if not c.get("index_url"):
                out.append(F(
                    "ETF", "fee_review_note_not_shown",
                    f'{r.get("fund_name")} {c.get("ticker") or c.get("class_id") or ""}'.strip(),
                    "no index_url",
                    "EDGAR index link next to the filing document",
                ))
            if source_year and c.get("filing_date") and c["filing_date"][:4].isdigit():
                if int(c["filing_date"][:4]) < int(source_year) and not c.get("fee_not_current_note"):
                    out.append(F(
                        "ETF", "fee_review_note_not_shown",
                        f'{r.get("fund_name")} {c.get("ticker") or c.get("class_id") or ""}'.strip(),
                        c.get("filing_date"),
                        "fee_not_current_note when the fee source is from a different year",
                    ))
    return out


def etf_all_review_note_findings(root_load=_load, review=None, root=None):
    """Fail when any ETF review row in either review file has no on-page note.

    etf11-specific link-label and fragment checks stay in
    etf_fee_review_note_findings and are not applied here. A missing review
    file is a no-op. Rows are de-duplicated by class_id with etf11 first, so
    a later #42 review of the same class does not require a second note text.
    """
    import fee_currency_review as fee_review

    if review is None:
        labeled = [
            r for r in fee_review.load_all_etf_review_rows()
            if r.get("label") or r.get("result") in ("a", "b", "c")
        ]
    elif isinstance(review, (str, Path)):
        labeled = [
            r for r in fee_review.load_all_etf_review_rows(review)
            if r.get("label") or r.get("result") in ("a", "b", "c")
        ]
    else:
        labeled = [
            r for r in (review or [])
            if (r.get("tab") or "ETF") == "ETF"
            and (r.get("label") or r.get("result") in ("a", "b", "c"))
        ]
    out = []
    if not labeled:
        return out
    etf = root_load("etf_lineage.json") or {}
    for rev in labeled:
        matches = []
        for r in etf.get("rows") or []:
            for c in r.get("classes") or []:
                if fee_review.etf_class_matches_review(r, c, rev):
                    matches.append((r, c))
        item = (rev.get("ticker") or rev.get("class_id") or rev.get("series_id") or "").strip()
        fallback_date = rev.get("shown_date") or (
            fee_review.parse_shown(rev.get("shown")).get("shown_date") if rev.get("shown") else None
        )
        if not matches:
            out.append(F(
                "ETF", "fee_review_note_not_shown", item,
                "no matching published class",
                fee_review.display_note(rev, fallback_date) or "published ETF class displaying the review note",
            ))
            continue
        for r, c in matches:
            displayed = " ".join(filter(None, [c.get("note"), c.get("currency_note")]))
            date = fee_review._shown_date_for_display(rev, c, rev.get("result") == "c")
            expected_note = fee_review.display_note(rev, date)
            ok = bool(displayed) and (not date or date in displayed)
            if expected_note and "no fee table" in expected_note.lower():
                ok = ok and "no fee table" in displayed.lower()
            elif expected_note:
                label = (rev.get("label") or "").strip()
                ok = ok and (label[:40].lower() in displayed.lower() if label else True)
            if not ok:
                out.append(F(
                    "ETF", "fee_review_note_not_shown",
                    f'{r.get("fund_name")} {c.get("ticker") or c.get("class_id") or ""}'.strip(),
                    displayed or "(no note)",
                    expected_note or "currency_note including the shown filing date",
                ))
    return out


def load_fee_parser_misreads(path=None):
    """Load publish/fixtures/fee_parser_misreads.json if present. Missing file → []."""
    p = Path(path) if path else FEE_PARSER_MISREADS
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if isinstance(data, dict):
        return list(data.get("cases") or [])
    if isinstance(data, list):
        return data
    return []


def _fee_num(value):
    try:
        if value is None or value is False:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _parsed_fee_tuple(case):
    """Comparable parsed fee vector (total, net) for identical-value checks."""
    return (
        _fee_num(case.get("parsed_total") if "parsed_total" in case else case.get("parsed")),
        _fee_num(case.get("parsed_net")),
    )


def _more_than_3x_off(shown, parsed):
    if shown is None or parsed is None:
        return False
    if shown == 0:
        return parsed != 0
    lo, hi = (shown, parsed) if abs(shown) <= abs(parsed) else (parsed, shown)
    if lo == 0:
        return hi != 0
    return abs(hi) / abs(lo) > FEE_PARSER_RATIO_LIMIT


def _outside_plausibility_band(shown, parsed, band=None):
    """True when the parsed expense is more than `band` away from the shown value."""
    if shown is None or parsed is None:
        return False
    band = FEE_PARSER_BAND if band is None else band
    if shown == 0:
        return parsed != 0
    return abs(parsed - shown) > abs(shown) * band


def fee_parser_misread_findings(cases=None, path=None, severity="warn"):
    """Warn on two known fee-parser failure patterns.

    1. Two or more different classes in one document parse to identical fee values.
    2. A parsed value is more than 3x off the shown value, or outside a ±25%
       plausibility band around the shown value.

    The review fixture is optional; a missing file is a no-op. Severity is warn
    and does not fail --check.
    """
    if cases is None:
        cases = load_fee_parser_misreads(path)
    out = []
    by_doc = {}
    for c in cases or []:
        acc = c.get("accession")
        if acc:
            by_doc.setdefault(acc, []).append(c)

    flagged = set()

    def item(c):
        return f'{c.get("class") or c.get("ticker") or ""} {c.get("accession") or ""}'.strip()

    def mark(c, check, shown, expected):
        key = (check, c.get("class"), c.get("accession"))
        if key in flagged:
            return
        flagged.add(key)
        out.append(F("ETF", check, item(c), shown, expected, severity))

    for acc, group in by_doc.items():
        buckets = {}
        for c in group:
            cid = c.get("class") or c.get("ticker") or c.get("class_id")
            parsed = _parsed_fee_tuple(c)
            if cid is None or all(v is None for v in parsed):
                continue
            buckets.setdefault(parsed, set()).add(cid)
        identical_classes = set()
        for parsed, classes in buckets.items():
            if len(classes) >= 2:
                identical_classes |= classes
        if identical_classes:
            for c in group:
                cid = c.get("class") or c.get("ticker") or c.get("class_id")
                if cid in identical_classes:
                    parsed = _parsed_fee_tuple(c)
                    mark(
                        c,
                        "fee_parser_identical_values",
                        f"parsed total/net={parsed[0]}/{parsed[1]} for {cid}",
                        "different classes in one document must not parse to identical fee values",
                    )

    for c in cases or []:
        shown = _fee_num(c.get("shown_total") if "shown_total" in c else c.get("shown"))
        parsed = _fee_num(c.get("parsed_total") if "parsed_total" in c else c.get("parsed"))
        if shown is None or parsed is None:
            continue
        ratio_hit = _more_than_3x_off(shown, parsed)
        band_hit = _outside_plausibility_band(shown, parsed)
        if ratio_hit or band_hit:
            why = "more than 3x off the shown value" if ratio_hit else (
                f"outside the ±{int(FEE_PARSER_BAND * 100)}% plausibility band around the shown value"
            )
            mark(
                c,
                "fee_parser_implausible_value",
                f"shown={shown} parsed={parsed}",
                why,
            )
    return out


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


def rules_locator_code_findings(root=None):
    """Fail when the Rules fixture stamp does not match the current locator code.

    Cheap metadata check: it does not re-run the locator. Hooked from main()
    rather than run_checks() so stubbed unit tests are unaffected.
    """
    import anchors
    root = Path(root) if root else REPO
    path = root / "tests" / "fixtures" / "rules_current_link_anchors.json"
    if not path.is_file():
        return [F("Rules", "locator_code_head_stale", "rules_current_link_anchors.json",
                  "missing", "fixture present with a locator_code_head stamp")]
    data = json.loads(path.read_text(encoding="utf-8"))
    current = anchors.locator_code_stamp(root)
    recorded = {
        "locator_code_head": data.get("locator_code_head"),
        "locator_code_sha256": data.get("locator_code_sha256"),
    }
    expected = {
        "locator_code_head": current["locator_code_head"],
        "locator_code_sha256": current["locator_code_sha256"],
    }
    if recorded != expected:
        return [F("Rules", "locator_code_head_stale", "rules_current_link_anchors.json",
                  recorded, expected)]
    return []


def run_checks(root_load=_load, fx=None, root=None, fee_index=None, review=None):
    fx = fx or json.loads(FIXTURE.read_text(encoding="utf-8"))
    triples = all_triples(root_load)
    root = Path(root) if root else REPO
    return (triple_findings(triples, fx) + etf_card_findings(root_load, triples)
            + snapshot_findings(root_load, fx) + coverage_findings(root_load, fx)
            + names_name_findings(root_load) + banner_findings(root, root_load)
            + fee_currency_findings(root_load, fee_index, review=review)
            + fee_source_date_findings(root_load)
            + fee_review_note_findings(root_load, review=review, root=root)
            + etf_fee_review_note_findings(root_load, review=review, root=root)
            + etf_all_review_note_findings(root_load, review=review, root=root)
            + fee_parser_misread_findings()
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
    ap.add_argument("--refresh-fee-index", action="store_true",
                    help="rebuild tests/fixtures/fee_filings_index.json from stored docs (read-only)")
    ap.add_argument("--verify-db", action="store_true", help="also check the fixture against the live DB (read-only)")
    ap.add_argument("--db", default=str(DB_DEFAULT))
    ap.add_argument("--root", help="directory with the published JSON files (default: this repo)")
    ap.add_argument("--review-file", help="optional fee_currency_review.json; ignored if absent")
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
    if a.refresh_fee_index:
        root = Path(a.root) if a.root else REPO
        def loader(name, root=root):
            return json.loads((root / name).read_text(encoding="utf-8"))
        idx = build_fee_filings_index(a.db, loader)
        FEE_INDEX.write_text(json.dumps(idx, indent=0, sort_keys=True) + "\n", encoding="utf-8")
        print("fee index written:", FEE_INDEX,
              "classes:", len(idx.get("by_class") or {}),
              "series:", len(idx.get("by_series") or {}))
        return 0
    root = Path(a.root) if a.root else REPO
    def loader(name, root=root):
        return json.loads((root / name).read_text(encoding="utf-8"))
    findings, triples = run_checks(root_load=loader, root=root, review=a.review_file)
    findings += rules_locator_code_findings(root)
    if a.verify_db:
        findings += fixture_vs_db_findings(json.loads(FIXTURE.read_text(encoding="utf-8")), a.db)
    if a.audit_out:
        write_audit(findings, triples, a.audit_out)
    fails = [f for f in findings if f["severity"] == "fail"]
    warns = [f for f in findings if f["severity"] == "warn"]
    by = {}
    for f in findings:
        by.setdefault((f["tab"], f["check"], f["severity"]), []).append(f)
    print(f"{len(triples)} displayed (item, link, date, accession) triples; {len(fails)} failures, {len(warns)} warn, {len(findings) - len(fails) - len(warns)} info")
    for (tab, chk, sev), v in sorted(by.items()):
        print(f"  [{sev}] {tab}: {chk} x{len(v)} e.g. {v[0]['item'][:60]!r} shown={str(v[0]['shown'])[:50]!r} expected={str(v[0]['expected'])[:60]!r}")
    return 1 if (a.check and fails) else 0


if __name__ == "__main__":
    sys.exit(main())
