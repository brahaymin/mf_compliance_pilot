#!/usr/bin/env python3
"""Shared loader and display-note helper for publish/fee_currency_review.json.

The review files are optional. A missing or unreadable file yields no rows
and no notes, and does not raise. With no path, both publish/fee_currency_review.json
(Fee Changes) and publish/fee_currency_review_etf11.json (ETF tab) are loaded.
ETF rows are tagged tab="ETF" and their "shown" string is parsed into
shown_accession / shown_date / shown_form. Review rows are keyed by class_id +
newer_accession + tab + field; Fee Changes published rows often have a null
class_id and no newer accession, so notes are matched to those rows by
shown_accession, field, series_id, and ticker.

The on-page note keeps the shown filing date in the text.
"""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FEE_REVIEW = REPO / "publish" / "fee_currency_review.json"
ETF_FEE_REVIEW = REPO / "publish" / "fee_currency_review_etf11.json"
import sys as _s, pathlib as _p; _s.path.insert(0, str(_p.Path(__file__).resolve().parent)); import filing_cik as _filing_cik  # noqa: E402
EDGAR = "https://www.sec.gov/Archives/edgar/data/"
DB_DEFAULT = Path("/workspace/mf_compliance/data/mf_compliance.db")
LANDING_PENDING_REASON = "exact-spot link pending verified landing check"
ETF_MIXED_NOTE = "Some classes' fees come from other filings, linked per class."
ACC_RE = re.compile(r"^\d{10}-\d{2}-\d{6}$")


def _load_review_file(path):
    """Load one review JSON. Missing or unreadable file → []."""
    p = Path(path)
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


def parse_shown(shown):
    """Parse 'accession date form' from the etf11 shown field."""
    if isinstance(shown, dict):
        return {
            "shown_accession": shown.get("accession") or shown.get("shown_accession"),
            "shown_date": shown.get("date") or shown.get("shown_date") or shown.get("filing_date"),
            "shown_form": shown.get("form") or shown.get("shown_form") or shown.get("form_type"),
        }
    if not isinstance(shown, str) or not shown.strip():
        return {}
    parts = shown.split()
    out = {}
    if parts and ACC_RE.match(parts[0]):
        out["shown_accession"] = parts[0]
        if len(parts) >= 2:
            out["shown_date"] = parts[1]
        if len(parts) >= 3:
            out["shown_form"] = parts[2]
    return out


def normalize_etf_review_row(row):
    """Tag an etf11 review row as ETF and parse the shown filing string."""
    row = dict(row or {})
    if not row.get("tab"):
        row["tab"] = "ETF"
    parsed = parse_shown(row.get("shown"))
    for k, v in parsed.items():
        row.setdefault(k, v)
    return row


def load_fee_currency_review(path=None):
    """Load review rows. A specific path loads only that file (un-normalized).

    With no path, load both review files. ETF etf11 rows are normalized and
    tagged tab=ETF so they do not flow into the Fee Changes matcher.
    A missing file is a no-op.
    """
    if path is not None:
        p = Path(path)
        rows = _load_review_file(p)
        if p.name == ETF_FEE_REVIEW.name or p.resolve() == ETF_FEE_REVIEW.resolve():
            return [normalize_etf_review_row(r) for r in rows]
        return rows
    rows = list(_load_review_file(FEE_REVIEW))
    rows.extend(normalize_etf_review_row(r) for r in _load_review_file(ETF_FEE_REVIEW))
    return rows


def load_etf_fee_currency_review(path=None):
    """Load the ETF etf11 review file (normalized). Missing file → []."""
    p = Path(path) if path else ETF_FEE_REVIEW
    return [normalize_etf_review_row(r) for r in _load_review_file(p)]


def load_all_etf_review_rows(path=None):
    """ETF-tab rows from both review files. Missing file is a no-op.

    When path is given, load only that file (normalized, ETF rows only).
    With no path, etf11 rows come first, then fee_currency_review.json ETF
    rows whose class_id is not already in etf11, so first-match lookups
    keep the already-published etf11 note, fees, and links.
    """
    if path is not None:
        p = Path(path)
        rows = _load_review_file(p)
        if p.name == ETF_FEE_REVIEW.name or p.resolve() == ETF_FEE_REVIEW.resolve():
            return [normalize_etf_review_row(r) for r in rows]
        return [normalize_etf_review_row(r) for r in rows if (r.get("tab") or "") == "ETF"]
    etf11 = load_etf_fee_currency_review()
    seen = {r.get("class_id") for r in etf11 if r.get("class_id")}
    extra = []
    for r in _load_review_file(FEE_REVIEW):
        if (r.get("tab") or "") != "ETF":
            continue
        row = normalize_etf_review_row(r)
        cid = row.get("class_id")
        if cid and cid in seen:
            continue
        extra.append(row)
        if cid:
            seen.add(cid)
    return etf11 + extra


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
    if not label and result == "b":
        text = "Fees confirmed in later filing"
        if later:
            text += f" {later}"
        if date:
            text += f". The fee shown is from the filing dated {date}"
        return text + "."
    if not label and result == "c":
        text = "Updated from later filing"
        if later:
            text += f" {later}"
        if date and date not in text:
            text += f". The fee shown is from the filing dated {date}"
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


