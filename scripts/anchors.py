#!/usr/bin/env python3
"""Reusable exact-spot anchors for filing links.

Each anchor is keyed by (accession, tab, data_point_id, rule_type). One filing
can yield many anchors (a fee schedule, a waiver, a Names 80% policy, a rule
row, an ETF prospectus). This module parses each cached primary document once
and records per-document parse timing.

Locators implemented now:
  - names_policy: highlight the 80% investment-policy sentence
  - fee_schedule: pin this fund/class's fee-table Total line
  - waiver: pin the waiver / reimbursement or cap line
  - etf_prospectus: exact-spot on this fund's fee table for the card link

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
import unicodedata
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import quote, unquote

LABEL = (
    "No exact-spot anchor is possible; this link opens the primary document "
    "without a highlight."
)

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
    r"(?=\s+(?:seeks\b|Investment Objective|Principal Investment|Class [A-Z]\b|\([A-Z]{2,5}\)))"
)
GENERIC_HEADING_SKIP_RE = re.compile(
    r"^(?:the|this|each|a|an|its|their|our|other|another|such|these|those)\s",
    re.I,
)

IMPLEMENTED_RULE_TYPES = frozenset({"names_policy", "fee_schedule", "waiver", "etf_prospectus"})
RESERVED_RULE_TYPES = frozenset({"rule_row"})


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


def parse_fragment(frag: str) -> dict | None:
    """Alias for parse_text_fragment; None when there is no start token."""
    parsed = parse_text_fragment(frag)
    return parsed if parsed.get("start") else None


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


def _clean_names(names: list[str]) -> list[str]:
    out = []
    seen = set()
    for name in names:
        n = norm_space(name)
        if len(n) < 5:
            continue
        key = n.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(n)
    return out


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


def heading_positions(hay: str, names: list[str], require_cue: bool = True) -> list[int]:
    pos = []
    for name in _clean_names(names):
        for s, e in find_spans(hay, name):
            if _is_toc_cluster(hay, e):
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
    for t in list(item.get("tickers") or []) + [item.get("ticker")]:
        t = (t or "").strip().upper()
        if TICKER_TOKEN_RE.fullmatch(t) and t not in tickers:
            tickers.append(t)
    class_ids: list[str] = []
    for c in list(item.get("class_contract_ids") or []) + list(item.get("class_ids") or []) + [item.get("class_id")]:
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
        if title.casefold() in self_keys or any(title.casefold() in n or n in title.casefold() for n in self_keys):
            continue
        out.append((m.start(), title))
    return out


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
        # Fall back to any mention, so a late cover page still binds a section.
        self_heads = heading_positions(hay, self_names, require_cue=False)
    id_pos = identity_positions(hay, identities)
    # A ticker or class-ID line can start the section when the fund name was missed.
    for p in id_pos:
        if not any(abs(p - h) < 80 for h in self_heads):
            self_heads.append(p)
    self_heads = sorted(set(self_heads))
    if not self_heads:
        return []
    other_heads = heading_positions(hay, other_names, require_cue=True)
    other_heads.extend(p for p, _ in generic_heading_positions(hay, self_names))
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
            cued = heading_positions(hay, self_names, require_cue=True)
            kept = []
            for h in self_heads:
                if h in confirmed or h in cued:
                    kept.append(h)
            if kept:
                self_heads = kept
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

    in_section_stored = [(s, e) for s, e in stored if in_sections(s, bounds)] if bounds else []
    if in_section_stored:
        # Prefer the earliest in-section occurrence (usually the fund summary).
        return snap_to_policy_sentence(hay, in_section_stored[0], blocks=blocks), match_count, None

    if bounds:
        discovered = []
        for s, e in bounds:
            discovered.extend(discover_policy_spans(hay, s, e))
        if discovered:
            return snap_to_policy_sentence(hay, discovered[0], blocks=blocks), match_count, None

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

    # A unique stored policy is safe to use when section bounds were cut short
    # by a false heading, unless it clearly sits in a sibling fund's section.
    if len(stored) == 1 and not _in_sibling_section(stored[0]):
        return snap_to_policy_sentence(hay, stored[0], blocks=blocks), match_count, None

    if bounds and (other_funds > 0 or other_names) and not stored:
        if not heading_positions(hay, self_names, require_cue=False):
            return None, match_count, "fund heading not found; cannot bind the policy to this fund's section in a multi-fund filing"
        return (
            None,
            match_count,
            "no 80% policy passage in the fund's own section (after its heading and before the next fund heading)",
        )

    # No section bounds. For a single-fund filing, use the stored sentence or a discovery fallback.
    if other_funds <= 0 and not other_names:
        if len(stored) >= 1:
            return snap_to_policy_sentence(hay, stored[0], blocks=blocks), match_count, None
        discovered = discover_policy_spans(hay, 0, len(hay))
        if discovered:
            return snap_to_policy_sentence(hay, discovered[0], blocks=blocks), match_count, None
        return None, match_count, "policy sentence not found"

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
    return None, match_count, "no 80% policy passage in the fund's own section (after its heading and before the next fund heading)"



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


# ---- ETF / fee-table locators (block-aware; terms stay in one box) -----------
_PCT = re.compile(r"[\d.]+")
_TOTAL_HEAD = re.compile(r"Total Annual Fund Operating Expenses(?!\s+[Aa]fter)", re.I)
_WAIVER_HEAD = re.compile(
    r"Fee Waiver(?:s)?(?:\s+and(?:/or)?\s+(?:Reimbursement|Expense Reimbursements?)|/Expense Reimbursement)",
    re.I,
)
_ONE_PCT = r"\(?\s*[\d.]+\s*(?:%\)|\)\s*%|%)"
_FOOTNOTE = r"(?:\s*(?:\(\d+\)|\d{1,2}(?![.\d%])))*"
_TAIL_PCTS = re.compile(rf"{_FOOTNOTE}(?P<pcts>(?:\s+{_ONE_PCT})+)")
_ALT_TOTAL_HEAD = re.compile(r"Total annual operating expenses(?!\s+after)", re.I)


def _fund_name_variants(name: str) -> list[str]:
    name = (name or "").strip()
    if not name:
        return []
    variants = [name]
    titled = name.title().replace("Etf", "ETF").replace("Us ", "U.S. ").replace("U.S. ", "U.S. ")
    if titled != name:
        variants.append(titled)
    if name.upper() == "U.S. SMALL CAP VALUE PORTFOLIO":
        variants.append("U.S Small Cap Value Portfolio")
    if re.search(r"\s+300\s+", name):
        variants.append(re.sub(r"\s+300\s+", " ", name, count=1))
    if re.search(r"\s+Fund$", name, re.I):
        variants.append(re.sub(r"\s+Fund$", "", name, count=1, flags=re.I))
    out, seen = [], set()
    for v in variants:
        k = v.casefold()
        if k not in seen:
            seen.add(k)
            out.append(v)
    return out


def _item_names(item: dict) -> tuple[list[str], list[str], dict]:
    self_names = _fund_name_variants(item.get("fund_name") or "")
    other = _clean_names(item.get("sibling_fund_names") or [])
    return self_names, other, identities_from_item(item)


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


def fund_section_window(hay: str, item: dict) -> tuple[int, int]:
    """Prefer a heading- and identity-scoped section; fall back to the fee-table window."""
    self_names, other, identities = _item_names(item)
    bounds = section_bounds(hay, self_names, other, identities=identities)
    if bounds:
        scored = []
        for s, e in bounds:
            body = hay[s:e].casefold()
            score = 0
            if "annual fund operating expenses" in body or "annual operating expenses" in body:
                score += 6
            if "fees and expenses" in body:
                score += 3
            if "expense limitation" in body or "fee waiver" in body:
                score += 2
            scored.append((score, s, e))
        scored.sort(key=lambda x: x[0], reverse=True)
        if scored[0][0] > 0:
            return (scored[0][1], scored[0][2])
        return (bounds[0][0], bounds[0][1])
    return _fund_window(hay, item.get("fund_name") or "")


def _pick_line(
    hay: str, head: re.Pattern, wanted: list[float], item: dict | str,
) -> tuple[list[tuple[int, int]], tuple[int, int] | None]:
    if isinstance(item, str):
        item = {"fund_name": item}
    lo, hi = fund_section_window(hay, item)
    window_spans = _line_spans(hay[lo:hi], head, wanted)
    window_spans = [(s + lo, e + lo) for s, e in window_spans]
    all_spans = _line_spans(hay, head, wanted)
    chosen = window_spans or all_spans
    target = chosen[0] if chosen else None
    return all_spans, target



def range_from_fund_heading_to_line(
    hay: str,
    target: tuple[int, int],
    item: dict,
    match_count: int,
    blocks: list[tuple[int, int]] | None,
) -> dict | None:
    """Range from this fund's heading (one block) to the target line (one block)."""
    ts, te = target
    self_names, other, identities = _item_names(item)
    bounds = section_bounds(hay, self_names, other, identities=identities)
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
    # A ticker or class-ID often sits in the same heading block as the fund
    # name; start the range at the beginning of that block so the start term
    # can be the fund name, not a mid-heading token.
    box0 = block_containing(blocks, start_at)
    if box0:
        same = [h for h in before if box0[0] <= h < box0[1]]
        if same:
            start_at = min(same[0], box0[0]) if same[0] > box0[0] else same[0]
            # Prefer the block start when the fund name begins the heading.
            if hay[box0[0]:start_at].strip() == "" or any(
                hay[box0[0]:].casefold().startswith((n or "").casefold())
                for n in self_names if n
            ):
                start_at = box0[0]
    end_term = _clip_to_block(hay, ts, te, blocks)
    if not end_term or is_weak_start_term(end_term) and len(end_term.split()) < 2:
        # Prefer a short in-block end such as "Total Annual Fund Operating Expenses 1.10%"
        box = block_containing(blocks, ts)
        end_term = trim_end_to_boundary(hay, ts, hay[ts: min(te, box[1] if box else te)]) or end_term
    if not end_term:
        return None
    box = block_containing(blocks, start_at)
    start_term = heading_start_term(hay, start_at, self_names, blocks) if box else None
    if not start_term:
        start_term = _clip_to_block(hay, start_at, (box[1] if box else start_at + 80), blocks)
    if not start_term or is_weak_start_term(start_term):
        return None
    if start_term.casefold() in end_term.casefold() or end_term.casefold() in start_term.casefold():
        return None
    hits = fragment_matches(hay, start_term, end=end_term, blocks=blocks)
    if len(hits) == 1 and hits[0][0] >= start_at - 5:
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


