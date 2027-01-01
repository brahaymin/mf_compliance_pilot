"""A link that opens a filing on one row of a fee table, highlighted (the Fee changes and MF to ETF tabs).

The pipeline knows where a fee figure is in the filing's source (scripts/fee_tags.py in the pipeline repository:
the position of the tagged number). A reader needs a link that opens the filing on that row with the row
highlighted. This module turns the one into the other:

  1. `rows_in_view` finds the table row round each position and where that row is in the page's visible text (the
     text the browser searches), by marking the row's first and last cell before the page is turned into text;
  2. `row_link` builds a link whose first match in the browser is exactly that row. Where the row's first and last
     words are printed elsewhere too (a prospectus prints "Other Expenses" once for every fund), words before and
     after are added; where no link can single the whole row out, the link highlights the row's figures (told
     apart by the label before them), or else the row's label between the figure printed before it and the row's
     own first figure;
  3. `jobs_for` gives the browser check (scripts/check_waiver_landing.mjs) one job per row.

Nothing is shown from here: a link counts only after the browser check has opened it and seen the highlight on
that row. A row no link can single out gets none, and the tab does not show that row.
"""
from __future__ import annotations

import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import anchors  # noqa: E402
import build_waiver_sample as B  # noqa: E402

A, Z = "\ue000", "\ue001"                  # marks no filing prints (private-use characters)
_MARK = re.compile(f"{A}(\\d+)([se]){Z}")
_TR = re.compile(r"<tr\b[^>]*>", re.I)
_TR_CLOSE = re.compile(r"</tr\s*>", re.I)
_TD_OPEN = re.compile(r"<t[dh]\b[^>]*>", re.I)
_TD_CLOSE = re.compile(r"</t[dh]\s*>", re.I)
REACH = 20_000                             # how far back a row's opening tag is looked for, in characters


def row_bounds(doc: str, pos: int) -> tuple[int, int] | None:
    """(just inside the row's first cell, just before its last cell closes) for the table row printed at `pos`."""
    start = None
    for m in _TR.finditer(doc, max(0, pos - REACH), pos):
        start = m.end()
    end = _TR_CLOSE.search(doc, pos)
    if start is None or not end or _TR_CLOSE.search(doc, start, pos):
        return None                        # `pos` is not inside a row
    first = _TD_OPEN.search(doc, start, end.start())
    closes = list(_TD_CLOSE.finditer(doc, pos, end.start()))
    if not first or not closes or first.end() > pos:
        return None
    return first.end(), closes[-1].start()


def rows_in_view(doc: str, positions) -> tuple[str, list, dict[int, tuple[int, int]]]:
    """(the page's visible text, its blocks, {position: (start, end) of its row in that text}).

    A position whose row cannot be found, or cannot be placed for certain, is left out. For certain means: the page
    turned into text with the marks taken out again is, character for character, the page turned into text."""
    hay, blocks = anchors.visible_document(doc)
    marks = {}
    for n, pos in enumerate(sorted(set(positions))):
        b = row_bounds(doc, pos)
        if b:
            marks[pos] = (n, b)
    cuts = sorted([(b[0], f"{A}{n}s{Z}") for n, b in marks.values()] + [(b[1], f"{A}{n}e{Z}") for n, b in marks.values()])
    parts, last = [], 0
    for at, mark in cuts:
        parts += [doc[last:at], mark]
        last = at
    parts.append(doc[last:])
    marked, _ = anchors.visible_document("".join(parts))
    # Take the marks out again. A mark that stands between two cells' own blocks (a cell that opens with another
    # block, "<td> <div>") became a piece of its own, with a space on each side where the page has one: one of
    # the two goes with the mark. Anything else that differs means the place is not certain.
    where, out, size, last = {}, [], 0, 0
    for m in list(_MARK.finditer(marked)) + [None]:
        piece = marked[last:m.start() if m else len(marked)]
        if piece.startswith(" ") and (size == 0 or out[-1].endswith(" ")):
            piece = piece[1:]
        if piece:
            out.append(piece)
            size += len(piece)
        if m:
            where[(int(m.group(1)), m.group(2))] = size
            last = m.end()
    if "".join(out) != hay:
        return hay, blocks, {}
    spans = {}
    for pos, (n, _) in marks.items():
        if (n, "s") not in where or (n, "e") not in where:
            continue
        s, e = where[(n, "s")], where[(n, "e")]
        while s < e and hay[s].isspace():
            s += 1
        while e > s and hay[e - 1].isspace():
            e -= 1
        if e > s:
            spans[pos] = (s, e)
    return hay, blocks, spans


