#!/usr/bin/env python3
"""Reusable exact-spot anchors for filing links.

Each anchor is keyed by (accession, tab, data_point_id, rule_type). One filing
can yield many anchors (a fee schedule, a waiver, a Names 80% policy, a rule
row, an ETF prospectus). This module parses each cached primary document once
and records per-document parse timing.

Locators implemented now:
  - names_policy: highlight the 80% investment-policy sentence

Locators reserved for later steps (raise NotImplementedError if called):
  - rule_row, etf_prospectus

Locators implemented for Fee Changes:
  - fee_schedule, waiver

No EDGAR fetches. Documents are read only from a local cache path.
"""
from __future__ import annotations

import gzip
import hashlib
import html as htmllib
import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import quote, unquote

LABEL = (
    "No exact-spot anchor is possible; this link opens the primary document "
    "without a highlight."
)
# Same wording as scripts/fee_currency_review.py; used when an owned pin
# cannot be verified and the View link must open the primary document only.
LANDING_PENDING_REASON = "exact-spot link pending verified landing check"
REASON_NO_80PCT_POLICY = "no_80pct_policy"

# Short generic starts (Names): reject a start with no fund-specific token
# and at most this many words. "The Fund has adopted a policy" is 6 words.
GENERIC_START_MAX_WORDS = 8
GENERIC_START_STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "of", "to", "for", "in", "on", "its",
    "under", "with", "without", "from", "by", "as", "at", "plus",
    "fund", "funds", "portfolio", "portfolios", "class", "classes",
    "trust", "inc", "llc", "plc", "etf", "etfs", "lp", "ltd",
    "has", "have", "having", "adopted", "policy", "policies",
    "will", "invest", "invests", "investment", "investments",
    "least", "pursuant", "rule", "normal", "circumstances",
    "percent", "assets", "net", "borrowings", "purposes",
    "company", "act", "series", "share", "shares", "equity",
    "income", "bond", "bonds", "growth", "value", "index",
    "objective", "principal", "strategy", "strategies",
    "non", "fundamental", "diversified",
})

TAG_RE = re.compile(r"(?s)<[^>]+>")
TAG_NAME_RE = re.compile(r"^</?\s*([A-Za-z][A-Za-z0-9:-]*)")
HIDDEN_RE = re.compile(r"(?is)<ix:hidden\b[^>]*>.*?</ix:hidden>")
SCRIPT_RE = re.compile(r"(?is)<(script|style|noscript)\b[^>]*>.*?</\1>")
COMMENT_RE = re.compile(r"(?is)<!--.*?-->")

# Chrome renders these as breaks (whitespace). Inline tags (SUP, SUB, SPAN, B,
# I, U, EM, STRONG, FONT, A, SMALL, and any other non-block tag) add no space,
# so footnote markers stay flush: Reimbursement<sup>(2)</sup> -> Reimbursement(2).
BLOCK_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "body", "br", "caption",
    "center", "col", "colgroup", "dd", "dir", "div", "dl", "dt", "fieldset",
    "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5",
    "h6", "header", "hr", "html", "legend", "li", "main", "nav", "ol", "p",
    "pre", "section", "summary", "table", "tbody", "td", "tfoot", "th",
    "thead", "title", "tr", "ul", "details", "dialog",
})
# Chrome matches each text-fragment term inside one block-level box.
# <td> and <div> count; <br> is a line break, not a term boundary.
FRAGMENT_BLOCK_TAGS = frozenset(BLOCK_TAGS - {"br", "col", "colgroup"})
_INLINE_DISPLAY_RE = re.compile(r"(?i)display\s*:\s*inline\b(?!\s*-)")
_BLOCK_SEP = "\x1e"
SENT_RE = re.compile(r"(?<=[.?!])\s+(?=[A-Z0-9“\"'(\[])")

MIN_START = 24
MAX_START = 280
MAX_RANGE_WINDOW = 900
# Context prefixes/suffixes stay in a short distinctive window (about 3-8
# words, immediately before/after the start, same block). Grow only as far
# as uniqueness needs; never emit 1000+ character prefixes.
MAX_CONTEXT_WORDS = 8
MAX_CONTEXT_CHARS = 160

# A names-rule 80% policy mentions a share of assets, not mere "80% exposure".
POLICY_ASSET_RE = re.compile(
    r"(?i)(?:at least|no less than|not less than|minimum of)\s+80\s*%\s+"
    r"of(?:\s+(?:its|the fund['’]?s))?\s+(?:net\s+)?assets"
)
TURNOVER_RE = re.compile(
    r"(?i)portfolio\s+turnover|average value of (?:its|the fund['’]?s) portfolio|"
    r"% of the average value|no portfolio turnover|higher portfolio turnover"
)
BOILERPLATE_START_RE = re.compile(
    r"(?i)ask your salesperson|visit your financial intermediary|"
    r"objective may be changed without shareholder approval"
)
MIN_START_CHARS = 8
MIN_START_WORDS = 2
GENERIC_START_RE = re.compile(
    r"(?i)^(the\s+fund['’]?s\s+investment\s+objective|the\s+fund\s+will\s+invest|"
    r"the\s+fund\s+has\s+adopted)\b"
)

HEAD_FOLLOW_RE = re.compile(
    r"(?is)(?:seeks\b|investment objective|principal investment strateg|"
    r"under normal (?:circumstances|market conditions|conditions)|"
    r"has adopted a policy|will invest at least|pursues its investment|"
    r"\([A-Z]{2,5}\)|NYSE|Nasdaq|Cboe|ticker\b)"
)
# Next fund heading: Title ending in Fund/ETF/Portfolio, then a section cue.
GENERIC_HEADING_RE = re.compile(
    r"((?:[A-Z][A-Za-z0-9 /®™,&'’.()-]{4,90}?)(?:\s(?:Fund|ETF|Portfolio)))"
    r"(?=\s+(?:seeks\b|Investment Objective|Principal Investment|Class [A-Z]\b|Ticker\b|\([A-Z]{2,5}\)))"
)
GENERIC_HEADING_SKIP_RE = re.compile(
    r"^(?:the|this|each|a|an|its|their|our|other|another|such|these|those)\s",
    re.I,
)

IMPLEMENTED_RULE_TYPES = frozenset({"names_policy"})
RESERVED_RULE_TYPES = frozenset({"fee_schedule", "waiver", "rule_row", "etf_prospectus"})


def norm_space(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").replace("\xa0", " ").replace("\xad", "")).strip()


def _tag_to_space_or_empty(match: re.Match) -> str:
    raw = match.group(0)
    name_m = TAG_NAME_RE.match(raw)
    if not name_m:
        return " "
    name = name_m.group(1).split(":", 1)[-1].lower()
    return " " if name in BLOCK_TAGS else ""


# Elements Chrome omits from innerText: display:none, visibility:hidden,
# the hidden attribute, aria-hidden="true", and ixbrl hidden wrappers.
# The `hidden` alternative must not match the suffix of aria-hidden.
_HIDDEN_ATTR_RE = re.compile(
    "|".join(
        [
            r"""(?:(?:^|[\s"'])hidden(?:\s*=\s*(?:['"][^'"]*['"]|[^\s>]*))?(?:\s|/|$))""",
            r"""(?:style\s*=\s*['"][^'"]*?(?:display\s*:\s*none|visibility\s*:\s*hidden))""",
            r"""(?:aria-hidden\s*=\s*['"]true['"])""",
            r"""(?:class\s*=\s*['"][^'"]*\bix_hid_content\b)""",
        ]
    ),
    re.I | re.S,
)
_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
})
_TAG_STREAM_RE = re.compile(
    r"(?is)<(/)?([a-z][a-z0-9:-]*)\b([^>]*?)(/?)>"
    r"|<!--.*?-->"
    r"|<!DOCTYPE[^>]*>"
)


def _strip_hidden_trees(html: str) -> str:
    """Drop hidden elements and their descendants before visible-text extraction."""
    out: list[str] = []
    pos = 0
    depth = 0
    stack: list[str] = []
    for m in _TAG_STREAM_RE.finditer(html):
        if depth == 0:
            out.append(html[pos:m.start()])
        pos = m.end()
        raw = m.group(0)
        if raw.startswith("<!"):
            if depth == 0:
                out.append(raw)
            continue
        closing = bool(m.group(1))
        name = (m.group(2) or "").lower()
        attrs = m.group(3) or ""
        selfclose = bool(m.group(4)) or name in _VOID_TAGS
        if depth:
            if selfclose and not closing:
                continue
            if closing:
                if stack and stack[-1] == name:
                    stack.pop()
                    depth -= 1
                elif name in stack:
                    while stack and stack[-1] != name:
                        stack.pop()
                        depth -= 1
                    if stack:
                        stack.pop()
                        depth -= 1
            else:
                stack.append(name)
                depth += 1
            continue
        if not closing and _HIDDEN_ATTR_RE.search(attrs):
            if selfclose:
                continue
            stack.append(name)
            depth = 1
            continue
        out.append(raw)
    if depth == 0:
        out.append(html[pos:])
    return "".join(out)


def _is_fragment_block_tag(raw: str, name: str) -> bool:
    if name not in FRAGMENT_BLOCK_TAGS:
        return False
    low = raw.lower()
    if _INLINE_DISPLAY_RE.search(raw) and "inline-block" not in low and "inline-flex" not in low:
        return False
    return True


def _tag_to_sep_or_space(match: re.Match) -> str:
    raw = match.group(0)
    name_m = TAG_NAME_RE.match(raw)
    if not name_m:
        return " "
    name = name_m.group(1).split(":", 1)[-1].lower()
    if _is_fragment_block_tag(raw, name):
        return _BLOCK_SEP
    return " " if name in BLOCK_TAGS else ""


def visible_document(html: str) -> tuple[str, list[tuple[int, int]]]:
    """Visible text plus per-block spans into that text.

    Each span is one Chrome text-fragment block (a td, div, p, ...). Terms
    that would cross a span do not land in Chromium, even if unique in the
    concatenated innerText. Hidden subtrees are omitted. Inline tags add no
    space; <br> and other non-fragment block tags become whitespace.
    """
    text = SCRIPT_RE.sub(" ", html or "")
    text = COMMENT_RE.sub(" ", text)
    text = _strip_hidden_trees(text)
    text = HIDDEN_RE.sub(" ", text)
    text = TAG_RE.sub(_tag_to_sep_or_space, text)
    text = htmllib.unescape(text)
    blocks: list[tuple[int, int]] = []
    parts: list[str] = []
    size = 0
    for piece in text.split(_BLOCK_SEP):
        piece = norm_space(piece)
        if not piece:
            continue
        start = size + (1 if parts else 0)
        parts.append(piece)
        blocks.append((start, start + len(piece)))
        size = start + len(piece)
    return " ".join(parts), blocks


def visible_text(html: str) -> str:
    """Browser-faithful visible text for text-fragment matching.

    Block-level elements and <br> become whitespace; inline tags (including
    SUP/SUB footnote markers) add none. Hidden subtrees (display:none,
    visibility:hidden, hidden, aria-hidden, ix_hid_content) are omitted so
    running headers inside ixbrl wrappers do not leak into prefixes.
    Entities, including nbsp, are decoded and whitespace is collapsed.
    Generation and the source gate both use this. Prefer visible_document
    when block spans are needed.
    """
    return visible_document(html)[0]


def block_containing(blocks: list[tuple[int, int]] | None, pos: int) -> tuple[int, int] | None:
    if not blocks:
        return None
    for s, e in blocks:
        if s <= pos < e:
            return (s, e)
    for s, e in blocks:
        if pos == e:
            return (s, e)
    return None


def term_in_one_block(blocks: list[tuple[int, int]] | None, start: int, end: int) -> bool:
    """True if [start, end) sits inside a single block, or no blocks were given."""
    if not blocks:
        return True
    if start >= end:
        return False
    box = block_containing(blocks, start)
    return box is not None and start >= box[0] and end <= box[1]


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
    """Percent-encode a text-fragment token, including '-', '&' and ','."""
    # urllib.parse.quote leaves RFC 3986 unreserved characters, including '-',
    # but text-fragment syntax uses '-', '&' and ',' as delimiters.
    encoded = quote(norm_space(text), safe="")
    return encoded.replace("-", "%2D").replace("&", "%26").replace(",", "%2C")


def build_fragment(
    start: str,
    end: str | None = None,
    prefix: str | None = None,
    suffix: str | None = None,
) -> str:
    """Build #:~:text=[prefix-,]textStart[,textEnd][,-suffix]."""
    frag = "#:~:text="
    if prefix:
        frag += encode_token(prefix) + "-,"
    frag += encode_token(start)
    if end:
        frag += "," + encode_token(end)
    if suffix:
        frag += ",-" + encode_token(suffix)
    return frag


def is_word_char(ch: str) -> bool:
    if not ch:
        return False
    cat = unicodedata.category(ch)
    return cat[0] in ("L", "N") or cat in ("Mn", "Mc", "Me", "Pc")


def at_word_boundary(text: str, pos: int) -> bool:
    if pos <= 0 or pos >= len(text):
        return True
    return is_word_char(text[pos - 1]) != is_word_char(text[pos])


def trim_end_to_boundary(hay: str, pos: int, token: str) -> str:
    """Shrink a token that starts at pos so its end sits on a word boundary."""
    if not token:
        return token
    if pos + len(token) <= len(hay) and hay[pos:pos + len(token)].lower() != token.lower():
        token = hay[pos:pos + len(token)]
    while token and not at_word_boundary(hay, pos + len(token)):
        # Keep a trailing non-word query character (e.g. "0.05%"); Chrome
        # waives the word-boundary check on that side, same as fragment_matches.
        if not is_word_char(token[-1]):
            break
        token = token[:-1]
    return token


def _flexible_pattern(needle: str) -> str:
    """Spaces in a stored string may be absent in Chrome-faithful text (YieldMax ® vs YieldMax®)."""
    n = norm_space(needle)
    out = []
    for ch in n:
        if ch.isspace():
            out.append(r"\s*")
        else:
            out.append(re.escape(ch))
    return "".join(out)


