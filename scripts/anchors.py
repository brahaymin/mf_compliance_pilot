#!/usr/bin/env python3
"""Reusable exact-spot anchors for filing links.

Each anchor is keyed by (accession, tab, data_point_id, rule_type). One filing
can yield many anchors (a fee schedule, a waiver, a Names 80% policy, a rule
row, an ETF prospectus). This module parses each cached primary document once
and records per-document parse timing.

Locators implemented now:
  - names_policy: highlight the 80% investment-policy sentence
  - fee_schedule: this fund or class's own fee table, ending at its Total line
  - waiver: the fee-waiver / reimbursement line, or a published cap line
  - etf_prospectus: the card's Latest prospectus link, on that class's fee table

Locators implemented for current Rules rows:
  - rule_row: that row's source_snippet, with range or affix
    when many rules share a prospectus

No EDGAR fetches. Documents are read only from a local cache path.
"""
from __future__ import annotations

import gzip
import hashlib
import html as htmllib
import re
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Callable
from urllib.parse import quote, unquote

LABEL = (
    "No exact-spot anchor is possible; this link opens the primary document "
    "without a highlight."
)

TAG_RE = re.compile(r"(?s)<[^>]+>")
# Block-level tags (and br) become whitespace, matching Chrome innerText.
# Inline tags (sup, sub, span, b, i, font, a, …) are stripped with no space,
# so Reimbursement<sup>(2)</sup> becomes Reimbursement(2), not "Reimbursement (2)".
BLOCK_TAGS = (
    "address", "article", "aside", "blockquote", "br", "caption", "center",
    "dd", "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer",
    "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hr", "li", "main",
    "nav", "ol", "p", "pre", "section", "table", "tbody", "td", "tfoot", "th",
    "thead", "tr", "ul",
)
BLOCK_RE = re.compile(r"(?is)</?(?:address|article|aside|blockquote|br|caption|center|dd|div|dl|dt|fieldset|figcaption|figure|footer|form|h1|h2|h3|h4|h5|h6|header|hr|li|main|nav|ol|p|pre|section|table|tbody|td|tfoot|th|thead|tr|ul)\b[^>]*>")
HIDDEN_RE = re.compile(r"(?is)<ix:hidden\b[^>]*>.*?</ix:hidden>")
SCRIPT_RE = re.compile(r"(?is)<(script|style|noscript)\b[^>]*>.*?</\1>")
COMMENT_RE = re.compile(r"(?is)<!--.*?-->")
SENT_RE = re.compile(r"(?<=[.?!])\s+(?=[A-Z0-9“\"'(\[])")

MIN_START = 24
MAX_START = 280
MAX_RANGE_WINDOW = 900

IMPLEMENTED_RULE_TYPES = frozenset({"names_policy", "fee_schedule", "waiver", "etf_prospectus", "rule_row"})
RESERVED_RULE_TYPES = frozenset()


def norm_space(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ").replace("\xad", "")).strip()


# Length-preserving typography fold for snippet search only. Anchor tokens
# are always sliced from visible_text so they match Chrome innerText.
_TYPO_TABLE = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201b": "'",
    "\u201c": '"', "\u201d": '"',
    "\u2013": "-", "\u2014": "-", "\u2212": "-",
})


def typography_fold(text: str) -> str:
    return (text or "").translate(_TYPO_TABLE)


# typography-folded, case-folded visible text, keyed by id(hay). DocumentCache
# reuses the same hay string, so this avoids rebuilding a multi-MB copy per row.
_FOLD_CACHE: dict[int, str] = {}


def folded_visible(hay: str) -> str:
    key = id(hay)
    cached = _FOLD_CACHE.get(key)
    if cached is None:
        cached = typography_fold(hay).casefold()
        _FOLD_CACHE[key] = cached
    return cached


def visible_text(html: str) -> str:
    """Visible filing text, aligned with Chrome document.body.innerText.

    Only block elements and <br> become whitespace. Inline tags are removed
    without inserting a space. Keep this as the single normalization entry
    point (a later rebase may share it with fragment_matches).
    """
    text = SCRIPT_RE.sub(" ", html or "")
    text = COMMENT_RE.sub(" ", text)
    text = HIDDEN_RE.sub(" ", text)
    text = BLOCK_RE.sub(" ", text)
    text = TAG_RE.sub("", text)
    text = htmllib.unescape(text)
    return norm_space(text)


# Block tags that start a new Chrome text-fragment block. br/hr stay whitespace
# inside the parent block so a term can still include a line break in one cell.
_BLOCK_SPLIT = frozenset(tag for tag in BLOCK_TAGS if tag not in {"br"})


class _LeafBlockParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[str] = []
        self._buf: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        if tag in {"script", "style", "noscript"} or tag == "ix:hidden" or tag.endswith(":hidden"):
            self._skip += 1
            return
        if self._skip:
            return
        if tag in {"br", "hr"}:
            self._buf.append(" ")
            return
        if tag in _BLOCK_SPLIT:
            self._flush()

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"script", "style", "noscript"} or tag == "ix:hidden" or tag.endswith(":hidden"):
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if tag in _BLOCK_SPLIT:
            self._flush()

    def handle_data(self, data: str) -> None:
        if not self._skip and data:
            self._buf.append(data)

    def _flush(self) -> None:
        text = norm_space("".join(self._buf).replace("\xa0", " ").replace("\xad", ""))
        self._buf = []
        if text:
            self.blocks.append(text)


def leaf_blocks(html: str) -> list[str]:
    """Visible text of each leaf block (td, div, p, li, …).

    Chrome matches each text-fragment term inside a single block; a td or div
    counts. Inline tags add no space, matching visible_text.
    """
    parser = _LeafBlockParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        parser._flush()
    else:
        parser._flush()
    return parser.blocks


