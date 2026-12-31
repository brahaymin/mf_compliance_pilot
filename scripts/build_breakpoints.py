"""Breakpoint tables for the waiver preview, copied word for word from the newest filing of each trust.

Each table keeps the filing's own heading (the funds it covers), its rows and its footnotes as printed. Each row
gets a link to the filing that lands on that row (a text fragment, built with the same matcher as the passages and
checked in a browser by check_waiver_landing.mjs). The page only highlights the row whose printed range holds the
amount typed in; it adds no wording of its own.

  python scripts/build_breakpoints.py --docs <filing copies> --out breakpoints.json --report bp_report.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import anchors  # noqa: E402
import build_waiver_sample as B  # noqa: E402

# Newest 2026 filing of each trust that prints the Class A sales charge schedule (DWS: the shared SAI Part II).
SOURCES = [
    {"family": "DWS", "trust": "DEUTSCHE DWS INVESTMENT TRUST", "cik": 88064, "accession": "0000088053-26-000897",
     "form": "485BPOS", "date": "2026-11-24"},
    {"family": "Alger", "trust": "ALGER FUNDS", "cik": 3521, "accession": "0001193125-26-092853",
     "form": "497", "date": "2026-03-05"},
    {"family": "Alger", "trust": "ALGER FUNDS II", "cik": 92751, "accession": "0001193125-26-092852",
     "form": "497", "date": "2026-03-05"},
    {"family": "Alger", "trust": "ALGER INSTITUTIONAL FUNDS", "cik": 911415, "accession": "0001193125-26-092851",
     "form": "497", "date": "2026-03-05"},
    {"family": "Alger", "trust": "ALGER GLOBAL FOCUS FUND", "cik": 1219064, "accession": "0001193125-26-092850",
     "form": "497", "date": "2026-03-05"},
]

MONEY = r"\$[\d,]+(?:\.\d+)?(?: million)?"
LABEL = (rf"(?:Less than {MONEY}|{MONEY} but less than {MONEY}|{MONEY} - {MONEY}|{MONEY} and over)")
VALUE = r"(?:\d*\.\d+%?\**|\*+)"
ROW = re.compile(rf"({LABEL}) ({VALUE}) ({VALUE}) ({VALUE})")
DWS_HEAD = re.compile(r"Sales Charge Amount of Purchase As a Percentage of Offering Price\* As a Percentage of Net "
                      r"Asset Value\*\* Allowed to Dealers as a Percentage of Offering Price")
ALGER_HEAD = re.compile(r"Purchase Amount Sales Charge as a % of Offering Price Sales Charge as a % of Net Asset Value "
                        r"Dealer Allowance as a % of Offering Price")


def dollars(s: str) -> float:
    v = float(re.sub(r"[$,]| million", "", s))
    return v * 1_000_000 if "million" in s else v


def bounds(label: str) -> tuple[float, float | None]:
    """The printed range as numbers: [low, high). Used only to pick which printed row to highlight."""
    m = re.findall(MONEY, label)
    if label.startswith("Less than"):
        return 0.0, dollars(m[0])
    if "and over" in label:
        return dollars(m[0]), None
    if " - " in label:  # "$25,000 - $49,999": whole dollars, top included
        return dollars(m[0]), dollars(m[1]) + 1
    return dollars(m[0]), dollars(m[1])


def heading_before(hay: str, blocks, pos: int, family: str) -> tuple[str, int]:
    """The filing's own words just above the table (DWS: the funds it covers; Alger: the lead-in) and where they start."""
    blk = anchors.block_containing(blocks, pos - 1)
    i = blocks.index(blk) if blk in blocks else None
    for j in range(i, max(-1, i - 12), -1):
        t = hay[blocks[j][0]:blocks[j][1]].strip()
        if family == "DWS" and re.search(r"funds?: DWS", t):
            return t, blocks[j][0] + (len(hay[blocks[j][0]:blocks[j][1]]) - len(hay[blocks[j][0]:blocks[j][1]].lstrip()))
        if family == "Alger" and t.startswith("When you buy Class A Shares"):
            return t, hay.index(t, blocks[j][0])
    return "", -1


def range_fragment(hay: str, blocks, span: tuple[int, int]) -> tuple[str | None, tuple[int, int]]:
    """A link that highlights a table from the last words of its heading to its last cell (for a row that repeats
    in another table). Start and end terms each sit inside one block, as Chrome requires."""
    s, e = span
    hb = anchors.block_containing(blocks, s) or (s, e)
    lb = anchors.block_containing(blocks, e - 1) or (s, e)
    head = hay[s:hb[1]].strip().split(" ")
    last = hay[max(s, lb[0]):e].strip()
    for k in (3, 4, 5, 6, 8, 10):
        start = " ".join(head[-k:])
        s2 = hay.rindex(start, s, hb[1] + 1)
        frag = anchors.build_fragment(start, last)
        hits = anchors.fragment_matches(hay, frag, blocks=blocks)
        if hits and hits[0] == (s2, e):
            return frag, (s2, e)
    return None, span

