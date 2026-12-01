#!/usr/bin/env python3
"""Point every Names View link at the primary document with an exact-spot highlight.

Uses scripts/anchors.py (names_policy locator only). Reads cached filings from
the v1 DB (mode=ro, query_only=ON). No EDGAR fetches.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import anchors  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
DB_DEFAULT = Path("/workspace/mf_compliance/data/mf_compliance.db")
MF_ROOT = Path("/workspace/mf_compliance")
NAMES_FILE = "names_policy80.json"
FIXTURE_FILE = Path("tests/fixtures/names_link_anchors.json")
INDEX_RE = re.compile(r"-index\.html?($|[?#])", re.I)
PRIMARY_RE = re.compile(
    r"^https://www\.sec\.gov/Archives/edgar/data/\d+/\d{18}/[A-Za-z0-9._-]+\.(?:htm|html)$",
    re.I,
)


def load_filings(db_path: Path, accessions: list[str]) -> dict:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    out = {}
    chunk = 400
    for i in range(0, len(accessions), chunk):
        part = accessions[i : i + chunk]
        q = "SELECT accession, edgar_url, local_path FROM filings WHERE accession IN ({})".format(
            ",".join("?" * len(part))
        )
        for acc, url, path in con.execute(q, part):
            out[acc] = {"edgar_url": (url or "").strip(), "local_path": path or ""}
    con.close()
    return out


def load_series_identities(db_path: Path, series_ids: list[str]) -> dict[str, dict]:
    """Tickers and series/class IDs from the v1 DB (read-only) keyed by series_id."""
    out: dict[str, dict] = {
        sid: {"tickers": [], "class_contract_ids": []}
        for sid in series_ids
        if sid
    }
    if not out:
        return out
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    sids = list(out)
    chunk = 400

    def _add(sid: str, ticker: str | None, class_id: str | None) -> None:
        rec = out.get(sid)
        if rec is None:
            return
        t = (ticker or "").strip().upper()
        if t and t not in rec["tickers"] and t not in {"[NULL]", "N/A", "NONE", "NULL"}:
            rec["tickers"].append(t)
        c = (class_id or "").strip().upper()
        if c and c not in rec["class_contract_ids"]:
            rec["class_contract_ids"].append(c)

    for i in range(0, len(sids), chunk):
        part = sids[i : i + chunk]
        ph = ",".join("?" * len(part))
        for sid, ticker, cid in con.execute(
            f"""
            SELECT f.series_id, sc.ticker, sc.class_contract_id
            FROM funds f
            LEFT JOIN share_classes sc ON sc.fund_id = f.fund_id
            WHERE f.series_id IN ({ph})
            """,
            part,
        ):
            _add(sid, ticker, cid)
        for sid, ticker, cid in con.execute(
            f"""
            SELECT series_id, ticker, class_contract_id
            FROM sec_class_years
            WHERE series_id IN ({ph})
            """,
            part,
        ):
            _add(sid, ticker, cid)
        for sid, ticker in con.execute(
            f"SELECT series_id, ticker FROM process_status WHERE series_id IN ({ph})",
            part,
        ):
            _add(sid, ticker, None)
    con.close()
    return out


def primary_url(filing: dict | None) -> str | None:
    if not filing:
        return None
    url = (filing.get("edgar_url") or "").split("#", 1)[0].strip()
    if not url or INDEX_RE.search(url) or not PRIMARY_RE.match(url):
        return None
    return url


# Internal markers used in memory only; never written to the fixture.
_CARRY_VERBATIM = "_carry_verbatim"
_INTERNAL_KEYS = frozenset({_CARRY_VERBATIM, "_gate_detail"})


def _fixture_row(r: dict) -> dict:
    """Serialize one fixture row.

    Rows carried over under --only-keys are returned verbatim (all fields,
    original key order) so they stay byte-identical. A first-pass whitelist
    dropped start/end (and would drop any unlisted field) on 17 untouched
    rows; do not reconstruct those recs.
    """
    if r.get(_CARRY_VERBATIM):
        return {k: v for k, v in r.items() if k not in _INTERNAL_KEYS}
    # Newly located rows use the standard slim shape. Do not copy
    # result_row extras (start/end, fragment_match_count, ...) or a
    # --only-keys rerun will differ from the committed fixture.
    return {
        "key": r["key"],
        "anchor": r.get("anchor"),
        "match_count": r.get("match_count", 0),
        "anchor_type": r["anchor_type"],
        "doc_sha256": r.get("doc_sha256"),
        "reason": r.get("reason"),
    }


def run(names_path: Path, db_path: Path, fixture_path: Path, only_keys: set | None = None) -> dict:
    data = json.loads(names_path.read_text(encoding="utf-8"))
    rows = data["rows"]
    existing_by_key = {}
    if only_keys is not None and fixture_path.is_file():
        prev = json.loads(fixture_path.read_text(encoding="utf-8"))
        for rec in prev.get("rows") or []:
            k = rec.get("key") or {}
            existing_by_key[(k.get("accession"), k.get("data_point_id"))] = rec
    siblings = {}
    for r in rows:
        acc = r["accession"]
        siblings.setdefault(acc, [])
        for name in (r.get("fund_name"), r.get("sec_list_name")):
            if name and name not in siblings[acc]:
                siblings[acc].append(name)
    filings = load_filings(db_path, [r["accession"] for r in rows])
    identities = load_series_identities(db_path, [r.get("series_id") or "" for r in rows])
    cache = anchors.DocumentCache()
    results = []
    counts = {"unique_start": 0, "range": 0, "context": 0, "labeled": 0}

    for i, row in enumerate(rows):
        acc = row["accession"]
        key2 = (acc, row.get("series_id") or "")
        if only_keys is not None and key2 not in only_keys:
            rec = existing_by_key.get(key2)
            if rec:
                carried = dict(rec)
                carried[_CARRY_VERBATIM] = True
                results.append(carried)
                typ = rec.get("anchor_type") or "labeled"
                counts[typ] = counts.get(typ, 0) + 1
                continue
        filing = filings.get(acc)
        url = primary_url(filing)
        rel = (filing or {}).get("local_path") or ""
        path = (MF_ROOT / rel) if rel else None
        if path is not None and not path.is_file():
            path = None
        if not url:
            rec = anchors.result_row(
                anchors.make_key(acc, "Names", row.get("series_id") or "", "names_policy"),
                None,
                {
                    "anchor_type": "labeled",
                    "anchor": None,
                    "match_count": 0,
                    "reason": "accession not in filings" if not filing else "filings.edgar_url is not a primary document",
                },
            )
        else:
            item = dict(row)
            item["sibling_fund_names"] = [
                n for n in siblings.get(acc, [])
                if (n or "").casefold() not in {
                    (row.get("fund_name") or "").casefold(),
                    (row.get("sec_list_name") or "").casefold(),
                }
            ]
            ident = identities.get(row.get("series_id") or "") or {}
            item["tickers"] = list(ident.get("tickers") or [])
            item["class_contract_ids"] = list(ident.get("class_contract_ids") or [])
            if only_keys is not None:
                print(f"relocating {acc} {row.get('series_id') or ''} ({i+1}/{len(rows)})", flush=True)
            rec = anchors.anchor_for(
                cache,
                path,
                acc,
                "Names",
                row.get("series_id") or "",
                "names_policy",
                item,
            )
            rec["primary_url"] = url
            if path is not None:
                doc = cache.get(path)
                rec, _detail = anchors.accept_names_pin(
                    rec, doc.text, item, blocks=doc.blocks,
                )
                rec["_gate_detail"] = _detail
            else:
                rec = anchors.pending_names_label(rec)
                rec["_gate_detail"] = "cached_filing_missing"
        results.append(rec)
        counts[rec["anchor_type"]] = counts.get(rec["anchor_type"], 0) + 1
        dest = url or ((filing or {}).get("edgar_url") or row["sec_filing_url"]).split("#", 1)[0]
        if rec["anchor_type"] != "labeled" and rec.get("anchor"):
            row["sec_filing_url"] = dest + rec["anchor"]
            if row.get("link_note") == anchors.LABEL:
                del row["link_note"]
            if "link_reason" in row:
                del row["link_reason"]
        else:
            row["sec_filing_url"] = dest
            if rec.get("reason") == anchors.LANDING_PENDING_REASON:
                row["link_note"] = f"{anchors.LANDING_PENDING_REASON}. {anchors.LABEL}"
            else:
                row["link_note"] = anchors.LABEL
            row["link_reason"] = rec.get("reason") or "no exact-spot anchor"
        if (i + 1) % 100 == 0:
            print(
                f"... {i+1}/{len(rows)} unique={counts['unique_start']} "
                f"range={counts['range']} context={counts.get('context', 0)} labeled={counts['labeled']}",
                flush=True,
            )

    timing = cache.timing()
    meta = data.setdefault("meta", {})
    meta["link_fix_generated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    meta["link_fix_counts"] = {
        "rows": len(rows),
        "unique_start": counts["unique_start"],
        "range": counts["range"],
        "context": counts.get("context", 0),
        "labeled": counts["labeled"],
        "parse_seconds_median": timing["parse_seconds_median"],
        "parse_seconds_max": timing["parse_seconds_max"],
        "docs_parsed": timing["docs"],
        "source": "v1 MF DB filings.edgar_url + cached filings (read-only); no EDGAR fetches",
    }
    names_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    fixture = {
        "generated_at": meta["link_fix_generated_at"],
        "source": meta["link_fix_counts"]["source"],
        "timing": timing,
        "counts": {"rows": len(rows), **{k: counts.get(k, 0) for k in ("unique_start", "range", "context", "labeled")}},
        "rows": [_fixture_row(r) for r in results],
    }
    fixture_path.parent.mkdir(parents=True, exist_ok=True)
    fixture_path.write_text(json.dumps(fixture, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"counts": counts, "timing": timing, "results": results}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(REPO))
    ap.add_argument("--db", default=str(DB_DEFAULT))
    ap.add_argument("--only-keys", type=Path, default=None,
                    help="JSON list of {accession, data_point_id} to re-locate")
    args = ap.parse_args(argv)
    root = Path(args.root)
    only = None
    if args.only_keys:
        raw = json.loads(Path(args.only_keys).read_text(encoding="utf-8"))
        only = {(r["accession"], r.get("data_point_id") or r.get("series_id") or "") for r in raw}
        print(f"re-locating {len(only)} rows", flush=True)
    out = run(root / NAMES_FILE, Path(args.db), root / FIXTURE_FILE, only_keys=only)
    print(json.dumps({"counts": out["counts"], "timing": out["timing"]}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