def find_spans(hay: str, needle: str) -> list[tuple[int, int]]:
    needle_n = norm_space(needle)
    if not needle_n:
        return []
    hits = [(m.start(), m.end()) for m in re.finditer(re.escape(needle_n), hay, flags=re.IGNORECASE)]
    if hits:
        return hits
    pat = _flexible_pattern(needle_n)
    if pat == re.escape(needle_n):
        return []
    return [(m.start(), m.end()) for m in re.finditer(pat, hay, flags=re.IGNORECASE)]


def unique_in(hay: str, snippet: str, folded: str | None = None) -> bool:
    needle = norm_space(snippet).casefold()
    if not needle:
        return False
    text = folded if folded is not None else hay.casefold()
    i = text.find(needle)
    if i < 0:
        return False
    return text.find(needle, i + 1) < 0


def word_bounded_finds(folded: str, needle: str) -> list[tuple[int, int]]:
    needle = norm_space(needle).lower()
    if not needle:
        return []
    out = []
    start = 0
    while True:
        i = folded.find(needle, start)
        if i < 0:
            break
        j = i + len(needle)
        # Browser rule: a word-boundary check is waived on a side whose
        # query character on that side is itself a non-word character
        # (e.g. "Reimbursement(2)" ends with ')').
        start_ok = at_word_boundary(folded, i) or not is_word_char(needle[0])
        end_ok = at_word_boundary(folded, j) or not is_word_char(needle[-1])
        if start_ok and end_ok:
            out.append((i, j))
        start = i + 1
    return out


def _immediate_prefix_ok(folded: str, pos: int, prefix: str) -> bool:
    prefix = norm_space(prefix).lower()
    if not prefix:
        return True
    i = pos
    while i > 0 and folded[i - 1].isspace():
        i -= 1
    n = len(prefix)
    if i < n or folded[i - n : i] != prefix:
        return False
    return at_word_boundary(folded, i - n) or not is_word_char(prefix[0])


def _immediate_suffix_ok(folded: str, pos: int, suffix: str) -> bool:
    suffix = norm_space(suffix).lower()
    if not suffix:
        return True
    i = pos
    while i < len(folded) and folded[i].isspace():
        i += 1
    n = len(suffix)
    if i + n > len(folded) or folded[i : i + n] != suffix:
        return False
    return at_word_boundary(folded, i + n) or not is_word_char(suffix[-1])


def parse_text_fragment(fragment: str) -> dict:
    """Parse #:~:text=[prefix-,]textStart[,textEnd][,-suffix] into tokens.

    Tokens are split on unencoded commas; '-', '&' and ',' inside a token
    are percent-encoded. A trailing '-' on the first token marks a prefix;
    a leading '-' on the last token marks a suffix.
    """
    s = (fragment or "").strip()
    if "#:~:text=" in s:
        s = s.split("#:~:text=", 1)[1]
    elif s.lower().startswith("text="):
        s = s[5:]
    # One directive only; drop following &text= or other directives.
    s = re.split(r"&(?:text=|$)", s, maxsplit=1)[0]
    s = s.split("&", 1)[0]
    empty = {"start": "", "end": None, "prefix": None, "suffix": None}
    if not s:
        return empty
    parts = s.split(",")
    prefix = end = suffix = None
    if parts and parts[0].endswith("-") and len(parts) > 1:
        prefix = unquote(parts.pop(0)[:-1])
    if parts and parts[-1].startswith("-") and len(parts) > 1:
        suffix = unquote(parts.pop()[1:])
    start = unquote(parts[0]) if parts else ""
    if len(parts) > 1:
        end = unquote(parts[1])
    return {
        "start": norm_space(start),
        "end": norm_space(end) if end else None,
        "prefix": norm_space(prefix) if prefix else None,
        "suffix": norm_space(suffix) if suffix else None,
    }


def fragment_matches(
    text: str,
    fragment: str,
    end: str | None = None,
    prefix: str | None = None,
    suffix: str | None = None,
    blocks: list[tuple[int, int]] | None = None,
) -> list[tuple[int, int]]:
    """Spans matching a text fragment (case-insensitive, whitespace-normalized, word-bounded).

    `fragment` may be a full #:~:text=[prefix-,]start[,end][,-suffix] directive,
    or a bare start token (with optional end/prefix/suffix kwargs). Apply
    visible_text() or visible_document() to HTML before calling; this matcher
    does not re-parse tags. When `blocks` is provided, each term (prefix,
    textStart, textEnd, suffix) must sit inside a single block; a term that
    crosses a td or div is rejected even if it is unique in the concatenated
    text. A range may still start in one block and end in a later one.
    """
    start = fragment
    if fragment and (":~:text=" in fragment or fragment.lower().startswith("text=")):
        parsed = parse_text_fragment(fragment)
        start = parsed["start"]
        end = parsed["end"] or end
        prefix = parsed["prefix"] or prefix
        suffix = parsed["suffix"] or suffix
    hay = text
    folded = hay.lower()
    hits = []
    for s, e in word_bounded_finds(folded, start):
        if not term_in_one_block(blocks, s, e):
            continue
        if prefix:
            if not _immediate_prefix_ok(folded, s, prefix):
                continue
            pre = norm_space(prefix).lower()
            i = s
            while i > 0 and folded[i - 1].isspace():
                i -= 1
            if not term_in_one_block(blocks, i - len(pre), i):
                continue
            if not term_in_one_block(blocks, i - len(pre), e):
                continue
        end_at = e
        if end:
            found_end = None
            for es, ee in word_bounded_finds(folded[e:], end):
                abs_s, abs_e = e + es, e + ee
                if term_in_one_block(blocks, abs_s, abs_e):
                    found_end = abs_e
                    break
            if found_end is None:
                continue
            end_at = found_end
        if suffix:
            if not _immediate_suffix_ok(folded, end_at, suffix):
                continue
            suf = norm_space(suffix).lower()
            i = end_at
            while i < len(folded) and folded[i].isspace():
                i += 1
            if not term_in_one_block(blocks, i, i + len(suf)):
                continue
        hits.append((s, end_at))
    return hits


def count_directive_matches(
    hay: str,
    start: str,
    end: str | None = None,
    prefix: str | None = None,
    suffix: str | None = None,
    blocks: list[tuple[int, int]] | None = None,
) -> int:
    """Document-wide count of places a text-fragment directive matches.

    Uses the same whitespace-normalized, word-bounded, block-aware matcher
    as Chrome (fragment_matches). Always pass the full document text, not a
    section slice. This is the fragment-level count; it is not the
    policy-sentence match_count some locators store on a result row.
    """
    if not start:
        return 0
    return len(fragment_matches(hay, start, end=end, prefix=prefix, suffix=suffix, blocks=blocks))


def intended_passage(
    hay: str,
    start: str,
    end: str | None = None,
    prefix: str | None = None,
    suffix: str | None = None,
    blocks: list[tuple[int, int]] | None = None,
    target: tuple[int, int] | None = None,
    fragment: str | None = None,
) -> dict:
    """Describe the intended match of a directive in the full document.

    Returns fragment_match_count (full directive), start_match_count (the
    start term alone), intended_ordinal (1-based index among start-term
    matches), intended_block_index, and intended_text (the target block,
    or the matched span). A stored match_count of the policy sentence is
    a different figure and must not be used as this count.
    """
    if fragment and (":~:text=" in fragment or fragment.lower().startswith("text=")):
        parsed = parse_text_fragment(fragment)
        start = parsed["start"] or start
        end = parsed["end"] or end
        prefix = parsed["prefix"] or prefix
        suffix = parsed["suffix"] or suffix
    empty = {
        "fragment_match_count": 0,
        "start_match_count": 0,
        "intended_ordinal": None,
        "intended_block_index": None,
        "intended_text": None,
    }
    if not start:
        return empty
    start_hits = fragment_matches(hay, start, blocks=blocks)
    dir_hits = fragment_matches(hay, start, end=end, prefix=prefix, suffix=suffix, blocks=blocks)
    chosen = None
    if target:
        ts = target[0]
        # Prefer an exact start at ts; otherwise the latest (tightest) start
        # whose span covers ts. The first covering range is often a wide
        # earlier-start-to-same-end match and would record the wrong ordinal.
        for s, e in dir_hits:
            if s == ts:
                chosen = (s, e)
                break
        if chosen is None:
            for s, e in reversed(dir_hits):
                if s <= ts < e:
                    chosen = (s, e)
                    break
    if chosen is None and len(dir_hits) == 1:
        chosen = dir_hits[0]
    ordinal = None
    block_index = None
    text = None
    if chosen:
        for i, (s, _e) in enumerate(start_hits, 1):
            if s == chosen[0]:
                ordinal = i
                break
        if blocks:
            for i, (bs, be) in enumerate(blocks):
                if bs <= chosen[0] < be:
                    block_index = i
                    text = hay[bs:be].strip()
                    break
        if not text:
            text = hay[chosen[0]:chosen[1]].strip()
    return {
        "fragment_match_count": len(dir_hits),
        "start_match_count": len(start_hits),
        "intended_ordinal": ordinal,
        "intended_block_index": block_index,
        "intended_text": text,
    }



# Reason codes for check_passage_ownership. A landing pass is not enough:
# every exact-spot link must also pass this fund-ownership and full-sentence
# gate before publishing.
REASON_WRONG_FUND = "wrong_fund"
REASON_OWNERSHIP_UNDETERMINED = "ownership_undetermined"
REASON_POLICY_SENTENCE_INCOMPLETE = "policy_sentence_incomplete"
REASON_COVER_OR_TOC = "cover_or_toc"
REASON_RESTRICTIONS_SECTION = "restrictions_section"
REASON_PASSAGE_NOT_FOUND = "passage_not_found"

PASSAGE_OWNERSHIP_REASONS = (
    REASON_WRONG_FUND,
    REASON_OWNERSHIP_UNDETERMINED,
    REASON_POLICY_SENTENCE_INCOMPLETE,
    REASON_COVER_OR_TOC,
    REASON_RESTRICTIONS_SECTION,
    REASON_PASSAGE_NOT_FOUND,
)

_RESTRICTIONS_HEADING_RE = re.compile(
    r"(?i)\b(?:(?:fundamental|non-?fundamental)\s+(?:investment\s+)?"
    r"(?:polic(?:y|ies)|restrictions?|limitations?)|"
    r"(?:investment|operating)\s+(?:restrictions?|limitations?))\b"
)
_RESTRICTIONS_START_RE = re.compile(
    r"(?i)^(these restrictions can be changed|the fund may not\b|"
    r"the following (?:are|is) (?:the |this )?(?:fund['’]?s )?"
    r"(?:fundamental |non-?fundamental )?(?:investment )?restrictions)"
)
_BODY_CUE_RE = re.compile(
    r"(?i)principal investment strateg|investment objective|"
    r"under normal (?:circumstances|market conditions|conditions)"
)
_TOC_LABEL_RE = re.compile(r"(?i)\btable of contents\b")
_TOC_START_RE = re.compile(
    r"(?i)(?:^|[\n\x1e]|(?<=[\.\?!;:]))\s*((?:table of )?contents)\b"
)
_TOC_ENTRY_RE = re.compile(
    r"(?:[.]{2,}|[·•⋯…]{2,})\s*\d*[ivxlcdmIVXLCDM]*\s*$"
    r"|.+\s+\d{1,4}[a-zA-Z]?\s*$"
)
_FUND_TITLE_TAIL_RE = re.compile(
    r"(?i)\b(?:fund|etf|portfolio|trust)\b(?:\s*\(\s*[A-Z]{2,5}\s*\))?\s*$"
)
_GATE_HEAD_FOLLOW_RE = re.compile(
    r"(?is)^\s*(?:\(the\s+[“\"']Fund[”\"']\)|Supplement\b|Summary\b|"
    r"Ticker\b|seeks\b|Investment Objective|Principal Investment|"
    r"Class [A-Z]\b|\([A-Z]{2,5}\)|NYSE|Nasdaq|Cboe|"
    r"has adopted a policy|will invest at least|"
    r"under normal (?:circumstances|market conditions|conditions))"
)
# No comma in the name class, so mid-sentence "circumstances, the Fund" cannot match.
_GATE_HEAD_NAME_RE = re.compile(
    r"(?<![A-Za-z])((?:[A-Z][A-Za-z0-9 /®™&'’.()-]{4,90}?)"
    r"(?:\s(?:Fund|ETF|Portfolio|Trust)))"
)
_BAD_TITLE_RE = re.compile(
    r"(?i)^(under|to pursue|to provide|the fund|this fund|each fund|"
    r"the series|in accordance|these|a higher|shares|during the|"
    r"principal investment|operating expenses|the following|"
    r"if the fund|although|for more|see back|appendix|financial highlights|"
    r"portfolio turnover|the undersigned)"
)


def _iter_lines(hay: str):
    """Yield (start, end, text) for lines split on newlines or block separators."""
    pos = 0
    for m in re.finditer(r"[\n\x1e]", hay):
        yield pos, m.start(), hay[pos:m.start()]
        pos = m.end()
    yield pos, len(hay), hay[pos:]


_FLAT_TOC_ENTRY_RE = re.compile(
    r"\s*[A-Z][A-Za-z0-9 /®™&'’.,()&:-]{1,80}?"
    r"(?:[.]{2,}|[·•⋯…]{2,})?"
    r"\s+\d{1,4}[a-zA-Z]?(?=$|\s|[A-Z])"
)


def _extend_flattened_toc(hay: str, pos: int) -> int:
    """Advance pos through flattened TOC entries; stop at the first non-entry."""
    end = pos
    limit = min(len(hay), pos + 2000)
    while pos < limit:
        m = _FLAT_TOC_ENTRY_RE.match(hay, pos)
        if not m:
            break
        pos = m.end()
        end = pos
    return end


def toc_block_ranges(hay: str) -> list[tuple[int, int]]:
    """[start, end) ranges of detected TOC blocks, for the gate scan only.

    A TOC block starts at a line reading 'Contents' or 'Table of Contents'
    (case-insensitive), including a 'Contents' that follows a sentence break
    in flattened visible text, and continues through following lines that
    end in page numbers or dot leaders, ending at the first line that doesn't.
    """
    ranges: list[tuple[int, int]] = []
    lines = list(_iter_lines(hay))
    for m in _TOC_START_RE.finditer(hay):
        start = m.start(1)
        end = m.end(1)
        # Continue with subsequent lines that look like TOC entries.
        used_lines = False
        for ls, le, text in lines:
            if ls < end:
                continue
            if _TOC_ENTRY_RE.search(text.strip()):
                end = le
                used_lines = True
            else:
                break
        # Flattened visible text has no newlines; consume page-number /
        # dot-leader entries after Contents, stopping at the first non-entry.
        if not used_lines:
            end = _extend_flattened_toc(hay, end)
        ranges.append((start, max(end, m.end(1))))
    # Merge overlaps.
    ranges.sort()
    merged: list[list[int]] = []
    for s, e in ranges:
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return [(s, e) for s, e in merged]


