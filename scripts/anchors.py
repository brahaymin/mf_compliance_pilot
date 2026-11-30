#!/usr/bin/env python3
"""Reusable exact-spot anchors for filing links.

Each anchor is keyed by (accession, tab, data_point_id, rule_type). One filing
can yield many anchors (a fee schedule, a waiver, a Names 80% policy, a rule
row, an ETF prospectus). This module parses each cached primary document once
and records per-document parse timing.

Locators implemented now:
  - names_policy: highlight the 80% investment-policy sentence
  - fee_schedule: this fund or class's own fee table, ending at its Total line
  - waiver: the fee-waiver / reimbursement line for that table

Locators reserved for later steps (raise NotImplementedError if called):
  - rule_row, etf_prospectus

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
from urllib.parse import quote

LABEL = (
    "No exact-spot anchor is possible; this link opens the primary document "
    "without a highlight."
)

TAG_RE = re.compile(r"(?s)<[^>]+>")
HIDDEN_RE = re.compile(r"(?is)<ix:hidden\b[^>]*>.*?</ix:hidden>")
SCRIPT_RE = re.compile(r"(?is)<(script|style|noscript)\b[^>]*>.*?</\1>")
COMMENT_RE = re.compile(r"(?is)<!--.*?-->")
SENT_RE = re.compile(r"(?<=[.?!])\s+(?=[A-Z0-9“\"'(\[])")

MIN_START = 24
MAX_START = 280
MAX_RANGE_WINDOW = 900

IMPLEMENTED_RULE_TYPES = frozenset({"names_policy"})
RESERVED_RULE_TYPES = frozenset({"fee_schedule", "waiver", "rule_row", "etf_prospectus"})


def norm_space(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ").replace("\xad", "")).strip()


def visible_text(html: str) -> str:
    text = SCRIPT_RE.sub(" ", html or "")
    text = COMMENT_RE.sub(" ", text)
    text = HIDDEN_RE.sub(" ", text)
    text = TAG_RE.sub(" ", text)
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
    r"Fee Waiver(?:s)?(?:\s+and(?:/or)?\s+(?:Reimbursement|Expense Reimbursements?))?",
    re.I,
)
_ONE_PCT = r"\(?\s*[\d.]+\s*(?:%\)|\)\s*%|%)"
_FOOTNOTE = r"(?:\s*(?:\(\d+\)|\b\d+\b(?![.\d%])))*"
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
    spans = find_spans(hay, fund_name or "")
    if not spans:
        # Try a shortened name (drop leading "The ").
        short = re.sub(r"^(The)\s+", "", fund_name or "", flags=re.I).strip()
        spans = find_spans(hay, short) if short and short != fund_name else []
    if not spans:
        return (0, len(hay))
    start = spans[0][0]
    nxt = spans[1][0] if len(spans) > 1 and spans[1][0] - start > 400 else len(hay)
    return (start, min(len(hay), max(nxt, start + 12000)))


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


def locate_waiver(doc: CachedDocument, item: dict) -> dict:
    """Highlight the waiver / reimbursement line for this fund's fee table."""
    hay = doc.text
    waivers = [abs(float(x)) for x in (item.get("waivers") or [])]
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


def _reserved(doc: CachedDocument, item: dict) -> dict:
    raise NotImplementedError("locator reserved for a later tab step")


LOCATORS: dict[str, Callable] = {
    "names_policy": locate_names_policy,
    "fee_schedule": locate_fee_schedule,
    "waiver": locate_waiver,
    "rule_row": _reserved,
    "etf_prospectus": _reserved,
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
