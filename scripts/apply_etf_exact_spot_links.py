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


def loose_pair(hay, start, end=None, prefix=None, suffix=None):
    """Return exact hay slices for a loosely matched directive, or None if not unique."""
    starts = anchors.find_spans_loose(hay, start)
    if prefix:
        starts = [
            sp for sp in starts
            if anchors.find_spans_loose(hay[max(0, sp[0] - 400):sp[0]], prefix)
            and anchors.norm_space(hay[max(0, sp[0] - 400):sp[0]]).casefold().endswith(
                anchors.norm_space(prefix).casefold()
            )
        ]
    hits = []
    for ts, te in starts:
        if end:
            ends = anchors.find_spans_loose(hay[te:], end)
            if not ends:
                continue
            ee = te + ends[0][1]
            es = te + ends[0][0]
            if suffix:
                after = hay[ee:ee + 400]
                if not anchors.norm_space(after).casefold().startswith(anchors.norm_space(suffix).casefold()):
                    continue
            hits.append((ts, te, es, ee))
        else:
            if suffix:
                after = hay[te:te + 400]
                if not anchors.norm_space(after).casefold().startswith(anchors.norm_space(suffix).casefold()):
                    continue
            hits.append((ts, te, None, te))
    if len(hits) != 1:
        return None
    ts, te, es, ee = hits[0]
    return {
        "start": hay[ts:te],
        "end": hay[es:ee] if es is not None else None,
        "prefix": prefix,
        "suffix": suffix,
        "match_count": 1,
    }


def located_from_existing(hay, url):
    if "#:~:text=" not in (url or ""):
        return None
    parsed = anchors.parse_fragment("#" + url.split("#", 1)[1])
    if not parsed or not parsed["start"]:
        return None
    # Exact first
    n = anchors.count_directive_matches(
        hay, parsed["start"], parsed["end"], parsed["prefix"], parsed["suffix"]
    )
    if n == 1:
        typ = "unique_start"
        if parsed["prefix"] or parsed["suffix"]:
            typ = "affix"
        elif parsed["end"]:
            typ = "range"
        return {
            "anchor_type": typ,
            "start": parsed["start"],
            "end": parsed["end"],
            "prefix": parsed["prefix"],
            "suffix": parsed["suffix"],
            "anchor": "#" + url.split("#", 1)[1],
            "match_count": 1,
            "reason": None,
            "kept": True,
        }
    # Loose unique: rewrite tokens to the exact visible slice
    got = loose_pair(hay, parsed["start"], parsed["end"], parsed["prefix"], parsed["suffix"])
    if not got:
        return None
    typ = "unique_start"
    if got["prefix"] or got["suffix"]:
        typ = "affix"
    elif got["end"]:
        typ = "range"
    return {
        "anchor_type": typ,
        "start": got["start"],
        "end": got["end"],
        "prefix": got["prefix"],
        "suffix": got["suffix"],
        "anchor": anchors.build_fragment(got["start"], got["end"], got["prefix"], got["suffix"]),
        "match_count": 1,
        "reason": None,
        "kept": False,
        "rewritten": True,
    }


def fragment_in_fund_window(hay, parsed, fund_name) -> bool:
    if not parsed or not parsed.get("start"):
        return False
    lo, hi = anchors._fund_window(hay, fund_name)
    # Also try title-case / typo variants when the first window is the whole doc.
    starts = anchors.find_spans_loose(hay, parsed["start"]) or anchors.find_spans(hay, parsed["start"])
    if not starts:
        return False
    in_sec = [s for s in starts if lo <= s[0] < hi]
    if in_sec:
        return True
    # If the only match is outside this fund's section, it is the wrong table.
    return False


def finalize(hay, loc, fund_name):
    """Record actual fragment uniqueness. Rebuild when the constructed start is not unique."""
    if not loc or loc.get("anchor_type") == "labeled" or not loc.get("anchor"):
        return loc
    parsed = anchors.parse_fragment(loc["anchor"])
    if not parsed:
        return loc
    n = anchors.count_directive_matches(
        hay, parsed["start"], parsed["end"], parsed.get("prefix"), parsed.get("suffix")
    )
    loc["match_count"] = n
    loc["unique"] = n == 1
    if n != 1:
        return None
    if loc.get("anchor_type") == "unique_start":
        loc["match_count"] = 1
    return loc


