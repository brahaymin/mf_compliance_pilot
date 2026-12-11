#!/usr/bin/env python3
"""Build rules_library.json: sales-charge waivers, breakpoints and discount privileges for the Search page.

Input: the accepted rows of a waivers_extract run in mf_compliance (results/waivers/<run>/accepted.jsonl, and
its waves <run>-w1 ... when it was sent in waves). Only rows that pass every automatic check are published:
  - the quote is in the filing word for word (quote_check pass);
  - the row is tied to SEC series IDs by the fund's exact name on the SEC list, or by an "all funds" statement
    (id_match series_name or all_funds; looser name matches stay off the page);
  - no review reason (unmatched class, low model confidence, a blanked field).
Intermediary appendices (broker-specific lists) are not published yet.

Every published row says that a person has not checked it (label unchecked). The link opens the filing at
the quoted sentence when the quote is one sentence; a table row (cells joined with " | ") opens the filing.

  python scripts/build_rules_library.py --results ../mf_compliance/results/waivers --run sample50-2026-12-04
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "rules_library.json"
KINDS = {"waivers": "Sales-charge waiver", "breakpoints": "Breakpoint", "privileges": "Discount privilege"}
STRONG = {"series_name", "all_funds"}
TEXT_FIELDS = ("who_qualifies", "conditions", "limits", "accounts_included", "accounts_excluded")


def run_rows(results: Path, run: str) -> list[dict]:
    waves = sorted(results.glob(f"{run}-w*"), key=lambda p: int(p.name.rsplit("-w", 1)[1]))
    dirs = [p for p in waves if (p / "accepted.jsonl").exists()] or [results / run]
    return [json.loads(x) for d in dirs if (d / "accepted.jsonl").exists()
            for x in (d / "accepted.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]


def link(url: str, quote: str, kind: str = "") -> tuple[str, bool]:
    if kind == "breakpoints" or " | " in quote or "\n" in quote:      # table cells: no highlight
        return url, False
    return url + "#:~:text=" + urllib.parse.quote(quote, safe=""), True


def summary(r: dict) -> str:
    """One plain line from the row's fields (never new facts: only what the model read from the quote)."""
    k = r["kind"]
    if k == "breakpoints":
        lo, hi = r.get("amount_from"), r.get("amount_to")
        rng = (f"${lo:,.0f}" if lo is not None else "") + (f" to ${hi:,.0f}" if hi is not None else " and over")
        pct = r.get("pct_offering_price")
        return f"{r.get('schedule_label') or 'Sales charge'}: {rng.strip()}" + (f", {pct}% of offering price" if pct is not None else "")
    bits = [r.get(f) for f in TEXT_FIELDS if r.get(f)]
    head = (r.get("waiver_category") or r.get("privilege_type") or "").replace("_", " ")
    return "; ".join([b for b in [head.capitalize() if head else None, *bits] if b])[:400]


def publishable(r: dict) -> bool:
    return (r.get("kind") in KINDS and r.get("quote_check") == "pass" and r.get("id_match") in STRONG
            and not r.get("review") and r.get("series_ids"))


def build(results: Path, runs: list[str]) -> dict:
    rows, seen, sources = [], set(), []
    for run in runs:
        got = run_rows(results, run)
        man = results / run / "manifest.jsonl"
        trust = {f["accession"]: f.get("trust") for f in
                 (json.loads(x) for x in man.read_text(encoding="utf-8").splitlines() if x.strip())} if man.exists() else {}
        sources.append({"run": run, "accepted_rows": len(got)})
        for r in got:
            if not publishable(r):
                continue
            key = (r["accession"], r["kind"], " ".join(r["quote"].split()))
            if key in seen:
                continue
            seen.add(key)
            url, exact = link(r["document_url"], r["quote"], r["kind"])
            rows.append({
                "kind": r["kind"], "kind_label": KINDS[r["kind"]],
                "fund_name": (f"All funds of {trust[r['accession']]}" if r.get("id_match") == "all_funds"
                              and trust.get(r["accession"]) else r.get("fund_name")),
                "trust": trust.get(r["accession"]), "class_scope": r.get("class_scope"),
                "series_ids": r["series_ids"], "tickers": r.get("tickers") or [],
                "accession": r["accession"], "form": r.get("form_type"), "filing_date": r["filing_date"],
                "quote": r["quote"], "summary": summary(r), "section_heading": r.get("section_heading"),
                "charge_type": r.get("charge_type"), "category": r.get("waiver_category") or r.get("privilege_type"),
                "sec_filing_url": url, "exact_spot": exact, "labels": ["unchecked"],
            })
    rows.sort(key=lambda x: (x["fund_name"] or "", x["kind"], x["filing_date"], x["accession"]))
    return {"meta": {"source": "SEC EDGAR public filings", "sources": sources,
                     "item": "Sales-charge waivers, breakpoints and discount privileges (FINRA Regulatory Notice 21-07)",
                     "method": "Extracted by Claude from each filing; kept only if the quote appears in the filing "
                               "word for word and the fund is tied to its SEC series ID. Not yet checked by a person.",
                     "filings": len({r["accession"] for r in rows}), "row_count": len(rows)},
            "rows": rows}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--results", required=True, help="mf_compliance results/waivers")
    ap.add_argument("--run", action="append", required=True)
    a = ap.parse_args(argv)
    data = build(Path(a.results), a.run)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=0, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(data["meta"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
