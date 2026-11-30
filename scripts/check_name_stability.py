#!/usr/bin/env python3
"""Fail if a graded live Names-tab name changes without an approved entry.

Existing rows are keyed by series_id (and class_id when present). A change is
allowed only when publish/approved_name_changes.json lists that identity,
the prior name, and the new name. Empty by default, so any graded-name
change fails the weekly run.

Usage:
  python scripts/check_name_stability.py --graded LIVE.json --out NEW.json \
      --approved approved_name_changes.json
Exit 0 = PASS, 1 = FAIL, 2 = usage error.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Imported for the shared identity helper.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from apply_names_filing_names import row_identity  # noqa: E402


def load_approved(path: Path) -> list[dict]:
    if not path.exists():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return data
    return list(data.get("changes") or [])


def approval_matches(entry: dict, key: tuple, old: str, new: str) -> bool:
    sid = (entry.get("series_id") or "").strip().upper()
    cid = (entry.get("class_id") or "").strip().upper()
    entry_key = (sid, cid) if cid else (sid,)
    return (
        entry_key == key
        and entry.get("from") == old
        and entry.get("to") == new
    )


def check(graded: dict, out: dict, approved: list[dict]) -> list[dict]:
    """Return unapproved changes for identities present in the graded file."""
    # Existing graded rows are the same identity AND the same accession.
    # A new accession for a known series is a changed filing, not an
    # unapproved edit of a graded name.
    live = {}
    for row in graded.get("rows") or []:
        acc = (row.get("accession") or "").strip()
        live[(row_identity(row), acc)] = row
    violations = []
    for row in out.get("rows") or []:
        key = row_identity(row)
        acc = (row.get("accession") or "").strip()
        prior = live.get((key, acc))
        if not prior:
            continue
        old, new = prior.get("fund_name"), row.get("fund_name")
        if old == new:
            continue
        if any(approval_matches(e, key, old, new) for e in approved):
            continue
        violations.append(
            {
                "series_id": row.get("series_id"),
                "class_id": row.get("class_id") or "",
                "accession": row.get("accession"),
                "from": old,
                "to": new,
            }
        )
    return violations


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--graded", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--approved", required=True)
    args = ap.parse_args(argv)
    graded = json.loads(Path(args.graded).read_text(encoding="utf-8"))
    out = json.loads(Path(args.out).read_text(encoding="utf-8"))
    approved = load_approved(Path(args.approved))
    violations = check(graded, out, approved)
    if violations:
        print(f"FAIL name_stability: {len(violations)} unapproved graded-name change(s)")
        for v in violations[:20]:
            print(f"  {v['series_id']} {v['accession']}: {v['from']!r} -> {v['to']!r}")
        if len(violations) > 20:
            print(f"  ... +{len(violations) - 20} more")
        return 1
    print("PASS name_stability: no unapproved graded-name changes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