def _in_toc_block(pos: int, blocks: list[tuple[int, int]]) -> bool:
    return any(s <= pos < e for s, e in blocks)


def _find_norm_span(hay: str, needle: str) -> tuple[int, int] | None:
    """First whitespace-tolerant occurrence of needle in hay, or None."""
    needle = norm_space(needle)
    if not needle:
        return None
    hits = find_spans(hay, needle)
    if hits:
        return hits[0]
    words = needle.split()
    if len(words) >= 8:
        hits = find_spans(hay, " ".join(words[:8]))
        if hits:
            return hits[0]
    return None


def _locate_passage_span(
    hay: str,
    passage: str | None,
    start: str | None,
    end: str | None,
    prefix: str | None,
    suffix: str | None,
    fragment: str | None,
    blocks: list[tuple[int, int]] | None,
    intended_ordinal: int | None = None,
) -> tuple[int, int] | None:
    if fragment and (":~:text=" in fragment or fragment.lower().startswith("text=")):
        parsed = parse_text_fragment(fragment)
        start = parsed["start"] or start
        end = parsed["end"] or end
        prefix = parsed["prefix"] or prefix
        suffix = parsed["suffix"] or suffix
    hits = []
    if start:
        hits = fragment_matches(
            hay, start, end=end, prefix=prefix, suffix=suffix, blocks=blocks
        )
        if not hits:
            hits = fragment_matches(hay, start, blocks=blocks)
        if hits:
            if intended_ordinal and 1 <= intended_ordinal <= len(hits):
                return hits[intended_ordinal - 1]
            if passage:
                pspan = _find_norm_span(hay, passage)
                if pspan:
                    for h in hits:
                        if h[0] <= pspan[0] < h[1] or pspan[0] <= h[0] < pspan[1]:
                            return h
            return hits[0]
    if passage:
        found = _find_norm_span(hay, passage)
        if found:
            return found
    return None


def _start_term_end(hay: str, span_s: int, span_e: int, start: str | None) -> int:
    """End offset of the start term only, not the whole range."""
    if start:
        hits = fragment_matches(hay[span_s:span_e], start)
        if hits:
            return span_s + hits[0][1]
        return min(span_e, span_s + max(len(start) + 20, 80))
    return min(span_e, span_s + 200)


def _start_looks_like_fund_title(text: str, self_names: list[str]) -> bool:
    t = norm_space(text)
    if not t or len(t) > 180:
        return False
    if POLICY_ASSET_RE.search(t):
        return False
    folded = t.casefold()
    for n in _clean_names(self_names):
        if n.casefold() in folded or folded in n.casefold():
            return True
    return bool(_FUND_TITLE_TAIL_RE.search(t)) and len(t.split()) <= 16


def _is_cover_or_toc_span(
    hay: str, span_s: int, term_e: int, self_names: list[str]
) -> bool:
    """True when the START TERM is on a cover page, TOC, or fund-name listing."""
    start_text = hay[span_s:term_e]
    if POLICY_ASSET_RE.search(start_text):
        return False
    title_like = _start_looks_like_fund_title(start_text, self_names)
    if not title_like:
        return False
    pre = hay[max(0, span_s - 600):span_s]
    fol = hay[term_e:min(len(hay), term_e + 400)]
    if _TOC_LABEL_RE.search(pre[-400:] + start_text + fol[:200]):
        return True
    if _in_toc_block(span_s, toc_block_ranges(hay)):
        return True
    if _is_toc_cluster(hay, term_e):
        return True
    if span_s < 8000:
        return True
    return False


def _is_restrictions_span(hay: str, span_s: int, term_e: int) -> bool:
    start_text = norm_space(hay[span_s:term_e])
    if _RESTRICTIONS_START_RE.search(start_text):
        return True
    pre = hay[max(0, span_s - 3000):span_s]
    last = None
    for m in _RESTRICTIONS_HEADING_RE.finditer(pre):
        last = m
    if last is None:
        return False
    after = pre[last.end():]
    if _BODY_CUE_RE.search(after):
        return False
    return True


def _alias_fold(name: str) -> str:
    """Gate-only name fold: drop ®/™ and a leading 'VIP ' prefix."""
    t = norm_space(name).casefold()
    for ch in ("®", "™", "℠", "(r)", "(tm)"):
        t = t.replace(ch, "")
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^vip\s+", "", t)
    return t


def _title_is_self(title: str, self_names: list[str]) -> bool:
    t = _alias_fold(title)
    if not t:
        return False
    for n in _clean_names(self_names):
        n = _alias_fold(n)
        if not n:
            continue
        if t == n or t in n or n in t:
            return True
        if min(len(t), len(n)) >= 16 and (t.endswith(n) or n.endswith(t)):
            return True
    return False


_SENTENCE_BREAK_IN_TITLE_RE = re.compile(r"(?<=[a-z0-9])\.\s+[A-Z]")
_BARE_THE_FUND_RE = re.compile(r"(?i)\bthe fund$")


def _usable_gate_title(title: str) -> bool:
    title = norm_space(title)
    if len(title) < 8 or GENERIC_HEADING_SKIP_RE.search(title) or _BAD_TITLE_RE.search(title):
        return False
    if len(title.split()) > 12:
        return False
    # Sentence break (. + space after a lowercase/digit), but keep "U.S. Growth Fund".
    if _SENTENCE_BREAK_IN_TITLE_RE.search(title):
        return False
    # Section titles ending in a bare "The Fund", not a name ending in "Fund".
    if _BARE_THE_FUND_RE.search(title):
        return False
    return True


def _gate_heading_marks(
    hay: str,
    self_names: list[str],
    other_names: list[str],
    identities: dict | None,
) -> list[tuple[int, str, str]]:
    """Fund-section marks as (offset, 'self'|'other', title). Locator logic is unchanged.

    Heading candidates that sit inside a detected TOC block are skipped.
    """
    toc = toc_block_ranges(hay)
    self_heads = heading_positions(hay, self_names, require_cue=True)
    if not self_heads:
        self_heads = heading_positions(hay, self_names, require_cue=False)
    self_heads = [p for p in self_heads if not _in_toc_block(p, toc)]
    for p in identity_positions(hay, identities):
        if _in_toc_block(p, toc):
            continue
        if not any(abs(p - h) < 80 for h in self_heads):
            self_heads.append(p)
    other_heads: list[int] = []
    for p in heading_positions(hay, other_names, require_cue=True):
        if not _in_toc_block(p, toc):
            other_heads.append(p)
    if other_names:
        for p in heading_positions(hay, other_names, require_cue=False):
            if not _in_toc_block(p, toc) and p not in other_heads:
                other_heads.append(p)
    for m in _GATE_HEAD_NAME_RE.finditer(hay):
        title = norm_space(m.group(1))
        if not _usable_gate_title(title):
            continue
        if _in_toc_block(m.start(), toc):
            continue
        if not _GATE_HEAD_FOLLOW_RE.search(hay[m.end():m.end() + 180]):
            continue
        pos = m.start()
        if _title_is_self(title, self_names):
            if not any(abs(pos - h) < 80 for h in self_heads):
                self_heads.append(pos)
        else:
            if not any(abs(pos - h) < 80 for h in other_heads):
                other_heads.append(pos)
    for p, title in generic_heading_positions(hay, self_names):
        if _in_toc_block(p, toc) or not _usable_gate_title(title):
            continue
        if _title_is_self(title, self_names):
            if not any(abs(p - h) < 80 for h in self_heads):
                self_heads.append(p)
            continue
        if not any(abs(p - h) < 80 for h in other_heads):
            other_heads.append(p)
    def _title_at(pos: int) -> str:
        # Title at this offset only. Do not use a long hay slice: it can
        # include a later self heading (e.g. VIP ... III then VIP ... I).
        m = _GATE_HEAD_NAME_RE.match(hay[pos:pos + 120])
        return norm_space(m.group(1)) if m else ""

    self_heads = sorted(set(self_heads))
    # Drop an "other" mark only when that heading is this fund restated.
    other_heads = [
        p for p in sorted(set(other_heads))
        if not _title_is_self(_title_at(p), self_names)
    ]
    marks = [(p, "self", "") for p in self_heads]
    marks.extend((p, "other", "") for p in other_heads)
    marks.sort()
    return marks


def _policy_sentence_complete(
    hay: str,
    span_s: int,
    span_e: int,
    policy_sentence: str | None,
) -> bool:
    """The passage must contain a complete 80% / names-rule sentence.

    Passes when (1) the start term opens the same sentence that holds a
    complete 80% / names-rule clause, even if "80%" sits after span_e, or
    (2) that clause starts inside the intended span (a range whose end term
    is a prefix of the policy). Never takes the next sentence after a
    heading or a finished sentence. If a stored policy_sentence is not in
    the span, the landed sentence is evaluated instead.
    """
    if policy_sentence and norm_space(policy_sentence):
        found = _find_norm_span(hay, policy_sentence)
        if found is not None and span_s <= found[0] < span_e:
            return True
    # Unique-start prefix: the start term's own sentence holds the 80% clause.
    sent_s, sent_e = sentence_at(hay, span_s)
    if sent_s <= span_s < sent_e and POLICY_ASSET_RE.search(hay[sent_s:sent_e]):
        return True
    region_end = min(len(hay), max(span_e, span_s) + 400)
    for m in POLICY_ASSET_RE.finditer(hay[span_s:region_end]):
        abs_pos = span_s + m.start()
        if abs_pos >= span_e:
            continue
        _s, e = sentence_at(hay, abs_pos)
        if e > abs_pos + 20:
            return True
    return False


def check_passage_ownership(
    hay: str,
    passage: str | None = None,
    *,
    fund_name: str,
    self_names: list | None = None,
    other_names: list | None = None,
    formerly_named: list | dict | str | None = None,
    policy_sentence: str | None = None,
    identities: dict | None = None,
    start: str | None = None,
    end: str | None = None,
    prefix: str | None = None,
    suffix: str | None = None,
    fragment: str | None = None,
    intended_ordinal: int | None = None,
    blocks: list[tuple[int, int]] | None = None,
    require_policy: bool = True,
) -> dict:
    """Correctness gate over a stored intended passage and the filing text.

    Passes only when all of the following hold:
      (a) the passage sits in the target fund's own section, tied to that
          fund by its name or series heading. In a multi-fund filing the
          nearest preceding fund heading must be the target fund, and no
          other fund's heading may sit between that heading and the passage;
      (b) the passage contains the full policy sentence (the 80% / names-rule
          sentence from start to end, not cut off). Set require_policy=False
          to skip (b) when the row has no 80% / names-rule sentence
          (e.g. an ETF fee or waiver target);
      (c) the start is not on a cover, TOC, or restrictions /
          fundamental-policies section.

    Returns {"ok": True, "reason": None} or {"ok": False, "reason": <code>}.
    Reason codes: wrong_fund, ownership_undetermined, policy_sentence_incomplete,
    cover_or_toc, restrictions_section, passage_not_found. If ownership cannot
    be determined, the result is a fail with reason "ownership_undetermined"
    (no guessing).

    Ops rule: a Chrome landing pass is not enough, and every exact-spot link
    must also pass this fund-ownership and full-sentence gate before publishing.
    """
    self = _clean_names(list(self_names or []) + [fund_name or "", formerly_named])
    others = _clean_names(other_names or [])
    span = _locate_passage_span(
        hay, passage, start, end, prefix, suffix, fragment, blocks,
        intended_ordinal=intended_ordinal,
    )
    if span is None:
        return {"ok": False, "reason": REASON_PASSAGE_NOT_FOUND}
    span_s, span_e = span
    term_e = _start_term_end(hay, span_s, span_e, start)
    if _is_cover_or_toc_span(hay, span_s, term_e, self):
        return {"ok": False, "reason": REASON_COVER_OR_TOC}
    if _is_restrictions_span(hay, span_s, term_e):
        return {"ok": False, "reason": REASON_RESTRICTIONS_SECTION}
    marks = _gate_heading_marks(hay, self, others, identities)
    # Headings inside the intended span still bind the section (e.g. a
    # supplement that starts at a unique date, then the fund heading, then
    # the 80% sentence).
    preceding = [(p, k) for p, k, _t in marks if p < span_e]
    if not preceding:
        return {"ok": False, "reason": REASON_OWNERSHIP_UNDETERMINED}
    nearest_pos, nearest_kind = preceding[-1]
    if nearest_kind == "other":
        return {"ok": False, "reason": REASON_WRONG_FUND}
    if any(p > nearest_pos and p < span_e and k == "other" for p, k, _t in marks):
        return {"ok": False, "reason": REASON_WRONG_FUND}
    if require_policy and not _policy_sentence_complete(hay, span_s, span_e, policy_sentence):
        return {"ok": False, "reason": REASON_POLICY_SENTENCE_INCOMPLETE}
    return {"ok": True, "reason": None}


def annotate_intended(
    rec: dict,
    hay: str,
    blocks: list[tuple[int, int]] | None = None,
    target: tuple[int, int] | None = None,
) -> dict:
    """Attach fragment-level counts and the intended passage to a locator result."""
    if rec.get("start"):
        rec.update(intended_passage(
            hay,
            rec.get("start") or "",
            end=rec.get("end"),
            prefix=rec.get("prefix"),
            suffix=rec.get("suffix"),
            blocks=blocks,
            target=target,
            fragment=rec.get("anchor"),
        ))
    else:
        rec.setdefault("fragment_match_count", 0)
        rec.setdefault("start_match_count", 0)
        rec.setdefault("intended_ordinal", None)
        rec.setdefault("intended_block_index", None)
        rec.setdefault("intended_text", None)
    return rec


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


