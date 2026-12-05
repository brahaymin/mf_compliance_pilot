#!/usr/bin/env python3
"""Shape gate for the published Names Rule pilot JSON (names_policy80.json).

Used by the refresh (which refuses to publish a file that fails) and by the
test suite. Returns human-readable errors; never prints row text.
"""
from __future__ import annotations

import re

REQUIRED = (
    "fund_name",
    "series_id",
    "filing_date",
    "form",
    "accession",
    "sec_filing_url",
    "policy_sentence",
    "status",
)
SEC_PREFIXES = ("https://www.sec.gov/", "https://sec.gov/")


def shape_errors(data, max_errors: int = 20) -> list:
    errors = []

    def add(msg):
        if len(errors) < max_errors:
            errors.append(msg)

    if not isinstance(data, dict):
        return ["top level is not an object"]
    meta = data.get("meta")
    if not isinstance(meta, dict):
        add("meta missing")
        meta = {}
    review = meta.get("review_score")
    if not isinstance(review, dict) or not isinstance(review.get("score_both_correct"), (int, float)):
        add("meta.review_score.score_both_correct missing")
    elif not 0 <= review["score_both_correct"] <= 1:
        add("meta.review_score.score_both_correct out of range")
    rows = data.get("rows")
    if not isinstance(rows, list) or not rows:
        add("rows missing or empty")
        return errors
    if isinstance(meta.get("row_count"), int) and meta["row_count"] != len(rows):
        add(f"meta.row_count {meta['row_count']} != {len(rows)} rows")
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            add(f"row {i} is not an object")
            continue
        missing = [k for k in REQUIRED if k not in row]
        if missing:
            add(f"row {i} missing {missing}")
            continue
        if row["status"] != "pilot":
            add(f"row {i} status is not 'pilot'")
        if not isinstance(row["series_id"], str) or not row["series_id"].strip():
            add(f"row {i} empty series_id")
        url = row["sec_filing_url"]
        if not isinstance(url, str) or not url.startswith(SEC_PREFIXES):
            add(f"row {i} non-SEC URL")
        oc = row.get("other_funds_count")
        if not isinstance(oc, int) or isinstance(oc, bool) or oc < 0:
            add(f"row {i} bad other_funds_count")
        if not isinstance(row.get("note"), str):
            add(f"row {i} note is not a string")
        if "name_note" in row and not isinstance(row.get("name_note"), str):
            add(f"row {i} name_note is not a string")
        if "name_class" in row and row["name_class"] not in ("same", "typography", "rename", "unconfirmed"):
            add(f"row {i} bad name_class")
        if "formerly_named" in row:
            former = row["formerly_named"]
            if not isinstance(former, list):
                add(f"row {i} formerly_named is not a list")
            else:
                for item in former:
                    if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not isinstance(item.get("years"), str):
                        add(f"row {i} bad formerly_named entry")
                        break
        if row.get("name_class") == "rename":
            note = row.get("name_note") or ""
            if "SEC series list shows:" not in note:
                add(f"row {i} rename is missing the SEC series list note")
        if row.get("name_class") == "unconfirmed":
            note = row.get("name_note") or ""
            if "Filing name not confirmed" not in note:
                add(f"row {i} unconfirmed is missing the gap note")
        if "id_match" in row:
            for msg in identifier_errors(row):
                add(f"row {i} {msg}")
    return errors


TICKER = re.compile(r"^[A-Z0-9]{1,6}$")
FILE_NO = re.compile(r"^811-\d{3,6}(-\d{2})?$")
CLASS_CONTRACT = re.compile(r"^C\d{9}$")


def identifier_errors(row) -> list:
    """SEC identifiers (scripts/apply_names_identifiers.py): well formed, and all blank when not matched."""
    out = []
    how = row.get("id_match")
    if how not in ("header", "sec_list", "header_filer", "header_series", ""):
        return ["bad id_match"]
    for k in ("trust", "cik", "file_no_811"):
        if not isinstance(row.get(k), str):
            out.append(f"{k} is not a string")
    classes, tickers = row.get("share_classes"), row.get("tickers")
    if not isinstance(classes, list) or not isinstance(tickers, list):
        return out + ["share_classes / tickers not lists"]
    if out:
        return out
    if how == "":
        if row["trust"] or row["cik"] or row["file_no_811"] or classes or tickers:
            out.append("identifiers present but id_match is blank")
        return out
    if how == "header_filer":
        # trust from the filing's single filer: no share classes or tickers, trust and CIK required
        if classes or tickers:
            out.append("header_filer row has share classes or tickers")
        if not row["trust"] or not row["cik"]:
            out.append("header_filer row is missing trust or cik")
    if how == "header_series":
        # trust and CIK from the single filer, share classes listed under the row's series ID in the header
        if not row["trust"] or not row["cik"]:
            out.append("header_series row is missing trust or cik")
        if not classes or any(c.get("source") != "header" for c in classes if isinstance(c, dict)):
            out.append("header_series row needs share classes from the header")
    if row["cik"] and not row["cik"].isdigit():
        out.append("bad cik")
    if row["file_no_811"] and not FILE_NO.match(row["file_no_811"]):
        out.append("bad file_no_811")
    want = []
    for c in classes:
        if not isinstance(c, dict) or not CLASS_CONTRACT.match(str(c.get("class_contract_id"))):
            out.append("bad share class")
            break
        t = c.get("ticker")
        if t and not TICKER.match(t):
            out.append("bad ticker")
            break
        if t and t not in want:
            want.append(t)
    if not out and tickers != want:
        out.append("tickers do not match the share classes")
    return out