def footnotes_after(hay: str, end: int, family: str) -> list[str]:
    tail = hay[end:end + 1500]
    out = []
    if family == "DWS":
        m = re.match(r"\s*(\* The offering price.*?\*\*\*\* Commission is payable by DDI\.)", tail)
        if m:
            out = [x.strip() for x in re.split(r"(?=(?<!\*)\*{1,4} [A-Z])", m.group(1)) if x.strip()]
    else:
        m = re.match(r"\s*(\* Purchases of Class A Shares which.*?within 12 months of purchase\.)", tail)
        if m:
            out = [m.group(1).strip()]
    return out


def tables_in(docs: B.Docs, src: dict) -> tuple[str, list[dict]]:
    for name in docs.names(src["accession"]):
        hay, blocks, _ = docs.text(src["accession"], name)
        head = DWS_HEAD if src["family"] == "DWS" else ALGER_HEAD
        heads = list(head.finditer(hay))
        if not heads:
            continue
        out = []
        for k, h in enumerate(heads):
            stop = heads[k + 1].start() if k + 1 < len(heads) else len(hay)
            pos, rows = h.end(), []
            while True:
                m = ROW.match(hay, pos + 1) if hay[pos:pos + 1] == " " else ROW.match(hay, pos)
                if not m or m.start() >= stop:
                    break
                lo, hi = bounds(m.group(1))
                frag = B.fragment_for(hay, blocks, (m.start(), m.end()))
                rows.append({"label": m.group(1), "offering": m.group(2), "nav": m.group(3), "dealer": m.group(4),
                             "low": lo, "high": hi, "text": m.group(0),
                             "fragment": frag, "span": [m.start(), m.end()]})
                pos = m.end()
            if not rows:
                continue
            heading, hs = heading_before(hay, blocks, h.start(), src["family"])
            tspan = (hs if hs >= 0 else h.start(), pos)
            tfrag, tspan = range_fragment(hay, blocks, tspan)
            for r in rows:   # a row that repeats in another table links to its whole table instead
                if not r["fragment"] and tfrag:
                    r["fragment"], r["span"], r["link_covers"] = tfrag, list(tspan), "table"
            out.append({"heading": heading, "columns": hay[h.start():h.end()], "rows": rows,
                        "fragment": tfrag, "span": list(tspan),
                        "footnotes": footnotes_after(hay, pos, src["family"])})
        return name, out
    return "", []


def one_source(docs: B.Docs, src: dict) -> tuple[dict, list[dict], int]:
    """One filing's tables as printed, the links to check in a browser, and the count of rows with no link at all.
    (Used here for the fixed SOURCES and by the weekly refresh for a newer filing of the same trust.)"""
    jobs, missing = [], 0
    name, tables = tables_in(docs, src)
    url = B.edgar_url(src["cik"], src["accession"], name) if name else None
    hay = docs.text(src["accession"], name)[0] if name else ""
    if src["family"] == "DWS" and name:
        m = re.search(r"Part II: Appendix II-F—Class A Sales Charge Schedule Class A Purchases\..*?Deutsche DWS "
                      r"Investments VIT Funds\.", hay)
        src = {**src, "intro": m.group(0) if m else ""}
    for t in tables:
        ts, te = t.pop("span")
        if t["fragment"]:
            st = anchors.parse_text_fragment(t["fragment"])["start"]
            jobs.append({"accession": src["accession"], "quote": hay[ts:te], "url": url, "fragment": t["fragment"],
                         "start": st, "ordinal": sum(1 for x, _ in anchors.fragment_matches(hay, st, blocks=None)
                                                     if x <= ts), "passage": hay[ts:te]})
        for r in t["rows"]:
            s, e = r.pop("span")
            if not r["fragment"]:
                missing += 1
                continue
            st = anchors.parse_text_fragment(r["fragment"])["start"]
            ordinal = sum(1 for x, _ in anchors.fragment_matches(hay, st, blocks=None) if x <= s)
            jobs.append({"accession": src["accession"], "quote": r["text"], "url": url,
                         "fragment": r["fragment"], "start": st, "ordinal": ordinal, "passage": hay[s:e]})
    return {**src, "doc": name, "url": url, "tables": tables}, jobs, missing


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--docs", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--report", required=True, type=Path)
    a = ap.parse_args()
    docs = B.Docs(a.docs)
    result, jobs, missing = [], [], 0
    for src in SOURCES:
        one, its_jobs, its_missing = one_source(docs, src)
        result.append(one)
        jobs += its_jobs
        missing += its_missing
        print(src["trust"], one["doc"], len(one["tables"]), "tables", sum(len(t["rows"]) for t in one["tables"]), "rows")
    a.out.write_text(json.dumps({"sources": result}, indent=1, ensure_ascii=False))
    a.report.write_text(json.dumps({"browser_jobs": jobs}, indent=1, ensure_ascii=False))
    print("rows without a unique link:", missing, "| links to check:", len(jobs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
