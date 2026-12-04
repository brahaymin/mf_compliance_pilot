#!/usr/bin/env python3
"""Add SEC identifiers (trust, CIK, 811- number, share classes, tickers) to the Names rows.

Source: the full site comparison run in the private mf_compliance repo
(results/names_rule/site-compare-all-2026-12/): identifiers.json, built from each filing's own SEC
header and the SEC's mutual fund ticker list, and accepted.jsonl, whose match_status says how each
extracted fund was tied to its SEC series.

A Names row (one fund = SEC series, one filing = accession) gets identifiers in one of two ways:
  1. Full identifiers (trust, CIK, 811-, share classes, tickers) when identifiers.json has an entry for
     exactly that accession and series ID, and accepted.jsonl tied a policy from that filing to that
     series by the filing's SEC header ("header") or an exact name match on the SEC fund list
     ("sec_list").
  2. Otherwise trust, CIK and 811- only ("header_filer") when that filing's SEC header lists the row's
     series and names exactly one filer: a single registrant files for every series it lists, so the
     trust is certain. Share classes and tickers stay blank (the header data kept for this run does not
     tie classes to such rows). A filing made jointly by several registrants gives no trust.
Every other row keeps the fields blank. Nothing is guessed or carried over from another filing.

Fields written on every row (blank when not matched):
  trust          registrant (trust) name, as the SEC header gives it
  cik            registrant CIK, digits without leading zeros
  file_no_811    Investment Company Act file number (811-...)
  share_classes  [{class_contract_id, class_name, ticker, source}] in header order; ticker "" if none;
                 source "header" or "sec_ticker_file"
  tickers        the share classes' tickers (uppercase, no duplicates), for search and the ticker filter
  id_match       "header", "sec_list" (way 1), "header_filer" (way 2), or "" (blank)

Re-running with the same inputs gives the same file. No network requests.

  python scripts/apply_names_identifiers.py --results DIR [--dry-run]
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
NAMES = REPO / "names_policy80.json"

FIELDS = ("trust", "cik", "file_no_811", "share_classes", "tickers", "id_match")
MATCHES = ("header", "sec_list")
TICKER = re.compile(r"^[A-Z0-9]{1,6}$")
FILE_NO = re.compile(r"^811-\d{3,6}(-\d{2})?$")   # e.g. 811-03480; a few carry a suffix (811-02968-99)
CLASS_ID = re.compile(r"^C\d{9}$")


class IdentifierError(ValueError):
    pass


def blank() -> dict:
    return {"trust": "", "cik": "", "file_no_811": "", "share_classes": [], "tickers": [], "id_match": ""}


def load(results: Path) -> tuple[dict, dict, dict]:
    idf = json.loads((results / "identifiers.json").read_text(encoding="utf-8"))
    series = {}
    for s in idf["series"]:
        k = (s["accession"], s["series_id"])
        if k in series:
            raise IdentifierError(f"two identifier entries for {k}")
        series[k] = s
    status = collections.defaultdict(set)
    with (results / "accepted.jsonl").open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                r = json.loads(line)
                if r.get("series_id"):
                    status[(r["accession"], r["series_id"])].add(r.get("match_status") or "")
    return series, status, idf.get("filings") or {}


def from_single_filer(row: dict, filings: dict) -> dict:
    """Way 2: trust, CIK and 811- from the filing's SEC header, when it lists this series and has one filer."""
    f = filings.get(row["accession"]) or {}
    filers = f.get("filers") or []
    if row["series_id"] not in (f.get("header_series") or []) or len(filers) != 1:
        return blank()
    one = filers[0]
    name = (one.get("name") or "").strip()
    cik = one.get("cik")
    if not name or cik in (None, ""):
        return blank()
    fno = (one.get("file_no_811") or "").strip()
    if fno and not FILE_NO.match(fno):
        raise IdentifierError(f"{row['accession']}: unexpected 811 number {fno!r}")
    out = blank()
    out.update(trust=name, cik=str(int(cik)), file_no_811=fno, id_match="header_filer")
    return out


def identifiers_for(row: dict, series: dict, status: dict, filings: dict | None = None) -> dict:
    key = (row["accession"], row["series_id"])
    s = series.get(key)
    how = status.get(key) or set()
    if s is None or len(how) != 1 or next(iter(how)) not in MATCHES:
        return from_single_filer(row, filings or {})
    out = blank()
    out["id_match"] = next(iter(how))
    out["trust"] = (s.get("registrant_name") or "").strip()
    cik = s.get("registrant_cik")
    out["cik"] = str(int(cik)) if cik not in (None, "") else ""
    fno = (s.get("investment_company_file_no") or "").strip()
    if fno and not FILE_NO.match(fno):
        raise IdentifierError(f"{key}: unexpected 811 number {fno!r}")
    out["file_no_811"] = fno
    for c in s.get("classes") or []:
        cid = c.get("class_contract_id") or ""
        if not CLASS_ID.match(cid):
            raise IdentifierError(f"{key}: unexpected class id {cid!r}")
        t = (c.get("ticker") or "").strip().upper()
        if t and not TICKER.match(t):
            raise IdentifierError(f"{key}: unexpected ticker {t!r}")
        out["share_classes"].append({"class_contract_id": cid, "class_name": (c.get("class_name") or "").strip(),
                                     "ticker": t, "source": c.get("source") or ""})
        if t and t not in out["tickers"]:
            out["tickers"].append(t)
    return out


def apply(data: dict, series: dict, status: dict, filings: dict | None = None) -> collections.Counter:
    counts = collections.Counter()
    owner = {}
    trust_of = {}
    for row in data["rows"]:
        ids = identifiers_for(row, series, status, filings)
        if ids["cik"] and trust_of.setdefault(row["series_id"], ids["cik"]) != ids["cik"]:
            raise IdentifierError(f"{row['series_id']}: two CIKs ({trust_of[row['series_id']]}, {ids['cik']})")
        row.update(ids)
        counts["rows"] += 1
        counts["matched_" + (ids["id_match"] or "none")] += 1
        counts["rows_with_tickers"] += bool(ids["tickers"])
        for t in ids["tickers"]:
            if owner.setdefault(t, row["series_id"]) != row["series_id"]:
                raise IdentifierError(f"ticker {t} on two funds: {owner[t]} and {row['series_id']}")
    counts["distinct_tickers"] = len(owner)
    data["meta"]["identifiers"] = {
        "source": "Each filing's SEC header (trust, CIK, 811- number, series, share classes, tickers) and "
                  "the SEC mutual fund ticker list; run names_rule site-compare-all-2026-12.",
        "rule": "All identifiers when the fund was tied to this filing's series by the SEC header or an exact "
                "SEC fund-list name match (id_match header / sec_list). Otherwise trust, CIK and 811- only "
                "when the filing's SEC header lists the series and has a single filer (header_filer). "
                "Otherwise left blank, never guessed.",
        "rows_matched": counts["rows"] - counts["matched_none"],
        "rows_trust_only": counts["matched_header_filer"],
        "rows_with_tickers": counts["rows_with_tickers"],
        "distinct_tickers": counts["distinct_tickers"],
    }
    return counts


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--results", required=True, help="mf_compliance results/names_rule/site-compare-all-2026-12")
    ap.add_argument("--names", default=str(NAMES))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    path = Path(a.names)
    data = json.loads(path.read_text(encoding="utf-8"))
    series, status, filings = load(Path(a.results))
    counts = apply(data, series, status, filings)
    print(json.dumps(dict(sorted(counts.items())), indent=1))
    if not a.dry_run:
        # newline="\n": the published file uses Unix line ends on every OS (its sha256 is in the definition)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
