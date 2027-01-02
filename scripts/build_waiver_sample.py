#!/usr/bin/env python3
"""Waiver sample (DWS, Alger): every passage word for word, each link landing on the passage itself.

Reads the pipeline's rule results (results/trust_rules/<run>/rules.jsonl, changes.jsonl) and local copies of the
filing documents (<docs>/<accession>/documents.json + <name>.gz, copied from the filing library). For each
(passage, filing) pair it finds the document that holds the passage, picks the occurrence under the passage's own
heading when the same words appear more than once, and builds a #:~:text= link whose FIRST match in the browser's
visible text is exactly that occurrence (anchors.fragment_matches, the matcher the Names and Fee pages use).

Nothing is reworded: the site shows `quote` exactly as stored, and a heading only when those words appear in the
filing. A pair with no exact-spot link is left out of the page and listed in the report.

  python scripts/build_waiver_sample.py --results ../mf_compliance/results/trust_rules --runs dws26 alger26 \
      --docs site_docs --out waivers_sample.json --report publish/waivers_sample_report.json
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import anchors  # noqa: E402

# Same length on both sides, so positions found in folded text hold in the original.
FOLD = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
                      "‑": "-", "‐": "-", "−": "-"})
FAMILY = {"dws": "DWS", "alger": "Alger"}
DOC_RE = re.compile(r"\.html?$", re.I)


class Docs:
    def __init__(self, root: Path):
        self.root = root
        self.cache: dict[tuple[str, str], tuple[str, list, str]] = {}

    def names(self, acc: str) -> list[str]:
        p = self.root / acc / "documents.json"
        if not p.exists():
            return []
        return [n for n in json.loads(p.read_text(encoding="utf-8")) if DOC_RE.search(n)]

    def text(self, acc: str, name: str):
        key = (acc, name)
        if key not in self.cache:
            p = self.root / acc / f"{name}.gz"
            if not p.exists():
                self.cache[key] = ("", [], "")
            else:
                hay, blocks = anchors.visible_document(anchors.decode_bytes(gzip.decompress(p.read_bytes())))
                self.cache[key] = (hay, blocks, hay.translate(FOLD).lower())
        return self.cache[key]


def spans_of(folded: str, needle: str) -> list[tuple[int, int]]:
    n = anchors.norm_space(needle).translate(FOLD).lower()
    if not n:
        return []
    out = [(m.start(), m.end()) for m in re.finditer(re.escape(n), folded)]
    if not out:
        pat = anchors._flexible_pattern(n)
        out = [(m.start(), m.end()) for m in re.finditer(pat, folded)]
    if not out:
        out = [(m.start(), m.end()) for m in re.finditer(joined_pattern(n), folded)]
    if not out:
        g = across_page_breaks(folded, n)
        out = [g] if g else []
    return out


MARKS = "■□▪▫◾◽◼◻●○•◦·∙‣⁃►▶▸▹➢➤✓✔*"
NOT_WORDS = re.compile(r"#+|\|+|\|?:?-{3,}:?\|?")
FRACTIONS = {"1⁄2": "½", "1/2": "½", "1⁄4": "¼", "1/4": "¼", "3⁄4": "¾", "3/4": "¾"}


def joined_pattern(n: str) -> str:
    """A rule is the whole paragraph, so its quote can join list items that the filing prints with a list mark
    between them, and a fraction the filing prints as one sign (70½) can be spelled out (701⁄2). The words, their
    order and their punctuation still have to be the filing's own: only a list mark may sit where the quote has a
    space, a list mark standing alone in the quote may be missing from the filing's text, and only those fractions
    may be written either way."""
    gap = r"\s*(?:[" + re.escape(MARKS) + r"]\s*)?"
    out, i = [], 0
    while i < len(n):
        frac = next((f for f in FRACTIONS if n.startswith(f, i)), None)
        if frac:
            out.append("(?:" + re.escape(frac[0]) + "[⁄/]" + re.escape(frac[2]) + "|" + FRACTIONS[frac] + ")")
            i += len(frac)
        elif n[i] in FRACTIONS.values():
            f = next(k for k, v in FRACTIONS.items() if v == n[i])
            out.append("(?:" + re.escape(f[0]) + "[⁄/]" + re.escape(f[2]) + "|" + n[i] + ")")
            i += 1
        elif n[i].isspace():
            out.append(gap)
            i += 1
        elif n[i] in MARKS and not n[i - 1:i].strip() and not n[i + 1:i + 2].strip():
            # A list mark standing alone in the quote ("● Breakpoints ... ● Rights of accumulation ..."): the filing
            # may draw its list marks instead of printing them, so its text has none. A mark is not a word.
            out.append(r"(?:[" + re.escape(MARKS) + r"]\s*)?")
            i += 1
            while i < len(n) and n[i].isspace():
                i += 1
        elif n[i] == '"' or (n[i] == "-" and n[i - 1:i].isalnum() and n[i + 1:i + 2].isalnum()):
            # Spacing only: the filing may print a space inside its quotation marks (" reinstatement feature. ") or
            # after a hyphen where a line once broke (step- daughter).
            out.append((r"\s*" if n[i] == '"' else "") + re.escape(n[i]) + r"\s*")
            i += 1
        else:
            out.append(re.escape(n[i]))
            i += 1
    return "".join(out)


MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december"
# What a filing prints at a page break, with every run of digits written as N: the running foot and head
# ("Prospectus February 1, 2024 38 Investing in the Funds", "Table of Contents", "II-12", "PROSTKR24-01", the page
# of pages "Prospectus 61/ 88", a revised foot "Prospectus March 1, 2022, as revised May 16, 2022 87") and a list
# number standing alone. Nothing else may sit between two pieces of one quote.
FURNITURE = re.compile(r"(?:prospectus n/ ?n|prospectus|statement of additional information|"
                       r"(?:%s) n, n(?:, as revised (?:%s) n, n)?|investing in the funds?|"
                       r"table of contents|appendix [a-z]|pro[a-z]{2,8}n-n|a-n/a-n|[ivx]+-n|\(n\)|n|[%s\s])+" %
                       (MONTHS, MONTHS, re.escape(MARKS)))
PAGE_GAP = 320


def across_page_breaks(folded: str, n: str) -> tuple[int, int] | None:
    """One quote printed across a page break: every word of the quote in order, with only the page's running foot
    and head between its pieces (FURNITURE). Marks the stored quote carries from its reading (## before a heading,
    | between the cells of a table, the --- rule under a table's head) are not words."""
    w = [t for t in n.split() if not NOT_WORDS.fullmatch(t)]

    def longest(i: int, lo_pos: int, hi_pos: int | None):
        lo, hi, best = 0, len(w) - i, None
        while lo < hi:
            mid = (lo + hi + 1) // 2
            m = re.compile(joined_pattern(" ".join(w[i:i + mid]))).search(folded, lo_pos)
            if m and (hi_pos is None or m.start() <= hi_pos):
                lo, best = mid, m
            else:
                hi = mid - 1
        return lo, best

    k, m = longest(0, 0, None)
    if not k or (k < 4 and k < len(w)):
        return None
    start, cur, i, breaks = m.start(), m.end(), k, 0
    while i < len(w):
        k, m = longest(i, cur, cur + PAGE_GAP)
        if not k or (k < 3 and i + k < len(w)):
            return None
        between = re.sub(r"\d+", "n", folded[cur:m.start()])
        if between.strip():
            breaks += 1
            if breaks > 4 or not FURNITURE.fullmatch(between):
                return None
        cur, i = m.end(), i + k
    return (start, cur)


def pick(folded: str, spans: list[tuple[int, int]], lead: str) -> tuple[int, int]:
    """The occurrence under its own heading: the span after the nearest preceding heading occurrence."""
    if len(spans) == 1 or not lead:
        return spans[0]
    heads = [s for s, _ in spans_of(folded, lead)]
    if not heads:
        return spans[0]
    best, gap = spans[0], None
    for s, e in spans:
        before = [h for h in heads if h <= s]
        if before and (gap is None or s - before[-1] < gap):
            best, gap = (s, e), s - before[-1]
    return best


def same_heading(folded: str, lead: str, a: tuple[int, int], b: tuple[int, int], reach: int = 6000) -> bool:
    """True when both occurrences sit under the passage's own heading (or the filing never prints it)."""
    heads = [h for h, _ in spans_of(folded, lead)] if lead else []
    if not heads:
        return True
    def under(span):
        before = [h for h in heads if h <= span[0]]
        return bool(before) and span[0] - before[-1] <= reach
    return under(a) and under(b)


def words(text: str) -> list[str]:
    return text.split(" ")


# How many words of the passage's start and of its end a link names, shortest first. The long steps are for a filing
# that prints two wordings of one paragraph (a combined statement for several funds): they start and end alike
# and differ in the middle, so only a long start or end singles out the one that is meant (found 1 Jan 2027: 29
# whole paragraphs had no link for this reason). Every link is still opened in a real browser before it is kept.
LADDER = (4, 5, 6, 8, 10, 14, 20, 30, 45, 70, 110, 170)


def fragment_for(hay: str, blocks, span: tuple[int, int], others: list | None = None) -> str | None:
    """Shortest fragment whose first browser match is exactly `span` (start and end). With `others` (a list), fills
    it with every fragment that does, for a second try after the browser did not land on the first."""
    s, e = span
    bs = anchors.block_containing(blocks, s) or (s, e)
    be = anchors.block_containing(blocks, e - 1) or (s, e)
    head = words(hay[s:min(e, bs[1])].strip())
    tail = words(hay[max(s, be[0]):e].strip())
    whole = words(hay[s:e])
    # Context words for a prefix or suffix: the rest of the same block, else the neighbouring block (Chrome lets a
    # prefix sit in the block before the passage, e.g. the firm's heading; checked again in a real browser).
    def neighbour(pos: int, step: int):
        if not blocks:
            return None
        i = blocks.index(bs) if step < 0 else blocks.index(be)
        j = i + step
        return blocks[j] if 0 <= j < len(blocks) else None
    if s > bs[0]:
        pre_words = words(hay[bs[0]:s].strip())
    else:
        nb = neighbour(s, -1)
        pre_words = words(hay[nb[0]:nb[1]].strip()) if nb else []
    if e < be[1]:
        suf_words = words(hay[e:be[1]].strip())
    else:
        nb = neighbour(e, 1)
        suf_words = words(hay[nb[0]:nb[1]].strip()) if nb else []
    pre_words = [w for w in pre_words if w]
    suf_words = [w for w in suf_words if w]

    def ok(frag: str) -> bool:
        # start and end terms are each cut from inside one block above; context may sit in a neighbouring block.
        hits = anchors.fragment_matches(hay, frag, blocks=None)
        return bool(hits) and hits[0] == (s, e)

    tries: list[tuple[str, str | None]] = []
    if bs == be and len(whole) <= 10:
        tries.append((" ".join(whole), None))
    for k in LADDER:
        if bs == be and len(whole) <= 2 * k:
            if (" ".join(whole), None) not in tries:
                tries.append((" ".join(whole), None))
            continue
        tries.append((" ".join(head[:k]), " ".join(tail[-k:])))
    if others is None:
        for start, end in tries:
            frag = anchors.build_fragment(start, end)
            if ok(frag):
                return frag
            for m in (1, 2, 3, 5, 8, 12):
                if pre_words and len(pre_words) >= m:
                    f2 = anchors.build_fragment(start, end, prefix=" ".join(pre_words[-m:]))
                    if ok(f2):
                        return f2
                if suf_words and len(suf_words) >= m:
                    f3 = anchors.build_fragment(start, end, suffix=" ".join(suf_words[:m]))
                    if ok(f3):
                        return f3
        return None
    # Second chances for a link the browser did not land on: every other fragment that matches this span first,
    # plainest first (no context words, then words after the passage, then words before it; longer ones later).
    plain, after, before = [], [], []
    for start, end in tries:
        plain.append(anchors.build_fragment(start, end))
        for m in (1, 2, 3, 5, 8, 12):
            if suf_words and len(suf_words) >= m:
                after.append(anchors.build_fragment(start, end, suffix=" ".join(suf_words[:m])))
            if pre_words and len(pre_words) >= m:
                before.append(anchors.build_fragment(start, end, prefix=" ".join(pre_words[-m:])))
    for frag in plain + after + before:
        if frag not in others and ok(frag):
            others.append(frag)
    return others[0] if others else None


def to_word_breaks(hay: str, span: tuple[int, int], reach: int = 8) -> tuple[int, int]:
    """The span widened to the nearest word breaks, at most `reach` characters each way."""
    s, e = span
    a = s
    while a > 0 and s - a < reach and hay[a - 1].isalnum() and hay[a].isalnum():
        a -= 1
    if a > 0 and hay[a - 1].isalnum() and hay[a].isalnum():
        a = s
    b = e
    while b < len(hay) and b - e < reach and hay[b - 1].isalnum() and hay[b].isalnum():
        b += 1
    if b < len(hay) and hay[b - 1].isalnum() and hay[b].isalnum():
        b = e
    return (a, b)


LIST_ITEM_START = re.compile(r"\(?(?:\d{1,3}|[ivxlc]{1,5}|[a-z])[.)]", re.I)


def from_line_above(hay: str, blocks, span: tuple[int, int], lead: str = "", reach: int = 260) -> tuple[int, int] | None:
    """The span with the heading printed just above it: back over list marks to the nearest block with words, when
    that block is no more than `reach` characters and is a heading or lead-in, not another item of the list (whose
    words belong to a different rule and must not be highlighted with this one). A line counts as a heading when it
    is the rule's own stored heading, or ends with a colon, or carries no closing mark, no list mark before it and
    no list number."""
    s, e = span
    bs = anchors.block_containing(blocks, s)
    if not blocks or bs is None or s != bs[0] and hay[bs[0]:s].strip():
        return None
    blank = MARKS + " \t\n\r\xa0"
    i = blocks.index(bs) - 1
    while i >= 0 and not hay[blocks[i][0]:blocks[i][1]].strip(blank):
        i -= 1
    if i < 0 or s - blocks[i][0] > reach:
        return None
    line = hay[blocks[i][0]:blocks[i][1]].strip(blank)
    words = lambda t: re.sub(r"[^a-z0-9]+", " ", t.translate(FOLD).lower()).strip()
    own = bool(words(lead)) and words(lead.lstrip("# ")) == words(line)
    if not own and not line.endswith(":"):
        marked = i > 0 and not hay[blocks[i - 1][0]:blocks[i - 1][1]].strip(blank) and hay[blocks[i - 1][0]:blocks[i - 1][1]].strip()
        if marked or hay[blocks[i][0]:blocks[i][1]].lstrip()[:1] in MARKS or LIST_ITEM_START.match(line) \
                or re.search(r"[.;,)]$|\b(?:and|or)$", line):
            return None
    return (blocks[i][0], e)


_GAPS = dict.fromkeys([32, 160, 9, 10, 11, 12, 13])


def copy_number(hay: str, span: tuple[int, int]) -> tuple[int, int]:
    """(which copy, of how many): where a filing prints the very same passage more than once, the number of the copy
    this span is, counted down the document, with spaces left out of the comparison. The browser check counts the
    copies on the page the same way and wants the highlight on this one."""
    squeezed = hay.translate(_GAPS).lower()
    p = hay[span[0]:span[1]].translate(_GAPS).lower()
    at = len(hay[:span[0]].translate(_GAPS))
    starts, i = [], squeezed.find(p)
    while p and i >= 0:
        starts.append(i)
        i = squeezed.find(p, i + 1)
    return (starts.index(at) + 1 if at in starts else 0), len(starts)


def edgar_url(cik, acc: str, doc: str) -> str:
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{doc}"


CLOSING_MARKS = ".);:,"


def spans_closing_marks_aside(hay: str, blocks, folded: str, quote: str) -> list[tuple[int, int]]:
    """Where a filing prints the quote's words and ends the passage there, but closes it differently: a list item
    printed without its full stop, or a bracket closed in one year's filing and not in another's. The quote is
    matched without its own final closing marks, and only where nothing but closing marks follows up to the end
    of its paragraph or list item, so a sentence the filing carries on with more words never matches. The span
    takes the filing's own closing marks."""
    core = quote.rstrip(CLOSING_MARKS + " \u00a0")
    if core == quote.rstrip() or len(core.split()) < 3:
        return []
    out = []
    for s, e in spans_of(folded, core):
        b = anchors.block_containing(blocks, e - 1)
        if b is None or hay[e:b[1]].strip(CLOSING_MARKS + " \t\n\r\u00a0"):
            continue
        out.append((s, e + len(hay[e:b[1]].rstrip())))
    return out


def locate(docs: Docs, quote: str, lead: str, src: dict) -> dict:
    acc = src["accession"]
    names = docs.names(acc)
    if not names:
        return {"status": "no_documents"}
    for name in names:
        hay, blocks, folded = docs.text(acc, name)
        sp = spans_of(folded, quote)
        closing = False
        if not sp:
            sp = spans_closing_marks_aside(hay, blocks, folded, quote)
            closing = bool(sp)
        if not sp:
            continue
        span = pick(folded, sp, lead)
        above = False
        frag = fragment_for(hay, blocks, span)
        if not frag and span != sp[0] and same_heading(folded, lead, sp[0], span):
            # The same words repeat under the same heading (a multi-fund filing repeats its lists): the first copy
            # is the same passage in the same place in the filing's structure.
            span = sp[0]
            frag = fragment_for(hay, blocks, span)
        if not frag:
            # A footnote number printed tight against the first word ("1Investments of ...") leaves no word break
            # for the browser to start at: start at the number, which is the passage's own mark.
            wide = to_word_breaks(hay, span)
            if wide != span:
                frag = fragment_for(hay, blocks, wide)
                if frag:
                    span = wide
        if not frag:
            # The passage opens with words that repeat nearby (each firm's list starts "Breakpoints as described in
            # the fund's prospectus.") and nothing after them tells the copies apart for the browser: start the link
            # at the line printed just above the passage (its heading or the line before it), which does.
            wide = from_line_above(hay, blocks, span, lead)
            if wide:
                frag = fragment_for(hay, blocks, wide)
                if frag:
                    span, above = wide, True
        if not frag:
            return {"status": "no_unique_fragment", "doc": name, "occurrences": len(sp)}
        lead_in_doc = bool(lead) and bool(spans_of(folded, lead))
        start_term = anchors.parse_text_fragment(frag)["start"]
        ordinal = sum(1 for a, _ in anchors.fragment_matches(hay, start_term, blocks=blocks) if a <= span[0])
        copy, copies = copy_number(hay, span)
        return {"status": "ok", "doc": name, "url": edgar_url(src["cik"], acc, name), "fragment": frag,
                "occurrences": len(sp), "lead_in_filing": lead_in_doc, "start_term": start_term,
                "start_ordinal": ordinal, "passage": hay[span[0]:span[1]], "starts_line_above": above,
                "closing_marks_differ": closing, "passage_copy": copy, "passage_copies": copies}
    return {"status": "not_in_filing"}


def load_jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def family_of(run: str) -> str:
    return FAMILY[re.match(r"[a-z]+", run).group(0)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", required=True)
    ap.add_argument("--runs", nargs="+", required=True)
    ap.add_argument("--docs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report", required=True)
    a = ap.parse_args()
    docs = Docs(Path(a.docs))
    res = Path(a.results)
    memo: dict[tuple[str, str, str], dict] = {}

    def cite(quote: str, lead: str, src: dict) -> dict:
        key = (quote, lead, src["accession"])
        if key not in memo:
            memo[key] = locate(docs, quote, lead, src)
        loc = memo[key]
        return {"form": src.get("form"), "date": src.get("date"), "accession": src["accession"], **loc}

    passages: dict[tuple, dict] = {}
    changes, report_rows = [], []
    for run in a.runs:
        fam = family_of(run)
        for r in load_jsonl(res / run / "rules.jsonl"):
            key = (fam, r["trust"], r["quote"], r.get("lead") or "", r.get("firm") or "")
            p = passages.setdefault(key, {"family": fam, "trust": r["trust"], "firm": r.get("firm") or "",
                                          "heading": r.get("lead") or "", "classes": r.get("classes") or "",
                                          "cat": r.get("cat") or "", "quote": r["quote"], "cites": {}})
            for s in r.get("sources", []):
                p["cites"].setdefault(s["accession"], cite(r["quote"], p["heading"], s))
        for c in load_jsonl(res / run / "changes.jsonl"):
            if c.get("kind") == "same" or not c.get("material"):
                continue
            o = (c.get("old_rules") or [{}])[0]
            n = (c.get("new_rules") or [{}])[0]
            row = {"family": fam, "trust": c["trust"], "kind": c["kind"], "firm": n.get("firm") or o.get("firm") or "",
                   "heading": n.get("lead") or o.get("lead") or ""}
            for side, r in (("old", o), ("new", n)):
                if r.get("quote"):
                    src = sorted(r.get("sources", []), key=lambda s: s.get("date") or "")
                    pick_src = (src[-1] if side == "old" else src[0]) if src else None
                    row[side] = {"quote": r["quote"], **(cite(r["quote"], r.get("lead") or "", pick_src) if pick_src else {"status": "no_source"})}
            changes.append(row)

    out_rows = []
    for p in passages.values():
        good = sorted((c for c in p["cites"].values() if c["status"] == "ok"), key=lambda c: c["date"] or "", reverse=True)
        bad = [c for c in p["cites"].values() if c["status"] != "ok"]
        for c in bad:
            report_rows.append({"trust": p["trust"], "quote": p["quote"][:120], **{k: c.get(k) for k in ("accession", "status", "doc", "occurrences")}})
        if not good:
            continue
        heading = p["heading"] if any(c.get("lead_in_filing") for c in good) else ""
        out_rows.append({"family": p["family"], "trust": p["trust"], "firm": p["firm"], "heading": heading,
                         "classes": p["classes"], "cat": p["cat"], "quote": p["quote"],
                         "cites": [{k: c[k] for k in ("form", "date", "accession", "doc", "url", "fragment")} for c in good]})
    ok_changes = []
    for ch in changes:
        sides = [ch.get(s) for s in ("old", "new") if ch.get(s)]
        if sides and all(s.get("status") == "ok" for s in sides):
            for s in sides:
                for k in ("status", "occurrences", "lead_in_filing", "start_term", "start_ordinal", "passage",
                          "passage_copy", "passage_copies"):
                    s.pop(k, None)
            ok_changes.append(ch)
        else:
            report_rows.append({"trust": ch["trust"], "change": ch["kind"],
                                "status": [s.get("status") for s in sides]})
    checks = [c for c in memo.values() if c["status"] == "ok"]
    Path(a.out).write_text(json.dumps({"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                       "passages": out_rows, "changes": ok_changes}, ensure_ascii=False, indent=0),
                           encoding="utf-8")
    Path(a.report).parent.mkdir(parents=True, exist_ok=True)
    Path(a.report).write_text(json.dumps({
        "pairs": len(memo), "ok": len(checks),
        "by_status": {s: sum(1 for c in memo.values() if c["status"] == s) for s in {c["status"] for c in memo.values()}},
        "passages_shown": len(out_rows), "changes_shown": len(ok_changes), "changes_total": len(changes),
        "left_out": report_rows,
        "browser_jobs": [{"accession": k[2], "quote": k[0], "url": c["url"], "fragment": c["fragment"],
                          "start": c["start_term"], "ordinal": c["start_ordinal"], "passage": c["passage"],
                          "passage_copy": c["passage_copy"], "passage_copies": c["passage_copies"]}
                         for k, c in memo.items() if c["status"] == "ok"],
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"pairs {len(memo)}, exact-spot {len(checks)}, passages shown {len(out_rows)}, changes {len(ok_changes)}/{len(changes)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