def pin_total_line(hay, c, fund_name):
    line = (c.get("total_line") or c.get("cap_line") or "").strip()
    if line:
        spans = anchors.find_spans_loose(hay, line)
        if spans:
            # Prefer a span in the fund's section
            lo, hi = anchors._fund_window(hay, fund_name)
            in_sec = [s for s in spans if s[0] >= lo and s[1] <= hi] or spans
            return anchors.unique_start_range_or_affix(hay, in_sec[0], len(spans))
    totals = []
    if isinstance(c.get("expense_total"), (int, float)):
        totals.append(c["expense_total"])
    if isinstance(c.get("expense_net_cap"), (int, float)):
        totals.append(c["expense_net_cap"])
    return anchors.locate_fee_schedule(
        anchors.CachedDocument(path="x", sha256="0", text=hay, parse_seconds=0, nbytes=len(hay)),
        {"fund_name": fund_name, "totals": totals},
    )


def _class_header_bonus(header, c):
    """Prefer the fee table whose lead-in names this share class."""
    name = (c.get("name") or "").lower()
    ticker = (c.get("ticker") or "")
    h = header.lower()
    bonus = 0
    if ticker and ticker in header:
        bonus -= 20000
    if "institutional plus" in name and "institutional plus" in h:
        bonus -= 8000
    elif "institutional" in name and "institutional" in h and "etf" not in h:
        bonus -= 4000
    if "etf" in name.split() and "etf" in h:
        bonus -= 8000
    if "admiral" in name and "admiral" in h:
        bonus -= 8000
    if "investor" in name and "investor" in h:
        bonus -= 8000
    return bonus