def decode_bytes(raw: bytes) -> str:
    for enc in ("utf-8", "utf-16", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def read_cached_bytes(path) -> bytes:
    raw = path.read_bytes()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return raw


def encode_token(text: str) -> str:
    return quote(norm_space(text), safe="")


def build_fragment(start: str, end: str | None = None, prefix: str | None = None, suffix: str | None = None) -> str:
    frag = "#:~:text="
    if prefix:
        frag += encode_token(prefix) + "-,"
    frag += encode_token(start)
    if end:
        frag += "," + encode_token(end)
    if suffix:
        frag += ",-" + encode_token(suffix)
    return frag


def parse_fragment(frag: str) -> dict | None:
    """Split a #:~:text= directive into start, end, prefix, and suffix tokens."""
    raw = (frag or "").lstrip("#")
    if raw.startswith(":~:text="):
        raw = raw[len(":~:text="):]
    if not raw:
        return None
    parts = raw.split(",")
    prefix = end = suffix = None
    if parts and parts[0].endswith("-") and len(parts) > 1:
        prefix = unquote(parts[0][:-1])
        parts = parts[1:]
    if parts and parts[-1].startswith("-"):
        suffix = unquote(parts[-1][1:])
        parts = parts[:-1]
    if not parts:
        return None
    start = unquote(parts[0])
    if len(parts) > 1:
        end = unquote(parts[1])
    return {"start": start, "end": end, "prefix": prefix, "suffix": suffix}


def parse_text_fragment(fragment: str) -> dict:
    """Alias used by check_landing.py; always returns a token dict."""
    return parse_fragment(fragment) or {"start": "", "end": None, "prefix": None, "suffix": None}


def loose_pattern(text: str) -> re.Pattern | None:
    """Case-insensitive pattern that allows flexible spaces, including before %."""
    text = norm_space(text)
    if not text:
        return None
    esc = re.escape(text).replace("%", r"\s*%").replace(r"\ ", r"\s+")
    return re.compile(esc, re.I)


def find_spans_loose(hay: str, needle: str) -> list[tuple[int, int]]:
    pat = loose_pattern(needle)
    if not pat:
        return []
    return [(m.start(), m.end()) for m in pat.finditer(hay)]


def find_spans(hay: str, needle: str) -> list[tuple[int, int]]:
    needle_n = norm_space(needle)
    if not needle_n:
        return []
    return [(m.start(), m.end()) for m in re.finditer(re.escape(needle_n), hay, flags=re.IGNORECASE)]


def unique_in(hay: str, snippet: str, folded: str | None = None) -> bool:
    needle = norm_space(snippet).casefold()
    if not needle:
        return False
    text = folded if folded is not None else hay.casefold()
    i = text.find(needle)
    if i < 0:
        return False
    return text.find(needle, i + 1) < 0


def sentence_spans(hay: str) -> list[tuple[int, int, str]]:
    if not hay:
        return []
    parts = SENT_RE.split(hay)
    spans = []
    pos = 0
    for part in parts:
        if not part:
            continue
        start = hay.find(part, pos)
        if start < 0:
            start = pos
        end = start + len(part)
        spans.append((start, end, part.strip()))
        pos = end
    return spans


def nearest_sentence_index(spans: list[tuple[int, int, str]], pos: int) -> int:
    for i, (s, e, _) in enumerate(spans):
        if s <= pos < e:
            return i
    best, best_d = 0, 10**9
    for i, (s, e, _) in enumerate(spans):
        d = min(abs(pos - s), abs(pos - e))
        if d < best_d:
            best, best_d = i, d
    return best


def unique_prefix(hay: str, text: str, min_len: int = MIN_START, folded: str | None = None) -> str | None:
    text = norm_space(text)
    if not text:
        return None
    folded = hay.casefold() if folded is None else folded
    words = text.split()
    for i in range(1, len(words) + 1):
        cand = " ".join(words[:i])
        if len(cand) < min_len and i < len(words):
            continue
        if unique_in(hay, cand, folded):
            if len(cand) > MAX_START:
                for j in range(i, 0, -1):
                    trial = " ".join(words[:j])
                    if len(trial) <= MAX_START and unique_in(hay, trial, folded):
                        return trial
            return cand
    return text if unique_in(hay, text, folded) else None


def pick_occurrence(
    spans: list[tuple[int, int]],
    hay: str,
    names: list[str],
    other_funds: int,
) -> tuple[int, int] | None:
    if not spans:
        return None
    if len(spans) == 1:
        return spans[0]
    name_pos: list[int] = []
    for name in names:
        n = norm_space(name)
        if len(n) < 5:
            continue
        name_pos.extend(s for s, _ in find_spans(hay, n))
    name_pos = sorted(set(name_pos))
    best = None
    best_gap = None
    for s, e in spans:
        prev = [p for p in name_pos if p <= s]
        if not prev:
            continue
        gap = s - prev[-1]
        if best_gap is None or gap < best_gap:
            best_gap, best = gap, (s, e)
    if best is not None and best_gap <= 12000:
        return best
    if other_funds <= 0:
        return spans[0]
    return None


def unique_start_or_range(hay: str, policy: str, target: tuple[int, int], match_count: int) -> dict:
    """unique start, then an EDV-style range from a unique nearby sentence, else labeled."""
    ts, te = target
    policy_slice = hay[ts:te]
    folded = hay.casefold()
    start = unique_prefix(hay, policy_slice, folded=folded)
    if start:
        return {
            "anchor_type": "unique_start",
            "start": start,
            "end": None,
            "anchor": build_fragment(start),
            "match_count": match_count,
            "reason": None,
        }
    sents = sentence_spans(hay)
    si = nearest_sentence_index(sents, ts)
    end_token = unique_prefix(hay[ts:], policy_slice, folded=folded[ts:]) or " ".join(policy_slice.split()[:12])
    for back in range(1, 12):
        idx = si - back
        if idx < 0:
            break
        start_s = sents[idx][0]
        if ts - start_s > MAX_RANGE_WINDOW:
            break
        end_of_pre = sents[si - 1][1] if si > 0 else sents[idx][1]
        cand = hay[start_s:end_of_pre].strip()
        if len(cand) < MIN_START:
            continue
        if len(cand) > MAX_START:
            cand = unique_prefix(hay, cand, folded=folded) or cand[:MAX_START].rsplit(" ", 1)[0]
        if unique_in(hay, cand, folded):
            return {
                "anchor_type": "range",
                "start": cand,
                "end": end_token,
                "anchor": build_fragment(cand, end_token),
                "match_count": match_count,
                "reason": None,
            }
    if si > 0:
        prev = sents[si - 1][2]
        words = prev.split()
        for i in range(1, len(words) + 1):
            cand = " ".join(words[-i:])
            if len(cand) < MIN_START:
                continue
            if unique_in(hay, cand, folded):
                return {
                    "anchor_type": "range",
                    "start": cand,
                    "end": end_token,
                    "anchor": build_fragment(cand, end_token),
                    "match_count": match_count,
                    "reason": None,
                }
    # Walk backward word-by-word from the policy; a unique nearby phrase is
    # an EDV-style range start even when sentence splits fail.
    before = hay[max(0, ts - MAX_RANGE_WINDOW):ts].strip()
    words = before.split()
    for i in range(1, len(words) + 1):
        cand = " ".join(words[-i:])
        if len(cand) < MIN_START:
            continue
        if unique_in(hay, cand, folded):
            return {
                "anchor_type": "range",
                "start": cand,
                "end": end_token,
                "anchor": build_fragment(cand, end_token),
                "match_count": match_count,
                "reason": None,
            }
    return {
        "anchor_type": "labeled",
        "start": None,
        "end": None,
        "anchor": None,
        "match_count": match_count,
        "reason": "no unique nearby sentence",
    }


@dataclass
class CachedDocument:
    path: str
    sha256: str
    text: str
    parse_seconds: float
    nbytes: int
    blocks: list[str] = field(default_factory=list)


@dataclass
class DocumentCache:
    """Parse each cached document once; record per-document timing."""

    docs: dict[str, CachedDocument] = field(default_factory=dict)

    def get(self, path) -> CachedDocument:
        key = str(path)
        if key not in self.docs:
            t0 = time.perf_counter()
            raw = read_cached_bytes(path)
            sha = hashlib.sha256(raw).hexdigest()
            html = decode_bytes(raw)
            text = visible_text(html)
            blocks = leaf_blocks(html)
            elapsed = time.perf_counter() - t0
            self.docs[key] = CachedDocument(
                path=key, sha256=sha, text=text, parse_seconds=elapsed, nbytes=len(raw),
                blocks=blocks,
            )
        return self.docs[key]

    def timing(self) -> dict:
        times = [d.parse_seconds for d in self.docs.values()]
        if not times:
            return {"docs": 0, "parse_seconds_median": 0.0, "parse_seconds_max": 0.0}
        ordered = sorted(times)
        n = len(ordered)
        mid = n // 2
        median = ordered[mid] if n % 2 else (ordered[mid - 1] + ordered[mid]) / 2
        return {
            "docs": n,
            "parse_seconds_median": round(median, 4),
            "parse_seconds_max": round(max(times), 4),
        }


def make_key(accession: str, tab: str, data_point_id: str, rule_type: str) -> dict:
    return {
        "accession": accession,
        "tab": tab,
        "data_point_id": data_point_id,
        "rule_type": rule_type,
    }


def result_row(key: dict, doc: CachedDocument | None, located: dict) -> dict:
    return {
        "key": key,
        "anchor": located.get("anchor"),
        "match_count": located.get("match_count", 0),
        "anchor_type": located.get("anchor_type", "labeled"),
        "doc_sha256": doc.sha256 if doc else None,
        "reason": located.get("reason"),
        "start": located.get("start"),
        "end": located.get("end"),
    }


def locate_names_policy(doc: CachedDocument, item: dict) -> dict:
    """Highlight the 80% policy sentence for one Names row."""
    hay = doc.text
    policy = item.get("policy_sentence") or ""
    spans = find_spans(hay, policy)
    match_count = len(spans)
    names = [item.get("fund_name") or "", item.get("sec_list_name") or ""]
    other = item.get("other_funds_count") or 0
    target = pick_occurrence(spans, hay, names, other)
    if not target:
        return {
            "anchor_type": "labeled",
            "start": None,
            "end": None,
            "anchor": None,
            "match_count": match_count,
            "reason": "policy sentence not found" if not spans else "could not pick occurrence",
        }
    return unique_start_or_range(hay, policy, target, match_count)


def _ws_only_between(a: str) -> bool:
    return a == "" or a.isspace()


def count_directive_matches(
    hay: str,
    start: str,
    end: str | None = None,
    prefix: str | None = None,
    suffix: str | None = None,
    folded: str | None = None,
) -> int:
    """Count Chrome-like text-fragment candidates (case-insensitive, space-collapsed)."""
    folded = hay.casefold() if folded is None else folded
    s = norm_space(start).casefold()
    e = norm_space(end).casefold() if end else None
    p = norm_space(prefix).casefold() if prefix else None
    u = norm_space(suffix).casefold() if suffix else None
    if not s:
        return 0
    count = 0
    i = 0
    while True:
        j = folded.find(s, i)
        if j < 0:
            break
        after = j + len(s)
        end_pos = after
        if e:
            k = folded.find(e, after)
            if k < 0:
                i = after
                continue
            end_pos = k + len(e)
        if p:
            before = folded[:j].rstrip()
            if not before.endswith(p):
                i = after
                continue
            gap = folded[len(before):j]
            if not _ws_only_between(gap):
                i = after
                continue
        if u:
            rest = folded[end_pos:]
            stripped = rest.lstrip()
            if not stripped.startswith(u):
                i = after
                continue
            gap = rest[: len(rest) - len(stripped)]
            if not _ws_only_between(gap):
                i = after
                continue
        count += 1
        i = after
    return count


def affix_fragment(hay: str, start_off: int, end_off: int, start: str, end: str | None = None) -> dict | None:
    """prefix-/-suffix context that uniquely pins start (and optional end)."""
    folded = hay.casefold()
    pre = norm_space(hay[:start_off]).split()
    post = norm_space(hay[end_off:]).split()
    # prefix only, suffix only, then both, shortest first
    for plen in range(0, min(12, len(pre)) + 1):
        prefix = " ".join(pre[-plen:]) if plen else None
        max_s = min(12, len(post)) if plen == 0 else min(8, len(post))
        for slen in range(0, max_s + 1):
            if plen == 0 and slen == 0:
                continue
            suffix = " ".join(post[:slen]) if slen else None
            n = count_directive_matches(hay, start, end, prefix=prefix, suffix=suffix, folded=folded)
            if n == 1:
                return {
                    "anchor_type": "affix",
                    "start": start,
                    "end": end,
                    "prefix": prefix,
                    "suffix": suffix,
                    "anchor": build_fragment(start, end, prefix=prefix, suffix=suffix),
                    "reason": None,
                }
    return None


def unique_start_range_or_affix(hay: str, target: tuple[int, int], match_count: int) -> dict:
    """Unique start, EDV-style range to the target line, then prefix-/-suffix."""
    result = unique_start_or_range(hay, hay[target[0]:target[1]], target, match_count)
    if result.get("anchor_type") != "labeled":
        return result
    start = norm_space(hay[target[0]:target[1]])
    words = start.split()
    start_tok = " ".join(words[:12]) if len(words) > 12 else start
    pinned = affix_fragment(hay, target[0], target[1], start_tok)
    if pinned:
        pinned["match_count"] = match_count
        return pinned
    result["reason"] = result.get("reason") or "no unique start, range, or affix"
    return result


_PCT = re.compile(r"[\d.]+")
_TOTAL_HEAD = re.compile(r"Total Annual Fund Operating Expenses(?!\s+[Aa]fter)", re.I)
_WAIVER_HEAD = re.compile(
    r"Fee Waiver(?:s)?(?:\s+and(?:/or)?\s+(?:Reimbursement|Expense Reimbursements?)|/Expense Reimbursement)?",
    re.I,
)
_ONE_PCT = r"\(?\s*[\d.]+\s*(?:%\)|\)\s*%|%)"
_FOOTNOTE = r"(?:\s*(?:\(\d+\)|\d{1,2}(?![.\d%])))*"
_TAIL_PCTS = re.compile(rf"{_FOOTNOTE}(?P<pcts>(?:\s+{_ONE_PCT})+)")


def _values_ok(pcts: list[float], wanted: list[float]) -> bool:
    if not wanted:
        return True
    return any(any(abs(p - w) < 0.005 for w in wanted) for p in pcts)


def _line_spans(hay: str, head: re.Pattern, wanted: list[float]) -> list[tuple[int, int]]:
    out = []
    for m in head.finditer(hay):
        tail = hay[m.end(): m.end() + 160]
        tm = _TAIL_PCTS.match(tail)
        if not tm:
            continue
        pcts = [float(x) for x in _PCT.findall(tm.group("pcts"))]
        if not _values_ok(pcts, wanted):
            continue
        out.append((m.start(), m.end() + tm.end()))
    return out


def _fund_window(hay: str, fund_name: str) -> tuple[int, int]:
    """Window around this fund's fee table, skipping table-of-contents mentions."""
    names = _fund_name_variants(fund_name) or ([fund_name] if fund_name else [])
    if not names:
        return (0, len(hay))
    candidates: list[tuple[int, int, int]] = []
    for v in names:
        spans = find_spans_loose(hay, v) or find_spans(hay, v)
        for s, e in spans:
            after = hay[e:e + 900].casefold()
            score = 0
            if "annual fund operating expenses" in after or "annual operating expenses" in after:
                score += 6
            if "fees and expenses" in after:
                score += 3
            if "institutional class" in after or "etf class" in after or "etf shares" in after:
                score += 2
            if "expense limitation" in after:
                score += 4
            candidates.append((score, s, e))
    if not candidates:
        return (0, len(hay))
    candidates.sort(key=lambda x: (x[0], -x[1]), reverse=True)
    start = candidates[0][1]
    return (start, min(len(hay), start + 20000))


def _pick_line(hay: str, head: re.Pattern, wanted: list[float], fund_name: str) -> tuple[list[tuple[int, int]], tuple[int, int] | None]:
    lo, hi = _fund_window(hay, fund_name)
    window_spans = _line_spans(hay[lo:hi], head, wanted)
    window_spans = [(s + lo, e + lo) for s, e in window_spans]
    all_spans = _line_spans(hay, head, wanted)
    chosen = window_spans or all_spans
    target = chosen[0] if chosen else None
    return all_spans, target


def locate_fee_schedule(doc: CachedDocument, item: dict) -> dict:
    """Highlight this fund/class's own fee table, ending at its Total line."""
    hay = doc.text
    totals = [float(x) for x in (item.get("totals") or [])]
    spans, target = _pick_line(hay, _TOTAL_HEAD, totals, item.get("fund_name") or "")
    if not target:
        return {
            "anchor_type": "labeled",
            "start": None,
            "end": None,
            "anchor": None,
            "match_count": 0,
            "reason": "fee table Total line not found for this fund",
        }
    return unique_start_range_or_affix(hay, target, len(spans))



def _spans_for_trimmed_fee_line(hay: str, line: str) -> list[tuple[int, int]]:
    """A published own-figure line may have been trimmed from a multi-class row."""
    m = re.search(r"^(.*?)\s+(\d+(?:\.\d+)?)\s*%\s*$", norm_space(line))
    if not m:
        return []
    label, fig = m.group(1), m.group(2)
    out = []
    for ls, le in find_spans_loose(hay, label):
        # Look ahead on this row (~200 chars) for this class's figure.
        window = hay[le:le + 220]
        fm = loose_pattern(fig + "%")
        if fm and fm.search(window):
            end = le + fm.search(window).end()
            out.append((ls, end))
    return out


def locate_waiver(doc: CachedDocument, item: dict) -> dict:
    """Highlight the waiver / reimbursement line, or a published cap line."""
    hay = doc.text
    if item.get("fee_basis") == "cap" or item.get("cap_pct") is not None or item.get("expense_net_cap") is not None:
        return locate_cap(doc, item)
    if item.get("cap_line") and "Expense Limitation" in (item.get("cap_line") or ""):
        return locate_cap(doc, item)
    waivers = [abs(float(x)) for x in (item.get("waivers") or [])]
    # Prefer a stored net/waiver line when it is in the document.
    for key in ("net_line", "waiver_line"):
        line = (item.get(key) or "").strip()
        if line:
            spans = find_spans_loose(hay, line)
            if not spans:
                spans = _spans_for_trimmed_fee_line(hay, line)
            if spans:
                return unique_start_range_or_affix(hay, spans[0], len(spans))
    spans, target = _pick_line(hay, _WAIVER_HEAD, waivers, item.get("fund_name") or "")
    if not target:
        return {
            "anchor_type": "labeled",
            "start": None,
            "end": None,
            "anchor": None,
            "match_count": 0,
            "reason": "waiver line not found for this fund",
        }
    return unique_start_range_or_affix(hay, target, len(spans))


def _fund_name_variants(name: str) -> list[str]:
    name = (name or "").strip()
    if not name:
        return []
    variants = [name]
    titled = name.title().replace("Etf", "ETF").replace("Us ", "U.S. ").replace("U.S. ", "U.S. ")
    # Common SEC style: U.S. Core Equity 1 Portfolio
    if titled != name:
        variants.append(titled)
    # Filing typo used in the Dimensional 000248 cap table
    if name.upper() == "U.S. SMALL CAP VALUE PORTFOLIO":
        variants.append("U.S Small Cap Value Portfolio")
    # Vanguard Mega Cap filings omit the "300" used in the SEC class list name.
    if re.search(r"\s+300\s+", name):
        variants.append(re.sub(r"\s+300\s+", " ", name, count=1))
    # Some Vanguard headings drop a trailing "Fund": "Vanguard FTSE All-World ex-US Index (the “Fund”)".
    if re.search(r"\s+Fund$", name, re.I):
        variants.append(re.sub(r"\s+Fund$", "", name, count=1, flags=re.I))
    # Dedup preserve order
    out, seen = [], set()
    for v in variants:
        k = v.casefold()
        if k not in seen:
            seen.add(k)
            out.append(v)
    return out


def locate_cap(doc: CachedDocument, item: dict) -> dict:
    """Pin the Nov-1 (or stored) expense-limitation cap for this fund/class."""
    hay = doc.text
    fund = item.get("fund_name") or ""
    cap_pct = item.get("cap_pct")
    if cap_pct is None:
        cap_pct = item.get("expense_net_cap")
    class_name = item.get("class_name") or "ETF Class"
    if cap_pct is None:
        return {
            "anchor_type": "labeled",
            "start": None,
            "end": None,
            "anchor": None,
            "match_count": 0,
            "reason": "cap line not found for this fund",
        }
    pct = f"{float(cap_pct):.2f}%"
    # Prefer a fund-name occurrence that is immediately followed by class cap figures
    # (the cap table), not a table-of-contents mention.
    row = None
    for v in _fund_name_variants(fund):
        for s, e in find_spans_loose(hay, v):
            after = hay[e:e + 400]
            fig_hits = []
            for dash in ("–", "-", "—"):
                for needle in (f"{class_name} {dash} {pct}", f"{class_name}{dash} {pct}"):
                    fig_hits.extend(find_spans_loose(after, needle))
            if not fig_hits:
                continue
            # If this window also contains "as of 11/1/26" earlier, prefer the figure after it.
            marker = after.casefold().rfind("as of 11/1/26")
            later = [h for h in fig_hits if marker < 0 or h[0] >= marker] or fig_hits
            fe = e + later[-1][1]  # last matching cap figure in this row (the as-of-11/1 amount)
            row = (s, fe)
            break
        if row:
            break
    if not row:
        return {
            "anchor_type": "labeled",
            "start": None,
            "end": None,
            "anchor": None,
            "match_count": 0,
            "reason": "cap line not found for this fund",
        }
    result = unique_start_range_or_affix(hay, row, 1)
    # Keep the cap figure in the highlight when a short unique start would omit it.
    if result.get("anchor_type") == "unique_start" and pct not in (result.get("start") or ""):
        end = hay[row[0]:row[1]]
        # Prefer a short end token equal to this class's cap figure.
        for dash in ("–", "-", "—"):
            token = f"{class_name} {dash} {pct}"
            if token in end or find_spans_loose(end, token):
                end = next((end[s:e] for s, e in find_spans_loose(end, token)), token)
                break
        result = {
            "anchor_type": "range",
            "start": result["start"],
            "end": end,
            "anchor": build_fragment(result["start"], end),
            "match_count": 1,
            "reason": None,
        }
    return result



def locate_etf_prospectus(doc: CachedDocument, item: dict) -> dict:
    """Exact spot on this class's fee table for the card-level prospectus link."""
    reuse = (item.get("reuse_anchor") or "").strip()
    if reuse:
        parsed = parse_fragment(reuse)
        if parsed:
            n = count_directive_matches(
                doc.text, parsed["start"], parsed["end"], parsed["prefix"], parsed["suffix"]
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
                    "anchor": reuse if reuse.startswith("#") else "#" + reuse,
                    "match_count": 1,
                    "reason": None,
                }
    return locate_fee_schedule(doc, item)


def fragment_matches(
    hay: str,
    start: str,
    end: str | None = None,
    prefix: str | None = None,
    suffix: str | None = None,
) -> int:
    """Count browser-style text-fragment matches in already-visible text."""
    return count_directive_matches(hay, start, end, prefix, suffix)


def _snippet_candidates(item: dict) -> list[str]:
    out = []
    for key in ("source_snippet", "condition_text", "description"):
        val = norm_space(item.get(key) or "")
        if val and val not in out:
            out.append(val)
    return out


_JOIN_CACHE: dict[int, tuple] = {}


def clear_parse_caches() -> None:
    _JOIN_CACHE.clear()
    _FOLD_CACHE.clear()


def _join_blocks(blocks: list[str]) -> tuple[str, list[tuple[int, int, int]]]:
    """Joined typography-folded text and compact (joined_start, block_i, block_len) index."""
    key = id(blocks)
    cached = _JOIN_CACHE.get(key)
    if cached is not None:
        return cached
    folded_blocks = [typography_fold(b).casefold() for b in blocks]
    parts: list[str] = []
    compact: list[tuple[int, int, int]] = []
    pos = 0
    for i, fb in enumerate(folded_blocks):
        if parts:
            parts.append(" ")
            pos += 1
        compact.append((pos, i, len(fb)))
        parts.append(fb)
        pos += len(fb)
    joined = "".join(parts)
    _JOIN_CACHE[key] = (joined, compact)
    return joined, compact


def _longest_run_in_blocks(blocks: list[str], snippet: str) -> tuple[int, int] | None:
    hay, _index = _join_blocks(blocks)
    words = typography_fold(norm_space(snippet)).casefold().split()
    if not words or not hay:
        return None
    full = " ".join(words)
    pos = hay.find(full)
    if pos >= 0:
        return pos, pos + len(full)
    best_q = None
    best_len = 0
    i = 0
    n = len(words)
    while i < n:
        lo, hi = 1, n - i
        found = 0
        while lo <= hi:
            mid = (lo + hi) // 2
            q = " ".join(words[i:i + mid])
            if hay.find(q) >= 0:
                found = mid
                lo = mid + 1
            else:
                hi = mid - 1
        if found > best_len:
            best_len = found
            best_q = " ".join(words[i:i + found])
        i += max(1, found)
    if not best_q or (best_len < 4 and len(best_q) < 24):
        return None
    pos = hay.find(best_q)
    if pos < 0:
        return None
    return pos, pos + len(best_q)


def _block_span(index, start: int, end: int) -> tuple[int, int, int, int] | None:
    def at(pos: int):
        lo, hi = 0, len(index) - 1
        hit = None
        while lo <= hi:
            mid = (lo + hi) // 2
            s, bi, ln = index[mid]
            if s <= pos:
                hit = mid
                lo = mid + 1
            else:
                hi = mid - 1
        if hit is None:
            return None
        s, bi, ln = index[hit]
        off = pos - s
        if 0 <= off < ln:
            return bi, off
        return None

    first = last = None
    p = start
    while p < end and first is None:
        first = at(p)
        p += 1
    p = end - 1
    while p >= start and last is None:
        last = at(p)
        p -= 1
    if first is None or last is None:
        return None
    return first[0], first[1], last[0], last[1] + 1


# Chrome's text-fragment matcher does not land on a term that contains
# ASCII hyphen-minus (U+002D). Em/en dashes are fine. Keep every emitted
# start/end/prefix/suffix hyphen-free and unique in the visible text.
ASCII_HYPHEN = "-"
MIN_SAFE_TERM = 16
_HEADING_HINT_RE = re.compile(
    r"(?i)\b(?:waivers?|discounts?|available at|sales charge|letters? of intent|"
    r"rights of accumulation|breakpoints?|investment objective|prospectus)\b"
)


def has_ascii_hyphen(text: str) -> bool:
    return ASCII_HYPHEN in (text or "")


def hyphen_free_spans(text: str) -> list[str]:
    """Maximal word-spans of text that contain no ASCII hyphen-minus."""
    words = norm_space(text).split()
    spans: list[str] = []
    cur: list[str] = []
    for w in words:
        if ASCII_HYPHEN in w:
            if cur:
                spans.append(" ".join(cur))
                cur = []
        else:
            cur.append(w)
    if cur:
        spans.append(" ".join(cur))
    return spans


def is_weak_start_term(text: str) -> bool:
    t = norm_space(text)
    words = t.split()
    # Allow short but distinctive three-word headings such as "Alpha Bond Fund".
    if len(t) < 12:
        return True
    if len(words) < 3 and len(t) < MIN_START:
        return True
    return False


def pick_safe_term(hay: str, text: str, min_len: int = MIN_START,
                   require_unique: bool = True, allow_short: bool = False) -> str | None:
    """Hyphen-free, word-bounded term taken from text.

    unique_start terms must be unique by themselves. Range/affix terms only
    have to appear in the text; the combination is checked by fragment_matches.
    """
    text = norm_space(text)
    if not text:
        return None
    folded = typography_fold(hay).casefold()
    floor = 3 if allow_short else 12

    def ok(cand: str) -> bool:
        cand = norm_space(cand)
        if not cand or has_ascii_hyphen(cand):
            return False
        if len(cand) < floor:
            return False
        if not allow_short and is_weak_start_term(cand):
            return False
        needle = typography_fold(cand).casefold()
        if folded.find(needle) < 0:
            return False
        if require_unique and not unique_in(hay, cand, folded):
            return False
        return True

    def from_span(span: str) -> str | None:
        clipped = _clip_term(span)
        if ok(clipped):
            return clipped
        words = norm_space(span).split()
        # Prefer longer windows; try from both the start and other offsets
        # so a generic prefix ("Purchases of Class") is not the only attempt.
        for length in range(len(words), 2, -1):
            for i in range(0, len(words) - length + 1):
                cand = _clip_term(" ".join(words[i:i + length]))
                if len(cand) < min_len and length < len(words):
                    continue
                if ok(cand):
                    return cand
        return None

    if not has_ascii_hyphen(text):
        return from_span(text)
    for span in sorted(hyphen_free_spans(text), key=len, reverse=True):
        got = from_span(span)
        if got:
            return got
    return None


def _identity_needles(item: dict) -> list[str]:
    raw: list[str] = []
    for key in ("fund_names", "fund_name", "sec_list_name"):
        val = item.get(key)
        if isinstance(val, list):
            raw.extend(str(v) for v in val if v)
        elif val:
            raw.append(str(val))
    for t in item.get("tickers") or []:
        if t:
            raw.append(str(t))
    for sid in item.get("series_ids") or []:
        if sid:
            raw.append(str(sid))
    for cid in item.get("class_ids") or []:
        if cid:
            raw.append(str(cid))
    out: list[str] = []
    seen: set[str] = set()
    for n in raw:
        folded = typography_fold(norm_space(n)).casefold()
        if len(folded) < 5 or folded in seen:
            continue
        seen.add(folded)
        out.append(folded)
    out.sort(key=len, reverse=True)
    return out


def _other_needles(item: dict) -> list[str]:
    raw: list[str] = []
    val = item.get("other_fund_names")
    if isinstance(val, list):
        raw.extend(str(v) for v in val if v)
    elif val:
        raw.append(str(val))
    out: list[str] = []
    seen: set[str] = set()
    for n in raw:
        folded = typography_fold(norm_space(n)).casefold()
        if len(folded) < 5 or folded in seen:
            continue
        seen.add(folded)
        out.append(folded)
    return out


def _section_slice(blocks: list[str], item: dict) -> tuple[int, int] | None:
    """Block range [start, end) for this fund's section, if a heading is found."""
    needles = _identity_needles(item)
    if not needles or not blocks:
        return None
    others = _other_needles(item)
    hits: list[int] = []
    other_hits: list[int] = []
    folded_blocks = [typography_fold(b).casefold() for b in blocks]
    for i, fb in enumerate(folded_blocks):
        if any(n in fb for n in needles):
            if len(blocks[i]) <= 320 or any(n == fb or fb.startswith(n) for n in needles):
                hits.append(i)
        elif others and any(n in fb for n in others) and len(blocks[i]) <= 320:
            other_hits.append(i)
    if not hits:
        return None
    start = hits[0]
    end = len(blocks)
    for j in other_hits:
        if j > start:
            end = j
            break
    if end == len(blocks):
        self_set = set(needles)
        for j in range(start + 1, len(blocks)):
            if j in hits:
                continue
            b = blocks[j]
            fb = folded_blocks[j]
            if any(n in fb for n in self_set):
                continue
            title_like = len(b) <= 80 and not b.endswith((".", ";", ":"))
            if title_like or (len(b) <= 200 and _HEADING_HINT_RE.search(b)):
                end = j
                break
    return start, end


def _heading_index(blocks: list[str], bi: int, fund_needles: list[str] | None = None) -> int | None:
    lo = max(0, bi - 50)
    best = None
    for j in range(bi, lo - 1, -1):
        b = blocks[j]
        if not b or len(b) > 240:
            continue
        fb = typography_fold(b).casefold()
        if fund_needles and any(n in fb for n in fund_needles):
            return j
        if _HEADING_HINT_RE.search(b) or (len(b) <= 90 and not b.endswith((".", ";", ":"))):
            if best is None:
                best = j
    return best


def _clip_term(text: str, max_len: int = 180) -> str:
    text = norm_space(text)
    if len(text) <= max_len:
        return text
    words = text.split()
    out: list[str] = []
    for w in words:
        trial = " ".join(out + [w])
        if len(trial) > max_len and out:
            break
        out.append(w)
    return " ".join(out) if out else text[:max_len]


def _terms_are_safe(start: str, end: str | None = None,
                    prefix: str | None = None, suffix: str | None = None) -> bool:
    for term in (start, end, prefix, suffix):
        if term and has_ascii_hyphen(term):
            return False
    return bool(start)


def _finalize_terms(hay: str, start: str, end: str | None = None,
                    prefix: str | None = None, suffix: str | None = None) -> dict:
    if not _terms_are_safe(start, end, prefix, suffix):
        return {
            "anchor_type": "labeled", "start": None, "end": None, "anchor": None,
            "prefix": None, "suffix": None, "match_count": 0,
            "reason": "start term would contain an ASCII hyphen", "unique": False,
        }
    n = fragment_matches(hay, start, end, prefix, suffix)
    if end or prefix or suffix:
        atype = "affix" if (prefix or suffix) else "range"
        return {
            "anchor_type": atype,
            "start": start,
            "end": end,
            "prefix": prefix,
            "suffix": suffix,
            "anchor": build_fragment(start, end, prefix, suffix),
            "match_count": n,
            "reason": None,
            "unique": n == 1,
        }
    return {
        "anchor_type": "unique_start",
        "start": start,
        "end": None,
        "prefix": None,
        "suffix": None,
        "anchor": build_fragment(start),
        "match_count": n,
        "reason": None,
        "unique": n == 1,
    }


def _try_heading_range(hay: str, blocks: list[str], bi: int, snippet_block: str,
                       fund_needles: list[str] | None = None) -> dict | None:
    """Range from a heading-scoped, hyphen-free start to the snippet end."""
    hj = _heading_index(blocks, bi, fund_needles)
    if hj is None or hj == bi:
        return None
    start = pick_safe_term(hay, blocks[hj], require_unique=False)
    end = pick_safe_term(hay, snippet_block, require_unique=False, allow_short=True)
    if not start or not end:
        return None
    if typography_fold(start).casefold() == typography_fold(end).casefold():
        return None
    loc = _finalize_terms(hay, start, end)
    if loc.get("match_count", 0) == 1 and loc.get("anchor"):
        return loc
    return None


def _fragment_in_blocks(hay: str, blocks: list[str], span: tuple[int, int, int, int],
                        fund_needles: list[str] | None = None) -> dict:
    """Build a fragment whose every term sits inside one block.

    A row or multi-cell passage is a range from the label cell to the value cell.
    Prefix and suffix, when used, also come from a single neighboring block.
    Terms never include ASCII hyphen-minus, which Chrome will not land on.
    """
    bi, b_off, bj, e_off = span
    first = blocks[bi]
    last = blocks[bj]
    labeled = {
        "anchor_type": "labeled", "start": None, "end": None, "anchor": None,
        "match_count": 0, "reason": "no unique single-block start for this rule row",
    }

    def accept(loc: dict | None) -> dict | None:
        if not loc or not loc.get("anchor"):
            return None
        if loc.get("match_count", 0) < 1:
            return None
        if loc.get("anchor_type") == "unique_start" and loc.get("match_count") != 1:
            return None
        if loc.get("anchor_type") in {"range", "affix"} and loc.get("match_count") != 1:
            # Prefer a uniquely landing range; allow >=1 only as last resort below.
            return loc if loc.get("match_count") >= 1 else None
        return loc

    if bi == bj:
        raw = first[b_off:e_off] or first
        # Prefer a hyphen-free unique start from the whole block (not a mid-sentence clip).
        for source in (first, raw):
            start = pick_safe_term(hay, source)
            if start:
                loc = accept(_finalize_terms(hay, start))
                if loc and loc["anchor_type"] == "unique_start":
                    return loc
        # Two hyphen-free spans in the same block can form a range.
        spans = hyphen_free_spans(raw if raw else first)
        if len(spans) >= 2:
            s = pick_safe_term(hay, spans[0], min_len=MIN_SAFE_TERM, require_unique=False)
            e = pick_safe_term(hay, spans[-1], min_len=MIN_SAFE_TERM, require_unique=False, allow_short=True)
            if s and e and typography_fold(s).casefold() != typography_fold(e).casefold():
                loc = accept(_finalize_terms(hay, s, e))
                if loc and loc.get("match_count") == 1:
                    return loc
        headed = _try_heading_range(hay, blocks, bi, first, fund_needles)
        if headed:
            return headed
        start = pick_safe_term(hay, first) or pick_safe_term(hay, raw, min_len=MIN_SAFE_TERM)
        if start and bi > 0:
            prefix = pick_safe_term(hay, blocks[bi - 1], min_len=MIN_SAFE_TERM, require_unique=False)
            if prefix:
                loc = accept(_finalize_terms(hay, start, prefix=prefix))
                if loc and loc.get("match_count") == 1:
                    return loc
        if start and bj + 1 < len(blocks):
            suffix = pick_safe_term(hay, blocks[bj + 1], min_len=MIN_SAFE_TERM, require_unique=False, allow_short=True)
            if suffix:
                loc = accept(_finalize_terms(hay, start, suffix=suffix))
                if loc and loc.get("match_count") == 1:
                    return loc
        labeled["reason"] = "no unique hyphen-free single-block start for this rule row"
        return labeled

    start = (
        pick_safe_term(hay, first[b_off:] or first, require_unique=False)
        or pick_safe_term(hay, first, require_unique=False)
    )
    end = (
        pick_safe_term(hay, last[:e_off] or last, require_unique=False, allow_short=True)
        or pick_safe_term(hay, last, require_unique=False, allow_short=True)
    )
    if start and end and typography_fold(start).casefold() != typography_fold(end).casefold():
        loc = accept(_finalize_terms(hay, start, end))
        if loc and loc.get("match_count") == 1:
            return loc
    headed = _try_heading_range(hay, blocks, bi, last, fund_needles)
    if headed:
        return headed
    if start and end and bi > 0:
        prefix = pick_safe_term(hay, blocks[bi - 1], min_len=MIN_SAFE_TERM, require_unique=False)
        if prefix:
            loc = accept(_finalize_terms(hay, start, end, prefix=prefix))
            if loc and loc.get("match_count") == 1:
                return loc
    labeled["reason"] = "no unique hyphen-free single-block range for this rule row"
    return labeled


def locate_rule_row(doc: CachedDocument, item: dict) -> dict:
    """Pin a current Rules row to its source passage, with each term in one block.

    Scope the search to the fund's own section when the fund name, ticker, or
    series/class ID can be matched to a heading, then prefer a heading-scoped
    range. Every term is hyphen-free so headless Chrome can land on it.
    """
    hay = doc.text
    blocks = doc.blocks or ([hay] if hay else [])
    fund_needles = _identity_needles(item)
    used_span = None
    section = _section_slice(blocks, item)
    search_plan: list[tuple[int, list[str]]] = []
    if section:
        s0, s1 = section
        search_plan.append((s0, blocks[s0:s1]))
    search_plan.append((0, blocks))
    for cand in _snippet_candidates(item):
        for offset, subset in search_plan:
            run = _longest_run_in_blocks(subset, cand)
            if not run:
                continue
            _joined, index = _join_blocks(subset)
            span = _block_span(index, run[0], run[1])
            if not span:
                continue
            used_span = (span[0] + offset, span[1], span[2] + offset, span[3])
            break
        if used_span:
            break
    if used_span is None:
        return {
            "anchor_type": "labeled",
            "start": None,
            "end": None,
            "anchor": None,
            "match_count": 0,
            "reason": "source snippet not found in the cached filing text",
        }
    loc = _fragment_in_blocks(hay, blocks, used_span, fund_needles=fund_needles)
    if not loc.get("anchor") or loc.get("match_count", 0) == 0:
        return {
            "anchor_type": "labeled",
            "start": None,
            "end": None,
            "anchor": None,
            "match_count": 0,
            "reason": loc.get("reason") or "no unique start, range, or affix for this rule row",
        }
    terms = [loc.get("start"), loc.get("end"), loc.get("prefix"), loc.get("suffix")]
    if any(has_ascii_hyphen(term) for term in terms if term):
        return {
            "anchor_type": "labeled",
            "start": None,
            "end": None,
            "anchor": None,
            "match_count": 0,
            "reason": "a fragment term would contain an ASCII hyphen",
        }
    folded_blocks = [typography_fold(b).casefold() for b in blocks]
    for term in terms:
        if not term:
            continue
        ft = typography_fold(term).casefold()
        if not any(ft in fb for fb in folded_blocks):
            return {
                "anchor_type": "labeled",
                "start": None,
                "end": None,
                "anchor": None,
                "match_count": 0,
                "reason": "a fragment term would cross a block or cell boundary",
            }
    loc["reason"] = None
    return loc


LOCATORS: dict[str, Callable] = {
    "names_policy": locate_names_policy,
    "fee_schedule": locate_fee_schedule,
    "waiver": locate_waiver,
    "rule_row": locate_rule_row,
    "etf_prospectus": locate_etf_prospectus,
}


def locate(rule_type: str, doc: CachedDocument, item: dict) -> dict:
    if rule_type not in LOCATORS:
        raise ValueError(f"unknown rule_type: {rule_type}")
    return LOCATORS[rule_type](doc, item)


def anchor_for(
    cache: DocumentCache,
    path,
    accession: str,
    tab: str,
    data_point_id: str,
    rule_type: str,
    item: dict,
) -> dict:
    key = make_key(accession, tab, data_point_id, rule_type)
    if path is None:
        return result_row(key, None, {
            "anchor_type": "labeled", "anchor": None, "match_count": 0,
            "reason": "cached filing missing",
        })
    doc = cache.get(path)
    located = locate(rule_type, doc, item)
    return result_row(key, doc, located)
