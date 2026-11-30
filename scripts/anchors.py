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

Locators reserved for later steps (raise NotImplementedError if called):
  - rule_row

No EDGAR fetches. Documents are read only from a local cache path.
"""
from __future__ import annotations

import gzip
import hashlib
import html as htmllib
import re
import time
from dataclasses import dataclass, field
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

IMPLEMENTED_RULE_TYPES = frozenset({"names_policy", "fee_schedule", "waiver", "etf_prospectus"})
RESERVED_RULE_TYPES = frozenset({"rule_row"})


def norm_space(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ").replace("\xad", "")).strip()


def visible_text(html: str) -> str:
    """Visible filing text, aligned with Chrome document.body.innerText.

    Only block elements and <br> become whitespace. Inline tags are removed
    without inserting a space.
    """
    text = SCRIPT_RE.sub(" ", html or "")
    text = COMMENT_RE.sub(" ", text)
    text = HIDDEN_RE.sub(" ", text)
    text = BLOCK_RE.sub(" ", text)
    text = TAG_RE.sub("", text)
    text = htmllib.unescape(text)
    return norm_space(text)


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
            text = visible_text(decode_bytes(raw))
            elapsed = time.perf_counter() - t0
            self.docs[key] = CachedDocument(
                path=key, sha256=sha, text=text, parse_seconds=elapsed, nbytes=len(raw)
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


def _reserved(doc: CachedDocument, item: dict) -> dict:
    raise NotImplementedError("locator reserved for a later tab step")


LOCATORS: dict[str, Callable] = {
    "names_policy": locate_names_policy,
    "fee_schedule": locate_fee_schedule,
    "waiver": locate_waiver,
    "rule_row": _reserved,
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
