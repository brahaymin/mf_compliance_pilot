"""Synthetic-database helpers for pilot refresh tests. Synthetic data only."""
from __future__ import annotations

import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"



def make_db(path, *, filings=None, structured_rules=None, funds=None, share_classes=None):
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE filings (
            filing_id INTEGER PRIMARY KEY,
            form_type TEXT,
            accession TEXT,
            filing_date TEXT,
            edgar_url TEXT
        );
        CREATE TABLE funds (
            fund_id INTEGER PRIMARY KEY,
            cik TEXT,
            series_id TEXT,
            fund_name TEXT,
            family TEXT
        );
        CREATE TABLE share_classes (
            class_id INTEGER PRIMARY KEY,
            fund_id INTEGER,
            ticker TEXT,
            class_name TEXT,
            class_contract_id TEXT
        );
        CREATE TABLE structured_rules (
            rule_id INTEGER PRIMARY KEY,
            category TEXT,
            description TEXT,
            condition_text TEXT,
            source_snippet TEXT,
            ticker TEXT,
            fund_family TEXT,
            accession TEXT,
            form_type TEXT,
            filing_date TEXT,
            intermediary TEXT,
            status TEXT
        );
        CREATE TABLE waiver_rules (
            rule_id INTEGER PRIMARY KEY
        );
        """
    )
    if funds:
        conn.executemany(
            "INSERT INTO funds(fund_id, cik, series_id, fund_name, family) VALUES (?,?,?,?,?)",
            funds,
        )
    if share_classes:
        conn.executemany(
            "INSERT INTO share_classes(class_id, fund_id, ticker, class_name, class_contract_id) VALUES (?,?,?,?,?)",
            share_classes,
        )
    if filings:
        conn.executemany(
            "INSERT INTO filings(filing_id, form_type, accession, filing_date, edgar_url) VALUES (?,?,?,?,?)",
            filings,
        )
    if structured_rules:
        conn.executemany(
            """INSERT INTO structured_rules(
                rule_id, category, description, condition_text, source_snippet,
                ticker, fund_family, accession, form_type, filing_date, intermediary, status
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            structured_rules,
        )
    conn.commit()
    conn.close()
    return path


def names_contract_answer(data: dict, rows: list[dict] | None = None, total: int | None = None) -> dict:
    """Rows of the site's Names data file, shaped as the API's "names" contract hands them over (API repository,
    contracts/v1/names.md), so a test can stand in for the API when it draws the Names rule page. The real
    answer is the API's work and is tested there; this only renames the fields the way the contract does."""
    meta = data.get("meta") or {}
    labels = meta.get("labels") or {}
    rows = data["rows"] if rows is None else rows
    ver = meta.get("verification") or {}
    person = ver.get("person_review") or {}
    stamps = [meta.get("generated_at") or ""] + [u.get("applied_at") or "" for u in meta.get("daily_updates") or []]

    def one(r: dict) -> dict:
        return {
            "fund_name": r.get("fund_name") or None, "sec_list_name": r.get("sec_list_name") or None,
            "name_class": r.get("name_class") or None, "name_note": r.get("name_note") or None,
            "formerly_named": [{"name": f.get("name"), "years": f.get("years") or None} for f in r.get("formerly_named") or []],
            "series_id": r.get("series_id") or None, "trust": r.get("trust") or None,
            "cik": int(r["cik"]) if str(r.get("cik") or "").isdigit() else None, "file_no_811": r.get("file_no_811") or None,
            "share_classes": r.get("share_classes") or [], "tickers": r.get("tickers") or [],
            "id_match": r.get("id_match") or None, "other_funds_count": r.get("other_funds_count") or 0,
            "row_role": r.get("row_role") or "policy",
            "labels": [{"id": i, "label": (labels.get(i) or {}).get("label", i)} for i in r.get("labels") or []],
            "status_note": r.get("status_note") or None, "note": r.get("note") or None,
            "quote": r.get("policy_sentence"), "form_type": r.get("form") or None, "filing_date": r.get("filing_date"),
            "accession": r.get("accession"), "link": r.get("sec_filing_url"),
        }
    return {
        "contract": "names", "version": "1.0", "source": "database",
        "data_through": max((r["filing_date"] for r in data["rows"]), default=None),
        "question": {"q": "", "ticker": [], "label": [], "form": None, "role": None, "filed_from": None, "filed_to": None,
                     "latest_only": False, "series_id": None, "accession": None},
        "total": len(rows) if total is None else total, "all_rows": len(data["rows"]), "offset": 0, "limit": 100,
        "rows": [one(r) for r in rows],
        "menus": {"labels": [{"id": k, "label": v.get("label", k), "rule": v.get("rule")} for k, v in labels.items()],
                  "forms": sorted({r["form"] for r in data["rows"] if r.get("form")}),
                  "roles": [{"id": "policy", "label": "The 80% policy"},
                            {"id": "notice", "label": "A notice about the policy (not the policy itself)"}]},
        "about": {"last_updated": max((s for s in stamps if s), default=None), "checked_on": ver.get("checked_at"),
                  "rows_checked": ver.get("rows"), "quotes_checked": ver.get("quote_checked"),
                  "links_checked": ver.get("highlight_checked"),
                  "person_review": ({"n": person["n"], "correct": person["correct"], "checked_on": person.get("checked_at")}
                                    if "n" in person and "correct" in person else None)},
    }
