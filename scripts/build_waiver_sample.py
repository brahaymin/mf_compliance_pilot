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
    return out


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


def fragment_for(hay: str, blocks, span: tuple[int, int]) -> str | None:
    """Shortest fragment whose first browser match is exactly `span` (start and end)."""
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
    for k in (4, 5, 6, 8, 10, 14):
        if bs == be and len(whole) <= 2 * k:
            if (" ".join(whole), None) not in tries:
                tries.append((" ".join(whole), None))
            continue
        tries.append((" ".join(head[:k]), " ".join(tail[-k:])))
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


def edgar_url(cik, acc: str, doc: str) -> str:
    return f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{doc}"


def locate(docs: Docs, quote: str, lead: str, src: dict) -> dict:
    acc = src["accession"]
    names = docs.names(acc)
    if not names:
        return {"status": "no_documents"}
    for name in names:
        hay, blocks, folded = docs.text(acc, name)
        sp = spans_of(folded, quote)
        if not sp:
            continue
        span = pick(folded, sp, lead)
        frag = fragment_for(hay, blocks, span)
        if not frag and span != sp[0] and same_heading(folded, lead, sp[0], span):
            # The same words repeat under the same heading (a multi-fund filing repeats its lists): the first copy
            # is the same passage in the same place in the filing's structure.
            span = sp[0]
            frag = fragment_for(hay, blocks, span)
        if not frag:
            return {"status": "no_unique_fragment", "doc": name, "occurrences": len(sp)}
        lead_in_doc = bool(lead) and bool(spans_of(folded, lead))
        start_term = anchors.parse_text_fragment(frag)["start"]
        ordinal = sum(1 for a, _ in anchors.fragment_matches(hay, start_term, blocks=blocks) if a <= span[0])
        return {"status": "ok", "doc": name, "url": edgar_url(src["cik"], acc, name), "fragment": frag,
                "occurrences": len(sp), "lead_in_filing": lead_in_doc, "start_term": start_term,
                "start_ordinal": ordinal, "passage": hay[span[0]:span[1]]}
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
                for k in ("status", "occurrences", "lead_in_filing", "start_term", "start_ordinal", "passage"):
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
                          "start": c["start_term"], "ordinal": c["start_ordinal"], "passage": c["passage"]}
                         for k, c in memo.items() if c["status"] == "ok"],
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"pairs {len(memo)}, exact-spot {len(checks)}, passages shown {len(out_rows)}, changes {len(ok_changes)}/{len(changes)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