def unique_start_range_or_affix(
    hay: str,
    target: tuple[int, int],
    match_count: int,
    blocks: list[tuple[int, int]] | None = None,
    item: dict | None = None,
) -> dict:
    """Unique start, then an in-block or heading-scoped range, then a short prefix/suffix."""
    result = unique_start_or_range(hay, hay[target[0]:target[1]], target, match_count, blocks=blocks)
    if result.get("anchor_type") != "labeled":
        return result
    if item:
        headed = range_from_fund_heading_to_line(
            hay, target, item, match_count, blocks,
        )
        if headed:
            return headed
    pinned = pin_with_context(hay, target, match_count, blocks=blocks)
    if pinned.get("anchor_type") != "labeled":
        return pinned
    result["reason"] = result.get("reason") or "no unique start, in-block range, or affix"
    return result


def directive_unique(doc: CachedDocument, located: dict) -> dict | None:
    """Keep a constructed or reused fragment only when it uniquely matches in-block."""
    if not located or located.get("anchor_type") == "labeled" or not located.get("anchor"):
        return located
    hits = fragment_matches(doc.text, located["anchor"], blocks=doc.blocks)
    located["match_count"] = len(hits)
    located["unique"] = len(hits) == 1
    if len(hits) != 1:
        return None
    return located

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

