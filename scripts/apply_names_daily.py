#!/usr/bin/env python3
"""Add the rows of one Names daily-update run (mf_compliance scripts/names_daily_update.py) to the page data.

Input: the run's results folder (mf_compliance results/names_rule/daily/<run>/: manifest.jsonl,
accepted.jsonl, identifiers.json, rejected.jsonl, left_off.jsonl) and the live documents it downloaded
(<accession-folder>__<file>.gz, raw bytes).

For each followed fund (series) in each new filing, one new row, only when every check passes:
  * a quote-checked policy sentence tied to that series by the filing's SEC header or an exact SEC
    fund-list name; when the filing gives that fund more than one sentence, the one word for word the
    same as the fund's current row, otherwise the fund goes to review (never a pick);
  * an exact-spot highlight link that lands on that sentence (same method as the 2 Dec run,
    scripts/apply_names_claude_run.py);
  * SEC identifiers by the same rules as scripts/apply_names_identifiers.py.
Anything else goes on the review list (publish/names_review_2026-12.json) with the reason, never on
the page. Existing rows are not changed, except their history labels ("earlier filing", "same text as
earlier filing", scripts/names_labels.py add_history) and a pending policy change whose effective date
has passed (now "in effect"). A (series, filing) already on the page or the review list is skipped, so
a rerun changes nothing.

  python scripts/apply_names_daily.py --results DIR --docs DIR --mf-scripts ../mf_compliance/scripts [--dry-run]

Then: build_datasets.py, bump the asset version, check_names_highlights.py --only-new, release checks.
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import anchors  # noqa: E402
import apply_names_claude_run as claude_run  # noqa: E402
import apply_names_identifiers as ids  # noqa: E402
import names_labels  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
NAMES = REPO / "names_policy80.json"
REVIEW = REPO / "publish" / "names_review_2026-12.json"
FIXTURE = REPO / "tests" / "fixtures" / "names_link_anchors.json"
NEW_ROWS = REPO / "publish" / "names_daily_new_rows.json"     # the rows added by the last run (for checks)
CIK_MAP = REPO / "filing_cik_map.json"                         # accession -> the CIK its links use
SEC_DAILY = REPO / "tests" / "fixtures" / "source_dates_sec_daily.json"   # date and form per the SEC daily index
URL_CIK = re.compile(r"/Archives/edgar/data/(\d+)/")
NAME_FIELDS = ("fund_name", "sec_list_name", "fund_name_source", "name_class", "name_note", "formerly_named")


def read_jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()] if p.exists() else []


def write_json(p: Path, obj) -> None:
    # newline="\n": the published files use Unix line ends on every OS (their sha256 is in the definition)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")


def names_for(sid: str, extracted: dict, page_rows: list[dict], normalize_name) -> dict:
    """Naming fields for a new row: the fund's current row when its name is the same fund name as in this
    filing's SEC header (no rename), otherwise the header's series name, labeled as such."""
    cur = max((r for r in page_rows if r["series_id"] == sid), key=lambda r: (r["filing_date"], r["accession"]),
              default=None)
    header_name = (extracted.get("series_name") or "").strip()
    if cur and normalize_name(cur["fund_name"]) == normalize_name(header_name):
        return {k: cur.get(k, "" if k != "formerly_named" else []) for k in NAME_FIELDS}
    return {"fund_name": header_name, "sec_list_name": header_name, "fund_name_source": "sec_header",
            "name_class": "same", "name_note": "Name from the SEC filing header.",
            "formerly_named": list((cur or {}).get("formerly_named") or [])}


def choose_sentence(cands: list[dict], current: str | None, norm) -> tuple[dict | None, str | None]:
    """(row, None) or (None, reason). Several different sentences for one fund: the one equal to the fund's
    current sentence, else review."""
    distinct = {}
    for c in cands:
        distinct.setdefault(norm(c["quote"]), c)
    if not distinct:
        return None, "no_policy_for_this_fund"
    if len(distinct) == 1:
        return next(iter(distinct.values())), None
    if current and norm(current) in distinct:
        return distinct[norm(current)], None
    return None, "several_policy_sentences"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--results", required=True, help="mf_compliance results/names_rule/daily/<run>")
    ap.add_argument("--docs", required=True, help="mf_compliance output/names_daily_docs")
    ap.add_argument("--mf-scripts", required=True, help="mf_compliance/scripts (quote_check, sec_identifiers)")
    ap.add_argument("--today", default=date.today().isoformat())
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    sys.path.insert(0, a.mf_scripts)
    import quote_check as qc  # noqa: E402
    from sec_identifiers import normalize_name  # noqa: E402

    today = date.fromisoformat(a.today)
    res, docs = Path(a.results), Path(a.docs)
    data = json.loads(NAMES.read_text(encoding="utf-8"))
    review = json.loads(REVIEW.read_text(encoding="utf-8"))
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    rows = data["rows"]
    done = {(r["series_id"], r["accession"]) for r in rows + review["rows"]}
    manifest = read_jsonl(res / "manifest.jsonl")
    accepted = read_jsonl(res / "accepted.jsonl")
    rejected = read_jsonl(res / "rejected.jsonl")
    no_answer = {x["accession"]: x["reason"] for x in read_jsonl(res / "left_off.jsonl")
                 if x["reason"].startswith("no_answer")}
    series, status, filings = ids.load(res)
    ident_meta = json.loads((res / "identifiers.json").read_text(encoding="utf-8"))
    by_acc = collections.defaultdict(list)
    for r in accepted:
        by_acc[r["accession"]].append(r)
    summary = json.loads((res / "summary.json").read_text(encoding="utf-8")) if (res / "summary.json").exists() else {}

    cache = anchors.DocumentCache()
    qc_text: dict[str, str] = {}
    new_rows, new_review, fixture_rows = [], [], []
    counts = collections.Counter()
    for f in manifest:
        acc = f["accession"]
        for sid in f["series_ids"]:
            if (sid, acc) in done:
                counts["already_done"] += 1
                continue
            cur = max((r for r in rows if r["series_id"] == sid), key=lambda r: (r["filing_date"], r["accession"]),
                      default=None)
            known_name = (cur or next((r for r in review["rows"] if r["series_id"] == sid), {})).get("fund_name", "")

            def leave_out(reason, sentence="", **extra):
                counts[f"left_off:{reason}"] += 1
                new_review.append({"series_id": sid, "fund_name": known_name, "accession": acc,
                                   "form": f["form_type"], "filing_date": f["filing_date"], "reason": reason,
                                   "site_sentence": (cur or {}).get("policy_sentence", ""), "new_sentence": sentence,
                                   "verdict": "daily_update", "run": res.name, **extra})

            if acc in no_answer:
                leave_out(no_answer[acc])
                continue
            cands = [r for r in by_acc[acc] if r.get("series_id") == sid and r.get("match_status") in ids.MATCHES]
            if not cands and any(r.get("accession") == acc for r in rejected):
                leave_out("quote_check_failed")
                continue
            x, why = choose_sentence(cands, (cur or {}).get("policy_sentence"), lambda s: qc.normalize(s).lower())
            if why:
                leave_out(why, sentence=" | ".join(sorted({c["quote"] for c in cands}))[:2000])
                continue
            url = x["document_url"]
            if not claude_run.PRIMARY.match(url):
                leave_out("not_primary_document", x["quote"])
                continue
            path = docs / f"{url.split('/')[-2]}__{url.split('/')[-1]}.gz"
            if not path.exists():
                leave_out("document_not_downloaded", x["quote"])
                continue
            doc = cache.get(path)
            if str(path) not in qc_text:
                qc_text[str(path)] = qc.FilingText.from_html(anchors.decode_bytes(anchors.read_cached_bytes(path))).text
            q = x["quote"]
            spans = claude_run.occurrences(doc.text.translate(claude_run.FOLD), q)
            if not spans:
                leave_out("sentence_not_in_visible_text", q)
                continue
            k = claude_run.ordinal_of(qc_text[str(path)], q, x.get("char_start"))
            if len(spans) == 1:
                ts, te = spans[0]
            elif 0 <= k < len(spans) and x.get("_location") in ("unique", "fund_name"):
                ts, te = spans[k]
            else:
                leave_out("repeated_sentence_location_unknown", q, occurrences=len(spans))
                continue
            frag, anchor_type, match_count = claude_run.highlight(doc.text, doc.blocks, ts, te)
            if not frag:
                leave_out("no_exact_highlight_possible", q)
                continue
            header_series = (filings.get(acc) or {}).get("header_series") or []
            row = {**names_for(sid, x, rows, normalize_name),
                   "series_id": sid, "other_funds_count": max(0, len(header_series) - 1), "note": "",
                   "filing_date": f["filing_date"], "form": f["form_type"], "accession": acc,
                   "sec_filing_url": url + frag, "policy_sentence": doc.text[ts:te], "status": "pilot"}
            try:
                row.update(ids.identifiers_for(row, series, status, filings))
            except ids.IdentifierError as e:
                leave_out("identifier_error", q, detail=str(e))
                continue
            # the link must use the trust's own CIK from the filing's SEC header (rule R57: never a filing
            # agent's folder); filing_cik_map.json records it
            if not row["cik"] or URL_CIK.search(url).group(1) != row["cik"]:
                leave_out("link_cik_not_the_trust", q)
                continue
            role, labels, notes = names_labels.label_row(row, doc.text, today)
            row.update(row_role=role, labels=labels, _notes=notes)
            new_rows.append(row)
            counts["added"] += 1
            counts[f"anchor:{anchor_type}"] += 1
            fixture_rows.append({"key": {"accession": acc, "tab": "Names", "data_point_id": sid,
                                         "rule_type": "names_policy"},
                                 "anchor": frag, "match_count": match_count, "anchor_type": anchor_type,
                                 "doc_sha256": doc.sha256, "reason": None})

    # history labels for every fund that got a new row; other rows only roll a passed policy-change date
    touched = {r["series_id"] for r in new_rows}
    for r in rows:
        if names_labels.roll_pending(r, today):
            counts["policy_change_now_in_effect"] += 1
        if r["series_id"] in touched:
            r["labels"], r["_notes"] = names_labels.without_history(r)
    group = [r for r in rows if r["series_id"] in touched] + new_rows
    names_labels.add_history(group)
    for r in group:
        r["status_note"] = " ".join(r.pop("_notes"))
    for r in new_rows:
        counts.update(f"new_label:{x}" for x in r["labels"])
    all_rows = rows + new_rows
    by_key = collections.defaultdict(list)
    for r in all_rows:
        by_key[(r["fund_name"].casefold(), r["series_id"])].append(r)
    data["rows"] = [r for k in sorted(by_key) for r in sorted(by_key[k], key=lambda r: r["filing_date"], reverse=True)]

    # identifiers: same checks as apply_names_identifiers over the whole page (one CIK per fund, one fund
    # per ticker), then the counts
    owner, cik_of = {}, {}
    for r in data["rows"]:
        if r["cik"] and cik_of.setdefault(r["series_id"], r["cik"]) != r["cik"]:
            raise SystemExit(f"{r['series_id']}: two CIKs ({cik_of[r['series_id']]}, {r['cik']}): stopping")
        for t in r["tickers"]:
            if owner.setdefault(t, r["series_id"]) != r["series_id"]:
                raise SystemExit(f"ticker {t} on two funds: {owner[t]} and {r['series_id']}: stopping")
    im = data["meta"]["identifiers"]
    im.update(rows_matched=sum(1 for r in data["rows"] if r["id_match"]),
              rows_trust_only=sum(1 for r in data["rows"] if r["id_match"] == "header_filer"),
              rows_series_classes=sum(1 for r in data["rows"] if r["id_match"] == "header_series"),
              rows_with_tickers=sum(1 for r in data["rows"] if r["tickers"]), distinct_tickers=len(owner))

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    meta = data["meta"]
    meta["row_count"] = len(data["rows"])
    v = meta["verification"]
    v.update(rows=len(data["rows"]), quote_checked=v["quote_checked"] + len(new_rows),
             highlight_checked=v["highlight_checked"] + len(new_rows))
    if new_rows:
        v["checked_at"] = today.isoformat()      # the date of the latest check (the new rows' check)
    meta["labels_as_of"] = today.isoformat()
    cost = json.loads((res / "cost.json").read_text(encoding="utf-8")) if (res / "cost.json").exists() else {}
    report = {"run": res.name, "applied_at": now, "days": summary.get("days"),
              "filings_sent": len(manifest), "rows_added": len(new_rows), "left_off": len(new_review),
              "measured_usd": cost.get("measured_usd"), "cik_disagreements": sum(
                  1 for s in ident_meta.get("series", []) if s.get("cik_disagreement"))}
    report["rows"] = [[r["series_id"], r["accession"]] for r in new_rows]
    meta.setdefault("daily_updates", []).append(report)
    print(json.dumps({"rows_before": len(rows), "rows_added": len(new_rows), "rows_after": len(data["rows"]),
                      "counts": dict(sorted(counts.items()))}, indent=1))
    if a.dry_run:
        return 0
    write_json(NAMES, data)
    fixture["rows"] += fixture_rows
    for k, n in counts.items():
        if k.startswith("anchor:"):
            fixture["counts"][k] = fixture["counts"].get(k, 0) + n
    write_json(FIXTURE, fixture)
    review["rows"] += new_review
    review["counts"] = dict(collections.Counter(r["reason"] for r in review["rows"]))
    write_json(REVIEW, review)
    write_json(NEW_ROWS, {"run": res.name, "rows": [[r["series_id"], r["accession"]] for r in new_rows]})
    cmap = json.loads(CIK_MAP.read_text(encoding="utf-8"))
    daily = json.loads(SEC_DAILY.read_text(encoding="utf-8")) if SEC_DAILY.exists() else {
        "source": "SEC daily form index (Archives/edgar/daily-index), via scripts/apply_names_daily.py; for "
                  "filings newer than the DB snapshot in source_dates_db.json", "filings": {}}
    for r in new_rows:
        cmap[r["accession"]] = int(r["cik"])
        daily["filings"][r["accession"]] = {"date": r["filing_date"], "form": r["form"], "run": res.name}
    CIK_MAP.write_text(json.dumps(cmap, indent=0, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    daily["filings"] = dict(sorted(daily["filings"].items()))
    write_json(SEC_DAILY, daily)
    return 0


if __name__ == "__main__":
    sys.exit(main())
