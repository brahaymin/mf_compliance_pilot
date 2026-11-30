#!/usr/bin/env python3
"""Shared loader and display-note helper for publish/fee_currency_review.json.

The review file is optional. A missing or unreadable file yields no rows and
no notes, and does not raise. Review rows are keyed by class_id +
newer_accession + tab + field; Fee Changes published rows often have a null
class_id and no newer accession, so notes are matched to those rows by
shown_accession, field, series_id, and ticker.

The on-page note keeps the shown filing date in the text.
"""
from __future__ import annotations

import json
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FEE_REVIEW = REPO / "publish" / "fee_currency_review.json"


def load_fee_currency_review(path=None):
    """Load publish/fee_currency_review.json if present. Missing file → no labels."""
    p = Path(path) if path else FEE_REVIEW
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if isinstance(data, dict):
        return list(data.get("rows") or [])
    if isinstance(data, list):
        return data
    return []


def display_note(review_row, shown_date=None):
    """Short on-page note. Always includes the shown filing date when known."""
    row = review_row or {}
    date = shown_date or row.get("shown_date")
    result = row.get("result")
    label = (row.get("label") or "").strip()
    later = " ".join(p for p in (row.get("newer_form"), row.get("newer_accession")) if p)
    if later and row.get("newer_date"):
        later += f", filed {row['newer_date']}"
    elif row.get("newer_date"):
        later = f"filed {row['newer_date']}"
    no_table = result == "a" or "no fee table" in label.lower()
    if no_table:
        text = "The later filing has no fee table for this class"
        if later:
            text += f" ({later})"
        if date:
            text += f", so the fee shown is from the filing dated {date}"
        return text + "."
    if label:
        text = label.rstrip(".")
        if date and date not in text:
            text += f". The fee shown is from the filing dated {date}"
        return text + "."
    return ""


def fee_changes_row_matches_review(row, review_row):
    """True when a published Fee Changes row is the review row's on-page target."""
    if not row or not review_row:
        return False
    if (review_row.get("tab") or "Fee Changes") != "Fee Changes":
        return False
    if review_row.get("field") and review_row.get("field") != row.get("field"):
        return False
    if review_row.get("shown_accession") and review_row.get("shown_accession") != row.get("filing_accession_new"):
        return False
    if review_row.get("series_id") and review_row.get("series_id") != row.get("series_id"):
        return False
    rev_ticker, row_ticker = review_row.get("ticker"), row.get("ticker")
    if rev_ticker and row_ticker and rev_ticker != row_ticker:
        return False
    # Require at least one positive identifier so an empty review row cannot match all.
    return bool(
        review_row.get("shown_accession")
        or review_row.get("series_id")
        or (rev_ticker and row_ticker)
        or review_row.get("class_id")
    )


def review_for_fee_changes_row(row, review_rows):
    """Return the first labeled Fee Changes review row that matches, or None."""
    for rev in review_rows or []:
        if (rev.get("tab") or "Fee Changes") != "Fee Changes":
            continue
        if not (rev.get("label") or rev.get("result") in ("a", "b", "c")):
            continue
        if fee_changes_row_matches_review(row, rev):
            return rev
    return None


def apply_fee_review_notes(rows, review_rows=None, review_path=None):
    """Set currency_note on matching Fee Changes rows. Returns how many were annotated.

    A missing review file (review_rows is None and the path is absent) leaves
    rows unchanged and does not raise. Notes are only written for matches;
    unmatched rows keep any existing currency_note.
    """
    if review_rows is None:
        review_rows = load_fee_currency_review(review_path)
    n = 0
    for r in rows or []:
        rev = review_for_fee_changes_row(r, review_rows)
        if not rev:
            continue
        note = display_note(rev, r.get("filing_date_new") or rev.get("shown_date"))
        if note:
            r["currency_note"] = note
            n += 1
    return n


def render_fee_row_note_html(row):
    """Minimal card HTML for a regression test; escapes text content."""
    from html import escape

    note = escape(row.get("currency_note") or row.get("note") or "")
    name = escape(row.get("fund_name") or "")
    field = escape(row.get("field_label") or row.get("field") or "")
    date = escape(row.get("filing_date_new") or "")
    acc = escape(row.get("filing_accession_new") or "")
    parts = ['<article class="fund-card">', f"<h2>{name}</h2>"]
    if date or acc:
        parts.append(
            f'<p class="sub filing">New fee appeared in {acc} · filed {date}</p>'
        )
    if note:
        parts.append(f'<p class="notice info currency-note">{note}</p>')
    if field:
        parts.append(f"<table class=\"fee-table\"><tbody><tr><td>{field}</td></tr></tbody></table>")
    parts.append("</article>")
    return "".join(parts)