def identity_found(hay: str, item: dict) -> bool:
    if fee_heading_positions(hay, item):
        return True
    if find_spans(hay, item.get("fund_name") or ""):
        return True
    if _ticker_positions(hay, _fee_tickers(item)) or _id_positions(hay, _fee_ids(item)):
        return True
    return False

REASON_NEIGHBOR_ROW_START = "neighbor_row_start"
REASON_NEIGHBOR_ROW_END = "neighbor_row_end"
REASON_CELL_OWNER_UNDETERMINED = "cell_owner_undetermined"
REASON_CELL_PASSAGE_NOT_FOUND = "passage_not_found"

# Common fee-table class-column / class-row labels.
_CLASS_LABEL_RE = re.compile(
    r"(?i)(?:institutional|investor|advisor|retail|service|administrator|"
    r"retirement|brokerage|wealth|premium|select|r-\d+|etf)\s+class"
    r"(?:\s+shares)?|class\s+[a-z0-9]{1,4}\b"
)


def _name_positions(hay: str, names: list[str]) -> list[tuple[int, int, str]]:
    """Word-bounded hits of each name (and its variants) in hay.

    Returns (start, end, original_name) sorted by start, then longer first.
    """
    hits: list[tuple[int, int, str]] = []
    seen: set[tuple[int, int]] = set()
    for name in names:
        for variant in _fund_name_variants(name) or [name]:
            v = (variant or "").strip()
            if len(v) < 4:
                continue
            for s, e in find_spans(hay, v):
                key = (s, e)
                if key in seen:
                    continue
                seen.add(key)
                hits.append((s, e, name))
    hits.sort(key=lambda h: (h[0], -(h[1] - h[0])))
    return hits