def force_fund_range(hay, fund_name, c):
    """Range from this fund's fee-section heading to its Total line.

    A fund can have several fee tables in one filing (Institutional vs ETF).
    Walk every heading of this fund that is followed shortly by "Fees and
    Expenses", then pick the Total line in that section that matches this
    class's expense figure, preferring a lead-in that names the share class.
    """
    import re as _re
    wanted = [float(c["expense_total"])] if c.get("expense_total") is not None else []
    line = (c.get("total_line") or "").strip()
    variants = anchors._fund_name_variants(fund_name)
    sections = []
    for v in variants:
        hits = anchors.find_spans_loose(hay, v) or anchors.find_spans(hay, v)
        for s, e in hits:
            m = _re.search(r"Fees and Expenses", hay[e:e + 4000], _re.I)
            if not m:
                continue
            fee_at = e + m.start()
            after = hay[e:e + 80]
            # Keep only the fund's own section heading, not cover or contents
            # listings that later reach another fund's "Fees and Expenses".
            if not _re.search(
                r"^\s*(Investment Objective(?!\s+and)|\(the\s+.Fund.|Fees and Expenses|,\s*seeks)",
                after,
                _re.I,
            ):
                continue
            sections.append((s, e, fee_at))
    candidates = []
    seen = set()
    for s, e, fee_at in sections:
        region_end = min(len(hay), fee_at + 6000)
        region = hay[s:region_end]
        spans = []
        if line:
            spans.extend(anchors.find_spans_loose(region, line))
        if wanted:
            spans.extend(anchors._line_spans(region, anchors._TOTAL_HEAD, wanted))
        for a, b in spans:
            ts, te = s + a, s + b
            if ts <= fee_at or (ts, te) in seen:
                continue
            seen.add((ts, te))
            candidates.append((s, e, ts, te, fee_at))
    if not candidates:
        return None
    def score(x):
        s, e, ts, te, fee_at = x
        return _class_header_bonus(hay[s:ts], c) + (ts - s)
    best = min(candidates, key=score)
    s, e, ts, te, _fee = best
    start_tok = hay[s:e]
    end_tok = hay[ts:te]
    if anchors.count_directive_matches(hay, start_tok, end_tok) == 1:
        return {
            "anchor_type": "range",
            "start": start_tok,
            "end": end_tok,
            "anchor": anchors.build_fragment(start_tok, end_tok),
            "match_count": 1,
            "reason": None,
            "unique": True,
        }
    loc = anchors.unique_start_range_or_affix(hay, (ts, te), 1)
    if loc.get("anchor"):
        parsed = anchors.parse_fragment(loc["anchor"])
        n = anchors.count_directive_matches(
            hay, parsed["start"], parsed.get("end"), parsed.get("prefix"), parsed.get("suffix")
        ) if parsed else 0
        loc["match_count"] = n
        loc["unique"] = n == 1
        if n == 1:
            return loc
    return None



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

    # 1) Fix / verify class fee links, attach blank reasons
    class_frag = {}  # (accession, class_id) -> fragment including #
    for r in data["rows"]:
        fund = r["fund_name"]
        for c in r["classes"]:
            has_fee = "expense_total" in c or c.get("fee_basis") == "cap"
            if not has_fee and not c.get("reason"):
                c["reason"] = DEFAULT_REASON
                blanked += 1
                continue
            if not c.get("accession") or not c.get("filing_url"):
                continue
            acc = c["accession"]
            doc = cache.get(fmap[acc]["path"])
            hay = doc.text
            base = c["filing_url"].split("#", 1)[0]
            loc = finalize(hay, located_from_existing(hay, c["filing_url"]), fund)
            if loc is None and c.get("fee_basis") == "cap":
                loc = finalize(hay, anchors.locate_cap(doc, {
                    "fund_name": fund,
                    "class_name": c.get("name") or "ETF Class",
                    "expense_net_cap": c.get("expense_net_cap"),
                    "cap_pct": c.get("expense_net_cap"),
                    "cap_line": c.get("cap_line"),
                }), fund)
                rebuilt += 1
            elif loc is None:
                loc = finalize(hay, pin_total_line(hay, c, fund), fund)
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
            else:
                frag = loc["anchor"] if loc["anchor"].startswith("#") else "#" + loc["anchor"]
                c["filing_url"] = base + frag
                class_frag[(acc, c["class_id"])] = frag
            fixture.append(rec(acc, c["class_id"], "fee_schedule", loc, doc.sha256, c["filing_url"]))

            # waiver / cap anchors
            need_w = c.get("fee_basis") == "cap" or (
                isinstance(c.get("waiver_amount"), (int, float)) and c["waiver_amount"] > 0
            )
            if need_w:
                item = {
                    "fund_name": fund,
                    "class_name": c.get("name") or "ETF Class",
                    "fee_basis": c.get("fee_basis"),
                    "cap_line": c.get("cap_line"),
                    "cap_pct": c.get("expense_net_cap"),
                    "expense_net_cap": c.get("expense_net_cap"),
                    "net_line": c.get("net_line"),
                    "waivers": [c["waiver_amount"]] if c.get("waiver_amount") else [],
                }
                wav = finalize(hay, anchors.locate_waiver(doc, item), fund) or anchors.locate_waiver(doc, item)
                if wav and wav.get("anchor_type") != "labeled" and wav.get("anchor"):
                    c["waiver_url"] = base + (wav["anchor"] if wav["anchor"].startswith("#") else "#" + wav["anchor"])
                    waivers += 1
                else:
                    # still record; no URL if we couldn't pin
                    c.pop("waiver_url", None)
                    labeled += 1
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
        hay = doc.text
        base = group[0][1]["filing_url"].split("#", 1)[0]
        for r, c in group:
            loc = force_fund_range(hay, r["fund_name"], c)
            if not loc or not loc.get("anchor"):
                continue
            frag = loc["anchor"] if loc["anchor"].startswith("#") else "#" + loc["anchor"]
            c["filing_url"] = base + frag
            class_frag[(acc, c["class_id"])] = frag
            # replace fixture row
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
        item = {"fund_name": r["fund_name"], "reuse_anchor": chosen[1] if chosen else None}
        if chosen and isinstance(chosen[0].get("expense_total"), (int, float)):
            item["totals"] = [chosen[0]["expense_total"]]
        loc = finalize(hay, anchors.locate_etf_prospectus(doc, item), r["fund_name"]) or anchors.locate_etf_prospectus(doc, item)
        if loc.get("anchor_type") == "labeled" or not loc.get("anchor"):
            labeled += 1
            f["url"] = base
        else:
            frag = loc["anchor"] if loc["anchor"].startswith("#") else "#" + loc["anchor"]
            f["url"] = base + frag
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
