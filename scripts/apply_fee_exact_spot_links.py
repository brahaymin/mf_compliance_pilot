#!/usr/bin/env python3
"""Add exact-spot fee_schedule and waiver anchors to fee_changes.json.

Uses only cached primary documents from the v1 MF DB (mode=ro,
PRAGMA query_only=ON). No EDGAR fetches.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from collections import OrderedDict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import anchors  # noqa: E402

DB = Path("/workspace/mf_compliance/data/mf_compliance.db")
DATA = Path("/workspace/mf_compliance")
FEES = ROOT / "fee_changes.json"
FIXTURE = ROOT / "tests" / "fixtures" / "fee_link_anchors.json"
TAB = "Fee Changes"
LABEL = anchors.LABEL


def open_db():
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    return con


def filings_map(con, accs):
    out = {}
    for acc in accs:
        row = con.execute(
            "SELECT edgar_url, local_path FROM filings WHERE accession=?", (acc,)
        ).fetchone()
        if not row or not row[0] or not row[1]:
            raise SystemExit(f"missing filings row for {acc}")
        path = DATA / row[1]
        if not path.is_file():
            raise SystemExit(f"missing cached filing {path}")
        out[acc] = {"edgar_url": row[0], "path": path}
    return out


def side_values(rows, side, field):
    key = "new" if side == "new" else "old"
    return sorted({abs(float(r[key])) for r in rows if r.get("field") == field})


def rec(accession, data_point_id, rule_type, located, sha, url):
    return {
        "key": {
            "accession": accession,
            "tab": TAB,
            "data_point_id": data_point_id,
            "rule_type": rule_type,
        },
        "anchor": located.get("anchor"),
        "match_count": located.get("match_count"),
        "anchor_type": located["anchor_type"],
        "doc_sha256": sha,
        "reason": located.get("reason"),
        "unique": located["anchor_type"] != "labeled",
        "url": url,
    }


def apply():
    data = json.loads(FEES.read_text(encoding="utf-8"))
    groups = OrderedDict()
    for r in data["rows"]:
        groups.setdefault(r["series_id"] + "|" + r["filing_accession_new"], []).append(r)

    accs = sorted({
        r[f"filing_accession_{side}"]
        for r in data["rows"]
        for side in ("new", "prior")
        if r.get(f"filing_accession_{side}")
    })
    con = open_db()
    try:
        fmap = filings_map(con, accs)
    finally:
        con.close()

    cache = anchors.DocumentCache()
    fixture_rows = []
    # series+side -> urls
    urls = {}

    for rows in groups.values():
        r0 = rows[0]
        series = r0["series_id"]
        name = r0["fund_name"]
        need_waiver = any(r["field"] in ("waiver", "net") for r in rows)
        for side in ("new", "prior"):
            acc = r0[f"filing_accession_{side}"]
            meta = fmap[acc]
            doc = cache.get(meta["path"])
            base = meta["edgar_url"]
            fee = anchors.locate_fee_schedule(doc, {
                "fund_name": name,
                "totals": side_values(rows, side, "total"),
            })
            if fee["anchor_type"] == "labeled" or not fee.get("anchor"):
                fee_url = base
            else:
                fee_url = base + fee["anchor"]
            fixture_rows.append(rec(acc, series, "fee_schedule", fee, doc.sha256, fee_url))
            wav_url = None
            if need_waiver:
                wav = anchors.locate_waiver(doc, {
                    "fund_name": name,
                    "waivers": side_values(rows, side, "waiver"),
                })
                if wav["anchor_type"] != "labeled" and wav.get("anchor"):
                    wav_url = base + wav["anchor"]
                else:
                    wav_url = base  # labeled fallback; apply should not hit this
                fixture_rows.append(rec(acc, series, "waiver", wav, doc.sha256, wav_url))
            urls[(series, side)] = (fee_url, wav_url)

    for r in data["rows"]:
        for side in ("new", "prior"):
            fee_url, wav_url = urls[(r["series_id"], side)]
            r[f"doc_url_{side}"] = fee_url
            r[f"waiver_url_{side}"] = wav_url

    FEES.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    types = {}
    for rec_ in fixture_rows:
        types[rec_["anchor_type"]] = types.get(rec_["anchor_type"], 0) + 1
    payload = {
        "rows": fixture_rows,
        "parse_timing": cache.timing(),
        "counts": {
            "fee_schedule": sum(1 for r in fixture_rows if r["key"]["rule_type"] == "fee_schedule"),
            "waiver": sum(1 for r in fixture_rows if r["key"]["rule_type"] == "waiver"),
            "by_type": types,
        },
    }
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    labeled = [r for r in fixture_rows if r["anchor_type"] == "labeled"]
    print(
        f"wrote {FEES.name} and {FIXTURE.relative_to(ROOT)}: "
        f"{payload['counts']} labeled={len(labeled)}"
    )
    if labeled:
        for r in labeled:
            print(" LABELED", r["key"], r.get("reason"))
        raise SystemExit("expected 0 labeled fee/waiver anchors")


if __name__ == "__main__":
    apply()