def _row_fund_kind(
    pos: int,
    self_hits: list[tuple[int, int, str]],
    other_hits: list[tuple[int, int, str]],
) -> str | None:
    """Nearest fund heading that begins at or before pos: 'self', 'other', or None."""
    preceding: list[tuple[int, int, str]] = []
    for s, e, _n in self_hits:
        if s <= pos:
            preceding.append((s, e, "self"))
    for s, e, _n in other_hits:
        if s <= pos:
            preceding.append((s, e, "other"))
    if not preceding:
        return None
    preceding.sort(key=lambda h: (h[0], h[1]))
    return preceding[-1][2]


def _class_label_kind(
    hay: str,
    pos: int,
    fund_pos: int | None,
    self_class_names: list[str],
) -> str | None:
    """Nearest class label on this row (after the fund heading, at or before pos).

    Returns 'self', 'other', or None if no class label sits on the row.
    """
    self_fold = {norm_space(n).casefold() for n in self_class_names if n and n.strip()}
    window_s = fund_pos if fund_pos is not None else max(0, pos - 400)
    # Read past pos so a start that IS a class label (e.g. "ETF Class – 0.17%")
    # can finish matching; only labels that begin at or before pos count.
    row = hay[window_s:min(len(hay), pos + 40)]
    last = None
    for m in _CLASS_LABEL_RE.finditer(row):
        if window_s + m.start() <= pos:
            last = m
    if last is None:
        return None
    label = norm_space(last.group(0)).casefold()
    if label in self_fold:
        return "self"
    # "ETF Class Shares" should match a self name of "ETF Class".
    for s in self_fold:
        if label == s or label.startswith(s + " ") or s.startswith(label + " "):
            return "self"
    return "other"


def _endpoint_owner(
    hay: str,
    pos: int,
    self_hits: list[tuple[int, int, str]],
    other_hits: list[tuple[int, int, str]],
    self_class_names: list[str],
) -> str:
    """'self', 'other', or 'undetermined' for the cell at pos."""
    kind = _row_fund_kind(pos, self_hits, other_hits)
    if kind is None:
        return "undetermined"
    if kind == "other":
        return "other"
    # Self fund row: also reject a neighbor *class* row in the same fund.
    fund_pos = None
    preceding_self = [s for s, e, _n in self_hits if s <= pos]
    if preceding_self:
        fund_pos = max(preceding_self)
    class_kind = _class_label_kind(hay, pos, fund_pos, self_class_names)
    if class_kind == "other":
        return "other"
    if class_kind == "self":
        return "self"
    # Fund row is self but the class column/row is not marked: fail closed
    # when the target named a class (we cannot confirm this cell is theirs).
    if self_class_names:
        return "undetermined"
    return "self"