def filing_index_url(accession):
    """EDGAR filing index page for an accession (public; no guessing)."""
    if not accession or not ACC_RE.match(str(accession)):
        return None
    return _filing_cik.index_url(accession)  # fund CIK from the DB map (R57); None = pending


def strip_text_fragment(url):
    """Return a document URL without a #:~:text= (or any) fragment."""
    if not url:
        return url
    return str(url).split("#", 1)[0]


def _open_ro(db_path=None):
    path = Path(db_path) if db_path is not None else DB_DEFAULT
    if not path or not path.is_file():
        return None, None
    con = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    return path, con


def load_filing_doc_urls(data=None, db_path=None):
    """Map accession -> plain EDGAR document URL from published data, then the DB.

    The DB is opened read-only (mode=ro, PRAGMA query_only=ON). No EDGAR fetch.
    """
    urls = {}
    for r in (data or {}).get("rows") or []:
        f = r.get("filing") or {}
        if f.get("accession") and f.get("url"):
            urls.setdefault(f["accession"], strip_text_fragment(f["url"]))
        for c in r.get("classes") or []:
            if c.get("accession") and c.get("filing_url"):
                urls.setdefault(c["accession"], strip_text_fragment(c["filing_url"]))
    path, con = _open_ro(db_path)
    if con is None:
        return urls
    try:
        for acc, url in con.execute(
            "SELECT accession, edgar_url FROM filings WHERE accession IS NOT NULL AND edgar_url IS NOT NULL"
        ):
            if acc and url:
                urls.setdefault(acc, strip_text_fragment(url))
    except sqlite3.Error:
        return urls
    finally:
        con.close()
    return urls


def etf_class_matches_review(series_row, class_row, review_row):
    """True when a published ETF class is the review row's on-page target."""
    if not class_row or not review_row:
        return False
    if (review_row.get("tab") or "ETF") != "ETF":
        return False
    cid, rid = class_row.get("class_id"), review_row.get("class_id")
    if rid and cid and rid == cid:
        if review_row.get("series_id") and series_row and review_row["series_id"] != series_row.get("series_id"):
            return False
        return True
    if rid and cid and rid != cid:
        return False
    if review_row.get("series_id") and series_row and review_row["series_id"] != series_row.get("series_id"):
        return False
    rt, ct = review_row.get("ticker"), class_row.get("ticker")
    if rt and ct and rt == ct:
        return True
    return False


def review_for_etf_class(series_row, class_row, review_rows):
    """Return the first labeled ETF review row that matches this class, or None."""
    for rev in review_rows or []:
        if (rev.get("tab") or "ETF") != "ETF":
            continue
        if not (rev.get("label") or rev.get("result") in ("a", "b", "c")):
            continue
        if etf_class_matches_review(series_row, class_row, rev):
            return rev
    return None


def _pct_strings(value):
    """Plausible ways a fee figure appears in a filing line."""
    if value is None:
        return []
    v = float(value)
    out = [f"{v}%", f"{v:.2f}%", f"{v:.3f}%"]
    compact = f"{v:.10f}".rstrip("0").rstrip(".")
    out.append(f"{compact}%")
    # unique, longest first so 0.590% is tried before 0.59%
    uniq = []
    for s in out:
        if s not in uniq:
            uniq.append(s)
    return sorted(uniq, key=len, reverse=True)


def swap_fee_figure(line, old, new):
    """Replace the first old-fee figure in a filing line with the new figure."""
    if not line or old is None or new is None:
        return line
    new_s = None
    for tok in _pct_strings(old):
        if tok in line:
            # Keep the same decimal style when the old token used two places.
            if tok.endswith("%") and "." in tok:
                places = len(tok[tok.find(".") + 1 : -1])
                new_s = f"{float(new):.{places}f}%"
            else:
                new_s = f"{float(new)}%"
            return line.replace(tok, new_s, 1)
    return line


def _shown_date_for_display(rev, class_row, updated):
    """Date of the filing the displayed fee is taken from."""
    if updated:
        return class_row.get("filing_date") or rev.get("newer_date")
    return (
        rev.get("shown_date")
        or class_row.get("filing_date")
        or (parse_shown(rev.get("shown")).get("shown_date") if rev else None)
    )