def both_sides(hay: str, blocks, span: tuple[int, int]) -> str | None:
    """A link with words before AND after the passage, for one whose first and last words are printed elsewhere
    too. Like every link here it must match exactly `span` first (the browser's rule, scripts/anchors.py)."""
    s, e = span
    bs, be = anchors.block_containing(blocks, s), anchors.block_containing(blocks, e - 1)
    if not bs or not be:
        return None
    i, j = blocks.index(bs), blocks.index(be)
    whole, head, tail = B.words(hay[s:e]), B.words(hay[s:min(e, bs[1])].strip()), B.words(hay[max(s, be[0]):e].strip())
    inside_before, inside_after = hay[bs[0]:s].strip(), hay[e:be[1]].strip()
    pre = B.words(inside_before) if inside_before else (B.words(hay[blocks[i - 1][0]:blocks[i - 1][1]].strip()) if i else [])
    suf = B.words(inside_after) if inside_after else (B.words(hay[blocks[j + 1][0]:blocks[j + 1][1]].strip())
                                                      if j + 1 < len(blocks) else [])
    if not pre or not suf:
        return None
    terms = [(" ".join(whole), None)] if bs == be and len(whole) <= 12 else \
        [(" ".join(head[:k]), " ".join(tail[-k:])) for k in (4, 6, 10)]
    for start, end in terms:
        for m in (1, 2, 3, 5, 8):
            for n in (1, 2, 3, 5, 8):
                frag = anchors.build_fragment(start, end, prefix=" ".join(pre[-m:]), suffix=" ".join(suf[:n]))
                hits = anchors.fragment_matches(hay, frag, blocks=None)
                if hits and hits[0] == (s, e):
                    return frag
    return None


def single_out(hay: str, blocks, span: tuple[int, int]) -> str | None:
    return B.fragment_for(hay, blocks, span) or both_sides(hay, blocks, span)


MIN_PASSAGE = 6                            # shorter than this the browser check cannot tell printed copies apart


def _long_enough(hay: str, span: tuple[int, int]) -> bool:
    return len("".join(hay[span[0]:span[1]].split())) >= MIN_PASSAGE


def row_link(hay: str, blocks, span: tuple[int, int]) -> tuple[str, tuple[int, int], str] | None:
    """(link, the text it highlights, "row", "figures" or "label"). The whole row where a link can single it out;
    else the row's figures, told apart by the label printed before them; else the row's label, told apart by the
    figure before it and the row's own first figure. None: no link opens on this row and nothing else."""
    frag = single_out(hay, blocks, span)
    if frag:
        return frag, span, "row"
    first = anchors.block_containing(blocks, span[0])
    if not first or first[1] >= span[1]:
        return None
    i = blocks.index(first)
    if i + 1 < len(blocks) and blocks[i + 1][0] < span[1]:
        figures = (blocks[i + 1][0], span[1])
        while figures[0] < figures[1] and hay[figures[0]].isspace():
            figures = (figures[0] + 1, figures[1])
        if _long_enough(hay, figures):
            frag = single_out(hay, blocks, figures)
            if frag:
                return frag, figures, "figures"
    e = first[1]
    while e > span[0] and hay[e - 1].isspace():
        e -= 1
    if not _long_enough(hay, (span[0], e)):
        return None
    frag = single_out(hay, blocks, (span[0], e))
    return (frag, (span[0], e), "label") if frag else None


def jobs_for(doc: str, accession: str, url: str, positions) -> tuple[dict[int, dict], Counter]:
    """({position: the browser check's job for its row}, what happened). Positions in one row share one job."""
    hay, blocks, spans = rows_in_view(doc, positions)
    jobs, stats, by_span = {}, Counter(), {}
    for pos in sorted(set(positions)):
        if pos not in spans:
            stats["row not found"] += 1
            continue
        if spans[pos] not in by_span:
            got = row_link(hay, blocks, spans[pos])
            if got:
                frag, (s, e), kind = got
                start = anchors.parse_text_fragment(frag)["start"]
                copy, copies = B.copy_number(hay, (s, e))
                by_span[spans[pos]] = {
                    "accession": accession, "quote": f"fee row at {min(p for p in positions if spans.get(p) == spans[pos])}",
                    "url": url, "fragment": frag, "start": start, "passage": hay[s:e], "highlights": kind,
                    "row": hay[spans[pos][0]:spans[pos][1]], "passage_copy": copy, "passage_copies": copies,
                    "ordinal": sum(1 for a, _ in anchors.fragment_matches(hay, start, blocks=blocks) if a <= s)}
                stats["link to the " + kind] += 1
            else:
                by_span[spans[pos]] = None
                stats["no link singles the row out"] += 1
        if by_span[spans[pos]]:
            jobs[pos] = by_span[spans[pos]]
    return jobs, stats