def _fragment_endpoints(
    hay: str,
    start: str | None,
    end: str | None,
    prefix: str | None,
    suffix: str | None,
    fragment: str | None,
    blocks: list[tuple[int, int]] | None,
) -> tuple[int, int] | None:
    """Start and end character offsets of the intended fragment in hay."""
    if fragment and (":~:text=" in fragment or str(fragment).lower().startswith("text=")):
        parsed = parse_text_fragment(fragment)
        start = start or parsed.get("start")
        end = end or parsed.get("end")
        prefix = prefix or parsed.get("prefix")
        suffix = suffix or parsed.get("suffix")
    if not start:
        return None
    hits = fragment_matches(hay, start, end=end, prefix=prefix, suffix=suffix, blocks=blocks)
    if not hits:
        return None
    span_s, span_e = hits[0][0], hits[0][1]
    if end:
        end_hits = [s for s, e in find_spans(hay, end) if span_s <= s < span_e or (s < span_e <= e) or (s >= span_s and e <= span_e)]
        if end_hits:
            return span_s, end_hits[-1]
        # Fall back to the start of the end term if it ends at span_e.
        folded_end = end.casefold()
        tail = hay[span_s:span_e].casefold()
        at = tail.rfind(folded_end)
        if at >= 0:
            return span_s, span_s + at
    return span_s, span_s


def check_table_cell_ownership(
    hay: str,
    *,
    fund_name: str,
    class_name: str | None = None,
    tickers: list | None = None,
    class_ids: list | None = None,
    other_names: list | None = None,
    start: str | None = None,
    end: str | None = None,
    prefix: str | None = None,
    suffix: str | None = None,
    fragment: str | None = None,
    blocks: list[tuple[int, int]] | None = None,
) -> dict:
    """ETF / class fee-table ownership gate.

    Passes only when the fragment's start AND end both sit in the target
    class's own fee-table row or column, matched by class name, ticker, or
    class ID. A range that starts (or ends) on a neighbor fund's or class's
    row fails, because it would show another fund's data as this fund's.

    This is the table-cell companion to Names' check_passage_ownership
    (defined on the Names branch). Fail-closed reason codes:
      neighbor_row_start, neighbor_row_end, cell_owner_undetermined,
      passage_not_found.
    """
    ends = _fragment_endpoints(hay, start, end, prefix, suffix, fragment, blocks)
    if ends is None:
        return {"ok": False, "reason": REASON_CELL_PASSAGE_NOT_FOUND}
    start_pos, end_pos = ends
    self_names = _clean_names([fund_name or ""])
    others = _clean_names(list(other_names or []))
    # A self name must not also be treated as a neighbor.
    self_fold = {n.casefold() for n in self_names}
    others = [n for n in others if n.casefold() not in self_fold]
    self_hits = _name_positions(hay, self_names)
    other_hits = _name_positions(hay, others)
    self_classes = _clean_names([class_name or ""])
    # Tickers and class IDs can appear as row/column heads; treat them as
    # additional self class labels when present in the item.
    for tkr in tickers or []:
        t = (tkr or "").strip()
        if t:
            self_classes.append(t)
    for cid in class_ids or []:
        c = (cid or "").strip()
        if c:
            self_classes.append(c)

    start_owner = _endpoint_owner(hay, start_pos, self_hits, other_hits, self_classes)
    if start_owner == "undetermined":
        return {"ok": False, "reason": REASON_CELL_OWNER_UNDETERMINED}
    if start_owner == "other":
        return {"ok": False, "reason": REASON_NEIGHBOR_ROW_START}
    end_owner = _endpoint_owner(hay, end_pos, self_hits, other_hits, self_classes)
    if end_owner == "undetermined":
        return {"ok": False, "reason": REASON_CELL_OWNER_UNDETERMINED}
    if end_owner == "other":
        return {"ok": False, "reason": REASON_NEIGHBOR_ROW_END}
    return {"ok": True, "reason": None}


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


