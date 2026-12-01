"""Pure first-occurrence rule for the GFA review landing check (no doc or anchors imports).

A link is verified only if the FIRST place its anchor matches in the document is the
intended passage (the copy of the TSV text printed on the TSV page) AND Chrome landed.
Spans are (start, end) character offsets in the visible document text.
"""
import re
from bisect import bisect_right

PAGE_RE = re.compile(r"Prospectus (\d{1,3})\b")


def page_at(hay, offset):
    """Running-header page number in force at an offset (last 'Prospectus N' before it)."""
    marks = [(m.start(), int(m.group(1))) for m in PAGE_RE.finditer(hay)]
    i = bisect_right([p for p, _ in marks], offset) - 1
    return marks[i][1] if i >= 0 else None


def occurrences(hay, text):
    words = text.replace("\u00b7", " ").split()
    if not words:
        return []
    pat = r"\s+".join(re.escape(w) for w in words)
    return [(m.start(), m.end()) for m in re.finditer(pat, hay, re.I)]


def locate_intended(hay, text, page):
    """First occurrence of the TSV text on the TSV page, else None. Only even pages carry the
    "Prospectus N" running header, so an odd page N maps to header N-1."""
    marker = page if page % 2 == 0 else page - 1  # only even pages print "Prospectus N"; odd pages follow it
    for s, e in occurrences(hay, text):
        if page_at(hay, s) == marker:
            return (s, e)
    return None


def first_occurrence_verdict(spans, intended, chrome_landed, own_start=False):
    """Return ('landed'|'failed'|'untested', reason)."""
    if not chrome_landed:
        return "failed", "did not land in Chrome"
    if intended is None:
        return "untested", "intended copy not locatable on the TSV page"
    if not spans:
        return "untested", "anchor matches nowhere in the document text (no first match to compare)"
    fs, fe = spans[0]
    if not (fs < intended[1] and fe > intended[0]):
        return "untested", f"first match (offset {fs}) is not the intended copy (offset {intended[0]})"
    if own_start and not (intended[0] <= fs < intended[1]):
        return "untested", "first match starts outside the intended passage"
    return "landed", None
