#!/usr/bin/env python3
"""Pin current Rules rows to an exact-spot highlight in the cached primary doc.

Historical rules and Legacy snippets are left unchanged (STEP 6). Reads cached
filings from the v1 DB (mode=ro, query_only=ON). No EDGAR fetches.
"""
from __future__ import annotations

import json
import os
import time
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import anchors  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
DB_DEFAULT = Path("/workspace/mf_compliance/data/mf_compliance.db")
MF_ROOT = Path("/workspace/mf_compliance")
RULES_INPUT = REPO / "structured_rules_sample.json"
# Output paths may be redirected for a comparison regen. Defaults keep the
# committed files (behavior unchanged when the env vars are unset).
RULES_FILE = Path(os.environ.get("RULES_LOCATOR_RULES_OUT") or RULES_INPUT)
FIXTURE_FILE = Path(os.environ.get("RULES_LOCATOR_FIXTURE_OUT") or (
    REPO / "tests" / "fixtures" / "rules_current_link_anchors.json"
))
FIRST_ACCESSION = "0001193125-26-331721"
# 0 disables the limit (used by the before/after identity test).
ACCESSION_TIMEOUT_SEC = float(os.environ.get("RULES_LOCATOR_ACCESSION_TIMEOUT_SEC", "90"))
TIMEOUT_TYPE = "labeled: locator timeout"
TIMEOUT_REASON = "locator timeout"


def match_cache_from_env() -> bool:
    """Default on (current behavior). Set RULES_LOCATOR_MATCH_CACHE=0 to disable."""
    raw = os.environ.get("RULES_LOCATOR_MATCH_CACHE", "1").strip().lower()
    return raw not in {"0", "false", "off", "no"}


def fixture_payload(rows, counts, timing, match_cache: bool) -> dict:
    stamp = anchors.locator_code_stamp(REPO)
    return {
        "tab": "Rules",
        "rule_type": "rule_row",
        "scope": "current",
        "locator_code_files": stamp["locator_code_files"],
        "locator_code_head": stamp["locator_code_head"],
        "locator_code_sha256": stamp["locator_code_sha256"],
        "generated_at_head": stamp["generated_at_head"],
        "match_cache": match_cache,
        "rows": rows,
        "timing": timing,
        "counts": counts,
    }
PRIMARY_RE = __import__("re").compile(
    r"^https://www\.sec\.gov/Archives/edgar/data/\d+/\d{18}/[A-Za-z0-9._-]+\.(?:htm|html)$",
    __import__("re").I,
)
INDEX_RE = __import__("re").compile(r"-index\.html?($|[?#])", __import__("re").I)


def open_db(path: Path = DB_DEFAULT):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.execute("PRAGMA query_only=ON")
    return con