def _spans_for_trimmed_fee_line(hay: str, line: str) -> list[tuple[int, int]]:
    """A published own-figure line may have been trimmed from a multi-class row."""
    m = re.search(r"^(.*?)\s+(\d+(?:\.\d+)?)\s*%\s*$", norm_space(line))
    if not m:
        return []
    label, fig = m.group(1), m.group(2)
    out = []
    for ls, le in find_spans_loose(hay, label):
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
    lo, hi = fund_section_window(hay, item)
    for key in ("net_line", "waiver_line"):
        line = (item.get(key) or "").strip()
        if line:
            spans = find_spans_loose(hay, line)
            if not spans:
                spans = _spans_for_trimmed_fee_line(hay, line)
            in_sec = [s for s in spans if lo <= s[0] < hi] or spans
            if in_sec:
                return unique_start_range_or_affix(
                    hay, in_sec[0], len(spans), blocks=doc.blocks, item=item,
                )
    spans, target = _pick_line(hay, _WAIVER_HEAD, waivers, item)
    if not target:
        # Fidelity-style "Total annual operating expenses after fee waiver..."
        after = re.compile(
            r"Total annual operating expenses after(?: fee waiver(?: and/or expense reimbursement)?)?",
            re.I,
        )
        spans, target = _pick_line(hay, after, waivers or [], item)
    if not target:
        return {
            "anchor_type": "labeled",
            "start": None,
            "end": None,
            "anchor": None,
            "match_count": 0,
            "reason": "waiver line not found for this fund",
        }
    return unique_start_range_or_affix(hay, target, len(spans) or 1, blocks=doc.blocks, item=item)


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
    lo, hi = fund_section_window(hay, item)
    row = None
    for v in _fund_name_variants(fund):
        for s, e in find_spans_loose(hay, v):
            if not (lo <= s < hi or (lo, hi) == (0, len(hay))):
                # Still allow a cap table just after the section heading.
                if s < lo - 40 or s >= hi:
                    continue
            after = hay[e:e + 400]
            fig_hits = []
            for dash in ("–", "-", "—"):
                for needle in (f"{class_name} {dash} {pct}", f"{class_name}{dash} {pct}"):
                    fig_hits.extend(find_spans_loose(after, needle))
            if not fig_hits:
                continue
            marker = after.casefold().rfind("as of 11/1/26")
            later = [h for h in fig_hits if marker < 0 or h[0] >= marker] or fig_hits
            fe = e + later[-1][1]
            row = (s, fe)
            break
        if row:
            break
    if not row:
        # Last resort: the class cap figure itself, scoped to this section.
        fig_spans = []
        for dash in ("–", "-", "—"):
            fig_spans.extend(find_spans_loose(hay[lo:hi], f"{class_name} {dash} {pct}"))
        fig_spans = [(s + lo, e + lo) for s, e in fig_spans]
        if fig_spans:
            row = fig_spans[0]
    if not row:
        return {
            "anchor_type": "labeled",
            "start": None,
            "end": None,
            "anchor": None,
            "match_count": 0,
            "reason": "cap line not found for this fund",
        }
    result = unique_start_range_or_affix(hay, row, 1, blocks=doc.blocks, item=item)
    if result.get("anchor_type") == "unique_start" and pct not in (result.get("start") or ""):
        # Prefer a range whose end term is the class cap figure (one block).
        end_term = None
        for dash in ("–", "-", "—"):
            token = f"{class_name} {dash} {pct}"
            hits = fragment_matches(hay, token, blocks=doc.blocks)
            in_row = [h for h in hits if h[0] >= row[0] and h[1] <= row[1] + 5]
            if len(in_row) == 1 or (hits and in_row):
                end_term = token
                break
        if end_term and result.get("start"):
            ranged = fragment_matches(hay, result["start"], end=end_term, blocks=doc.blocks)
            if len(ranged) == 1:
                result = {
                    "anchor_type": "range",
                    "start": result["start"],
                    "end": end_term,
                    "prefix": None,
                    "suffix": None,
                    "anchor": build_fragment(result["start"], end_term),
                    "match_count": 1,
                    "reason": None,
                }
    return result


def locate_etf_prospectus(doc: CachedDocument, item: dict) -> dict:
    """Exact spot on this class's fee table for the card-level prospectus link."""
    reuse = (item.get("reuse_anchor") or "").strip()
    if reuse:
        kept = directive_unique(doc, {
            "anchor_type": "range" if "text=" in reuse and "," in reuse.split("text=", 1)[-1] else "unique_start",
            "anchor": reuse if reuse.startswith("#") else "#" + reuse,
            "start": None,
            "end": None,
            "reason": None,
        })
        if kept:
            parsed = parse_text_fragment(kept["anchor"])
            typ = "unique_start"
            if parsed.get("prefix") or parsed.get("suffix"):
                typ = "context" if parsed.get("prefix") or parsed.get("suffix") else typ
                typ = "affix" if typ == "context" else typ
            elif parsed.get("end"):
                typ = "range"
            kept["anchor_type"] = typ
            kept["start"] = parsed.get("start")
            kept["end"] = parsed.get("end")
            kept["prefix"] = parsed.get("prefix")
            kept["suffix"] = parsed.get("suffix")
            return kept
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
