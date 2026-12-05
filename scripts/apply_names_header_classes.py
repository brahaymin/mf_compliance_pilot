#!/usr/bin/env python3
"""Share classes and tickers for Names rows that have trust and CIK only (id_match "header_filer").

Those rows' funds were not tied to a series by name, but their row carries the SEC series ID, and the
filing's own SEC header (<accession>.hdr.sgml) lists that series ID with its share classes
(CLASS-CONTRACT-ID, CLASS-CONTRACT-NAME, CLASS-CONTRACT-TICKER-SYMBOL). This step reads the header and
copies the classes listed under exactly that series ID: a match by SEC ID, not by name. The row becomes
id_match "header_series". Trust and CIK are unchanged (they came from the same header's single filer).

Nothing is guessed: a series the header does not list, or lists twice with different classes, stays as
it is. The run stops if a ticker would sit on two funds.

  python scripts/apply_names_header_classes.py --mf-scripts ../mf_compliance/scripts [--dry-run]

sec.gov only, at most 1 request per second (scripts/sec_rate.py), SEC_USER_AGENT from the environment,
never printed. Headers are cached under --cache so a rerun sends nothing.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import apply_names_identifiers as ids  # noqa: E402
import sec_rate  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
NAMES = REPO / "names_policy80.json"


def classes_for(header: dict, sid: str) -> list[dict] | None:
    """The share classes the header lists under series `sid`, or None if it does not list it."""
    hit = [s for s in header["series"] if s["series_id"] == sid]
    if len(hit) != 1:
        return None
    out = []
    for c in hit[0]["classes"]:
        cid = c.get("class_contract_id") or ""
        if not ids.CLASS_ID.match(cid):
            raise ids.IdentifierError(f"{sid}: unexpected class id {cid!r}")
        t = (c.get("ticker") or "").strip().upper()
        if t and not ids.TICKER.match(t):
            raise ids.IdentifierError(f"{sid}: unexpected ticker {t!r}")
        out.append({"class_contract_id": cid, "class_name": (c.get("class_name") or "").strip(), "ticker": t,
                    "source": "header"})
    return out


def upgrade(row: dict, header: dict) -> bool:
    """Add the classes and tickers of the row's series from the header. True if the row changed."""
    if row.get("id_match") != "header_filer":
        return False
    cls = classes_for(header, row["series_id"])
    if not cls:
        return False
    row["share_classes"] = cls
    row["tickers"] = list(dict.fromkeys(c["ticker"] for c in cls if c["ticker"]))
    row["id_match"] = "header_series"
    return True


def header_url(row: dict) -> str:
    u = row["sec_filing_url"].split("#")[0]
    folder = u.rsplit("/", 1)[0]
    return f"{folder}/{row['accession']}.hdr.sgml"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--mf-scripts", required=True, help="mf_compliance/scripts (sec_identifiers.parse_header)")
    ap.add_argument("--cache", default=str(REPO / ".cache" / "headers"))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    sys.path.insert(0, a.mf_scripts)
    from sec_identifiers import parse_header  # noqa: E402

    data = json.loads(NAMES.read_text(encoding="utf-8"))
    todo = [r for r in data["rows"] if r.get("id_match") == "header_filer"]
    cache = Path(a.cache)
    cache.mkdir(parents=True, exist_ok=True)
    need = sorted({r["accession"]: r for r in todo if not (cache / f"{r['accession']}.hdr.sgml").exists()}.values(),
                  key=lambda r: r["accession"])
    if need:
        ua = os.environ.get("SEC_USER_AGENT", "").strip() or os.environ.get("EDGAR_IDENTITY", "").strip()
        if not ua:
            raise SystemExit("set SEC_USER_AGENT (never printed)")
        with sec_rate.SecGate() as gate:      # SEC fair access: 1 request per second, one SEC script per machine
            for i, r in enumerate(need, 1):
                gate.wait()
                req = urllib.request.Request(header_url(r), headers={"User-Agent": ua})
                with urllib.request.urlopen(req, timeout=120) as resp:
                    (cache / f"{r['accession']}.hdr.sgml").write_bytes(resp.read())
                if i % 50 == 0:
                    print(f"  headers read: {i} of {len(need)}", flush=True)
    counts = collections.Counter()
    for r in todo:
        header = parse_header((cache / f"{r['accession']}.hdr.sgml").read_text(encoding="utf-8", errors="replace"))
        if upgrade(r, header):
            counts["upgraded"] += 1
            counts["upgraded_with_tickers"] += bool(r["tickers"])
        else:
            counts["unchanged"] += 1
    owner = {}
    for r in data["rows"]:
        for t in r["tickers"]:
            if owner.setdefault(t, r["series_id"]) != r["series_id"]:
                raise SystemExit(f"ticker {t} on two funds: {owner[t]} and {r['series_id']}: stopping")
    im = data["meta"]["identifiers"]
    im.update(rows_trust_only=sum(1 for r in data["rows"] if r["id_match"] == "header_filer"),
              rows_series_classes=sum(1 for r in data["rows"] if r["id_match"] == "header_series"),
              rows_with_tickers=sum(1 for r in data["rows"] if r["tickers"]), distinct_tickers=len(owner))
    im["rule"] = ("All identifiers when the fund was tied to this filing's series by the SEC header or an exact "
                  "SEC fund-list name match (id_match header / sec_list). Otherwise trust, CIK and 811- only "
                  "when the filing's SEC header lists the series and has a single filer (header_filer), plus "
                  "the share classes and tickers the header lists under that series ID (header_series). "
                  "Otherwise left blank, never guessed.")
    print(json.dumps({**dict(counts), "rows_with_tickers": im["rows_with_tickers"],
                      "distinct_tickers": im["distinct_tickers"]}, indent=1))
    if not a.dry_run:
        NAMES.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