def unique_prefix(
    hay: str,
    text: str,
    min_len: int = MIN_START,
    folded: str | None = None,
    blocks: list[tuple[int, int]] | None = None,
) -> str | None:
    text = norm_space(text)
    if not text:
        return None
    def _unique(cand: str) -> bool:
        return count_directive_matches(hay, cand, blocks=blocks) == 1
    words = text.split()
    for i in range(1, len(words) + 1):
        cand = " ".join(words[:i])
        if len(cand) < min_len and i < len(words):
            continue
        if _unique(cand):
            if len(cand) > MAX_START:
                for j in range(i, 0, -1):
                    trial = " ".join(words[:j])
                    if len(trial) <= MAX_START and _unique(trial):
                        return trial
            return cand
    return text if _unique(text) else None


_NAME_DICT_KEYS = ("name", "fund_name", "former_name", "sec_list_name")


def name_strings(value) -> list[str]:
    """Extract display names from a string, a dict, or a list of those.

    Names rows store formerly_named as a list of {"name": ..., "years": ...}
    dicts (e.g. S000030601). A bare dict of that shape is also accepted.
    Unparsable values are skipped: they are not used as headings and they
    do not raise (fail closed).
    """
    if value is None or value is False:
        return []
    if isinstance(value, str):
        n = norm_space(value)
        return [n] if n else []
    if isinstance(value, dict):
        for key in _NAME_DICT_KEYS:
            raw = value.get(key)
            if isinstance(raw, str):
                n = norm_space(raw)
                if n:
                    return [n]
        return []
    if isinstance(value, (list, tuple)):
        out: list[str] = []
        for item in value:
            out.extend(name_strings(item))
        return out
    return []


def _clean_names(names: list | None) -> list[str]:
    out = []
    seen = set()
    for name in names or []:
        for n in name_strings(name):
            if len(n) < 5:
                continue
            key = n.casefold()
            if key in seen:
                continue
            seen.add(key)
            out.append(n)
    return out



def fund_specific_tokens(item: dict | None) -> set[str]:
    """Distinctive tokens from the fund's name, former names, tickers, and IDs.

    Generic legal words (Fund, Portfolio, policy, invest, …) are dropped.
    Tickers and series/class IDs are kept even when short.
    """
    item = item or {}
    raw: list[str] = []
    raw.extend(name_strings(item.get("fund_name")))
    raw.extend(name_strings(item.get("sec_list_name")))
    raw.extend(name_strings(item.get("formerly_named")))
    tokens: set[str] = set()
    for name in raw:
        cleaned = (
            name.replace("®", " ").replace("™", " ").replace("℠", " ")
            .replace("–", " ").replace("—", " ").replace("-", " ")
        )
        for tok in re.findall(r"[A-Za-z0-9]+", cleaned):
            folded = tok.casefold()
            if folded in GENERIC_START_STOPWORDS:
                continue
            if len(folded) >= 3:
                tokens.add(folded)
    for tkr in item.get("tickers") or []:
        tkr = (tkr or "").strip()
        if tkr:
            tokens.add(tkr.casefold())
    for cid in item.get("class_contract_ids") or []:
        cid = (cid or "").strip()
        if cid:
            tokens.add(cid.casefold())
    sid = (item.get("series_id") or item.get("data_point_id") or "").strip()
    if sid:
        tokens.add(sid.casefold())
    return tokens


def is_short_generic_start(start: str | None, item: dict | None = None) -> bool:
    """True when a start has no fund-specific words and is at most 8 words.

    Threshold (documented): a start is short-generic if both (1) none of its
    tokens is a fund-specific token from fund_specific_tokens (name, former
    names, tickers, series/class IDs; stopwords such as Fund/policy/invest
    do not count) and (2) it contains at most GENERIC_START_MAX_WORDS (8)
    words. Example: "The Fund has adopted a policy" (6 words, no fund-
    specific token) is rejected. A longer distinctive start such as
    "The Fund has adopted a policy pursuant to Rule 35d-1 under the 1940
    Act to" has more than 8 words and is not rejected by this rule alone.
    A short start that includes a fund-specific token (e.g. "The Innovator
    Fund invests") is not rejected.
    """
    text = (start or "").strip()
    if not text:
        return False
    words = re.findall(r"[A-Za-z0-9]+(?:'[A-Za-z]+)?", text)
    if len(words) > GENERIC_START_MAX_WORDS:
        return False
    specific = fund_specific_tokens(item)
    return not any(w.casefold() in specific for w in words)


def pending_names_label(rec: dict) -> dict:
    """Strip any pin and mark the row pending a verified owned landing."""
    out = dict(rec)
    out["anchor_type"] = "labeled"
    out["anchor"] = None
    out["start"] = None
    out["end"] = None
    out["prefix"] = None
    out["suffix"] = None
    out["reason"] = LANDING_PENDING_REASON
    out["intended_text"] = None
    out["intended_ordinal"] = None
    out["intended_block_index"] = None
    return out


def accept_names_pin(
    rec: dict,
    hay: str,
    item: dict,
    blocks: list[tuple[int, int]] | None = None,
) -> tuple[dict, str]:
    """Keep a Names pin only if it is owned and not a short generic start.

    Returns (rec, detail) where detail is "ok", "short_generic_start",
    a check_passage_ownership reason code, or "no_pin". Failures are
    relabeled with LANDING_PENDING_REASON. Never forces a pass.
    """
    if not rec.get("anchor") or rec.get("anchor_type") == "labeled":
        return pending_names_label(rec), (rec.get("reason") or "no_pin")
    if is_short_generic_start(rec.get("start"), item):
        return pending_names_label(rec), "short_generic_start"
    gate = check_passage_ownership(
        hay,
        rec.get("intended_text"),
        fund_name=item.get("fund_name") or "",
        self_names=[item.get("fund_name") or "", item.get("sec_list_name") or ""],
        other_names=item.get("sibling_fund_names"),
        formerly_named=item.get("formerly_named"),
        policy_sentence=item.get("policy_sentence"),
        identities=identities_from_item(item),
        start=rec.get("start"),
        end=rec.get("end"),
        prefix=rec.get("prefix"),
        suffix=rec.get("suffix"),
        fragment=rec.get("anchor"),
        intended_ordinal=rec.get("intended_ordinal"),
        blocks=blocks,
        require_policy=True,
    )
    if not gate.get("ok"):
        return pending_names_label(rec), (gate.get("reason") or "ownership_undetermined")
    return rec, "ok"


def is_heading_follow(hay: str, end: int) -> bool:

    return bool(HEAD_FOLLOW_RE.search(hay[end : end + 240]))


def _is_toc_cluster(hay: str, end: int) -> bool:
    """True when the name sits in a list of fund titles, not a fund section start."""
    fol = hay[end:end + 220]
    if re.search(r"(?is)seeks\b|investment objective|principal investment", fol):
        return False
    # Another Fund/ETF/Portfolio title starts very soon (table of contents / share list).
    return bool(re.search(
        r"(?is)^.{0,160}?\b(?:[A-Z][A-Za-z0-9 /®™,&'’.()-]{3,60}\s)?(?:Fund|ETF|Portfolio)\b",
        fol,
    )) and not is_heading_follow(hay, end)


def normalize_name(name: str) -> str:
    """Fold case, punctuation, hyphens, and &/and so fund names match headings."""
    s = (name or "").replace("®", " ").replace("™", " ").replace("℠", " ")
    s = s.replace("–", " ").replace("—", " ").replace("-", " ")
    s = re.sub(r"[&+]", " and ", s)
    s = re.sub(r"[.'’/(),:]", " ", s)
    s = re.sub(r"\bvip\b", " ", s, flags=re.I)
    return norm_space(s).casefold()


def name_match_pattern(name: str) -> str | None:
    """Regex for a fund name, allowing case, hyphen, &/and, and optional ®/VIP."""
    tokens = normalize_name(name).split()
    if len(tokens) < 2:
        return None
    parts = []
    for tok in tokens:
        if tok == "and":
            parts.append(r"(?:and|&)")
        else:
            parts.append(re.escape(tok))
    # Hyphens, trademarks, and extra spaces may sit between tokens.
    gap = r"[\s®™℠\-–—/]+(?:(?:funds|inc|incorporated|trust|series|the)[\s®™℠\-–—/]+)?"
    return r"(?i)(?:vip\s+|:vip\s+)?" + gap.join(parts)


_FIND_NAME_SPANS_CACHE: dict[tuple[int, str], list[tuple[int, int]]] = {}


def find_name_spans(hay: str, name: str) -> list[tuple[int, int]]:
    """Case- and punctuation-tolerant fund-name hits in hay."""
    cache_key = (id(hay), name)
    cached = _FIND_NAME_SPANS_CACHE.get(cache_key)
    if cached is not None:
        return cached
    hits = list(find_spans(hay, name))
    pat = name_match_pattern(name)
    if not pat:
        _FIND_NAME_SPANS_CACHE[cache_key] = hits
        return hits
    seen = set(hits)
    for m in re.finditer(pat, hay):
        key = (m.start(), m.end())
        if key not in seen:
            seen.add(key)
            hits.append(key)
    hits.sort()
    _FIND_NAME_SPANS_CACHE[cache_key] = hits
    return hits


def _is_cover_or_toc_heading(hay: str, start: int, end: int) -> bool:
    """True when a name hit is a cover, TOC, or share-list mention, not a section start."""
    if _in_toc_block(start, toc_block_ranges(hay)):
        return True
    if _is_toc_cluster(hay, end):
        return True
    pre = hay[max(0, start - 80):start]
    fol = hay[end:end + 280]
    # Hyphen-separated cover list: "Global Fixed Income ETF - BNY Mellon Multi-Sector Income ETF"
    if re.search(r"(?i)(?:fund|etf|portfolio)\s*[-–—]\s*$", pre):
        return True
    if re.search(r"(?i)^\s*[-–—]\s*(?:the\s+)?[A-Z]", fol):
        return True
    # Page-number TOC: "Fund of America 6 The Tax-Exempt Bond Fund of America 11"
    if re.search(r"^\s*\d{1,3}\s+[A-ZThe][A-Za-z].{8,80}\s+\d{1,3}\b", fol):
        return True
    if re.search(r"(?i)each of the above is listed|not been approved or disapproved", fol):
        return True
    if re.search(r"(?is)^\s*\.\s*No information in the Registrant", fol):
        return True
    if re.search(r"(?i)incorporated herein by reference|management contract, dated", fol):
        return True
    # Cover / running masthead: "ETF Trust II Prospectus | June 22, 2026" without a section cue.
    section_cue = re.search(
        r"(?is)ticker\b|investment objective|principal investment|\bseeks\b|\([A-Z]{2,5}\)",
        hay[end:end + 80],
    )
    if not section_cue and re.search(r"(?i)prospectus\s*[|:]", fol[:160]):
        return True
    return False


def _is_formerly_parenthetical(hay: str, pos: int) -> bool:
    """True when pos sits in a '(formerly: Other Fund)' alias, not a new section."""
    return bool(re.search(r"(?is)formerly\s*:?\s*$", hay[max(0, pos - 24):pos]))


def heading_positions(hay: str, names: list[str], require_cue: bool = True) -> list[int]:
    pos = []
    for name in _clean_names(names):
        for s, e in find_name_spans(hay, name):
            if _is_cover_or_toc_heading(hay, s, e):
                continue
            if not require_cue or is_heading_follow(hay, e):
                pos.append(s)
    return sorted(set(pos))


TICKER_TOKEN_RE = re.compile(r"^[A-Z]{3,5}$")
CLASS_ID_RE = re.compile(r"^C\d{6,}$")
SERIES_ID_RE = re.compile(r"^S\d{6,}$")
IDENTITY_CUE_RE = re.compile(
    r"(?i)ticker|symbol|nasdaq|nyse|cboe|cusip|class id|series id|"
    r"class/ticker|share class|ticker symbol"
)


def identities_from_item(item: dict | None) -> dict:
    """Tickers and series/class IDs from the v1 DB, already attached to a Names row."""
    item = item or {}
    tickers: list[str] = []
    for t in item.get("tickers") or []:
        t = (t or "").strip().upper()
        if TICKER_TOKEN_RE.fullmatch(t) and t not in tickers:
            tickers.append(t)
    class_ids: list[str] = []
    for c in list(item.get("class_contract_ids") or []) + list(item.get("class_ids") or []):
        c = (c or "").strip().upper()
        if CLASS_ID_RE.fullmatch(c) and c not in class_ids:
            class_ids.append(c)
    sid = (item.get("series_id") or "").strip().upper()
    if not SERIES_ID_RE.fullmatch(sid):
        sid = ""
    return {"tickers": tickers, "class_ids": class_ids, "series_id": sid}


def _identity_context_ok(hay: str, start: int, end: int) -> bool:
    """Accept a ticker or SEC id when it sits in a heading or class table, not a random mention."""
    win = hay[max(0, start - 120):min(len(hay), end + 120)]
    if IDENTITY_CUE_RE.search(win):
        return True
    return is_heading_follow(hay, end)


def identity_positions(hay: str, identities: dict | None) -> list[int]:
    """Locations of this fund's ticker or series/class IDs in headings or class tables."""
    if not identities:
        return []
    pos: list[int] = []
    sid = identities.get("series_id") or ""
    if sid:
        for s, e in find_spans(hay, sid):
            if _identity_context_ok(hay, s, e):
                pos.append(s)
    for cid in identities.get("class_ids") or []:
        for s, e in find_spans(hay, cid):
            if _identity_context_ok(hay, s, e):
                pos.append(s)
    for tkr in identities.get("tickers") or []:
        pat = re.compile(rf"(?i)(?<![A-Za-z0-9]){re.escape(tkr)}(?![A-Za-z0-9])")
        for m in pat.finditer(hay):
            if _identity_context_ok(hay, m.start(), m.end()):
                pos.append(m.start())
    return sorted(set(pos))


def generic_heading_positions(hay: str, self_names: list[str]) -> list[tuple[int, str]]:
    self_keys = {n.casefold() for n in _clean_names(self_names)}
    out = []
    for m in GENERIC_HEADING_RE.finditer(hay):
        title = norm_space(m.group(1))
        if len(title) < 8 or GENERIC_HEADING_SKIP_RE.search(title):
            continue
        nt = normalize_name(title)
        if nt and any(
            nt == normalize_name(n) or normalize_name(n) in nt or nt in normalize_name(n)
            for n in self_keys
        ):
            continue
        if title.casefold() in self_keys or any(title.casefold() in n or n in title.casefold() for n in self_keys):
            continue
        out.append((m.start(), title))
    return out


