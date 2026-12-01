#!/usr/bin/env python3
"""Add exact-spot anchors to ETF prospectus, class fee, and waiver/cap links.

Cached primary documents only (v1 MF DB mode=ro, PRAGMA query_only=ON).
No EDGAR fetches.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import anchors  # noqa: E402
import export_etf_lineage as etf  # noqa: E402

DB = Path("/workspace/mf_compliance/data/mf_compliance.db")
DATA = Path("/workspace/mf_compliance")
JSON = ROOT / "etf_lineage.json"
FIXTURE = ROOT / "tests" / "fixtures" / "etf_link_anchors.json"
TAB = "ETF"
DEFAULT_REASON = etf.DEFAULT_BLANK_REASON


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
        "unique": located["anchor_type"] != "labeled" and (located.get("match_count") or 0) >= 1,
        "url": url,
    }



def sibling_names(data) -> dict:
    """accession -> fund names that share the filing (excluding later per-row filter)."""
    by_acc = {}
    for r in data["rows"]:
        accs = set()
        if r.get("filing") and r["filing"].get("accession"):
            accs.add(r["filing"]["accession"])
        for c in r["classes"]:
            if c.get("accession"):
                accs.add(c["accession"])
        for acc in accs:
            by_acc.setdefault(acc, [])
            name = r.get("fund_name") or ""
            if name and name not in by_acc[acc]:
                by_acc[acc].append(name)
    return by_acc


def class_item(row, cls, siblings, extra=None):
    acc = cls.get("accession") or ((row.get("filing") or {}).get("accession"))
    others = [
        n for n in siblings.get(acc, [])
        if (n or "").casefold() != (row.get("fund_name") or "").casefold()
    ]
    totals = []
    if isinstance(cls.get("expense_total"), (int, float)):
        totals.append(cls["expense_total"])
    if isinstance(cls.get("expense_net_cap"), (int, float)):
        totals.append(cls["expense_net_cap"])
    item = {
        "fund_name": row["fund_name"],
        "class_name": cls.get("name") or "ETF Class",
        "ticker": cls.get("ticker"),
        "tickers": [cls["ticker"]] if cls.get("ticker") else [],
        "series_id": row.get("series_id"),
        "class_id": cls.get("class_id"),
        "class_ids": [cls["class_id"]] if cls.get("class_id") else [],
        "sibling_fund_names": others,
        "totals": totals,
        "total_line": cls.get("total_line"),
        "cap_line": cls.get("cap_line"),
        "net_line": cls.get("net_line"),
        "waiver_line": cls.get("waiver_line"),
        "fee_basis": cls.get("fee_basis"),
        "cap_pct": cls.get("expense_net_cap"),
        "expense_net_cap": cls.get("expense_net_cap"),
        "waivers": [cls["waiver_amount"]] if cls.get("waiver_amount") else [],
    }
    if extra:
        item.update(extra)
    return item


def located_from_existing(doc, url):
    """Reuse a stored fragment only when it uniquely matches with block-aware terms."""
    if "#:~:text=" not in (url or ""):
        return None
    frag = "#" + url.split("#", 1)[1]
    parsed = anchors.parse_text_fragment(frag)
    if not parsed.get("start"):
        return None
    hits = anchors.fragment_matches(doc.text, frag, blocks=doc.blocks)
    if len(hits) != 1:
        return None
    typ = "unique_start"
    if parsed.get("prefix") or parsed.get("suffix"):
        typ = "affix"
    elif parsed.get("end"):
        typ = "range"
    return {
        "anchor_type": typ,
        "start": parsed["start"],
        "end": parsed["end"],
        "prefix": parsed["prefix"],
        "suffix": parsed["suffix"],
        "anchor": frag,
        "match_count": 1,
        "reason": None,
        "kept": True,
    }


def finalize(doc, loc):
    """Record actual fragment uniqueness using the shared block-aware matcher."""
    if not loc or loc.get("anchor_type") == "labeled" or not loc.get("anchor"):
        return loc
    kept = anchors.directive_unique(doc, loc)
    return kept


def pin_total_line(doc, item):
    hay = doc.text
    line = (item.get("total_line") or item.get("cap_line") or "").strip()
    if line:
        spans = anchors.find_spans_loose(hay, line)
        if spans:
            lo, hi = anchors.fund_section_window(hay, item)
            in_sec = [s for s in spans if lo <= s[0] < hi] or spans
            return anchors.unique_start_range_or_affix(
                hay, in_sec[0], len(spans), blocks=doc.blocks, item=item,
            )
    return anchors.locate_fee_schedule(doc, item)


def force_fund_range(doc, item, cls):
    """Pin this fund's own section when several series share a filing.

    Build a heading-to-Total range whose terms each stay in one block, or
    fall back to the block-aware fee locator.
    """
    loc = anchors.locate_fee_schedule(doc, item)
    if loc and loc.get("anchor_type") != "labeled" and loc.get("anchor"):
        if finalize(doc, loc):
            return loc
    hay = doc.text
    wanted = [float(cls["expense_total"])] if cls.get("expense_total") is not None else []
    line = (cls.get("total_line") or "").strip()
    lo, hi = anchors.fund_section_window(hay, item)
    target = None
    if line:
        spans = [s for s in (anchors.find_spans_loose(hay, line) or []) if lo <= s[0] < hi]
        if spans:
            target = spans[0]
    if target is None and wanted:
        _, target = anchors._pick_line(hay, anchors._TOTAL_HEAD, wanted, item)
    if target is None:
        return loc
    headed = anchors.range_from_fund_heading_to_line(
        hay, target, item, 1, doc.blocks,
    )
    return headed or loc



def apply():
    data = json.loads(JSON.read_text(encoding="utf-8"))
    accs = sorted({
        *(c["accession"] for r in data["rows"] for c in r["classes"] if c.get("accession")),
        *(r["filing"]["accession"] for r in data["rows"] if r.get("filing")),
    })
    con = open_db()
    try:
        fmap = filings_map(con, accs)
    finally:
        con.close()

    cache = anchors.DocumentCache()
    fixture = []
    kept = rewritten = rebuilt = labeled = 0
    blanked = 0
    waivers = 0
    siblings = sibling_names(data)

    # 1) Fix / verify class fee links, attach blank reasons
    class_frag = {}  # (accession, class_id) -> fragment including #
    for r in data["rows"]:
        for c in r["classes"]:
            has_fee = "expense_total" in c or c.get("fee_basis") == "cap"
            if not has_fee and not c.get("reason"):
                c["reason"] = DEFAULT_REASON
                blanked += 1
                continue
            if not c.get("accession") or not c.get("filing_url"):
                continue
            # #47 labeled rows stay plain until a later verified-landing chunk.
            if c.get("link_label"):
                acc = c["accession"]
                doc = cache.get(fmap[acc]["path"])
                labeled += 1
                loc = {
                    "anchor_type": "labeled",
                    "anchor": None,
                    "match_count": 0,
                    "reason": c.get("link_label"),
                }
                fixture.append(rec(acc, c["class_id"], "fee_schedule", loc, doc.sha256, c["filing_url"]))
                continue
            acc = c["accession"]
            doc = cache.get(fmap[acc]["path"])
            base = c["filing_url"].split("#", 1)[0]
            item = class_item(r, c, siblings)
            loc = finalize(doc, located_from_existing(doc, c["filing_url"]))
            if loc is None and c.get("fee_basis") == "cap":
                loc = finalize(doc, anchors.locate_cap(doc, item))
                rebuilt += 1
            elif loc is None:
                loc = finalize(doc, pin_total_line(doc, item))
                rebuilt += 1
            elif loc is not None and loc.get("kept"):
                kept += 1
            else:
                rewritten += 1
            if loc is None or loc.get("anchor_type") == "labeled" or not loc.get("anchor"):
                labeled += 1
                loc = loc or {
                    "anchor_type": "labeled",
                    "anchor": None,
                    "match_count": 0,
                    "reason": "could not pin a unique fee-table spot in this fund's section",
                }
                c["filing_url"] = base
                if loc.get("reason"):
                    c["link_reason"] = loc["reason"]
            else:
                frag = loc["anchor"] if loc["anchor"].startswith("#") else "#" + loc["anchor"]
                c["filing_url"] = base + frag
                c.pop("link_reason", None)
                class_frag[(acc, c["class_id"])] = frag
            fixture.append(rec(acc, c["class_id"], "fee_schedule", loc, doc.sha256, c["filing_url"]))

            # waiver / cap anchors
            need_w = c.get("fee_basis") == "cap" or (
                isinstance(c.get("waiver_amount"), (int, float)) and c["waiver_amount"] > 0
            )
            if need_w:
                wav = finalize(doc, anchors.locate_waiver(doc, item)) or anchors.locate_waiver(doc, item)
                if wav and wav.get("anchor_type") != "labeled" and wav.get("anchor"):
                    c["waiver_url"] = base + (wav["anchor"] if wav["anchor"].startswith("#") else "#" + wav["anchor"])
                    waivers += 1
                else:
                    c.pop("waiver_url", None)
                    labeled += 1
                    if wav and wav.get("reason"):
                        c["waiver_link_reason"] = wav["reason"]
                fixture.append(rec(acc, c["class_id"], "waiver", wav, doc.sha256, c.get("waiver_url") or base))

    # 1b) Rebuild fragments shared by more than one series on the same accession.
    shared = {}
    for r in data["rows"]:
        for c in r["classes"]:
            url = c.get("filing_url") or ""
            if "#:~:text=" not in url or not c.get("accession"):
                continue
            shared.setdefault((c["accession"], url.split("#", 1)[1]), []).append((r, c))
    for (acc, _frag), group in shared.items():
        series = {r["series_id"] for r, _c in group}
        if len(series) < 2:
            continue
        doc = cache.get(fmap[acc]["path"])
        base = group[0][1]["filing_url"].split("#", 1)[0]
        for r, c in group:
            item = class_item(r, c, siblings)
            loc = finalize(doc, force_fund_range(doc, item, c))
            if not loc or not loc.get("anchor") or loc.get("anchor_type") == "labeled":
                continue
            frag = loc["anchor"] if loc["anchor"].startswith("#") else "#" + loc["anchor"]
            c["filing_url"] = base + frag
            class_frag[(acc, c["class_id"])] = frag
            fixture[:] = [row for row in fixture if not (
                row["key"]["accession"] == acc and row["key"]["data_point_id"] == c["class_id"]
                and row["key"]["rule_type"] == "fee_schedule"
            )]
            fixture.append(rec(acc, c["class_id"], "fee_schedule", loc, doc.sha256, c["filing_url"]))

    # 2) Prospectus links: reuse a same-accession class fragment (ETF class preferred)
    for r in data["rows"]:
        f = r.get("filing")
        if not f:
            continue
        acc = f["accession"]
        doc = cache.get(fmap[acc]["path"])
        base = f["url"].split("#", 1)[0]
        preferred = None
        fallback = None
        for c in r["classes"]:
            if c.get("accession") != acc:
                continue
            frag = class_frag.get((acc, c.get("class_id")))
            if not frag:
                continue
            if c.get("etf") and preferred is None:
                preferred = (c, frag)
            elif fallback is None:
                fallback = (c, frag)
        chosen = preferred or fallback
        # Identities from the preferred class, plus the series itself.
        seed = chosen[0] if chosen else (r["classes"][0] if r["classes"] else {})
        item = class_item(r, seed, siblings, extra={"reuse_anchor": chosen[1] if chosen else None})
        loc = finalize(doc, anchors.locate_etf_prospectus(doc, item)) or anchors.locate_etf_prospectus(doc, item)
        if loc.get("anchor_type") == "labeled" or not loc.get("anchor"):
            labeled += 1
            f["url"] = base
            if loc.get("reason"):
                f["link_reason"] = loc["reason"]
        else:
            frag = loc["anchor"] if loc["anchor"].startswith("#") else "#" + loc["anchor"]
            f["url"] = base + frag
            f.pop("link_reason", None)
        fixture.append(rec(acc, r["series_id"], "etf_prospectus", loc, doc.sha256, f["url"]))

    # meta blank counts
    pub, blank, cap = etf._fee_counts(data["rows"])
    pub_a, blank_a, cap_a = etf._fee_counts([r for r in data["rows"] if r.get("status") == "active"])
    data["meta"]["fees_published"] = pub
    data["meta"]["fees_blank"] = blank
    data["meta"]["fees_capped"] = cap
    data["meta"]["fees_published_active"] = pub_a
    data["meta"]["fees_blank_active"] = blank_a
    data["meta"]["fees_capped_active"] = cap_a

    JSON.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    by_type = {}
    by_rule = {}
    for row in fixture:
        by_type[row["anchor_type"]] = by_type.get(row["anchor_type"], 0) + 1
        by_rule[row["key"]["rule_type"]] = by_rule.get(row["key"]["rule_type"], 0) + 1
    payload = {
        "rows": fixture,
        "parse_timing": cache.timing(),
        "counts": {
            "by_rule": by_rule,
            "by_type": by_type,
            "class_fee_kept": kept,
            "class_fee_rewritten": rewritten,
            "class_fee_rebuilt": rebuilt,
            "blank_reasons_added": blanked,
            "waiver_urls": waivers,
            "labeled": labeled,
        },
    }
    FIXTURE.parent.mkdir(parents=True, exist_ok=True)
    FIXTURE.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    errs = etf.shape_errors(data)
    print("shape_errors", errs)
    print("counts", payload["counts"], "timing", payload["parse_timing"])
    labeled_rows = [r for r in fixture if r["anchor_type"] == "labeled" or r.get("unique") is False]
    if labeled_rows:
        for r in labeled_rows[:20]:
            print(" LABELED", r["key"], r.get("reason"))
        # Caps/waivers that we couldn't pin are a problem; report but don't hide.
    if errs:
        raise SystemExit("shape_errors not empty")


if __name__ == "__main__":
    apply()
