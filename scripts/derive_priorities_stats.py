#!/usr/bin/env python3
"""Derive priorities_demo_stats.json from the public structured_rules_sample.json.

The Priorities tab illustrations are computed only from the already-screened
sample (counts and public filing identifiers). This script does not open the
database or pull new EDGAR data.

Usage:
  python3 scripts/derive_priorities_stats.py \
    --sample structured_rules_sample.json \
    --out priorities_demo_stats.json
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

# Phrase detectors used for the Appendix I / householding illustrations.
# Counts are over current rows; text is description + condition + snippet.
HOUSEHOLD_PHRASES = {
    "household": re.compile(r"household", re.I),
    "spouse": re.compile(r"\bspouse", re.I),
    "child / children": re.compile(r"\bchildren\b|\bchild\b", re.I),
    "401(k)": re.compile(r"401\s*\(\s*k\s*\)", re.I),
    "529": re.compile(r"\b529\b", re.I),
    "IRA": re.compile(r"\bIRAs?\b", re.I),
    "trust": re.compile(r"\btrusts?\b", re.I),
    "multi-broker / other broker": re.compile(
        r"multi[-\s]?broker|other broker|another broker|multiple broker", re.I
    ),
}

REINSTAT = re.compile(r"reinstat", re.I)
EXCHANGE = re.compile(r"\bexchange", re.I)
NAV_TRANSFER = re.compile(r"NAV\s+transfer", re.I)
CHARITY = re.compile(r"charit", re.I)
THIRTEEN_MONTH = re.compile(r"13\s*[- ]?month", re.I)
DAY_WINDOW = re.compile(r"(\d+)\s*(?:calendar\s+)?days|\b(\d+)\s*-\s*day", re.I)

# sample_meta fields copied from the structured sample so the source gate
# can confirm Priorities and Rules share one snapshot.
META_COPY = (
    "snapshot_date_america_chicago",
    "schema",
    "sample_entry_count",
    "status_counts",
    "fund_families_in_sample",
    "distinct_tickers_in_sample",
    "selection_note",
    "coverage_note",
)


def blob(rule, keys=("description", "condition_text", "source_snippet")):
    return " ".join(t for k in keys if (t := rule.get(k)))


def is_current(rule):
    return rule.get("status") == "current"


def named_intermediary(rule):
    val = rule.get("intermediary")
    if val is None:
        return None
    text = str(val).strip()
    return text or None


def parse_window(text):
    days = {g[0] or g[1] for g in DAY_WINDOW.findall(text or "") if (g[0] or g[1])}
    if len(days) == 1:
        return next(iter(days))
    return "unparsed"


def appendix_row(family, rows):
    cats = Counter(r.get("category") for r in rows)
    text_counts = {}
    for key, rx in (
        ("household_rows", HOUSEHOLD_PHRASES["household"]),
        ("spouse_rows", HOUSEHOLD_PHRASES["spouse"]),
        ("reinstatement_rows", REINSTAT),
        ("exchange_rows", EXCHANGE),
        ("nav_transfer_rows", NAV_TRANSFER),
        ("n529_rows", HOUSEHOLD_PHRASES["529"]),
        ("charity_rows", CHARITY),
    ):
        text_counts[key] = sum(1 for r in rows if rx.search(blob(r)))
    names = sorted({n for r in rows if (n := named_intermediary(r))})
    return {
        "fund_family": family,
        "current_rules": len(rows),
        "categories": {
            "sales_charge_waiver": cats.get("sales_charge_waiver", 0),
            "waiver_limitation": cats.get("waiver_limitation", 0),
            "roa": cats.get("roa", 0),
            "loi": cats.get("loi", 0),
            "breakpoint_schedule": cats.get("breakpoint_schedule", 0),
        },
        "has_breakpoint": cats.get("breakpoint_schedule", 0) > 0,
        "has_roa": cats.get("roa", 0) > 0,
        "has_loi": cats.get("loi", 0) > 0,
        "has_waiver": cats.get("sales_charge_waiver", 0) > 0,
        **text_counts,
        "named_intermediaries": len(names),
        "intermediary_names": names,
    }


def ntm_row(app):
    return {
        "fund_family": app["fund_family"],
        "loa": app["has_loi"],
        "roa": app["has_roa"],
        "reinstatement": app["reinstatement_rows"] > 0,
        "named_intermediaries": app["named_intermediaries"] > 0,
        "named_intermediary_count": app["named_intermediaries"],
        "current_rules": app["current_rules"],
    }


def ror_histogram(current_rules):
    rows = [r for r in current_rules if REINSTAT.search(blob(r))]
    windows = Counter()
    by_family = defaultdict(Counter)
    for r in rows:
        window = parse_window(blob(r))
        windows[window] += 1
        by_family[r.get("fund_family") or "(unset)"][window] += 1
    # Keep a stable key order: numeric windows then unparsed.
    def win_key(k):
        return (1, 0) if k == "unparsed" else (0, int(k) if str(k).isdigit() else 0)

    ordered = {k: windows[k] for k in sorted(windows, key=win_key)}
    by_fam_out = {}
    for fam in sorted(by_family):
        by_fam_out[fam] = {k: by_family[fam][k] for k in sorted(by_family[fam], key=win_key)}
    return {
        "current_reinstatement_rows": len(rows),
        "windows": ordered,
        "by_family": by_fam_out,
        "unparsed_rows": windows.get("unparsed", 0),
        "note": (
            "Windows are parsed from public prospectus text in the sample. "
            "Many rows mention reinstatement without a clear day count, so they "
            "are marked unparsed rather than forced into a bucket."
        ),
    }


def filing_cite(rule):
    return {
        "fund_family": rule.get("fund_family"),
        "accession": rule.get("accession"),
        "form_type": rule.get("form_type"),
        "filing_date": rule.get("filing_date"),
        "tickers": list(rule.get("tickers") or []),
    }


def loi_13_month(current_rules):
    loi = [r for r in current_rules if r.get("category") == "loi"]
    cite = [r for r in loi if THIRTEEN_MONTH.search(blob(r))]
    other = [r for r in loi if not THIRTEEN_MONTH.search(blob(r))]
    # Stable unique examples (accession + tickers); no EDGAR link, matching
    # the existing Priorities illustration shape (accession shown as text).
    seen = set()
    examples = []
    for r in sorted(other, key=lambda x: (x.get("filing_date") or "", x.get("accession") or ""), reverse=True):
        key = (r.get("accession"), tuple(r.get("tickers") or []))
        if key in seen:
            continue
        seen.add(key)
        examples.append(filing_cite(r))
        if len(examples) >= 12:
            break
    return {
        "current_loi_rows": len(loi),
        "cite_13_month": len(cite),
        "do_not_cite_13_month": len(other),
        "nonstandard_examples": examples,
    }


def intermediary_appendix(rules):
    by_acc = defaultdict(lambda: {"names": set(), "rule": None})
    for r in rules:
        name = named_intermediary(r)
        if not name or not r.get("accession"):
            continue
        rec = by_acc[r["accession"]]
        rec["names"].add(name)
        if rec["rule"] is None or (r.get("filing_date") or "") > (rec["rule"].get("filing_date") or ""):
            rec["rule"] = r
    length = Counter(str(len(v["names"])) for v in by_acc.values())
    ranked = sorted(
        by_acc.items(),
        key=lambda kv: (-len(kv[1]["names"]), kv[1]["rule"].get("filing_date") or "", kv[0]),
        reverse=False,
    )
    # sort: most names first, then newest filing, then accession
    ranked = sorted(
        by_acc.items(),
        key=lambda kv: (-len(kv[1]["names"]), kv[1]["rule"].get("filing_date") or "", kv[0]),
    )
    top = []
    for acc, rec in ranked[:8]:
        names = sorted(rec["names"])
        rule = rec["rule"]
        top.append({
            "accession": acc,
            "n_intermediaries": len(names),
            "fund_family": rule.get("fund_family"),
            "form_type": rule.get("form_type"),
            "filing_date": rule.get("filing_date"),
            "examples": names[:8],
        })
    return {
        "accessions_with_named_intermediary": len(by_acc),
        "length_histogram": {k: length[k] for k in sorted(length, key=lambda x: int(x))},
        "top_appendices": top,
    }


def nav_transfer_examples(current_rules):
    rows = [
        r for r in current_rules
        if r.get("category") == "waiver_limitation" and NAV_TRANSFER.search(blob(r))
    ]
    seen = set()
    out = []
    for r in rows:
        key = (r.get("accession"), tuple(r.get("tickers") or []), r.get("category"))
        # Keep duplicates only if they already appear as distinct rows in the
        # sample with the same cite; the illustration lists each matching row
        # once per unique (accession, tickers).
        if key in seen:
            # The prior export listed one duplicated GUDAX row; unique is clearer.
            continue
        seen.add(key)
        cite = filing_cite(r)
        cite["category"] = r.get("category")
        out.append(cite)
    return out


def householding_phrase_counts(current_rules):
    return {
        name: sum(1 for r in current_rules if rx.search(blob(r)))
        for name, rx in HOUSEHOLD_PHRASES.items()
    }


def derive(sample):
    rules = sample.get("rules") or []
    meta = sample.get("meta") or {}
    current = [r for r in rules if is_current(r)]
    families = list(meta.get("fund_families_in_sample") or [])
    if not families:
        families = sorted({r.get("fund_family") for r in current if r.get("fund_family")})
    by_fam = {f: [r for r in current if r.get("fund_family") == f] for f in families}
    appendix = [appendix_row(f, by_fam[f]) for f in families]
    sample_meta = {k: meta[k] for k in META_COPY if k in meta}
    current_count = (meta.get("status_counts") or {}).get("current", sum(1 for _ in current))
    return {
        "source": (
            "Derived only from the already-screened public structured_rules_sample.json. "
            "Counts and public filing identifiers only; no new EDGAR data and no personal information."
        ),
        "sample_meta": sample_meta,
        "current_rule_count": current_count,
        "appendix_i_coverage": appendix,
        "ntm_0285_checklist": [ntm_row(a) for a in appendix],
        "ror_histogram": ror_histogram(current),
        "loi_13_month": loi_13_month(current),
        "intermediary_appendix": intermediary_appendix(rules),
        "nav_transfer_examples": nav_transfer_examples(current),
        "householding_phrase_counts": householding_phrase_counts(current),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sample", default="structured_rules_sample.json")
    ap.add_argument("--out", default="priorities_demo_stats.json")
    args = ap.parse_args(argv)
    sample = json.loads(Path(args.sample).read_text(encoding="utf-8"))
    stats = derive(sample)
    Path(args.out).write_text(
        json.dumps(stats, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    meta = stats["sample_meta"]
    print(json.dumps({
        "out": str(Path(args.out).resolve()),
        "snapshot_date_america_chicago": meta.get("snapshot_date_america_chicago"),
        "sample_entry_count": meta.get("sample_entry_count"),
        "current_rule_count": stats["current_rule_count"],
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
