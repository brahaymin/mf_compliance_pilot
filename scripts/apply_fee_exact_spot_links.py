#!/usr/bin/env python3
"""Add exact-spot fee_schedule and waiver anchors to fee_changes.json.

Uses the shared block-aware normalizer in scripts/anchors.py. Reads cached
primary documents and series/class identity (name, ticker, series/class IDs,
sibling funds in the same filing) from the v1 MF DB (mode=ro,
PRAGMA query_only=ON). No EDGAR fetches.

Labeled rows keep a visible no-anchor note and a specific reason.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from collections import OrderedDict, defaultdict
from datetime import datetime, timezone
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


def open_db(path=DB):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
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


def load_identities(con, series_ids, accessions):
    """Fund name, tickers, class IDs, and per-filing sibling funds (read-only)."""
    by_series = {s: {"tickers": [], "class_ids": [], "class_names": []} for s in series_ids}
    if series_ids:
        q = """
            SELECT f.series_id, sc.class_contract_id, sc.ticker, sc.class_name
            FROM funds f
            JOIN share_classes sc ON sc.fund_id = f.fund_id
            WHERE f.series_id IN ({})
        """.format(",".join("?" * len(series_ids)))
        for sid, cid, ticker, cname in con.execute(q, list(series_ids)):
            rec = by_series.setdefault(
                sid, {"tickers": [], "class_ids": [], "class_names": []}
            )
            if ticker and ticker != "[NULL]" and ticker not in rec["tickers"]:
                rec["tickers"].append(ticker)
            if cid and cid not in rec["class_ids"]:
                rec["class_ids"].append(cid)
            if cname and cname not in rec["class_names"]:
                rec["class_names"].append(cname)
    siblings = defaultdict(list)
    if accessions:
        q = """
            SELECT fi.accession, f.series_id, f.fund_name
            FROM filings fi
            JOIN filing_classes fc ON fc.filing_id = fi.filing_id
            JOIN funds f ON f.series_id = fc.series_id
            WHERE fi.accession IN ({})
            GROUP BY fi.accession, f.series_id
        """.format(",".join("?" * len(accessions)))
        for acc, sid, name in con.execute(q, list(accessions)):
            siblings[acc].append({"series_id": sid, "fund_name": name})
    return by_series, siblings


def side_values(rows, side, field):
    key = "new" if side == "new" else "old"
    return sorted({abs(float(r[key])) for r in rows if r.get("field") == field})


def item_for(r0, rows, side, ident, siblings_for_acc):
    series = r0["series_id"]
    self_ident = ident.get(series) or {}
    tickers = list(self_ident.get("tickers") or [])
    # Row-level ticker (when present) comes first.
    row_tickers = []
    for r in rows:
        t = r.get("ticker")
        if t and t not in row_tickers:
            row_tickers.append(t)
    for t in tickers:
        if t not in row_tickers:
            row_tickers.append(t)
    sib_names, sib_tickers, sib_ids = [], [], []
    for sib in siblings_for_acc:
        if sib["series_id"] == series:
            continue
        if sib.get("fund_name"):
            sib_names.append(sib["fund_name"])
        other = ident.get(sib["series_id"]) or {}
        sib_tickers.extend(other.get("tickers") or [])
        sib_ids.extend(other.get("class_ids") or [])
        if sib["series_id"]:
            sib_ids.append(sib["series_id"])
    return {
        "fund_name": r0["fund_name"],
        "series_id": series,
        "tickers": row_tickers,
        "class_ids": list(self_ident.get("class_ids") or []),
        "class_names": list(self_ident.get("class_names") or []),
        "sibling_fund_names": sib_names,
        "sibling_tickers": sib_tickers,
        "sibling_class_ids": sib_ids,
        "other_funds_count": len(sib_names),
        "totals": side_values(rows, side, "total"),
        "waivers": side_values(rows, side, "waiver"),
    }


def apply_located(row, side, kind, located, base):
    note_key = f"{'doc' if kind == 'fee_schedule' else 'waiver'}_link_note_{side}"
    reason_key = f"{'doc' if kind == 'fee_schedule' else 'waiver'}_link_reason_{side}"
    url_key = f"{'doc' if kind == 'fee_schedule' else 'waiver'}_url_{side}"
    if located["anchor_type"] != "labeled" and located.get("anchor"):
        row[url_key] = base + located["anchor"]
        row.pop(note_key, None)
        row.pop(reason_key, None)
        return base + located["anchor"]
    row[url_key] = base
    row[note_key] = LABEL
    row[reason_key] = located.get("reason") or "no exact-spot anchor"
    return base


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
        "start": located.get("start"),
        "end": located.get("end"),
        "prefix": located.get("prefix"),
        "suffix": located.get("suffix"),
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
    series_ids = sorted({r["series_id"] for r in data["rows"]})
    con = open_db()
    try:
        fmap = filings_map(con, accs)
        # Also load identities for sibling series found on these filings.
        ident, siblings = load_identities(con, series_ids, accs)
        extra_series = sorted({
            s["series_id"]
            for rows in siblings.values()
            for s in rows
            if s["series_id"] not in ident
        })
        if extra_series:
            extra, _ = load_identities(con, extra_series, [])
            ident.update(extra)
    finally:
        con.close()

    cache = anchors.DocumentCache()
    fixture_rows = []
    urls = {}

    for rows in groups.values():
        r0 = rows[0]
        series = r0["series_id"]
        need_waiver = any(r["field"] in ("waiver", "net") for r in rows)
        for side in ("new", "prior"):
            acc = r0[f"filing_accession_{side}"]
            meta = fmap[acc]
            doc = cache.get(meta["path"])
            base = meta["edgar_url"].split("#", 1)[0]
            item = item_for(r0, rows, side, ident, siblings.get(acc) or [])
            fee = anchors.locate_fee_schedule(doc, item)
            fee_url = apply_located(r0, side, "fee_schedule", fee, base)
            # apply_located writes onto r0; copy onto every row in the group later
            fixture_rows.append(rec(acc, series, "fee_schedule", fee, doc.sha256, fee_url))
            wav_url = None
            wav = None
            if need_waiver:
                wav = anchors.locate_waiver(doc, item)
                wav_url = apply_located(r0, side, "waiver", wav, base)
                fixture_rows.append(rec(acc, series, "waiver", wav, doc.sha256, wav_url))
            urls[(series, side)] = {
                "fee_url": fee_url,
                "wav_url": wav_url,
                "doc_note": r0.get(f"doc_link_note_{side}"),
                "doc_reason": r0.get(f"doc_link_reason_{side}"),
                "wav_note": r0.get(f"waiver_link_note_{side}"),
                "wav_reason": r0.get(f"waiver_link_reason_{side}"),
            }

    for r in data["rows"]:
        for side in ("new", "prior"):
            pack = urls[(r["series_id"], side)]
            r[f"doc_url_{side}"] = pack["fee_url"]
            r[f"waiver_url_{side}"] = pack["wav_url"]
            if pack["doc_note"]:
                r[f"doc_link_note_{side}"] = pack["doc_note"]
                r[f"doc_link_reason_{side}"] = pack["doc_reason"]
            else:
                r.pop(f"doc_link_note_{side}", None)
                r.pop(f"doc_link_reason_{side}", None)
            if pack["wav_url"] is None:
                r.pop(f"waiver_link_note_{side}", None)
                r.pop(f"waiver_link_reason_{side}", None)
            elif pack["wav_note"]:
                r[f"waiver_link_note_{side}"] = pack["wav_note"]
                r[f"waiver_link_reason_{side}"] = pack["wav_reason"]
            else:
                r.pop(f"waiver_link_note_{side}", None)
                r.pop(f"waiver_link_reason_{side}", None)

    types = {}
    for rec_ in fixture_rows:
        types[rec_["anchor_type"]] = types.get(rec_["anchor_type"], 0) + 1
    timing = cache.timing()
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    meta = data.setdefault("meta", {})
    meta["link_fix_generated_at"] = generated
    meta["link_fix_counts"] = {
        "fee_schedule": sum(1 for r in fixture_rows if r["key"]["rule_type"] == "fee_schedule"),
        "waiver": sum(1 for r in fixture_rows if r["key"]["rule_type"] == "waiver"),
        "by_type": types,
        "parse_seconds_median": timing["parse_seconds_median"],
        "parse_seconds_max": timing["parse_seconds_max"],
        "docs_parsed": timing["docs"],
        "source": "v1 MF DB filings.edgar_url + cached local_path + series/class identity (read-only); no EDGAR fetches",
    }
    FEES.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    payload = {
        "generated_at": generated,
        "source": meta["link_fix_counts"]["source"],
        "timing": timing,
        "counts": {
            "rows": len(fixture_rows),
            "fee_schedule": meta["link_fix_counts"]["fee_schedule"],
            "waiver": meta["link_fix_counts"]["waiver"],
            "unique_start": types.get("unique_start", 0),
            "range": types.get("range", 0),
            "context": types.get("context", 0),
            "labeled": types.get("labeled", 0),
            "by_type": types,
        },
        "rows": fixture_rows,
    }
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    labeled = [r for r in fixture_rows if r["anchor_type"] == "labeled"]
    print(
        f"wrote {FEES.name} and {FIXTURE.relative_to(ROOT)}: "
        f"{payload['counts']} labeled={len(labeled)}"
    )
    for r in labeled:
        print(" LABELED", r["key"], r.get("reason"))


if __name__ == "__main__":
    apply()
