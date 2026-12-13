"""Database query engine: read-only lookups against the Postgres rules database (Supabase).

Shared by the website's API (api/fund.py) and, later, the MCP server, so both give the same answers.
It connects as mf_reader, which can read only the published views (pub.*), never the private tables.
Every rule comes back with its accession number and an SEC link that opens the filing at the quote.
"""
from __future__ import annotations

import os
import re
from datetime import date
from decimal import Decimal
from typing import Any

SERIES = re.compile(r"^S\d{9}$")
TICKER = re.compile(r"^[A-Z]{1,6}$")
MAX_NAME_RESULTS = 20


class NotConfigured(RuntimeError):
    """The database connection is not set up here (the test switch is off)."""


def database_url() -> str:
    url = os.environ.get("MF_READER_DATABASE_URL", "").strip()
    if not url:
        raise NotConfigured("the database API is not switched on for this deployment")
    return url


def connect():
    """A short-lived read-only connection. prepare_threshold=None suits Supabase's transaction pooler."""
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(database_url(), row_factory=dict_row, prepare_threshold=None, connect_timeout=8,
                           options="-c default_transaction_read_only=on -c statement_timeout=5000")


def _clean(row: dict) -> dict:
    out = {}
    for k, v in row.items():
        if isinstance(v, Decimal):
            v = float(v)
        elif isinstance(v, date):
            v = v.isoformat()
        out[k] = v
    return out


def find_funds(con, q: str) -> list[dict]:
    """Funds whose name contains q (case-insensitive), at most 20, with their current tickers."""
    q = " ".join(q.split())[:100]
    if len(q) < 3:
        raise ValueError("type at least 3 letters of the fund name")
    rows = con.execute(
        """SELECT f.series_id, f.fund_name, f.trust, f.cik,
                  array(SELECT DISTINCT t.ticker FROM tickers t WHERE t.series_id = f.series_id AND t.current
                        ORDER BY 1) AS tickers
           FROM funds f WHERE f.fund_name ILIKE %s
           ORDER BY f.fund_name LIMIT %s""",
        ("%" + q.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_") + "%", MAX_NAME_RESULTS)).fetchall()
    return [_clean(r) for r in rows]


def resolve_series(con, series: str | None = None, ticker: str | None = None) -> str | None:
    """The fund's SEC series id, from a series id or a ticker (current tickers first)."""
    if series:
        series = series.strip().upper()
        if not SERIES.match(series):
            raise ValueError("a series id looks like S000012345")
        return series
    t = (ticker or "").strip().upper()
    if not TICKER.match(t):
        raise ValueError("a ticker is 1 to 6 letters")
    row = con.execute("SELECT series_id FROM tickers WHERE ticker = %s ORDER BY current DESC, valid_from DESC LIMIT 1",
                      (t,)).fetchone()
    return row["series_id"] if row else None


def fund_rules(con, series_id: str) -> dict[str, Any] | None:
    """One fund: who it is, its tickers, former names, every published rule (with citations) and fee changes."""
    fund = con.execute("SELECT series_id, fund_name, trust, cik, status FROM funds WHERE series_id = %s",
                       (series_id,)).fetchone()
    if not fund:
        return None
    tickers = con.execute(
        """SELECT ticker, class_name, class_contract_id, current FROM tickers WHERE series_id = %s
           ORDER BY current DESC, ticker""", (series_id,)).fetchall()
    former = con.execute(
        "SELECT former_name, valid_from, valid_to FROM former_names WHERE series_id = %s ORDER BY valid_from",
        (series_id,)).fetchall()
    rules = con.execute(
        """SELECT topic, topic_label, fund_name AS fund_name_as_written, class_scope, quote, section_heading,
                  form_type, filing_date, accession, sec_filing_url
           FROM rules WHERE %s = ANY(series_ids)
           ORDER BY filing_date DESC, topic, rule_id""", (series_id,)).fetchall()
    fees = con.execute(
        """SELECT ticker, field_label, old_value, new_value, prior_form, prior_date, prior_accession, prior_url,
                  new_form, new_date, new_accession, new_url
           FROM fee_changes WHERE series_id = %s ORDER BY new_date DESC, ticker, class_seq""", (series_id,)).fetchall()
    return {
        "fund": _clean(fund),
        "tickers": [_clean(r) for r in tickers],
        "former_names": [_clean(r) for r in former],
        "rules": [_clean(r) for r in rules],
        "fee_changes": [_clean(r) for r in fees],
        "counts": {"rules": len(rules), "fee_changes": len(fees)},
    }