def fund_names_map(con, series_ids: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    ids = sorted({s for s in series_ids if s})
    for i in range(0, len(ids), 400):
        part = ids[i:i + 400]
        q = "SELECT series_id, fund_name FROM funds WHERE series_id IN ({})".format(
            ",".join("?" * len(part))
        )
        for sid, name in con.execute(q, part):
            if sid and name:
                out[sid] = name
    return out


def filings_map(con, accs: list[str]) -> dict:
    out = {}
    accs = sorted(set(accs))
    for i in range(0, len(accs), 400):
        part = accs[i:i + 400]
        q = "SELECT accession, edgar_url, local_path FROM filings WHERE accession IN ({})".format(
            ",".join("?" * len(part))
        )
        for acc, url, path in con.execute(q, part):
            out[acc] = {"edgar_url": (url or "").strip(), "local_path": path or ""}
    return out


def primary_url(filing: dict | None, fallback: str = "") -> str | None:
    for raw in ((filing or {}).get("edgar_url") or "", fallback):
        url = (raw or "").split("#", 1)[0].strip()
        if url and not INDEX_RE.search(url) and PRIMARY_RE.match(url):
            return url
    return None


def rec(acc, data_point_id, loc, sha, url):
    return {
        "key": anchors.make_key(acc, "Rules", data_point_id, "rule_row"),
        "anchor": loc.get("anchor"),
        "anchor_type": loc.get("anchor_type"),
        "match_count": loc.get("match_count", 0),
        "doc_sha256": sha,
        "reason": loc.get("reason"),
        "url": url,
    }


def apply() -> dict:
    match_cache = match_cache_from_env()
    stamp = anchors.locator_code_stamp(REPO)
    print(
        "REGEN_META "
        + json.dumps({**stamp, "match_cache": match_cache, "timeout_sec": ACCESSION_TIMEOUT_SEC,
                      "fixture_out": str(FIXTURE_FILE), "rules_out": str(RULES_FILE)}),
        flush=True,
    )
    data = json.loads(RULES_INPUT.read_text(encoding="utf-8"))
    current = [r for r in data["rules"] if r.get("status") == "current"]
    accs = sorted({r["accession"] for r in current if r.get("accession")})
    con = open_db()
    try:
        fmap = filings_map(con, accs)
        series_ids = [s for r in current for s in (r.get("series_ids") or [])]
        name_map = fund_names_map(con, series_ids)
    finally:
        con.close()

    cache = anchors.DocumentCache()
    fixture = []
    counts = {"unique_start": 0, "range": 0, "affix": 0, "labeled": 0, TIMEOUT_TYPE: 0, "current": len(current)}
    historical_untouched = sum(1 for r in data["rules"] if r.get("status") != "current")

    by_acc: dict[str, list] = {}
    for r in current:
        by_acc.setdefault(r["accession"], []).append(r)

    for acc, rows in by_acc.items():
        filing = fmap.get(acc)
        rel = (filing or {}).get("local_path") or ""
        path = (MF_ROOT / rel) if rel else None
        if path is not None and not path.is_file():
            path = None
        base = primary_url(filing, rows[0].get("edgar_url") or "")
        if path is None or not base:
            for r in rows:
                reason = "cached filing missing" if path is None else "no primary document URL"
                r["edgar_url"] = base or (r.get("edgar_url") or "").split("#", 1)[0]
                r["link_note"] = anchors.LABEL + " " + reason
                counts["labeled"] += 1
                fixture.append(rec(acc, r["id"], {
                    "anchor": None, "anchor_type": "labeled", "match_count": 0, "reason": reason,
                }, None, r["edgar_url"]))
            continue
        doc = cache.get(path)
        acc_names = []
        seen_names = set()
        for r in rows:
            for s in (r.get("series_ids") or []):
                n = name_map.get(s)
                if n and n not in seen_names:
                    seen_names.add(n)
                    acc_names.append(n)
        deadline = (time.monotonic() + ACCESSION_TIMEOUT_SEC) if ACCESSION_TIMEOUT_SEC > 0 else None
        anchors.set_accession_deadline(deadline)
        anchors.set_match_cache(match_cache)
        t0 = time.monotonic()
        acc_timeouts = []
        for r in rows:
            item = dict(r)
            self_names = [name_map[s] for s in (r.get("series_ids") or []) if s in name_map]
            item["fund_names"] = self_names
            item["other_fund_names"] = [n for n in acc_names if n not in self_names]
            r.pop("link_note", None)
            try:
                if deadline is not None and time.monotonic() >= deadline:
                    raise anchors.LocatorTimeout(TIMEOUT_REASON)
                loc = anchors.locate_rule_row(doc, item)
            except anchors.LocatorTimeout:
                loc = {
                    "anchor": None,
                    "anchor_type": TIMEOUT_TYPE,
                    "match_count": 0,
                    "reason": TIMEOUT_REASON,
                }
            if loc.get("anchor") and not str(loc.get("anchor_type") or "").startswith("labeled"):
                frag = loc["anchor"] if loc["anchor"].startswith("#") else "#" + loc["anchor"]
                r["edgar_url"] = base + frag
                counts[loc["anchor_type"]] = counts.get(loc["anchor_type"], 0) + 1
            else:
                r["edgar_url"] = base
                reason = loc.get("reason") or "no unique start, range, or affix for this rule row"
                r["link_note"] = anchors.LABEL + " " + reason
                if loc.get("anchor_type") == TIMEOUT_TYPE or reason == TIMEOUT_REASON:
                    loc = {
                        "anchor": None,
                        "anchor_type": TIMEOUT_TYPE,
                        "match_count": 0,
                        "reason": TIMEOUT_REASON,
                    }
                    counts[TIMEOUT_TYPE] = counts.get(TIMEOUT_TYPE, 0) + 1
                    acc_timeouts.append({"id": r["id"], "accession": acc})
                else:
                    loc = {
                        "anchor": None,
                        "anchor_type": "labeled",
                        "match_count": 0,
                        "reason": reason,
                    }
                    counts["labeled"] += 1
            fixture.append(rec(acc, r["id"], loc, doc.sha256, r["edgar_url"]))
        anchors.set_accession_deadline(None)
        elapsed = time.monotonic() - t0
        # Incremental write so a stop does not lose finished accessions.
        FIXTURE_FILE.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE_FILE.write_text(json.dumps(
            fixture_payload(fixture, counts, cache.timing(), match_cache),
            indent=2, ensure_ascii=False,
        ) + "\n", encoding="utf-8")
        RULES_FILE.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        # Release this filing before opening the next (large N-1As).
        cache.docs.pop(str(path), None)
        anchors.clear_parse_caches()
        print(f"  {acc} {len(rows)} rows elapsed={elapsed:.2f}s timeouts={len(acc_timeouts)}", flush=True)
        if acc == FIRST_ACCESSION and acc_timeouts:
            print("FIRST_FILING_TIMEOUT", json.dumps(acc_timeouts), flush=True)
            raise SystemExit(2)

    RULES_FILE.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    payload = fixture_payload(fixture, counts, cache.timing(), match_cache)
    FIXTURE_FILE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE_FILE.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    timeouts = [r for r in fixture if r.get("anchor_type") == TIMEOUT_TYPE]
    out = {"shape": "ok", "counts": counts, "historical_untouched": historical_untouched, "timing": cache.timing(),
           "timeout_labeled": len(timeouts), "timeout_rows": timeouts}

    print(json.dumps(out, indent=2))
    return out


if __name__ == "__main__":
    apply()
