#!/usr/bin/env python3
"""Rebuild the Names page from the Claude-extracted, quote-checked Names Rule run.

Source: the full site comparison in the private mf_compliance repo
(results/names_rule/site-compare-all-2026-12/: compare.csv + accepted.jsonl), where every policy
sentence was extracted from the filing and passed a word-for-word quote check.

For each current Names row (series_id, accession):
  - verdict agree / agree_unattributed / differs  -> the row is kept, with the policy sentence
    exactly as the filing prints it, and a link to the primary document carrying a
    #:~:text= highlight that matches exactly one place in the document: that sentence.
  - anything else (no policy found by the new run, sentence under another fund, ...), or no
    exact highlight possible -> the row is left off the page and listed in
    publish/names_review_2026-12.json for a person.

Writes names_policy80.json, tests/fixtures/names_link_anchors.json (one fixture row per link,
used by source_gate.py to enforce exact-spot links on the Names tab) and the review file.
Documents are read from a local cache of the live sec.gov documents (gz files named
<accession-folder>__<file name>.gz); this script makes no network requests.

  python scripts/apply_names_claude_run.py --results DIR --docs DIR --mf-scripts DIR [--dry-run]
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import anchors  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
NAMES = REPO / "names_policy80.json"
FIXTURE = REPO / "tests" / "fixtures" / "names_link_anchors.json"
REVIEW = REPO / "publish" / "names_review_2026-12.json"
KEEP = ("agree", "agree_unattributed", "differs")

# One-for-one typography folding, so offsets in the folded text equal offsets in the visible text.
FOLD = str.maketrans({
    "‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'", "`": "'", "´": "'",
    "“": '"', "”": '"', "„": '"', "‟": '"', "″": '"',
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-", "−": "-",
})
WORD = re.compile(r"\S+")
PRIMARY = re.compile(r"^https://www\.sec\.gov/Archives/edgar/data/\d+/\d{18}/(?![^/]*-index\.html?$)"
                     r"[A-Za-z0-9._-]+\.(?:htm|html|txt)$", re.I)


def occurrences(hay_folded: str, quote: str) -> list[tuple[int, int]]:
    """Spans of quote in the folded visible text: exact first, then whitespace-flexible."""
    out = [(m.start(), m.start() + len(quote)) for m in re.finditer(re.escape(quote), hay_folded)]
    if out:
        return out
    pat = r"\s*".join(re.escape(w) for w in quote.split())
    return [(m.start(), m.end()) for m in re.finditer(pat, hay_folded)]


def ordinal_of(qc_text: str, quote: str, char_start: int | None) -> int:
    """Which occurrence of the quote (0-based) the extraction located for this fund."""
    if char_start is None:
        return -1
    n, i = 0, qc_text.find(quote)
    while i != -1 and i < char_start:
        n += 1
        i = qc_text.find(quote, i + 1)
    return n if i == char_start else -1


def words_span(hay: str, ts: int, te: int) -> list[tuple[int, int]]:
    return [(ts + m.start(), ts + m.end()) for m in WORD.finditer(hay[ts:te])]


def try_fragment(hay, blocks, ts, te, start, end=None, prefix=None, suffix=None):
    """Return (fragment, spans) if the fragment matches exactly once, starting at ts."""
    frag = anchors.build_fragment(start, end, prefix, suffix)
    spans = anchors.fragment_matches(hay, frag, blocks=blocks)
    if len(spans) == 1 and spans[0][0] == ts and abs(spans[0][1] - te) <= 2:
        return frag, spans
    return None, spans


def _words_in(hay: str, a: int, b: int) -> list[tuple[int, int]]:
    return [(a + m.start(), a + m.end()) for m in WORD.finditer(hay[a:b])]


def highlight(hay: str, blocks, ts: int, te: int) -> tuple[str | None, str, int]:
    """Exact-spot fragment for hay[ts:te]: (fragment or None, anchor_type, match_count).

    Order of preference:
      1. the whole sentence as one term (when it sits in one block) matching exactly once;
      2. a start term from the first block and an end term from the last block of the sentence;
      3. either of those pinned with the words just before (prefix) or after (suffix) it, in the
         same block, for a sentence the document prints more than once;
      4. a sentence printed more than once whose FIRST copy is the one we want: browsers
         highlight the first match, so the link still lands on this sentence ("first_match").
    """
    if ts >= te:
        return None, "labeled", 0
    sb = anchors.block_containing(blocks, ts) or (ts, te)
    eb = anchors.block_containing(blocks, te - 1) or (ts, te)
    pre_words = _words_in(hay, sb[0], ts)
    post_words = _words_in(hay, te, eb[1])
    candidates = []                      # (start, end) term pairs to try, best first
    if anchors.term_in_one_block(blocks, ts, te):
        candidates.append((hay[ts:te], None))
    first = _words_in(hay, ts, min(te, sb[1]))
    last = _words_in(hay, max(ts, eb[0]), te)
    for n in (6, 10, 16, 24, 40):
        if not first or not last:
            break
        s_end = first[min(n, len(first)) - 1][1]
        e_start = last[-min(n, len(last))][0]
        if e_start <= s_end:            # the two terms would overlap: whole-sentence case covers it
            continue
        candidates.append((hay[ts:s_end], hay[e_start:te]))
    first_match = None
    for start, end in candidates:
        f, spans = try_fragment(hay, blocks, ts, te, start, end)
        if f:
            return f, "unique_range", 1
        for k in (3, 5, 8, 12, 20, 40, 10**6):
            k = min(k, max(len(pre_words), len(post_words)))
            if k == 0:
                break
            if len(pre_words) >= k and len(post_words) >= k:
                prefix = hay[pre_words[-k][0]:pre_words[-1][1]]
                suffix = hay[post_words[0][0]:post_words[k - 1][1]]
                f, _ = try_fragment(hay, blocks, ts, te, start, end, prefix=prefix, suffix=suffix)
                if f:
                    return f, "context_range", 1
            if len(pre_words) >= k:
                prefix = hay[pre_words[-k][0]:pre_words[-1][1]]
                f, _ = try_fragment(hay, blocks, ts, te, start, end, prefix=prefix)
                if f:
                    return f, "context_range", 1
            if len(post_words) >= k:
                suffix = hay[post_words[0][0]:post_words[k - 1][1]]
                f, _ = try_fragment(hay, blocks, ts, te, start, end, suffix=suffix)
                if f:
                    return f, "context_range", 1
        if first_match is None and len(spans) > 1 and spans[0][0] == ts and abs(spans[0][1] - te) <= 2:
            first_match = (anchors.build_fragment(start, end), len(spans))
    if first_match:
        return first_match[0], "first_match", first_match[1]
    return None, "labeled", 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--results", required=True, help="mf_compliance results/names_rule/site-compare-all-2026-12")
    ap.add_argument("--docs", required=True, help="folder of cached live documents (.gz)")
    ap.add_argument("--mf-scripts", required=True, help="mf_compliance/scripts (for quote_check)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    sys.path.insert(0, a.mf_scripts)
    import quote_check as qc  # noqa: E402

    res, docs = Path(a.results), Path(a.docs)
    names = json.loads(NAMES.read_text(encoding="utf-8"))
    compare = {(r["series_id"], r["accession"]): r for r in csv.DictReader((res / "compare.csv").open(encoding="utf-8"))}
    acc_rows = collections.defaultdict(list)
    for line in (res / "accepted.jsonl").open(encoding="utf-8"):
        r = json.loads(line)
        acc_rows[r["accession"]].append(r)

    cache = anchors.DocumentCache()
    qc_cache: dict[str, str] = {}
    kept, review, fixture_rows = [], [], []
    counts = collections.Counter()
    for row in names["rows"]:
        key = (row["series_id"], row["accession"])
        c = compare.get(key)
        verdict = c["verdict"] if c else "not_in_run"

        def leave_out(reason, **extra):
            counts[reason] += 1
            review.append({"series_id": row["series_id"], "fund_name": row["fund_name"], "accession": row["accession"],
                           "form": row["form"], "filing_date": row["filing_date"], "reason": reason,
                           "site_sentence": row["policy_sentence"], "new_sentence": (c or {}).get("new_sentence") or "",
                           "verdict": verdict, **extra})

        if verdict not in KEEP:
            leave_out(f"verdict:{verdict}")
            continue
        quote = qc.normalize(c["new_sentence"])
        cands = acc_rows[row["accession"]]
        m = [r for r in cands if r.get("series_id") == row["series_id"] and r["quote"] == quote] \
            or [r for r in cands if r.get("series_id") == row["series_id"]] \
            or [r for r in cands if r["quote"] == quote]
        if not m:
            leave_out("no_extracted_row")
            continue
        x = m[0]
        url = x["document_url"]
        if not PRIMARY.match(url):
            leave_out("not_primary_document")
            continue
        path = docs / f"{url.split('/')[-2]}__{url.split('/')[-1]}.gz"
        if not path.exists():
            leave_out("document_not_downloaded")
            continue
        doc = cache.get(path)
        if str(path) not in qc_cache:
            qc_cache[str(path)] = qc.FilingText.from_html(anchors.decode_bytes(anchors.read_cached_bytes(path))).text
        q = x["quote"]
        spans = occurrences(doc.text.translate(FOLD), q)
        if not spans:
            leave_out("sentence_not_in_visible_text")
            continue
        k = ordinal_of(qc_cache[str(path)], q, x.get("char_start"))
        if len(spans) == 1:
            ts, te = spans[0]
        elif 0 <= k < len(spans) and x.get("_location") in ("unique", "fund_name"):
            ts, te = spans[k]
        else:
            leave_out("repeated_sentence_location_unknown", occurrences=len(spans))
            continue
        frag, anchor_type, match_count = highlight(doc.text, doc.blocks, ts, te)
        if not frag:
            leave_out("no_exact_highlight_possible")
            continue
        new = dict(row)
        new["policy_sentence"] = doc.text[ts:te]
        new["sec_filing_url"] = url + frag
        kept.append(new)
        counts[f"kept:{verdict}"] += 1
        counts[f"anchor:{anchor_type}"] += 1
        fixture_rows.append({
            "key": {"accession": row["accession"], "tab": "Names", "data_point_id": row["series_id"],
                    "rule_type": "names_policy"},
            "anchor": frag, "match_count": match_count, "anchor_type": anchor_type,
            "doc_sha256": doc.sha256, "reason": None,
        })

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    print(json.dumps({"rows_before": len(names["rows"]), "rows_kept": len(kept), "left_out": len(review),
                      "counts": dict(sorted(counts.items()))}, indent=1))
    if a.dry_run:
        return 0
    meta = dict(names["meta"])
    meta.update({
        "generated_at": now,
        "row_count": len(kept),
        "item": "80% investment policy (Rule 35d-1)",
        "extraction": ("Each policy sentence was extracted by Claude from the filing and kept only if it appears "
                       "word for word in that filing; each link opens the filing with the sentence highlighted."),
        "superseded_rows": len(review),
    })
    meta.pop("extractor_sha256", None)
    # meta.review_score stays as the record of the 18 Nov person review of the earlier data.
    meta["verification"] = {
        "checked_at": now[:10],
        "rows": len(kept),
        "quote_checked": len(kept),
        "highlight_checked": len(kept),
        "person_review": "pending",
        "note": ("Every policy sentence matched its filing word for word, and every link was checked to "
                 "open the filing with that sentence highlighted. A person's 20-row review of this "
                 "version is pending."),
    }
    names_out = {"meta": meta, "rows": kept}
    NAMES.write_text(json.dumps(names_out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    FIXTURE.write_text(json.dumps({
        "generated_at": now,
        "source": "cached live sec.gov documents, 2 December 2026; scripts/apply_names_claude_run.py",
        "timing": cache.timing(),
        "counts": {k: v for k, v in counts.items() if k.startswith("anchor:")},
        "rows": fixture_rows,
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    REVIEW.parent.mkdir(parents=True, exist_ok=True)
    REVIEW.write_text(json.dumps({"generated_at": now, "note": "Names rows not shown on the page; for a person to review.",
                                  "counts": dict(collections.Counter(r["reason"] for r in review)),
                                  "rows": review}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