def _apply_fee_change(class_row, rev, doc_urls):
    """Update a result=c class to the later filing's verified fee figures."""
    new_total, new_net = rev.get("new_total"), rev.get("new_net")
    if new_total is None or new_net is None:
        return False
    old_total, old_net = class_row.get("expense_total"), class_row.get("expense_net")
    if class_row.get("total_line"):
        class_row["total_line"] = swap_fee_figure(class_row["total_line"], old_total, new_total)
    if class_row.get("net_line"):
        class_row["net_line"] = swap_fee_figure(class_row["net_line"], old_net, new_net)
    class_row["expense_total"] = new_total
    class_row["expense_net"] = new_net
    waiver = round(float(new_total) - float(new_net), 2)
    if waiver > 0:
        class_row["waiver_amount"] = waiver
        if not (class_row.get("net_line") or "").strip():
            class_row["net_line"] = (
                "Total annual operating expenses after fee waiver and/or "
                f"expense reimbursement {new_net}%"
            )
    else:
        class_row.pop("waiver_amount", None)
        class_row.pop("net_line", None)
    acc = rev.get("newer_accession")
    if acc:
        class_row["accession"] = acc
        url = doc_urls.get(acc)
        if url:
            class_row["filing_url"] = strip_text_fragment(url)
        if rev.get("newer_form"):
            class_row["form"] = rev["newer_form"]
        if rev.get("newer_date"):
            class_row["filing_date"] = rev["newer_date"]
    return True


def apply_etf_fee_review(data, review_rows=None, review_path=None, db_path=None, source_year=None):
    """Annotate ETF tab classes from the etf11 review. Returns a stats dict.

    result=c rows get the later filing's fee figures (verified against cached
    filings). Every matched class gets a currency_note, a plain document link,
    an EDGAR index link, and the landing-pending reason. No text-fragment
    links are written. Fund and class names are not changed. A missing review
    file is a no-op.
    """
    if review_rows is None:
        review_rows = load_etf_fee_currency_review(review_path)
    year = source_year or (data.get("meta") or {}).get("source_year")
    doc_urls = load_filing_doc_urls(data, db_path=db_path)
    stats = {
        "annotated": 0,
        "updated_fees": 0,
        "labeled_links": 0,
        "not_current": 0,
        "missing": 0,
        "class_ids": [],
    }
    labeled = [
        r for r in review_rows or []
        if (r.get("tab") or "ETF") == "ETF"
        and (r.get("label") or r.get("result") in ("a", "b", "c"))
    ]
    seen = set()
    for r in data.get("rows") or []:
        touched = False
        for c in r.get("classes") or []:
            rev = review_for_etf_class(r, c, labeled)
            if not rev:
                continue
            touched = True
            seen.add(rev.get("class_id") or c.get("class_id"))
            updated = False
            if rev.get("result") == "c":
                updated = _apply_fee_change(c, rev, doc_urls)
                if updated:
                    stats["updated_fees"] += 1
            # Always use a plain document URL plus the EDGAR index; never a fragment.
            if c.get("filing_url"):
                c["filing_url"] = strip_text_fragment(c["filing_url"])
            acc = c.get("accession")
            index = filing_index_url(acc)
            if index:
                c["index_url"] = index
            c["link_label"] = LANDING_PENDING_REASON
            stats["labeled_links"] += 1
            note = display_note(rev, _shown_date_for_display(rev, c, updated))
            if note:
                c["currency_note"] = note
                stats["annotated"] += 1
            date = c.get("filing_date") or ""
            if year and date and date[:4].isdigit() and int(date[:4]) < int(year):
                c["fee_not_current_note"] = (
                    f"Fees from filing dated {date} (not the current year)."
                )
                stats["not_current"] += 1
            else:
                c.pop("fee_not_current_note", None)
            stats["class_ids"].append(c.get("class_id"))
        if touched:
            # Refresh the mixed-filing card note from the (possibly updated) class accessions.
            accs = {c["accession"] for c in r.get("classes") or [] if c.get("accession")}
            if len(accs) > 1:
                r["filing_note"] = ETF_MIXED_NOTE
            else:
                r.pop("filing_note", None)
    expected = {r.get("class_id") for r in labeled if r.get("class_id")}
    stats["missing"] = len(expected - seen)
    meta = data.get("meta")
    if isinstance(meta, dict):
        meta["links_mixed"] = sum("filing_note" in r for r in data.get("rows") or [])
    return stats

def apply_etf_review_notes(data, review_rows=None, review_path=None):
    """Set currency_note on every matching ETF class that lacks one. Labels only.

    Does not change fee values, links, names, or an existing currency_note.
    A missing review file is a no-op. Returns how many notes were added.
    """
    if review_rows is None:
        review_rows = load_all_etf_review_rows(review_path)
    labeled = [
        r for r in review_rows or []
        if (r.get("tab") or "ETF") == "ETF"
        and (r.get("label") or r.get("result") in ("a", "b", "c"))
    ]
    n = 0
    for r in data.get("rows") or []:
        for c in r.get("classes") or []:
            if (c.get("currency_note") or "").strip():
                continue
            rev = review_for_etf_class(r, c, labeled)
            if not rev:
                continue
            note = display_note(rev, _shown_date_for_display(rev, c, False))
            if note:
                c["currency_note"] = note
                n += 1
    return n