def _identity_in_own_section(
    hay: str,
    pos: int,
    self_names: list[str],
    other_names: list[str],
    self_span_starts: list[int] | None = None,
    other_span_starts: list[int] | None = None,
) -> bool:
    """True when a ticker/ID hit is in this fund's own heading or class table.

    A ticker in a neighbor fund's table, or a cover/exhibit mention, is rejected
    so it cannot open a section that then grabs another fund's 80% passage.
    """
    if _is_cover_or_toc_heading(hay, pos, pos + 1):
        return False
    # Name of this fund nearby (heading or table caption).
    window = hay[max(0, pos - 240):min(len(hay), pos + 160)]
    if any(find_name_spans(window, n) for n in _clean_names(self_names)):
        return True
    # Nearest preceding fund heading must be self, not a sibling.
    if self_span_starts is None:
        self_span_starts = []
        for n in _clean_names(self_names):
            self_span_starts.extend(s for s, _e in find_name_spans(hay, n))
    if other_span_starts is None:
        other_span_starts = []
        for n in _clean_names(other_names):
            other_span_starts.extend(s for s, _e in find_name_spans(hay, n))
    prev_self = max((s for s in self_span_starts if s <= pos), default=-1)
    prev_other = max((s for s in other_span_starts if s <= pos), default=-1)
    return prev_self > prev_other and prev_self >= 0


def section_bounds(
    hay: str,
    self_names: list[str],
    other_names: list[str],
    identities: dict | None = None,
) -> list[tuple[int, int]]:
    """[start, end) ranges after this fund's heading and before the next fund's heading.

    The heading may be the fund name or, when a name heading is missing, a
    class-table / ticker / series-or-class-ID cue from the v1 DB.
    """
    self_heads = heading_positions(hay, self_names, require_cue=True)
    if not self_heads:
        # Uncued mentions, still skipping cover/TOC and exhibit hits.
        self_heads = heading_positions(hay, self_names, require_cue=False)
    _self_span_starts = []
    for n in _clean_names(self_names):
        _self_span_starts.extend(s for s, _e in find_name_spans(hay, n))
    _other_span_starts = []
    for n in _clean_names(other_names):
        _other_span_starts.extend(s for s, _e in find_name_spans(hay, n))
    id_pos = [
        p for p in identity_positions(hay, identities)
        if _identity_in_own_section(
            hay, p, self_names, other_names,
            self_span_starts=_self_span_starts,
            other_span_starts=_other_span_starts,
        )
    ]
    # A ticker or class-ID line can start the section when it sits in this
    # fund's own heading or ticker table, not a neighbor's table.
    for p in id_pos:
        if not any(abs(p - h) < 80 for h in self_heads):
            self_heads.append(p)
    self_heads = sorted(set(self_heads))
    if not self_heads:
        return []
    other_heads = heading_positions(hay, other_names, require_cue=True)
    other_heads.extend(
        p for p, title in generic_heading_positions(hay, self_names)
        if not _is_formerly_parenthetical(hay, p)
        and is_heading_follow(hay, p + len(title or ""))
    )
    other_heads = sorted(set(other_heads))
    if id_pos and self_heads:
        confirmed = []
        for i, start in enumerate(self_heads):
            nxt_self = self_heads[i + 1] if i + 1 < len(self_heads) else len(hay)
            nxt_other = min((p for p in other_heads if p > start), default=len(hay))
            end = min(nxt_self if nxt_self > start else len(hay), nxt_other)
            if any(start <= p < end for p in id_pos):
                confirmed.append(start)
        # Keep name headings that already carry a section cue; only drop an
        # unconfirmed head when it has no cue and a later identity-confirmed
        # head exists (typical TOC / running-header miss).
        if confirmed:
            cued = set(heading_positions(hay, self_names, require_cue=True))
            kept = []
            for h in self_heads:
                # Keep a cued name heading, or a start confirmed by this fund's
                # ticker / class ID. Cover/TOC hits are already excluded by
                # heading_positions, so a cued head is the fund's own summary.
                if h in confirmed or h in cued:
                    kept.append(h)
            if kept:
                self_heads = kept
    # A restated title a few lines later is not a new section.
    merged_heads = []
    for h in self_heads:
        if merged_heads and h - merged_heads[-1] < 400:
            continue
        merged_heads.append(h)
    self_heads = merged_heads
    bounds = []
    for i, start in enumerate(self_heads):
        nxt_self = self_heads[i + 1] if i + 1 < len(self_heads) else len(hay)
        nxt_other = min((p for p in other_heads if p > start), default=len(hay))
        end = min(nxt_self if nxt_self > start else len(hay), nxt_other)
        # Do not let a same-fund mention that is not a heading shrink the section;
        # nxt_self may be a TOC repeat. Prefer next other-fund heading when it is
        # later than a close self mention only if the self mention looks like a heading.
        # Already using heading_positions for self_heads when cues exist.
        if end <= start:
            end = nxt_other
        bounds.append((start, max(start, end)))
    # Merge overlapping / adjacent sections.
    bounds.sort()
    merged = []
    for s, e in bounds:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


def in_sections(pos: int, bounds: list[tuple[int, int]]) -> bool:
    return any(s <= pos < e for s, e in bounds)


def sentence_at(hay: str, pos: int) -> tuple[int, int]:
    """Expand a position (e.g. an '80%' match) to a sentence span."""
    sents = sentence_spans(hay)
    if not sents:
        return pos, min(len(hay), pos + 1)
    i = nearest_sentence_index(sents, pos)
    return sents[i][0], sents[i][1]


def discover_policy_spans(hay: str, start: int, end: int) -> list[tuple[int, int]]:
    region = hay[start:end]
    spans = []
    for m in POLICY_ASSET_RE.finditer(region):
        abs_pos = start + m.start()
        s, e = sentence_at(hay, abs_pos)
        # Keep the sentence inside or touching the section.
        if e <= start or s >= end:
            continue
        spans.append((max(s, start), min(e, end)))
    # Dedup
    uniq = []
    seen = set()
    for s, e in spans:
        if (s, e) not in seen:
            seen.add((s, e))
            uniq.append((s, e))
    return uniq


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


def pick_section_target(
    hay: str,
    policy: str,
    self_names: list[str],
    other_names: list[str],
    other_funds: int,
    blocks: list[tuple[int, int]] | None = None,
    identities: dict | None = None,
) -> tuple[tuple[int, int] | None, int, str | None]:
    """Return (target_span, stored_policy_match_count, reason_if_none)."""
    stored = find_spans(hay, policy)
    match_count = len(stored)
    bounds = section_bounds(hay, self_names, other_names, identities=identities)

    def _not_restrictions(span: tuple[int, int]) -> bool:
        return not _is_restrictions_span(hay, span[0], span[1])

    in_section_stored = [
        (s, e) for s, e in stored if bounds and in_sections(s, bounds) and _not_restrictions((s, e))
    ]
    if in_section_stored:
        # Prefer the earliest in-section summary occurrence, not a later 35d-1.
        return snap_to_policy_sentence(hay, in_section_stored[0], blocks=blocks), match_count, None

    if bounds:
        discovered = []
        for s, e in bounds:
            discovered.extend(
                sp for sp in discover_policy_spans(hay, s, e) if _not_restrictions(sp)
            )
        if discovered:
            return snap_to_policy_sentence(hay, discovered[0], blocks=blocks), match_count, None
        # Bounds exist but this fund's section has no usable 80% policy
        # (a fund of funds, or a summary that does not use 80% language).
        return None, match_count, REASON_NO_80PCT_POLICY

    def _in_sibling_section(span: tuple[int, int]) -> bool:
        if not other_names:
            return False
        sib_heads = heading_positions(hay, other_names, require_cue=True)
        self_heads = heading_positions(hay, self_names, require_cue=False)
        s = span[0]
        prev_sib = [p for p in sib_heads if p <= s]
        if not prev_sib:
            return False
        prev_self = [p for p in self_heads if p <= s]
        return not prev_self or prev_sib[-1] > prev_self[-1]

    # Do not fall back to a document-wide unique stored sentence that sits
    # outside this fund's section (that is how a fund of funds stole a
    # sibling's 80% policy). no_80pct_policy is the correct miss reason.

    if bounds and (other_funds > 0 or other_names) and not stored:
        if not heading_positions(hay, self_names, require_cue=False):
            return None, match_count, "fund heading not found; cannot bind the policy to this fund's section in a multi-fund filing"
        return (
            None,
            match_count,
            REASON_NO_80PCT_POLICY,
        )

    # No section bounds. For a single-fund filing, use the stored sentence or a discovery fallback.
    if other_funds <= 0 and not other_names:
        # Only use a document-wide hit if this fund's heading precedes it.
        self_heads = heading_positions(hay, self_names, require_cue=False)
        if self_heads and stored:
            later = [(s, e) for s, e in stored if s >= self_heads[0]]
            if later:
                return snap_to_policy_sentence(hay, later[0], blocks=blocks), match_count, None
            return None, match_count, REASON_NO_80PCT_POLICY
        if self_heads:
            discovered = discover_policy_spans(hay, self_heads[0], len(hay))
            if discovered:
                return snap_to_policy_sentence(hay, discovered[0], blocks=blocks), match_count, None
            return None, match_count, REASON_NO_80PCT_POLICY
        # No heading and no section: do not steal another fund's unique 80%.
        return None, match_count, REASON_NO_80PCT_POLICY

    # Multi-fund but no heading for this fund.
    # Keep the old close-name heuristic as a last resort.
    target = pick_occurrence(stored, hay, self_names, other_funds)
    if target:
        return snap_to_policy_sentence(hay, target, blocks=blocks), match_count, None
    if not heading_positions(hay, self_names, require_cue=False) and not find_spans(hay, (self_names or [""])[0] if self_names else ""):
        return None, match_count, "fund heading not found; cannot bind the policy to this fund's section in a multi-fund filing"
    if stored:
        return (
            None,
            match_count,
            "policy occurrences lie outside this fund's section (after its heading and before the next fund heading)",
        )
    return None, match_count, REASON_NO_80PCT_POLICY



def is_turnover_term(text: str) -> bool:
    return bool(TURNOVER_RE.search(text or ""))


def is_weak_start_term(text: str) -> bool:
    """Reject starts Chrome will not uniquely land: too short, turnover residue, boilerplate."""
    t = (text or "").strip()
    if len(t) < MIN_START_CHARS or len(t.split()) < MIN_START_WORDS:
        return True
    if is_turnover_term(t) or BOILERPLATE_START_RE.search(t):
        return True
    return False


def is_distinctive_unique_start(
    hay: str,
    text: str,
    blocks: list[tuple[int, int]] | None = None,
) -> bool:
    """True when `text` is safe to use as a unique start in this document.

    Unique fee amounts such as '0.05%' or '1.68%' are allowed even though
    is_weak_start_term would reject them as a single short token. A
    repeating label is not distinctive.
    """
    t = (text or "").strip()
    if not t or is_turnover_term(t) or BOILERPLATE_START_RE.search(t):
        return False
    if count_directive_matches(hay, t, blocks=blocks) != 1:
        return False
    if not is_weak_start_term(t):
        return True
    return bool(re.search(r"\d", t) and len(t) >= 4)


def snap_to_policy_sentence(
    hay: str,
    span: tuple[int, int],
    blocks: list[tuple[int, int]] | None = None,
) -> tuple[int, int]:
    """Move a stored/discovered span so it starts at the 80% policy sentence, not turnover residue.

    If the sentence begins in a prior heading block (e.g. "Principal Investment
    Strategies" then the 80% paragraph), start at the block that contains the 80%.
    """
    s, e = span
    if e <= s:
        return span
    m = POLICY_ASSET_RE.search(hay[s:min(e + 400, len(hay))])
    if not m:
        return span
    pos = s + m.start()
    ss, se = sentence_at(hay, pos)
    box = block_containing(blocks, pos)
    if box and box[0] > ss:
        ss = box[0]
        se = max(se, min(box[1], e if e > pos else box[1]))
    if is_turnover_term(hay[ss:min(ss + 80, se)]):
        ss, se = sentence_at(hay, pos)
        if box and box[0] > ss:
            ss = box[0]
    return ss, se


def _clip_to_block(hay: str, start: int, end: int, blocks: list[tuple[int, int]] | None) -> str:
    """Return hay[start:end] clipped to the block that contains start."""
    box = block_containing(blocks, start)
    limit = min(end, box[1] if box else end, start + MAX_START)
    raw = hay[start:limit]
    return (trim_end_to_boundary(hay, start, raw) or raw).strip()


def block_heading_positions(
    hay: str,
    names: list[str],
    blocks: list[tuple[int, int]] | None,
) -> list[int]:
    """Fund name at the start of a visible block (e.g. an <h1>), even if a TOC heuristic skipped it."""
    pos = []
    for name in _clean_names(names):
        for s, _e in find_spans(hay, name):
            box = block_containing(blocks, s)
            if box and not hay[box[0]:s].strip():
                pos.append(s)
    return sorted(set(pos))


def heading_start_term(
    hay: str,
    heading_pos: int,
    self_names: list[str],
    blocks: list[tuple[int, int]] | None,
) -> str | None:
    """A one-block start term at the fund heading (the fund name, or the heading line)."""
    box = block_containing(blocks, heading_pos)
    block_end = box[1] if box else min(len(hay), heading_pos + MAX_START)
    for name in _clean_names(self_names):
        end = heading_pos + len(name)
        if end <= len(hay) and hay[heading_pos:end].casefold() == name.casefold():
            if term_in_one_block(blocks, heading_pos, end) and not is_weak_start_term(hay[heading_pos:end]):
                return hay[heading_pos:end]
    slice_ = hay[heading_pos:min(block_end, heading_pos + MAX_START)]
    if not slice_.strip():
        return None
    # Drop a trailing exchange listing; en-dashes in "(NYSE Arca, Inc. – FECM)" often miss in Chrome.
    slice_ = re.sub(
        r"\s*\((?:NYSE|Nasdaq|Cboe|Arca)[^)]*\)\s*$",
        "",
        slice_.strip(),
        flags=re.I,
    ) or slice_
    words = slice_.split()
    # Prefer a short heading (up to 16 words) that stays in this block; never a 1-letter start.
    for i in range(min(len(words), 16), 1, -1):
        cand = " ".join(words[:i])
        clipped = trim_end_to_boundary(hay, heading_pos, cand) or cand
        if (
            clipped
            and not is_weak_start_term(clipped)
            and term_in_one_block(blocks, heading_pos, heading_pos + len(clipped))
        ):
            return clipped
    return None


