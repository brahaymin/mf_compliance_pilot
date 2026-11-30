#!/usr/bin/env python3
"""Refresh Coverage, the structured Rules sample, and Priorities stats from one DB snapshot.

Opens the v1 MF DB once, read-only (SQLite URI mode=ro and PRAGMA query_only=ON),
starts a single deferred transaction, and exports all three files from that
connection so they share one snapshot_date_america_chicago. Does not write the
database or WAL, and does not rewrite ETF, Names, Fee Changes, or contacts data.

Usage:
  python3 scripts/refresh_shared_snapshot.py \
    --db /path/to/mf_compliance.db \
    --structured-exporter /path/to/export_structured_sample.py \
    --out-dir .
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import derive_priorities_stats  # noqa: E402
import pii_screen  # noqa: E402
import refresh_pilot_data as rpd  # noqa: E402

DEFAULT_EXPORTER_ARGS = [
    "--family", "Guggenheim",
    "--family", "Fidelity",
    "--family", "New Age Alpha",
    "--family-since", "Guggenheim=2010-01-01",
    "--family-since", "New Age Alpha=2010-01-01",
    "--family-since", "Fidelity=2025-06-01",
    "--family-max", "Fidelity=1800",
    "--stratify-balanced",
    "--redact-contacts",
]


def open_snapshot(path):
    db = Path(path).expanduser().resolve()
    if not db.is_file():
        raise SystemExit(f"database not found: {db}")
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    conn.execute("PRAGMA query_only=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("CREATE TABLE _pilot_snapshot_probe (x INTEGER)")
    except sqlite3.OperationalError:
        pass
    else:
        conn.close()
        raise SystemExit("refusing to continue: database connection is not read-only")
    conn.execute("BEGIN")
    conn.execute("SELECT 1").fetchone()  # pin the WAL snapshot
    return conn


def stamp_structured_snapshot(path, snapshot):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    data.setdefault("meta", {})["snapshot_date_america_chicago"] = snapshot
    # Keep the exporter's compact form (no sort_keys; insertion order preserved).
    Path(path).write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )
    return data


def screen_updated(out_dir, names):
    report = []
    failed = False
    for name in names:
        path = Path(out_dir) / name
        hits, _ = pii_screen.scan_json_file(path)
        if hits:
            failed = True
        report.append({
            "name": name,
            "hits": len(hits),
            "by_kind": pii_screen.summarize(hits),
        })
    return report, failed


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", required=True, help="Path to mf_compliance.db (opened mode=ro)")
    ap.add_argument("--out-dir", default=str(REPO))
    ap.add_argument("--structured-exporter", required=True,
                    help="Path to export_structured_sample.py (private pipeline)")
    ap.add_argument("--structured-exporter-arg", action="append", default=None)
    args = ap.parse_args(argv)

    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    snapshot = datetime.now(ZoneInfo("America/Chicago")).strftime("%Y-%m-%d %H:%M %Z")
    coverage_path = out_dir / "coverage_slices.json"
    sample_path = out_dir / "structured_rules_sample.json"
    stats_path = out_dir / "priorities_demo_stats.json"

    conn = open_snapshot(args.db)
    try:
        coverage = rpd.export_coverage(conn)
        coverage["meta"]["snapshot_date_america_chicago"] = snapshot
        coverage["meta"]["pii_screen"] = "pending"
        rpd.dump_json(coverage_path, coverage)

        # Reuse this same connection inside the private exporter.
        exporter = Path(args.structured_exporter).resolve()
        scripts_dir = str(exporter.parent)
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        import db_connect  # noqa: WPS433  (private helper next to the exporter)
        db_connect.connect = lambda path, readonly=False, **kw: conn

        extra = args.structured_exporter_arg or DEFAULT_EXPORTER_ARGS
        import export_structured_sample as ess  # noqa: WPS433
        saved = sys.argv
        try:
            sys.argv = [str(exporter), "--db", str(Path(args.db).resolve()), "--out", str(sample_path), *extra]
            ess.main()
        finally:
            sys.argv = saved

        sample = stamp_structured_snapshot(sample_path, snapshot)
        stats = derive_priorities_stats.derive(sample)
        stats_path.write_text(
            json.dumps(stats, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    finally:
        conn.close()

    report, failed = screen_updated(
        out_dir,
        ["coverage_slices.json", "structured_rules_sample.json", "priorities_demo_stats.json"],
    )
    if not failed:
        coverage = json.loads(coverage_path.read_text(encoding="utf-8"))
        coverage["meta"]["pii_screen"] = "passed"
        rpd.dump_json(coverage_path, coverage)
        report, failed = screen_updated(
            out_dir,
            ["coverage_slices.json", "structured_rules_sample.json", "priorities_demo_stats.json"],
        )
    else:
        coverage = json.loads(coverage_path.read_text(encoding="utf-8"))
        coverage["meta"]["pii_screen"] = "failed"
        rpd.dump_json(coverage_path, coverage)

    summary = {
        "snapshot_date_america_chicago": snapshot,
        "out_dir": str(out_dir),
        "pii_screen": report,
        "pii_screen_ok": not failed,
        "coverage_filings": coverage["filings"]["count"],
        "coverage_filing_date_max": coverage["filings"]["filing_date_max"],
        "rules_entries": (sample.get("meta") or {}).get("sample_entry_count"),
        "rules_status_counts": (sample.get("meta") or {}).get("status_counts"),
        "priorities_current_rule_count": stats["current_rule_count"],
    }
    print(json.dumps(summary, indent=2, sort_keys=True))
    if failed:
        raise SystemExit("PII screen failed (matching text is not printed)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
