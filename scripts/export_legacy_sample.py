#!/usr/bin/env python3
"""Export the Legacy snippets sample (sample_rules.json) from the v1 MF DB.

This is the 360-row waiver_rules sample shown on the Rules tab's
"Legacy snippets" view. The original Nov 8, 2026 export was a one-time
privacy-screened dump; the exporter was not checked in. This script
rebuilds it with the same documented design:

  * Read-only open (SQLite URI mode=ro and PRAGMA query_only=ON).
  * waiver_rules joined to filings, funds, and share_classes.
  * Public regulatory fields only (ticker, fund name, optional family,
    description, source snippet, form type, filing date, accession, SEC URL).
  * Rows whose description or snippet match email, phone, street/PO Box,
    EIN/SSN, or local-path patterns are excluded (not redacted).
  * Exactly 360 rows, at most 3 per ticker, spread across the ticker list
    so many fund families appear. Within a ticker, rows are evenly spaced
    by rule_id so a ticker can contribute more than one description.
  * Snippets longer than 900 characters are truncated to 899 + "…".

The run is deterministic for a given database. Pass --snapshot to stamp a
shared snapshot date (America/Chicago). Without it, the current time in
that zone is used.

Usage:
  python3 scripts/export_legacy_sample.py --db /path/to/mf_compliance.db \\
    --out sample_rules.json --snapshot "2026-11-30 11:50 CST"
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TARGET_ROWS = 360
MAX_PER_TICKER = 3
SNIPPET_MAX = 900

# Same exclusion classes as the Nov 8 privacy note (rows are dropped, not redacted).
PII = [
    ("email", re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")),
    ("phone", re.compile(r"\(?\b\d{3}\)?[-. ]\d{3}[-. ]\d{4}\b")),
    ("street_address", re.compile(
        r"\b\d{2,6}\s+(?:[A-Z][a-z]+\s){1,3}(?:Street|St\.|Avenue|Ave\.?|Boulevard|Blvd\.?|Road|Rd\.|Drive|Lane|Suite)\b"
    )),
    ("po_box", re.compile(r"\bP\.?\s?O\.?\s+Box\b", re.I)),
    ("ssn_ein", re.compile(r"\b\d{3}-\d{2}-\d{4}\b|\b\d{2}-\d{7}\b")),
    ("local_path", re.compile(r"(/workspace/|/home/|data/american_funds|\.htm\.gz)")),
]


class ExportError(SystemExit):
    pass


def open_readonly(path):
    db = Path(path).expanduser().resolve()
    if not db.is_file():
        raise ExportError(f"database not found: {db}")
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    conn.execute("PRAGMA query_only=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("CREATE TABLE _legacy_sample_probe (x INTEGER)")
    except sqlite3.OperationalError:
        pass
    else:
        conn.close()
        raise ExportError("refusing to continue: database connection is not read-only")
    return conn


def pii_kind(*texts):
    blob = "\n".join(t for t in texts if t)
    for name, rx in PII:
        if rx.search(blob):
            return name
    return None


def truncate_snippet(text):
    if not text:
        return text
    if len(text) <= SNIPPET_MAX:
        return text
    return text[: SNIPPET_MAX - 1] + "…"


def pick_rows(groups, target=TARGET_ROWS, cap=MAX_PER_TICKER):
    """Systematic 360-row pick: spread tickers, then even rule_ids within each.

    Prefer 2 rows per chosen ticker, then fill with a 3rd until `target`.
    If 2-per-ticker would exceed `target`, evenly subsample the ticker list.
    """
    tickers = sorted(groups)
    # First pass: how many tickers do we need at 2 each, with a 3rd for the remainder?
    # n2 * 2 + n3 = target, n2 + n3 = n_tickers_used, 0 <= n3 <= n_tickers_used,
    # each chosen ticker has at least 1 row, preferably 2.
    able2 = [t for t in tickers if len(groups[t]) >= 2]
    able3 = [t for t in tickers if len(groups[t]) >= 3]
    # Use as many 2-row tickers as we can without going over, then add 3rds.
    # target = 2*A + 1*B, A+B = T, most have 2.
    # If we take T tickers with 2 rows: 2T. If 2T > target, T = target//2, remainder
    # target % 2 plus we can bump some to 3 instead of adding half-tickers.
    n_two = min(len(able2), target // 2)
    # Spread those tickers evenly across able2 (or all tickers with >=2).
    def spaced(seq, n):
        if n <= 0:
            return []
        if n >= len(seq):
            return list(seq)
        if n == 1:
            return [seq[0]]
        return [seq[round(i * (len(seq) - 1) / (n - 1))] for i in range(n)]

    chosen = spaced(able2, n_two)
    # Fill remainder with a 3rd row from tickers that have one, in chosen order.
    remainder = target - 2 * len(chosen)
    thirds = [t for t in chosen if t in set(able3)][:remainder]
    # If still short (not enough 3rds), add 1-row tickers or extra unused tickers.
    picked = []
    third_set = set(thirds)
    for t in chosen:
        want = 3 if t in third_set else 2
        rows = groups[t]
        if want >= len(rows):
            take = rows
        elif want == 1:
            take = [rows[0]]
        else:
            take = [rows[round(i * (len(rows) - 1) / (want - 1))] for i in range(want)]
        picked.extend(take)
    if len(picked) < target:
        used = {r["rule_id"] for r in picked}
        for t in tickers:
            for r in groups[t]:
                if r["rule_id"] in used:
                    continue
                # still honor cap
                have = sum(1 for p in picked if p["ticker"] == t)
                if have >= cap:
                    break
                picked.append(r)
                used.add(r["rule_id"])
                if len(picked) >= target:
                    break
            if len(picked) >= target:
                break
    return picked[:target]


def export(conn, snapshot):
    library_rules = int(conn.execute("SELECT COUNT(*) FROM waiver_rules").fetchone()[0])
    library_filings = int(conn.execute("SELECT COUNT(*) FROM filings").fetchone()[0])
    family_populated = int(conn.execute(
        "SELECT COUNT(*) FROM funds WHERE family IS NOT NULL AND trim(family) != ''"
    ).fetchone()[0]) > 0

    rows = conn.execute(
        """
        SELECT wr.rule_id, wr.rule_type, wr.description, wr.source_snippet,
               sc.ticker, f.fund_name, f.family,
               fi.form_type, fi.filing_date, fi.accession, fi.edgar_url
        FROM waiver_rules wr
        JOIN filings fi ON fi.filing_id = wr.filing_id
        JOIN share_classes sc ON sc.class_id = wr.class_id
        JOIN funds f ON f.fund_id = wr.fund_id
        WHERE sc.ticker IS NOT NULL AND trim(sc.ticker) != ''
          AND wr.source_snippet IS NOT NULL AND trim(wr.source_snippet) != ''
          AND length(sc.ticker) BETWEEN 2 AND 5
          AND sc.ticker NOT GLOB '*[^A-Z]*'
        ORDER BY wr.rule_id
        """
    )
    dropped = 0
    groups = {}
    for row in rows:
        if pii_kind(row["description"], row["source_snippet"]):
            dropped += 1
            continue
        rec = {
            "rule_id": int(row["rule_id"]),
            "ticker": row["ticker"],
            "fund_name": row["fund_name"],
            "family": row["family"] or None,
            "form_type": row["form_type"],
            "filing_date": row["filing_date"],
            "accession": row["accession"],
            "edgar_url": row["edgar_url"],
            "rule_type": row["rule_type"],
            "description": row["description"],
            "source_snippet": truncate_snippet(row["source_snippet"]),
        }
        groups.setdefault(rec["ticker"], []).append(rec)

    picked = pick_rows(groups)
    if len(picked) != TARGET_ROWS:
        raise ExportError(f"expected {TARGET_ROWS} rows, got {len(picked)}")
    # Stable output order: ticker, then rule_id (readable in the Legacy tab).
    picked.sort(key=lambda r: (r["ticker"] or "", r["rule_id"]))

    tickers = {r["ticker"] for r in picked}
    funds = {r["fund_name"] for r in picked}
    meta = {
        "title": "MF Compliance Rules Library — Pilot Sample",
        "snapshot_date_america_chicago": snapshot,
        "sample_count": len(picked),
        "library_waiver_rules_at_export": library_rules,
        "library_filings_at_export": library_filings,
        "distinct_tickers_in_sample": len(tickers),
        "distinct_fund_names_in_sample": len(funds),
        "family_field_populated_in_db": bool(family_populated),
        "family_note": (
            "The funds.family column is populated; family is included when present."
            if family_populated
            else (
                "The funds.family column is not populated in the current database; "
                "family is null in this sample. Search by fund name (often includes "
                "the sponsor brand) or ticker instead."
            )
        ),
        "coverage_note": (
            "One-time static pilot sample for partner demos. Not the complete live "
            "library. Automated regex-extracted text is unreviewed and is not legal advice."
        ),
        "privacy_note": (
            "Export includes only public mutual-fund regulatory fields. Rows with "
            "emails, phone numbers, street/PO Box addresses, EINs/SSNs, or local file "
            f"paths in snippet/description were excluded (dropped: {dropped})."
        ),
        "source": (
            "Read-only export from local mf_compliance.db waiver_rules joined to "
            "filings/funds/share_classes."
        ),
        "selection_note": (
            f"{TARGET_ROWS} rows, at most {MAX_PER_TICKER} per ticker, tickers spread "
            "across the eligible list, rows within a ticker spaced by rule_id. "
            "Deterministic for a given database snapshot."
        ),
    }
    return {"meta": meta, "rules": picked}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", required=True, help="Path to mf_compliance.db (opened mode=ro)")
    ap.add_argument("--out", default="sample_rules.json")
    ap.add_argument("--snapshot", default=None,
                    help="snapshot_date_america_chicago stamp (default: now in America/Chicago)")
    args = ap.parse_args(argv)
    snapshot = args.snapshot or datetime.now(ZoneInfo("America/Chicago")).strftime("%Y-%m-%d %H:%M %Z")
    conn = open_readonly(args.db)
    try:
        conn.execute("BEGIN")
        conn.execute("SELECT 1").fetchone()
        payload = export(conn, snapshot)
    finally:
        conn.close()
    Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    meta = payload["meta"]
    print(json.dumps({
        "out": str(Path(args.out).resolve()),
        "snapshot_date_america_chicago": meta["snapshot_date_america_chicago"],
        "sample_count": meta["sample_count"],
        "distinct_tickers_in_sample": meta["distinct_tickers_in_sample"],
        "distinct_fund_names_in_sample": meta["distinct_fund_names_in_sample"],
        "library_waiver_rules_at_export": meta["library_waiver_rules_at_export"],
        "library_filings_at_export": meta["library_filings_at_export"],
    }, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