def policy_end_term(
    hay: str,
    ts: int,
    te: int,
    blocks: list[tuple[int, int]] | None,
) -> str | None:
    """An 80%-policy end term in one block. Do not use a unique_prefix of hay[ts:]
    only — that can yield a generic heading like "Principal Investment Strategies"
    that is common earlier in the filing and makes heading ranges non-unique.
    """
    region_end = min(len(hay), max(te, ts) + 400)
    m = POLICY_ASSET_RE.search(hay[ts:region_end])
    pos = ts + m.start() if m else ts
    box = block_containing(blocks, pos) or block_containing(blocks, ts)
    start = box[0] if box else pos
    # Prefer the 80% block, even if ts still sits on a prior heading line.
    if box and pos >= box[0]:
        start = box[0]
    limit = min(box[1] if box else te, start + MAX_START)
    slice_ = hay[start:limit]
    if not slice_.strip():
        return None
    words = slice_.split()
    # Prefer a term that includes "80%", long enough to be the policy, one block.
    for n in range(min(16, len(words)), 5, -1):
        cand = " ".join(words[:n])
        cand = trim_end_to_boundary(hay, start, cand) or cand
        if "80%" in cand and term_in_one_block(blocks, start, start + len(cand)):
            return cand
    cand = " ".join(words[:12]) if words else slice_
    cand = trim_end_to_boundary(hay, start, cand) or cand
    if cand and term_in_one_block(blocks, start, start + len(cand)):
        return cand
    return _clip_to_block(hay, start, limit, blocks) or None


def range_from_section_heading(
    hay: str,
    target: tuple[int, int],
    self_names: list[str],
    other_names: list[str],
    match_count: int,
    blocks: list[tuple[int, int]] | None,
    identities: dict | None = None,
) -> dict | None:
    """Range from the fund's own heading (one block) to the 80% sentence (one block)."""
    ts, te = target
    bounds = section_bounds(hay, self_names, other_names, identities=identities)
    sec = next(((s, e) for s, e in bounds if s <= ts < e), None)
    heading_pos = None
    if sec:
        heading_pos = sec[0]
    heads = (
        heading_positions(hay, self_names, require_cue=True)
        or heading_positions(hay, self_names, require_cue=False)
        or block_heading_positions(hay, self_names, blocks)
    )
    before = [h for h in heads if h <= ts]
    # Prefer a block heading immediately before the policy if section bounds missed it.
    if before:
        if heading_pos is None or heading_pos >= ts or before[-1] > heading_pos:
            heading_pos = before[-1]
    if heading_pos is None or heading_pos >= ts:
        # Heading must start before the policy so the range lands in this section.
        return None
    start_term = heading_start_term(hay, heading_pos, self_names, blocks)
    end_term = policy_end_term(hay, ts, te, blocks)
    if not start_term or not end_term or is_weak_start_term(start_term):
        return None
    if not term_in_one_block(blocks, heading_pos, heading_pos + len(start_term)):
        return None
    hits = fragment_matches(hay, start_term, end=end_term, blocks=blocks)
    if len(hits) != 1:
        # Try a longer heading line if the bare name is too common.
        box = block_containing(blocks, heading_pos)
        if box:
            longer = _clip_to_block(hay, heading_pos, min(box[1], heading_pos + MAX_START), blocks)
            if longer and longer != start_term and not is_turnover_term(longer):
                hits = fragment_matches(hay, longer, end=end_term, blocks=blocks)
                if len(hits) == 1:
                    start_term = longer
    if len(hits) != 1:
        return None
    # The range must land at this heading (or at least in the same section after it).
    if hits[0][0] < heading_pos:
        return None
    return {
        "anchor_type": "range",
        "start": start_term,
        "end": end_term,
        "prefix": None,
        "suffix": None,
        "anchor": build_fragment(start_term, end_term),
        "match_count": match_count,
        "reason": None,
    }



def range_from_identity(
    hay: str,
    target: tuple[int, int],
    self_names: list[str],
    other_names: list[str],
    match_count: int,
    blocks: list[tuple[int, int]] | None,
    identities: dict | None,
) -> dict | None:
    """Range from a unique in-section ticker or series/class-ID line to the 80% policy."""
    if not identities:
        return None
    ts, te = target
    bounds = section_bounds(hay, self_names, other_names, identities=identities)
    sec = next(((s, e) for s, e in bounds if s <= ts < e), None)
    start_at = sec[0] if sec else None
    if start_at is None:
        heads = heading_positions(hay, self_names, require_cue=True) or heading_positions(hay, self_names, require_cue=False)
        before = [h for h in heads if h <= ts]
        start_at = before[-1] if before else None
    if start_at is None:
        return None
    end_term = policy_end_term(hay, ts, te, blocks)
    if not end_term:
        return None
    id_pos = [p for p in identity_positions(hay, identities) if start_at <= p < ts]
    for p in id_pos[:24]:
        box = block_containing(blocks, p)
        b0 = max(box[0] if box else p, start_at)
        b1 = box[1] if box else min(len(hay), p + 40)
        cand = _clip_to_block(hay, b0, b1, blocks)
        if not cand or is_weak_start_term(cand):
            # Prefer a short "Ticker Symbol: ABCD" style term in this block.
            words = hay[b0:b1].split()
            cand = None
            for n in (4, 5, 6, 8, 10):
                if n > len(words):
                    break
                gram = " ".join(words[:n])
                gram = trim_end_to_boundary(hay, b0, gram) or gram
                if gram and not is_weak_start_term(gram) and term_in_one_block(blocks, b0, b0 + len(gram)):
                    cand = gram
                    break
        if not cand or is_weak_start_term(cand):
            continue
        if cand.casefold() in end_term.casefold() or end_term.casefold() in cand.casefold():
            continue
        hits = fragment_matches(hay, cand, end=end_term, blocks=blocks)
        if len(hits) == 1 and hits[0][0] >= start_at:
            return {
                "anchor_type": "range",
                "start": cand,
                "end": end_term,
                "prefix": None,
                "suffix": None,
                "anchor": build_fragment(cand, end_term),
                "match_count": match_count,
                "reason": None,
            }
    return None


def range_from_section_lead(
    hay: str,
    target: tuple[int, int],
    self_names: list[str],
    other_names: list[str],
    match_count: int,
    blocks: list[tuple[int, int]] | None,
    identities: dict | None = None,
) -> dict | None:
    """Range from a non-turnover sentence in this fund's section to the 80% sentence.

    Unlike unique_start_or_range, this is not capped at MAX_RANGE_WINDOW, so a
    lead sentence after the heading can still pin a policy that follows a long fee table.
    """
    ts, te = target
    bounds = section_bounds(hay, self_names, other_names, identities=identities)
    sec = next(((s, e) for s, e in bounds if s <= ts < e), None)
    heads = (
        heading_positions(hay, self_names, require_cue=True)
        or heading_positions(hay, self_names, require_cue=False)
        or block_heading_positions(hay, self_names, blocks)
    )
    for p in identity_positions(hay, identities):
        if p not in heads:
            heads.append(p)
    heads = sorted(set(heads))
    before = [h for h in heads if h <= ts]
    start_at = before[-1] if before else (sec[0] if sec else None)
    if start_at is None:
        return None
    end_term = policy_end_term(hay, ts, te, blocks)
    if not end_term:
        return None

    def _is_fee_or_share_boilerplate(start_term: str) -> bool:
        low = start_term.casefold()
        needles = (
            "class/ticker",
            "fees and expenses",
            "this table describes the fees",
            "important additional information",
            "annual fund operating expenses",
            "contingent deferred sales charge",
            "shareholder fees",
            "example this example",
        )
        return any(n in low for n in needles)

    def _emit(start_term: str) -> dict | None:
        if not start_term or is_weak_start_term(start_term):
            return None
        if start_term.casefold() in end_term.casefold() or end_term.casefold() in start_term.casefold():
            return None
        hits = fragment_matches(hay, start_term, end=end_term, blocks=blocks)
        if len(hits) == 1 and hits[0][0] >= start_at:
            return {
                "anchor_type": "range",
                "start": start_term,
                "end": end_term,
                "prefix": None,
                "suffix": None,
                "anchor": build_fragment(start_term, end_term),
                "match_count": match_count,
                "reason": None,
            }
        return None

    # Walk visible blocks in the fund section, not sentence starts. A sentence
    # often begins before the heading ("PROSPECTUS 7 FUND NAME The Fund’s
    # investment objective is…") and would be skipped if we required s >= heading.
    # Prefer an objective / policy-adjacent unique start over fee-table or
    # share-class boilerplate; fall back to those only if nothing better pins.
    preferred = None
    fallback = None

    def _consider(start_term: str) -> None:
        nonlocal preferred, fallback
        rec = _emit(start_term)
        if not rec:
            return
        if preferred is None and not _is_fee_or_share_boilerplate(start_term):
            preferred = rec
        elif fallback is None:
            fallback = rec

    # Only the first blocks after the heading (objective / summary) and the
    # last blocks just before the 80% policy. Walking every intervening fee or
    # statutory block on a 1MB single-fund filing makes fragment_matches too
    # expensive and is also a worse pin.
    in_section = [
        box for box in (blocks or [])
        if box[1] > start_at and box[0] < ts
    ]
    head_n, tail_n = 40, 25
    if len(in_section) <= head_n + tail_n:
        candidates = in_section
    else:
        seen: set[tuple[int, int]] = set()
        candidates = []
        for box in in_section[:head_n] + in_section[-tail_n:]:
            if box not in seen:
                seen.add(box)
                candidates.append(box)

    for box in candidates:
        if preferred:
            break
        b0 = max(box[0], start_at)
        cand = _clip_to_block(hay, b0, box[1], blocks)
        _consider(cand)
        if preferred:
            break
        words = hay[b0:box[1]].split()
        for n in (8, 10, 12, 16):
            if n > len(words):
                break
            gram = " ".join(words[:n])
            gram = trim_end_to_boundary(hay, b0, gram) or gram
            _consider(gram)
            if preferred:
                break
    return preferred or fallback


def refine_generic_unique_start(
    hay: str,
    rec: dict,
    target: tuple[int, int],
    blocks: list[tuple[int, int]] | None,
) -> dict:
    """Pin a short or generic unique_start with an in-block prefix/suffix."""
    if rec.get("anchor_type") != "unique_start":
        return rec
    start = rec.get("start") or ""
    if not GENERIC_START_RE.search(start):
        return rec
    pinned = pin_with_context(hay, target, rec.get("match_count") or 1, blocks=blocks)
    # Keep a context pin only when it still lands on the same start.
    if pinned.get("anchor_type") == "context" and (pinned.get("prefix") or pinned.get("suffix")):
        if (pinned.get("start") or "").casefold().startswith(start[:24].casefold()) or pinned.get("start") == start:
            return pinned
        return pinned
    # Lengthen a generic unique_start so Chrome does not hit an earlier look-alike.
    ts, te = target
    box = block_containing(blocks, ts)
    limit = min(te, box[1] if box else te)
    longer = (trim_end_to_boundary(hay, ts, hay[ts:limit]) or hay[ts:limit]).strip()
    if longer and len(longer) > len(start) and not is_weak_start_term(longer) and unique_in(hay, longer) and term_in_one_block(blocks, ts, ts + len(longer)):
        rec = dict(rec)
        rec["start"] = longer
        rec["anchor"] = build_fragment(longer)
        return rec
    return rec


