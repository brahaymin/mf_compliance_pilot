#!/usr/bin/env python3
"""Add SEC identifiers (trust, CIK, 811- number, share classes, tickers) to the Names rows.

Source: the full site comparison run in the private mf_compliance repo
(results/names_rule/site-compare-all-2026-12/): identifiers.json, built from each filing's own SEC
header and the SEC's mutual fund ticker list, and accepted.jsonl, whose match_status says how each
extracted fund was tied to its SEC series.

A Names row (one fund = SEC series, one filing = accession) gets identifiers only when both hold:
  - identifiers.json has an entry for exactly that accession and series ID, and
  - accepted.jsonl tied a policy from that filing to that series by the filing's SEC header
    ("header") or by an exact name match on the SEC fund list ("sec_list").
Every other row keeps the fields blank. Nothing is guessed or carried over from another filing.

Fields written on every row (blank when not matched):
  trust          registrant (trust) name, as the SEC header gives it
  cik            registrant CIK, digits without leading zeros
  file_no_811    Investment Company Act file number (811-...)
  share_classes  [{class_contract_id, class_name, ticker, source}] in header order; ticker "" if none;
                 source "header" or "sec_ticker_file"
  tickers        the share classes' tickers (uppercase, no duplicates), for search and the ticker filter
  id_match       how the fund was tied to its series: "header", "sec_list", or "" (not matched)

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


def load(results: Path) -> tuple[dict, dict]:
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
    return series, status


def identifiers_for(row: dict, series: dict, status: dict) -> dict:
    key = (row["accession"], row["series_id"])
    s = series.get(key)
    how = status.get(key) or set()
    if s is None or len(how) != 1 or next(iter(how)) not in MATCHES:
        return blank()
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


def apply(data: dict, series: dict, status: dict) -> collections.Counter:
    counts = collections.Counter()
    owner = {}
    for row in data["rows"]:
        ids = identifiers_for(row, series, status)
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
        "rule": "Filled only when the fund was tied to this filing's series by the SEC header or an exact "
                "SEC fund-list name match; otherwise left blank, never guessed.",
        "rows_matched": counts["rows"] - counts["matched_none"],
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
    series, status = load(Path(a.results))
    counts = apply(data, series, status)
    print(json.dumps(dict(sorted(counts.items())), indent=1))
    if not a.dry_run:
        # newline="\n": the published file uses Unix line ends on every OS (its sha256 is in the definition)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
