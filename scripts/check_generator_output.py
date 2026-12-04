#!/usr/bin/env python3
"""Check filing-name generator output: allowed fields plus the PII screen.

Copied into this repo from the ops publish tree so CI can run the same
allow-list on the shipped Names JSON. The ops copy is left in place;
weekly_publish.sh should later call this repo copy.

The original 10 publish fields are required. Five generator fields that
ship on current Names rows are also required: formerly_named,
fund_name_source, name_class, name_note, sec_list_name. A sixth
generator field, name_source, is allowed but optional — it is listed in
the ops checker but is not present on the current shipped JSON, and the
ops comment describes a 10+5 set. Anything else, a missing required
field, or a PII hit, fails.

Usage: check_generator_output.py names_policy80.json
Exit 0 = PASS, 1 = FAIL.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

BASE_FIELDS = [
    "fund_name",
    "series_id",
    "other_funds_count",
    "note",
    "filing_date",
    "form",
    "accession",
    "sec_filing_url",
    "policy_sentence",
    "status",
]
# The five generator fields present on the current shipped Names JSON.
REQUIRED_GENERATOR_FIELDS = [
    "formerly_named",
    "fund_name_source",
    "name_class",
    "name_note",
    "sec_list_name",
]
# Listed in the ops checker; allowed if a future generator adds it.
OPTIONAL_GENERATOR_FIELDS = [
    "name_source",
    # Status labels and filing history (scripts/names_labels.py; rules in meta.labels and the
    # master list of rules and labels), since 2 Dec 2026.
    "row_role",
    "labels",
    "status_note",
    # SEC identifiers from the filing header and the SEC ticker list (scripts/apply_names_identifiers.py;
    # blank when not matched), since 4 Dec 2026.
    "trust",
    "cik",
    "file_no_811",
    "share_classes",
    "tickers",
    "id_match",
]
REQUIRED_FIELDS = BASE_FIELDS + REQUIRED_GENERATOR_FIELDS
ALLOWED = REQUIRED_FIELDS + OPTIONAL_GENERATOR_FIELDS

# Same patterns as the ops check_generator_output.py (PII screen still applied).
PII = {
    "email": r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}",
    "phone": r"(?<!\d)\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\d)",
    "local_path": r"/workspace|/home/|/cursor/|\.htm\.gz|data/american_funds|[A-Za-z]:\\\\",
    "user_agent_identity": r"(?i:user-agent|mozilla/|edgar_identity|edgartools)",
    "user_handle_or_private_store": r"(?i:brahaymin|onedrive|1-Family|mf_db)",
    "honorific_personal_name": r"\b(?:Mr|Mrs|Ms|Dr)\.\s+[A-Z][a-z]+",
    "ssn_or_account": r"\b\d{3}-\d{2}-\d{4}\b|(?i:account (?:number|no\.))",
    "non_sec_url": r"https?://(?!www\.sec\.gov/Archives/edgar/data/)[^\s\"]+",
    "db_internal_ids": r"(?i:filing_id|fund_id|class_id|local_path)",
}


def check_data(data: dict, label: str = "names_policy80.json") -> tuple[int, list[str]]:
    """Return (exit_code, report lines). 0 = PASS, 1 = FAIL."""
    rows = data.get("rows") or []
    blob = json.dumps(data, ensure_ascii=False)
    bad = 0
    lines = [f"Generator-output check on {label} ({len(rows)} rows)"]

    for name, rx in PII.items():
        hits = list(dict.fromkeys(re.findall(rx, blob)))
        bad += bool(hits)
        lines.append(f"{'FAIL' if hits else 'ok  '} {name}: {len(hits)} distinct hits")

    allowed = set(ALLOWED)
    required = set(REQUIRED_FIELDS)
    extras, missing = set(), set()
    if not rows:
        field_ok = False
        lines.append("FAIL no rows")
    else:
        for r in rows:
            keys = set(r.keys())
            extras |= keys - allowed
            missing |= required - keys
        field_ok = not extras and not missing
        if field_ok:
            lines.append("ok   fields exactly the publish set plus 5 generator fields")
        else:
            detail = []
            if extras:
                detail.append("unexpected: " + ", ".join(sorted(extras)))
            if missing:
                detail.append("missing: " + ", ".join(sorted(missing)))
            lines.append(
                "FAIL fields exactly the publish set plus 5 generator fields ("
                + "; ".join(detail)
                + ")"
            )
    bad += not field_ok

    lines.append("RESULT: " + ("PASS" if not bad else f"FAIL ({bad})"))
    return (0 if not bad else 1), lines


def check_path(path: str | Path) -> tuple[int, list[str]]:
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return check_data(data, str(path))


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 1:
        print("usage: check_generator_output.py names_policy80.json", file=sys.stderr)
        return 2
    code, lines = check_path(args[0])
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