def unique_start_or_range(hay: str, policy: str, target: tuple[int, int], match_count: int, blocks: list[tuple[int, int]] | None = None) -> dict:
    """unique start, then an EDV-style range from a unique nearby sentence, else labeled.

    Each emitted term stays inside one block. A target that spans table cells
    or line-divs becomes a range (first-block label, then a later-block end).
    A range start that repeats in the document must be pinned with a
    same-block prefix (at most MAX_CONTEXT_WORDS / MAX_CONTEXT_CHARS) or
    replaced by a unique start; a bare non-unique start is not emitted.
    """
    ts, te = target
    first = block_containing(blocks, ts)
    last = block_containing(blocks, te - 1) if te > ts else first
    start_limit = min(te, first[1]) if first else te
    policy_slice = hay[ts:te]
    first_slice = hay[ts:start_limit]
    start = unique_prefix(hay, first_slice, blocks=blocks)
    if start:
        start = trim_end_to_boundary(hay, ts, start)
        if (
            start
            and not is_weak_start_term(start)
            and count_directive_matches(hay, start, blocks=blocks) == 1
            and at_word_boundary(hay, ts)
            and term_in_one_block(blocks, ts, ts + len(start))
        ):
            rec = {
                "anchor_type": "unique_start",
                "start": start,
                "end": None,
                "prefix": None,
                "suffix": None,
                "anchor": build_fragment(start),
                "match_count": match_count,
                "reason": None,
            }
            return annotate_intended(rec, hay, blocks, target)

    def _same_block_prefix(n: int, pos: int) -> str | None:
        box = block_containing(blocks, pos)
        before = hay[box[0]:pos] if box and pos > box[0] else hay[:pos]
        words = before.split()
        if n <= 0 or not words:
            return None
        words = words[-n:]
        text = " ".join(words)
        while words and len(text) > MAX_CONTEXT_CHARS:
            words = words[1:]
            text = " ".join(words)
        if not text:
            return None
        # Prefix must sit in the same block as the start term.
        if box and not _immediate_prefix_ok(hay.lower(), pos, text):
            return None
        return text

    def emit_range(start_term: str, end_term: str | None, prefix: str | None = None) -> dict | None:
        if not start_term or not end_term:
            return None
        start_term = start_term.strip()
        end_term = end_term.strip()
        if not start_term or not end_term:
            return None
        if is_weak_start_term(start_term):
            return None
        # A range whose end is already inside the start wraps two policy
        # copies (first 80% sentence, then the next) and lands on the wrong fund.
        sl, el = start_term.casefold(), end_term.casefold()
        if sl.startswith(el) or el in sl:
            return None
        start_n = count_directive_matches(hay, start_term, blocks=blocks)
        if start_n != 1 and not prefix:
            # Try a same-block prefix of at most 8 words / 160 chars.
            box = block_containing(blocks, ts)
            before = (hay[box[0]:ts] if box and ts > box[0] else "")
            max_p = min(len(before.split()), MAX_CONTEXT_WORDS)
            for n in range(1, max_p + 1):
                cand = _same_block_prefix(n, ts)
                if not cand:
                    continue
                rec = emit_range(start_term, end_term, prefix=cand)
                if rec:
                    return rec
            return None
        hits = fragment_matches(hay, start_term, end=end_term, prefix=prefix, blocks=blocks)
        if len(hits) != 1:
            return None
        hs, he = hits[0]
        if hs != ts and not (hs <= ts < he):
            return None
        rec = {
            "anchor_type": "range",
            "start": start_term,
            "end": end_term,
            "prefix": prefix,
            "suffix": None,
            "anchor": build_fragment(start_term, end_term, prefix=prefix),
            "match_count": match_count,
            "reason": None,
        }
        return annotate_intended(rec, hay, blocks, target)

    if last:
        end_slice = hay[max(ts, last[0]):min(te, last[1])]
        end_pos = max(ts, last[0])
    else:
        end_slice = policy_slice
        end_pos = ts
    end_token = unique_prefix(hay[end_pos:], end_slice, blocks=None) or " ".join(end_slice.split()[-12:] or policy_slice.split()[:12])
    # unique_prefix on a slice would mis-count document-wide uniqueness; take a
    # boundary-trimmed end token and rely on emit_range's full-document check.
    if end_token:
        end_token = trim_end_to_boundary(hay, end_pos, end_token) or end_token
        if blocks and not term_in_one_block(blocks, end_pos, end_pos + len(end_token)):
            end_token = trim_end_to_boundary(hay, end_pos, end_slice) or end_slice

    # When the target crosses cells (a fee-table label + amount), a unique
    # amount in the last cell is a valid exact-spot start. Do not use this
    # for a single-block policy sentence, where a heading-to-policy range
    # is preferred.
    if (
        first and last and first != last
        and end_token
        and is_distinctive_unique_start(hay, end_token, blocks=blocks)
    ):
        rec = {
            "anchor_type": "unique_start",
            "start": end_token,
            "end": None,
            "prefix": None,
            "suffix": None,
            "anchor": build_fragment(end_token),
            "match_count": match_count,
            "reason": None,
        }
        return annotate_intended(rec, hay, blocks, target)

    if first and last and first != last and end_token:
        label = trim_end_to_boundary(hay, ts, first_slice) or first_slice
        rec = emit_range(label, end_token)
        if rec:
            return rec
        # The start term may fill its block (no same-block prefix) and still
        # form a unique range with the end term that opens at this target.
        # Prefer that over a previous table row, which would leave the line.
        if label and end_token:
            start_term = label.strip()
            end_term = end_token.strip()
            # Only stay on a repeating first-block label when that label is the
            # waiver line itself. Fee-table Totals should still fall back to a
            # unique previous cell (e.g. Other Expenses) as the range start.
            if (
                start_term and end_term and not is_weak_start_term(start_term)
                and re.search(r"waiver|reimbursement", start_term, re.I)
            ):
                sl, el = start_term.casefold(), end_term.casefold()
                if not (sl.startswith(el) or el in sl):
                    hits = fragment_matches(hay, start_term, end=end_term, blocks=blocks)
                    if len(hits) == 1 and hits[0][0] == ts:
                        rec = {
                            "anchor_type": "range",
                            "start": start_term,
                            "end": end_term,
                            "prefix": None,
                            "suffix": None,
                            "anchor": build_fragment(start_term, end_term),
                            "match_count": match_count,
                            "reason": None,
                        }
                        return annotate_intended(rec, hay, blocks, target)
        # A repeating table-cell label often fills its block, so there is no
        # same-block prefix. Fall back to a unique previous block (a fund
        # heading, a distinctive line) as the range start.
        if blocks:
            for bs, be in reversed(blocks):
                if be > ts:
                    continue
                if ts - bs > MAX_RANGE_WINDOW:
                    break
                cand = trim_end_to_boundary(hay, bs, hay[bs:be].strip()) or hay[bs:be].strip()
                if not cand or not is_distinctive_unique_start(hay, cand, blocks=blocks):
                    continue
                rec = emit_range(cand, end_token)
                if rec:
                    return rec
        words = first_slice.split()
        for i in range(1, len(words) + 1):
            cand = " ".join(words[:i])
            if len(cand) < min(MIN_START, len(first_slice)) and i < len(words):
                continue
            rec = emit_range(cand, end_token)
            if rec:
                return rec

    sents = sentence_spans(hay)
    si = nearest_sentence_index(sents, ts)
    for back in range(1, 12):
        idx = si - back
        if idx < 0:
            break
        start_s, end_s = sents[idx][0], sents[idx][1]
        if ts - start_s > MAX_RANGE_WINDOW:
            break
        # One sentence, one block. Multi-sentence starts cross cells/divs
        # and Chrome will not match them (e.g. a turnover sentence used as start).
        cand = _clip_to_block(hay, start_s, end_s, blocks)
        if len(cand) < MIN_START or is_weak_start_term(cand):
            continue
        rec = emit_range(cand, end_token)
        if rec:
            return rec
    if si > 0:
        prev_s, prev_e, prev = sents[si - 1][0], sents[si - 1][1], sents[si - 1][2]
        if not is_turnover_term(prev):
            words = prev.split()
            for i in range(1, len(words) + 1):
                cand = " ".join(words[-i:])
                if len(cand) < MIN_START:
                    continue
                # Keep the candidate inside the previous sentence's block.
                cand = _clip_to_block(hay, max(prev_s, prev_e - len(cand) - 8), prev_e, blocks) or cand
                if is_weak_start_term(cand):
                    continue
                rec = emit_range(cand, end_token)
                if rec:
                    return rec
    before_start = max(0, ts - MAX_RANGE_WINDOW)
    before = hay[before_start:ts].strip()
    words = before.split()
    for i in range(1, len(words) + 1):
        cand = " ".join(words[-i:])
        if len(cand) < MIN_START or is_weak_start_term(cand):
            continue
        rec = emit_range(cand, end_token)
        if rec:
            return rec
    rec = {
        "anchor_type": "labeled",
        "start": None,
        "end": None,
        "prefix": None,
        "suffix": None,
        "anchor": None,
        "match_count": match_count,
        "reason": "no unique nearby sentence",
    }
    return annotate_intended(rec, hay, blocks, target)


def _start_token(hay: str, ts: int, te: int) -> str:
    slice_ = hay[ts:te]
    words = slice_.split()
    cand = []
    for w in words:
        cand.append(w)
        text = " ".join(cand)
        if len(text) < MIN_START and w is not words[-1]:
            continue
        if len(text) > MAX_START:
            cand.pop()
            text = " ".join(cand)
            break
        if hay[ts:ts + len(text)].lower() != text.lower():
            text = hay[ts:ts + len(text)]
        text = trim_end_to_boundary(hay, ts, text)
        if text and len(text) >= min(MIN_START, te - ts) and at_word_boundary(hay, ts):
            return text
    raw = trim_end_to_boundary(hay, ts, slice_[:MAX_START])
    return raw or slice_


def _words_before(hay: str, pos: int) -> list[str]:
    return hay[:pos].split()


def _words_after(hay: str, pos: int) -> list[str]:
    return hay[pos:].split()


def pin_with_context(hay: str, target: tuple[int, int], match_count: int, blocks: list[tuple[int, int]] | None = None) -> dict:
    """Pin a non-unique passage with #:~:text=[prefix-,]start[,-suffix].

    Prefix and suffix stay in the same block as the start term (3-8 words,
    immediately before/after). Chrome will not highlight a prefix that
    crosses a div or paragraph.
    """
    ts, te = target
    box = block_containing(blocks, ts)
    te_clip = min(te, box[1]) if box else te
    start = _start_token(hay, ts, te_clip)
    if hay[ts:ts + len(start)].lower() != start.lower():
        start = hay[ts:min(te_clip, ts + max(MIN_START, min(MAX_START, te_clip - ts)))]
    if box and not term_in_one_block(blocks, ts, ts + len(start)):
        start = trim_end_to_boundary(hay, ts, hay[ts:box[1]]) or hay[ts:box[1]]
    if is_weak_start_term(start):
        return annotate_intended({
            "anchor_type": "labeled",
            "start": None,
            "end": None,
            "prefix": None,
            "suffix": None,
            "anchor": None,
            "match_count": match_count,
            "reason": "start term is too short, boilerplate, or turnover residue",
        }, hay, blocks, target)
    start_end = ts + len(start)
    if box:
        before = hay[box[0]:ts].split() if ts > box[0] else []
        after = hay[start_end:box[1]].split() if start_end < box[1] else []
    else:
        before = _words_before(hay, ts)
        after = _words_after(hay, start_end)

    def prefix_of(n: int) -> str | None:
        if n <= 0 or not before:
            return None
        words = before[-n:]
        text = " ".join(words)
        while words and len(text) > MAX_CONTEXT_CHARS:
            words = words[1:]
            text = " ".join(words)
        return text or None

    def suffix_of(n: int) -> str | None:
        if n <= 0 or not after:
            return None
        words = after[:n]
        text = " ".join(words)
        while words and len(text) > MAX_CONTEXT_CHARS:
            words = words[:-1]
            text = " ".join(words)
        return text or None

    def try_combo(prefix: str | None, suffix: str | None) -> dict | None:
        if not prefix and not suffix:
            return None
        hits = fragment_matches(hay, start, prefix=prefix, suffix=suffix, blocks=blocks)
        if len(hits) != 1:
            return None
        hs, he = hits[0]
        if hs != ts:
            return None
        return annotate_intended({
            "anchor_type": "context",
            "start": start,
            "end": None,
            "prefix": prefix,
            "suffix": suffix,
            "anchor": build_fragment(start, prefix=prefix, suffix=suffix),
            "match_count": match_count,
            "reason": None,
        }, hay, blocks, target)

    max_p = min(len(before), MAX_CONTEXT_WORDS)
    max_s = min(len(after), MAX_CONTEXT_WORDS)

    for n in range(1, max_p + 1):
        rec = try_combo(prefix_of(n), None)
        if rec:
            return rec
    for n in range(1, max_s + 1):
        rec = try_combo(None, suffix_of(n))
        if rec:
            return rec
    limit = max(max_p, max_s)
    for n in range(1, limit + 1):
        p = prefix_of(min(n, max_p)) if max_p else None
        s = suffix_of(min(n, max_s)) if max_s else None
        rec = try_combo(p, s)
        if rec:
            return rec

    return annotate_intended({
        "anchor_type": "labeled",
        "start": None,
        "end": None,
        "prefix": None,
        "suffix": None,
        "anchor": None,
        "match_count": match_count,
        "reason": (
            f"surrounding text is not unique within a short "
            f"{MAX_CONTEXT_WORDS}-word prefix or suffix window "
            f"({match_count} occurrences share the same nearby text)"
        ),
    }, hay, blocks, target)


@dataclass
class CachedDocument:
    path: str
    sha256: str
    text: str
    parse_seconds: float
    nbytes: int
    blocks: list[tuple[int, int]] = field(default_factory=list)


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
            text, blocks = visible_document(decode_bytes(raw))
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
    located = dict(located)
    if doc is not None:
        annotate_intended(located, doc.text, doc.blocks)
    return {
        "key": key,
        "anchor": located.get("anchor"),
        "match_count": located.get("match_count", 0),
        "fragment_match_count": located.get("fragment_match_count"),
        "start_match_count": located.get("start_match_count"),
        "intended_ordinal": located.get("intended_ordinal"),
        "intended_block_index": located.get("intended_block_index"),
        "intended_text": located.get("intended_text"),
        "anchor_type": located.get("anchor_type", "labeled"),
        "doc_sha256": doc.sha256 if doc else None,
        "reason": located.get("reason"),
        "start": located.get("start"),
        "end": located.get("end"),
        "prefix": located.get("prefix"),
        "suffix": located.get("suffix"),
    }


def locate_names_policy(doc: CachedDocument, item: dict) -> dict:
    """Highlight the 80% policy sentence for one Names row."""
    hay = doc.text
    policy = item.get("policy_sentence") or ""
    self_names = _clean_names([
        item.get("fund_name") or "",
        item.get("sec_list_name") or "",
        *name_strings(item.get("formerly_named")),
    ])
    other_names = _clean_names(item.get("sibling_fund_names") or [])
    # Do not treat this fund's own aliases as siblings.
    self_keys = {n.casefold() for n in self_names}
    other_names = [n for n in other_names if n.casefold() not in self_keys]
    other = item.get("other_funds_count") or 0
    identities = identities_from_item(item)
    target, match_count, miss_reason = pick_section_target(
        hay, policy, self_names, other_names, other, blocks=doc.blocks, identities=identities
    )
    if not target:
        return {
            "anchor_type": "labeled",
            "start": None,
            "end": None,
            "prefix": None,
            "suffix": None,
            "anchor": None,
            "match_count": match_count,
            "reason": miss_reason or "policy sentence not found",
        }
    rec = unique_start_or_range(hay, policy, target, match_count, blocks=doc.blocks)
    if rec["anchor_type"] == "unique_start":
        return refine_generic_unique_start(hay, rec, target, doc.blocks)
    headed = range_from_section_heading(
        hay, target, self_names, other_names, match_count, doc.blocks, identities=identities
    )
    if headed:
        return headed
    ident = range_from_identity(
        hay, target, self_names, other_names, match_count, doc.blocks, identities
    )
    if ident:
        return ident
    lead = range_from_section_lead(
        hay, target, self_names, other_names, match_count, doc.blocks, identities=identities
    )
    if lead:
        return lead
    if rec["anchor_type"] != "labeled":
        return rec
    return pin_with_context(hay, target, match_count, blocks=doc.blocks)

_PCT = re.compile(r"[\d.]+")
_TOTAL_HEAD = re.compile(r"Total Annual Fund Operating Expenses(?!\s+[Aa]fter)", re.I)
_WAIVER_HEAD = re.compile(
    r"Fee Waiver(?:s)?(?:\s+and(?:/or)?\s+(?:Reimbursement|Expense Reimbursements?))?",
    re.I,
)
_ONE_PCT = r"\(?\s*[\d.]+\s*(?:%\)|\)\s*%|%)"
_FOOTNOTE = r"(?:\s*(?:\(\d+\)|\b\d+\b(?![.\d%])))*"
_TAIL_PCTS = re.compile(rf"{_FOOTNOTE}(?P<pcts>(?:\s+{_ONE_PCT})+)")
FEE_HEAD_FOLLOW_RE = re.compile(
    r"(?is)fees and expenses|annual fund operating expenses|shareholder fees|"
    r"this table describes the fees|class/ticker|investment objective|"
    r"ticker\b|\([A-Z]{2,5}\)"
)


def _fee_self_names(item: dict) -> list[str]:
    names = [item.get("fund_name") or ""]
    names.extend(item.get("class_names") or [])
    return _clean_names(names)


def _fee_tickers(item: dict) -> list[str]:
    out, seen = [], set()
    for t in item.get("tickers") or []:
        tok = (t or "").strip().upper()
        if len(tok) < 3 or tok in seen or tok == "[NULL]":
            continue
        seen.add(tok)
        out.append(tok)
    return out


def _fee_ids(item: dict) -> list[str]:
    out, seen = [], set()
    for raw in [item.get("series_id") or "", *(item.get("class_ids") or [])]:
        tok = (raw or "").strip().upper()
        if len(tok) < 6 or tok in seen:
            continue
        seen.add(tok)
        out.append(tok)
    return out


def _ticker_positions(hay: str, tickers: list[str]) -> list[int]:
    pos = []
    for tok in tickers:
        pat = re.compile(rf"(?<![A-Za-z0-9]){re.escape(tok)}(?![A-Za-z0-9])", re.I)
        for m in pat.finditer(hay):
            pos.append(m.start())
    return sorted(set(pos))


def _id_positions(hay: str, ids: list[str]) -> list[int]:
    pos = []
    for tok in ids:
        pos.extend(s for s, _e in find_spans(hay, tok))
    return sorted(set(pos))


def _looks_like_fee_heading(hay: str, end: int) -> bool:
    return bool(FEE_HEAD_FOLLOW_RE.search(hay[end:end + 280])) or is_heading_follow(hay, end)


def fee_heading_positions(
    hay: str,
    item: dict,
    blocks: list[tuple[int, int]] | None = None,
) -> list[int]:
    """Heading starts for this fund: name, then ticker / series / class IDs."""
    self_names = _fee_self_names(item)
    pos = heading_positions(hay, self_names, require_cue=True)
    if not pos:
        pos = heading_positions(hay, self_names, require_cue=False)
    pos.extend(block_heading_positions(hay, self_names, blocks))
    # Name followed by a fee-table cue, even when the names-policy cue is absent.
    for name in self_names:
        for s, e in find_spans(hay, name):
            if _looks_like_fee_heading(hay, e) and not _is_toc_cluster(hay, e):
                pos.append(s)
    # Ticker or series/class ID next to a fee table or heading cue, or at a block start.
    for p in _ticker_positions(hay, _fee_tickers(item)) + _id_positions(hay, _fee_ids(item)):
        fol_end = p + 12
        if _looks_like_fee_heading(hay, fol_end) or is_heading_follow(hay, fol_end):
            pos.append(p)
            continue
        box = block_containing(blocks, p)
        if box and not hay[box[0]:p].strip():
            pos.append(p)
    return sorted(set(pos))


def fee_section_bounds(
    hay: str,
    item: dict,
    blocks: list[tuple[int, int]] | None = None,
) -> list[tuple[int, int]]:
    """[start, end) after this fund's heading and before the next fund heading."""
    self_names = _fee_self_names(item)
    other_names = _clean_names(item.get("sibling_fund_names") or [])
    self_heads = fee_heading_positions(hay, item, blocks)
    if not self_heads:
        return []
    other_heads = heading_positions(hay, other_names, require_cue=True)
    other_heads.extend(heading_positions(hay, other_names, require_cue=False))
    other_heads.extend(p for p, _ in generic_heading_positions(hay, self_names))
    other_heads.extend(block_heading_positions(hay, other_names, blocks))
    # Sibling fund names followed by a fee-table cue (not only a names-policy cue).
    for name in other_names:
        for s, e in find_spans(hay, name):
            if _looks_like_fee_heading(hay, e) and not _is_toc_cluster(hay, e):
                other_heads.append(s)
    # Sibling tickers / IDs that look like section starts.
    other_item = {
        "fund_name": "",
        "tickers": item.get("sibling_tickers") or [],
        "class_ids": item.get("sibling_class_ids") or [],
        "series_id": "",
    }
    for p in _ticker_positions(hay, _fee_tickers(other_item)) + _id_positions(hay, _fee_ids(other_item)):
        if _looks_like_fee_heading(hay, p + 8):
            other_heads.append(p)
    other_heads = sorted(set(other_heads))
    bounds = []
    for i, start in enumerate(self_heads):
        nxt_self = self_heads[i + 1] if i + 1 < len(self_heads) else len(hay)
        nxt_other = min((p for p in other_heads if p > start), default=len(hay))
        end = min(nxt_self if nxt_self > start else len(hay), nxt_other)
        if end <= start:
            end = nxt_other
        bounds.append((start, max(start, end)))
    bounds.sort()
    merged: list[tuple[int, int]] = []
    for s, e in bounds:
        if merged and s <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        else:
            merged.append((s, e))
    return merged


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
        short = re.sub(r"^(The)\s+", "", fund_name or "", flags=re.I).strip()
        spans = find_spans(hay, short) if short and short != fund_name else []
    if not spans:
        return (0, len(hay))
    start = spans[0][0]
    nxt = spans[1][0] if len(spans) > 1 and spans[1][0] - start > 400 else len(hay)
    return (start, min(len(hay), max(nxt, start + 12000)))


def identity_found(hay: str, item: dict) -> bool:
    if fee_heading_positions(hay, item):
        return True
    if find_spans(hay, item.get("fund_name") or ""):
        return True
    if _ticker_positions(hay, _fee_tickers(item)) or _id_positions(hay, _fee_ids(item)):
        return True
    return False


def _pick_fee_line(
    hay: str,
    head: re.Pattern,
    wanted: list[float],
    item: dict,
    blocks: list[tuple[int, int]] | None,
    kind: str,
) -> tuple[list[tuple[int, int]], tuple[int, int] | None, str | None]:
    """Pick the first matching line in this fund's own section."""
    all_spans = _line_spans(hay, head, wanted)
    other_names = _clean_names(item.get("sibling_fund_names") or [])
    other = item.get("other_funds_count") or len(other_names)
    bounds = fee_section_bounds(hay, item, blocks)
    in_sec = [(s, e) for s, e in all_spans if in_sections(s, bounds)] if bounds else []
    label = "fee table Total line" if kind == "fee_schedule" else "waiver line"
    if in_sec:
        return all_spans, in_sec[0], None
    if bounds and all_spans:
        return (
            all_spans,
            None,
            f"{label} lies outside this fund's section (after its heading and before the next fund heading)",
        )
    if not all_spans:
        return all_spans, None, f"{label} not found for this fund"
    # No section bounds. Single-fund filings can use the first matching line.
    if other <= 0 and not other_names:
        return all_spans, all_spans[0], None
    lo, hi = _fund_window(hay, item.get("fund_name") or "")
    window = [(s, e) for s, e in all_spans if lo <= s < hi]
    if window:
        return all_spans, window[0], None
    if not identity_found(hay, item):
        return (
            all_spans,
            None,
            "fund heading not found; cannot bind the fee table to this fund's section in a multi-fund filing",
        )
    return (
        all_spans,
        None,
        f"{label} lies outside this fund's section (after its heading and before the next fund heading)",
    )


def fee_end_term(
    hay: str,
    ts: int,
    te: int,
    blocks: list[tuple[int, int]] | None,
) -> str | None:
    """One-block end term for a fee-table or waiver line, preferably including a %."""
    box = block_containing(blocks, ts)
    start = ts
    if box and box[0] <= ts < box[1]:
        limit = min(box[1], max(te, ts), start + MAX_START)
    else:
        limit = min(len(hay), max(te, ts), start + MAX_START)
    slice_ = hay[start:limit]
    if not slice_.strip():
        return None
    words = slice_.split()
    for n in range(min(16, len(words)), 1, -1):
        cand = " ".join(words[:n])
        cand = trim_end_to_boundary(hay, start, cand) or cand
        if not cand or is_weak_start_term(cand):
            continue
        if term_in_one_block(blocks, start, start + len(cand)):
            if "%" in cand or n == min(16, len(words)):
                return cand
    cand = _clip_to_block(hay, start, limit, blocks)
    return cand or None


def range_from_fee_heading(
    hay: str,
    target: tuple[int, int],
    item: dict,
    match_count: int,
    blocks: list[tuple[int, int]] | None,
) -> dict | None:
    """Range from the fund's own heading (one block) to the fee/waiver line (one block)."""
    ts, te = target
    self_names = _fee_self_names(item)
    other_names = _clean_names(item.get("sibling_fund_names") or [])
    bounds = fee_section_bounds(hay, item, blocks)
    heading_pos = next((s for s, e in bounds if s <= ts < e), None)
    heads = fee_heading_positions(hay, item, blocks)
    before = [h for h in heads if h <= ts]
    if before and (heading_pos is None or heading_pos >= ts or before[-1] > heading_pos):
        heading_pos = before[-1]
    if heading_pos is None or heading_pos >= ts:
        return None
    start_term = heading_start_term(hay, heading_pos, self_names, blocks)
    # If the heading is a ticker or ID, use that short token only when a name start failed.
    if not start_term:
        box = block_containing(blocks, heading_pos)
        raw = hay[heading_pos:min((box[1] if box else heading_pos + 40), heading_pos + 40)]
        tok = (raw.split() or [""])[0].strip("()[],.")
        # Tickers and class IDs may be short (4-5 chars); allow them as a
        # range start only when the end term makes the fragment unique.
        if tok and len(tok) >= 3 and term_in_one_block(blocks, heading_pos, heading_pos + len(tok)):
            start_term = (
                tok
                if hay[heading_pos:heading_pos + len(tok)].casefold() == tok.casefold()
                else hay[heading_pos:heading_pos + len(tok)]
            )
    end_term = fee_end_term(hay, ts, te, blocks)
    if not start_term or not end_term:
        return None
    if is_weak_start_term(start_term) and len(start_term.split()) < 2 and len(start_term) < 8:
        # Allow a ticker/ID start (short) only when the range is unique.
        pass
    elif is_weak_start_term(start_term):
        return None
    if not term_in_one_block(blocks, heading_pos, heading_pos + len(start_term)):
        return None
    hits = fragment_matches(hay, start_term, end=end_term, blocks=blocks)
    if len(hits) != 1:
        box = block_containing(blocks, heading_pos)
        if box:
            longer = _clip_to_block(hay, heading_pos, min(box[1], heading_pos + MAX_START), blocks)
            if longer and longer != start_term and not is_turnover_term(longer):
                hits = fragment_matches(hay, longer, end=end_term, blocks=blocks)
                if len(hits) == 1:
                    start_term = longer
    if len(hits) != 1 or hits[0][0] < heading_pos:
        return None
    return {
        "anchor_type": "range",
        "start": start_term,
        "end": end_term,
        "prefix": None,
        "suffix": None,
        "anchor": build_fragment(start_term, end_term),
        "match_count": match_count,
        "reason": None,
    }


def pin_fee_line(
    doc: CachedDocument,
    target: tuple[int, int],
    match_count: int,
    item: dict,
) -> dict:
    hay = doc.text
    blocks = doc.blocks
    rec = unique_start_or_range(hay, hay[target[0]:target[1]], target, match_count, blocks=blocks)
    if rec["anchor_type"] == "unique_start" and not is_weak_start_term(rec.get("start") or ""):
        return refine_generic_unique_start(hay, rec, target, blocks)
    headed = range_from_fee_heading(hay, target, item, match_count, blocks)
    if headed:
        return headed
    if rec["anchor_type"] != "labeled" and not is_weak_start_term(rec.get("start") or ""):
        return rec
    pinned = pin_with_context(hay, target, match_count, blocks=blocks)
    if pinned.get("anchor_type") != "labeled" and not is_weak_start_term(pinned.get("start") or ""):
        return pinned
    if pinned.get("anchor_type") == "labeled":
        return pinned
    pinned["anchor_type"] = "labeled"
    pinned["anchor"] = None
    pinned["reason"] = pinned.get("reason") or "start term is too short or generic to use as an exact-spot highlight"
    return pinned


def _labeled(match_count: int, reason: str) -> dict:
    return {
        "anchor_type": "labeled",
        "start": None,
        "end": None,
        "prefix": None,
        "suffix": None,
        "anchor": None,
        "match_count": match_count,
        "reason": reason,
    }


def locate_fee_schedule(doc: CachedDocument, item: dict) -> dict:
    """Highlight this fund/class's own fee table, ending at its Total line."""
    hay = doc.text
    totals = [float(x) for x in (item.get("totals") or [])]
    spans, target, reason = _pick_fee_line(
        hay, _TOTAL_HEAD, totals, item, doc.blocks, "fee_schedule"
    )
    if not target:
        return _labeled(len(spans), reason or "fee table Total line not found for this fund")
    return pin_fee_line(doc, target, len(spans), item)


def locate_waiver(doc: CachedDocument, item: dict) -> dict:
    """Highlight the waiver / reimbursement line for this fund's fee table."""
    hay = doc.text
    waivers = [abs(float(x)) for x in (item.get("waivers") or [])]
    spans, target, reason = _pick_fee_line(
        hay, _WAIVER_HEAD, waivers, item, doc.blocks, "waiver"
    )
    if not target:
        return _labeled(len(spans), reason or "waiver line not found for this fund")
    return pin_fee_line(doc, target, len(spans), item)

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
