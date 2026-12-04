#!/usr/bin/env python3
"""Apply filing-first fund names and formerly-named labels to names_policy80.json.

DB-first and read-only (mode=ro, PRAGMA query_only=ON). For each Names row, the
displayed fund_name is the name the stored filing uses for that Series ID
(iXBRL / SGML SERIES-NAME, else a unique document match), cleaned of ticker
and share-class tails and supplement/overview prefixes, and bound to that
fund's own section in a multi-fund filing. SEC header fetches are used only
for remaining gaps, only when --no-fetch is not set, and are labeled
fund_name_source=sec_header. If the fetch is skipped or fails, the gap is
reported and the list name is kept with an unconfirmed label (never guessed).

Weekly --no-fetch runs may not use labeled header fills. There is no local
header cache, and weekly refresh is not allowed to call EDGAR, so unconfirmed
rows keep the SEC series-list name until a separately approved fetch run
labels them sec_header. Do not invent a fill from an unlabeled source.

Keep-live weekly design: pass --graded with the published Names JSON. Existing
rows (keyed by series_id, and class_id when present) whose accession has not
changed keep the graded live name and record name_source=graded_live. Only
new rows, or rows whose source filing accession changed, are cleaned.
Those record name_source=new_clean or changed_clean. A name_stability check
must fail the weekly run if a graded name changes without an approved entry.

Typography differences (registered marks, TM, /MA/, punctuation, spacing, &/and)
keep the filing's spelling and get no rename note. Real mismatches show the
filing name plus "SEC series list shows: …". Historical series-list names from
the yearly cache are added as formerly_named entries.

Monday Names refresh: run this script on the candidate JSON before publishing.

  python scripts/apply_names_filing_names.py
  python scripts/apply_names_filing_names.py --in names_policy80.json --out names_policy80.json --report /tmp/names_report.json
"""
from __future__ import annotations

import argparse
import csv
import glob
import gzip
import html as htmllib
import json
import os
import re
import sqlite3
import sys
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sec_rate  # noqa: E402  SEC fair access: at most 1 request per second here (rule R59)

REPO = Path(__file__).resolve().parent.parent
DB_DEFAULT = Path("/workspace/mf_compliance/data/mf_compliance.db")
CACHE_DEFAULT = Path("/workspace/mf_compliance/data/series_class_cache")
DATA_ROOT = Path("/workspace/mf_compliance")

TRADEMARK_RE = re.compile(
    r"®|™|©|\(\s*r\s*\)|\(\s*tm\s*\)|\(\s*sm\s*\)|(?<=[a-z])tm\b",
    re.I,
)
PLACEHOLDER_RE = re.compile(r"\[[^\]]+\]")
TAG_RE = re.compile(r"<[^>]+>")
NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")
AND_RE = re.compile(r"\band\b")
INC_RE = re.compile(r"\binc\b")
MA_RE = re.compile(r"\bma\b")
FUND_NAME_RE = re.compile(
    r"\b([A-Z0-9][A-Za-z0-9&®™©'’./()\-, ]{2,140}?)\s+(Funds?|ETFs?|Portfolios?|Trust)\b"
)
TICKER_RE = re.compile(r"\b([A-Z]{2,5})\b")
SID_RE = re.compile(r"S\d{9}", re.I)
IX_FACT_RE = re.compile(
    r"<ix:nonNumeric\b([^>]*)>([\s\S]*?)</ix:nonNumeric>",
    re.I,
)
SGML_PAIR_RE = re.compile(
    r"<SERIES-ID>\s*(S\d{9})\s*<SERIES-NAME>\s*([^\n<]+)",
    re.I,
)
CONTEXT_RE = re.compile(
    r"<xbrli:context[^>]*id=\"([^\"]+)\"([\s\S]*?)</xbrli:context>",
    re.I,
)


def typography_key(value: str) -> str:
    text = htmllib.unescape(value or "")
    text = TAG_RE.sub(" ", text)
    text = TRADEMARK_RE.sub(" ", text)
    text = PLACEHOLDER_RE.sub(" ", text)
    text = text.lower().replace("&", " and ")
    text = AND_RE.sub(" ", text)
    text = text.replace("/", " ")
    text = NON_ALNUM_RE.sub(" ", text)
    text = INC_RE.sub(" ", text)
    text = MA_RE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def visible_text(html_fragment: str) -> str:
    text = htmllib.unescape(html_fragment or "")
    text = TAG_RE.sub(" ", text)
    text = text.replace("\xad", "")
    return re.sub(r"\s+", " ", text).strip()


def tokens(value: str) -> list[str]:
    return [t for t in typography_key(value).split() if t]


def typography_equal(a: str, b: str) -> bool:
    ka, kb = typography_key(a), typography_key(b)
    return bool(ka) and ka == kb


def alnum_key(value: str) -> str:
    return typography_key(value).replace(" ", "")


def strip_the(value: str) -> str:
    return re.sub(r"^the ", "", typography_key(value)).strip()


def essentially_same(a: str, b: str) -> bool:
    """True for typography, case, marks, spacing artifacts, leading 'the', optional Fund/ETF/Inc."""
    if typography_equal(a, b) or (alnum_key(a) and alnum_key(a) == alnum_key(b)):
        return True
    if strip_the(a) and strip_the(a) == strip_the(b):
        return True
    ka, kb = typography_key(a), typography_key(b)
    for suf in (" fund", " etf", " portfolio", " trust", " funds", " etfs"):
        if ka.endswith(suf):
            ka = ka[: -len(suf)].strip()
        if kb.endswith(suf):
            kb = kb[: -len(suf)].strip()
    if ka and ka == kb:
        return True
    if ka.replace(" ", "") and ka.replace(" ", "") == kb.replace(" ", ""):
        return True
    return False


def spacing_is_broken(value: str, reference: str) -> bool:
    """True when the extracted spelling looks like an HTML artifact (glued or letter-spaced)."""
    words = value.split()
    if words and sum(1 for w in words if len(w) == 1) >= 3:
        return True
    if " " not in value.strip() and " " in reference.strip() and len(value) > 12:
        return True
    return False


def find_near_name(raw: str, list_name: str, max_extra: int = 2) -> str | None:
    """Find a span that contains every list-name token in order, allowing a few extra words."""
    want = tokens(list_name)
    if not want:
        return None
    text = visible_text(raw)
    if len(text) > 300000:
        text = text[:250000] + "\n" + text[-50000:]
    words = re.findall(r"[A-Za-z0-9®™]+", text)
    keys = [typography_key(w) for w in words]
    n, m = len(keys), len(want)
    for i, key in enumerate(keys):
        if key != want[0]:
            continue
        ti = 0
        j = i
        extras = 0
        while j < n and ti < m:
            if keys[j] == want[ti]:
                ti += 1
                j += 1
            elif extras < max_extra and keys[j] not in want:
                # A class ticker sitting in the heading is not part of the name.
                if re.fullmatch(r"[A-Z]{2,5}", words[j] or ""):
                    break
                extras += 1
                j += 1
            else:
                break
        if ti == m and (j - i) <= m + max_extra:
            parts = [re.escape(w) for w in words[i:j]]
            gap = SURFACE_GAP
            m2 = re.search(gap.join(parts), text, flags=re.I)
            span = m2.group(0) if m2 else " ".join(words[i:j])
            span = re.sub(r"\s+", " ", span).strip()
            cleaned = clean_fund_name(span) or span
            if 8 <= len(cleaned) <= 160:
                return cleaned
    return None


def is_plausible_fund_name(name: str, list_name: str | None = None) -> bool:
    if not name or len(name) < 8 or len(name) > 160:
        return False
    key = typography_key(name)
    if not key or key in GENERIC_HEADINGS:
        return False
    if re.search(r"(?i)^class\s*/\s*ticker\b|^ticker\s*:|^fund overview$|^trust summary$|^risk/?return summary$|^summary section$", name.strip()):
        return False
    if re.search(r"(?i)^class/ticker", name.strip()):
        return False
    if list_name and essentially_same(name, list_name):
        return True
    if not re.search(r"(?i)\b(funds?|etfs?|portfolios?|trust)\b", name):
        # Allow a short heading that is typography-equal after adding Fund, handled by essentially_same.
        return False
    return True



def read_filing(path: str, cap: int = 12_000_000) -> str:
    fp = path if path.startswith("/") else str(DATA_ROOT / path)
    opener = gzip.open if fp.endswith(".gz") else open
    with opener(fp, "rb") as fh:
        data = fh.read()
    if len(data) > cap:
        data = data[:cap]
    return data.decode("utf-8", errors="replace")


SURFACE_GAP = r"(?:[\s\-/,®™©.'’&()\[\]\u2010-\u2015\u2212]|\(\s*(?:R|TM|SM)\s*\))*"


def surface_form(raw: str, name: str, text: str | None = None) -> str | None:
    """Return the filing's own spelling of name, or None if not present."""
    toks = tokens(name)
    if not toks:
        return None
    text = text if text is not None else visible_text(raw)
    gap = SURFACE_GAP
    pat = re.compile(gap.join(re.escape(tok) for tok in toks), re.I)
    best = None
    best_score = -1
    for match in pat.finditer(text):
        surface = re.sub(r"\s+", " ", match.group(0)).strip()
        if not surface:
            continue
        score = _punct_score(surface)
        if score > best_score or (score == best_score and best is not None and len(surface) > len(best)):
            best, best_score = surface, score
    return best


GENERIC_HEADINGS = {
    "fund summary", "summary", "summary section", "important information about the fund",
    "important information", "ticker", "the fund", "the funds", "prospectus",
    "additional information", "fund", "etf",
}

PREFIX_STRIP_RE = re.compile(
    r"^(?:"
    r"fund\s+summary|"
    r"summary(?:\s+(?:section|information|of\s+key\s+information))?|"
    r"supplement(?:\s+dated)?(?:\s+as\s+of)?(?:\s+[A-Za-z]+(?:\s+\d{1,2},?\s+\d{4})?)?|"
    r"prospectus|"
    r"important information(?:\s+about\s+the\s+fund)?|"
    r"fund\s+overview(?:\s+key\s+facts(?:\s+about)?)?|"
    r"key\s+facts(?:\s+about)?|"
    r"(?:shares\s+)?of(?=\s)"
    r")(?:\s*[:.—–-]*)\s+",
    re.I,
)
SUFFIX_STRIP_RE = re.compile(
    r"\s*(?:[—–-]\s*)?(?:"
    r"fund\s+summary|"
    r"summary(?:\s+of\s+key\s+information)?|"
    r"class\s+[A-Z0-9]+(?:\s*\([^)]*\))?\s+shares|"
    r"(?:institutional|investor|advisor|retail)\s+shares|"
    r"\(\s*the\s+.{0,8}fund.{0,8}\)|"
    r"\(\s*ticker:\s*[A-Z]{2,5}\s*\)|"
    r"ticker:\s*[A-Z]{2,5}\b.*|"
    r"(?:class\s+)?ticker\s*/\s*(?:stock\s+)?exchange\b.*|"
    r"ticker\s*/\s*exchange\b.*|"
    r"\([A-Z]{2,5}\)|"
    r"(?:(?:investor|advisor|institutional|retail|class|etf\s+shares|shares)\s*:\s*[A-Z]{2,5}\s*(?:\|\s*)?)+"
    r"(?:[A-Za-z][A-Za-z /]*:\s*[A-Z]{2,5}\s*(?:\|\s*)?)*|"
    r"[A-Z]{2,5}\s*\|"
    r")\s*$",
    re.I,
)
ALIAS_PAREN_RE = re.compile(
    r"\s*\(\s*[\u201c\u201d\"\'][^\u201c\u201d\"\')]{1,80}[\u201c\u201d\"\']\s*\)\s*$",
)
FORMERLY_PAREN_RE = re.compile(
    r"\s*\(\s*(?:formerly|f/?k/?a|prior\s+to)\b[^)]*\)\s*$",
    re.I,
)
THE_FUND_ALIAS_RE = re.compile(
    r"\s*\(\s*the\s+.{0,80}\bfund\b.{0,40}\)\s*$",
    re.I,
)
EXCHANGE_TAIL_RE = re.compile(
    r"(?i)\s*(?:[—–-]\s*)?(?:listed\s+on\s+)?(?:the\s+)?"
    r"(?:NYSE(?:\s+Arca|\s+American)?|Cboe(?:\s+BZX(?:\s+Exchange)?)?|"
    r"NASDAQ(?:\s+Stock\s+Market)?)\s*$",
)


def clean_fund_name(value: str) -> str | None:
    """Strip heading junk and reject generic or overlong strings.

    Ticker and share-class tails, supplement dates, "Fund Overview / Key Facts
    About" wrappers, and a leading "of [the]" from a mid-sentence heading are
    removed. The loop reapplies prefix and suffix rules so a name can shed
    more than one wrapper (for example "—Summary Ticker: ABCD …").
    """
    text = visible_text(value)
    if not text:
        return None
    cut = re.split(
        r"(?:\s+[—–-]\s+)?(?:FUND SUMMARY|Fund Summary|Important Information|Principal Investment|THE “FUND” SEEKS|The Fund seeks)\b",
        text,
        maxsplit=1,
        flags=re.I,
    )[0]
    text = cut.strip(" :-—–")
    for _ in range(6):
        prev = text
        text = PREFIX_STRIP_RE.sub("", text).strip(" :-—–")
        text = re.sub(
            r"(?i)^(?:risk/?return\s+summary(?:\s+information)?|summary(?:\s+section)?)\s*[:.\-—–]*\s*",
            "",
            text,
        )
        text = SUFFIX_STRIP_RE.sub("", text).strip(" :-—–")
        text = re.sub(
            r"(?i)\s*(?:[—–-]\s*)?(?:summary(?:\s+(?:section|information|of\s+key\s+information))?|risk/?return\s+summary(?:\s+information)?)\s*$",
            "",
            text,
        )
        text = re.sub(r"(?i)\s+nasdaq\s*$", "", text)
        text = EXCHANGE_TAIL_RE.sub("", text)
        text = FORMERLY_PAREN_RE.sub("", text).strip(" :-—–(")
        text = ALIAS_PAREN_RE.sub("", text).strip(" :-—–(")
        text = THE_FUND_ALIAS_RE.sub("", text).strip(" :-—–(")
        text = re.sub(r"\s+", " ", text).strip(" :-—–(")
        if text == prev:
            break
    if len(text) > 160 or len(text) < 8:
        return None
    key = typography_key(text)
    if not key or key in GENERIC_HEADINGS:
        return None
    if key.startswith("ticker "):
        return None
    return text


def _cleaned(value: str | None) -> str | None:
    if not value:
        return None
    return clean_fund_name(value) or value


def follow_ix_continuation(raw: str, attrs: str, body: str) -> str:
    """Append ix:continuation text referenced by continuedAt on a RiskReturnHeading."""
    parts = [body]
    m = re.search(r"""continuedAt\s*=\s*["']([^"']+)["']""", attrs, re.I)
    nxt = m.group(1) if m else None
    seen: set[str] = set()
    while nxt and nxt not in seen:
        seen.add(nxt)
        found = None
        for am, bm in re.findall(
            r"<ix:continuation\b([^>]*)>([\s\S]*?)</ix:continuation>", raw, flags=re.I
        ):
            idm = re.search(r"""\bid\s*=\s*["']([^"']+)["']""", am, re.I)
            if idm and idm.group(1) == nxt:
                found = (am, bm)
                break
        if not found:
            break
        already = typography_key(visible_text(" ".join(parts)))
        piece = typography_key(visible_text(found[1]))
        if piece and piece not in already:
            parts.append(found[1])
        cm = re.search(r"""continuedAt\s*=\s*["']([^"']+)["']""", found[0], re.I)
        nxt = cm.group(1) if cm else None
    return " ".join(parts)


def ixbrl_series_name_lists(raw: str) -> dict[str, list[str]]:
    """Map series_id -> cleaned RiskReturnHeading texts bound to that series."""
    ctx_series: dict[str, set[str]] = defaultdict(set)
    for cid, body in CONTEXT_RE.findall(raw):
        for sid in SID_RE.findall(body):
            ctx_series[cid].add(sid.upper())
    found: dict[str, list[str]] = defaultdict(list)
    for attrs, body in IX_FACT_RE.findall(raw):
        if not re.search(r'name="[^"]*RiskReturnHeading"', attrs, re.I):
            continue
        ctx_m = re.search(r'contextRef="([^"]+)"', attrs, re.I)
        ctx = ctx_m.group(1) if ctx_m else ""
        sids = set(s.upper() for s in SID_RE.findall(ctx))
        sids |= ctx_series.get(ctx, set())
        sids |= set(s.upper() for s in SID_RE.findall(attrs))
        heading = clean_fund_name(follow_ix_continuation(raw, attrs, body))
        if not heading or not sids:
            continue
        for sid in sids:
            if heading not in found[sid]:
                found[sid].append(heading)
    return found


def ixbrl_series_names(raw: str) -> dict[str, str]:
    """Map series_id -> one RiskReturnHeading, following ix:continuation.

    When a series has several headings, prefer a name that is unique to that
    series over a longer heading that also appears on another series (a
    typical multi-fund filing mistake). Callers that know the list name
    should use pick_series_heading on ixbrl_series_name_lists instead.
    """
    found = ixbrl_series_name_lists(raw)
    heading_sids: dict[str, set[str]] = defaultdict(set)
    for sid, names in found.items():
        for n in names:
            heading_sids[n].add(sid)
    picked: dict[str, str] = {}
    for sid, names in found.items():
        named = [n for n in names if re.search(r"\b(Funds?|ETFs?|Portfolios?|Trust)\b", n, re.I) and len(n) <= 120]
        pool = named or [n for n in names if len(n) <= 120]
        if not pool:
            continue
        unique = [n for n in pool if heading_sids[n] == {sid}]
        use = unique or pool
        picked[sid] = max(use, key=len)
    return picked


def token_suffix(short: str, full: str) -> bool:
    """True when short's tokens are a proper trailing slice of full's tokens."""
    a, b = tokens(short), tokens(full)
    return bool(a) and len(b) > len(a) and b[-len(a):] == a


def heading_overlap_ok(list_name: str, heading: str) -> bool:
    """Reject another fund's heading even when a few tokens are shared."""
    if essentially_same(heading, list_name):
        return True
    want, have = set(tokens(list_name)), set(tokens(heading))
    if not want or not have:
        return False
    overlap = len(want & have)
    union = len(want | have)
    if overlap < 0.7 * len(want):
        return False
    if union and (overlap / union) < 0.5:
        return False
    return True


def unique_headings_for_series(ix_lists: dict[str, list[str]], sid: str) -> set[str]:
    mine = set(ix_lists.get(sid, []))
    others: set[str] = set()
    for other, names in ix_lists.items():
        if other != sid:
            others.update(names)
    return mine - others


def pick_series_heading(list_name: str, headings: list[str], unique: set[str] | None = None) -> str | None:
    """Pick the heading that belongs to this fund, not merely the longest one."""
    unique = unique or set()
    scored: list[tuple] = []
    for name in headings:
        if not name or not is_plausible_fund_name(name, list_name):
            continue
        want, have = set(tokens(list_name)), set(tokens(name))
        overlap = len(want & have)
        extra = len(have - want)
        scored.append((overlap, 1 if name in unique else 0, -extra, -abs(len(name) - len(list_name or "")), name))
    if not scored:
        return None
    scored.sort(reverse=True)
    best = scored[0][-1]
    if heading_overlap_ok(list_name, best) or token_suffix(best, list_name):
        return best
    # A heading uniquely bound to this series is this fund's own name, even
    # when a rename shares few tokens with the lagged series-list name.
    if best in unique:
        return best
    return None


def sgml_series_names(raw: str) -> dict[str, str]:
    out = {}
    for sid, name in SGML_PAIR_RE.findall(raw):
        out[sid.upper()] = name.strip()
    return out


def candidate_names(raw: str) -> list[str]:
    text = visible_text(raw)
    found = []
    seen = set()
    for m in FUND_NAME_RE.finditer(text):
        # Reconstruct "Name Fund/ETF"
        name = f"{m.group(1).strip()} {m.group(2).strip()}"
        name = re.sub(r"\s+", " ", name).strip(" -/,")
        key = typography_key(name)
        if not key or key in seen:
            continue
        if key in {"the fund", "the funds", "the etf", "the trust", "this fund", "each fund"}:
            continue
        if len(key) < 8:
            continue
        seen.add(key)
        found.append(name)
    return found


def unique_document_match(list_name: str, candidates: list[str]) -> str | None:
    """Pick a unique, conservative match to the list name among document names."""
    want = set(tokens(list_name))
    if not want:
        return None
    cleaned = []
    for c in candidates:
        name = clean_fund_name(c) or (c if typography_equal(c, list_name) and 8 <= len(c) <= 160 else None)
        if name:
            cleaned.append(name)
    typo = [c for c in cleaned if typography_equal(c, list_name)]
    if typo:
        return typo[0]
    contained = []
    for c in cleaned:
        have = set(tokens(c))
        if not have:
            continue
        # Accept only when every list token is present. Do not accept a shorter
        # name that drops a meaningful word (e.g. "William Blair Fund").
        if want <= have:
            contained.append(c)
    if not contained:
        return None

    def score(c: str) -> tuple:
        have = set(tokens(c))
        extra = len(have - want)
        return (extra, len(c))

    contained.sort(key=score)
    best = contained[0]
    if len(contained) > 1 and score(contained[1])[0] == score(best)[0]:
        # Ambiguous unless one typography-contains the list as a contiguous string.
        contig = [c for c in contained if typography_key(list_name) in typography_key(c)]
        if len(contig) == 1:
            return contig[0]
        return None
    extra, _ = score(best)
    if extra > 3:
        return None
    return best


GEO_PHRASES = (
    "new york", "new jersey", "new mexico", "north carolina", "south carolina",
    "north dakota", "south dakota", "west virginia", "rhode island",
    "district of columbia", "puerto rico", "california", "massachusetts",
    "pennsylvania", "connecticut", "washington", "virginia", "maryland",
    "illinois", "florida", "texas", "ohio", "michigan", "georgia", "arizona",
    "colorado", "minnesota", "wisconsin", "missouri", "indiana", "tennessee",
    "oregon", "alabama", "alaska", "arkansas", "delaware", "hawaii", "idaho",
    "iowa", "kansas", "kentucky", "louisiana", "maine", "mississippi",
    "montana", "nebraska", "nevada", "new hampshire", "oklahoma",
    "utah", "vermont", "wyoming",
)


def distinctive_geo_phrases(list_name: str) -> list[str]:
    key = typography_key(list_name)
    return [p for p in GEO_PHRASES if re.search(rf"\b{re.escape(p)}\b", key)]


def geography_or_name_tiebreak(list_name: str, candidates: list[str]) -> str | None:
    """When a 497 has no series/class ID, bind by a unique geography or name phrase.

    Example: two series on one SAI (New York vs California Intermediate) — pick
    the candidate that uniquely carries this series' geography tokens.
    """
    phrases = distinctive_geo_phrases(list_name)
    if not phrases:
        return None
    hits: list[str] = []
    seen: set[str] = set()
    for c in candidates:
        name = clean_fund_name(c) or c
        key = typography_key(name)
        if not all(re.search(rf"\b{re.escape(p)}\b", key) for p in phrases):
            continue
        if not is_plausible_fund_name(name, list_name):
            continue
        if key in seen:
            continue
        seen.add(key)
        hits.append(name)
    if len(hits) == 1:
        return hits[0]
    return None


def ticker_name_match(raw: str, tickers: list[str], candidates: list[str]) -> str | None:
    if not tickers:
        return None
    text = visible_text(raw)
    hits = []
    for tkr in tickers:
        if not tkr or tkr in {"NULL", "[NULL]"}:
            continue
        pat = re.compile(rf"(.{{8,160}}?)\s+{re.escape(tkr)}\b")
        for m in pat.finditer(text):
            window = m.group(1)
            # Take the last fund-like phrase in the window.
            names = list(FUND_NAME_RE.finditer(window))
            if names:
                last = names[-1]
                hits.append(f"{last.group(1).strip()} {last.group(2).strip()}")
    cleaned = []
    seen = set()
    for h in hits:
        h = re.sub(r"\s+", " ", h).strip()
        k = typography_key(h)
        if k and k not in seen:
            seen.add(k)
            cleaned.append(h)
    if len(cleaned) == 1:
        return cleaned[0]
    return None


def _normalize_header(cell: str) -> str:
    return (cell or "").replace("\ufeff", "").strip().lower().replace(" ", "_")


def find_csv_header_index(path: Path | str, max_scan: int = 30) -> int:
    """Return the line index of the header row, skipping title/preamble rows."""
    with open(path, encoding="utf-8", errors="replace") as fh:
        for i, line in enumerate(fh):
            if i >= max_scan:
                break
            try:
                cells = next(csv.reader([line]))
            except csv.Error:
                continue
            norms = [_normalize_header(c) for c in cells]
            if "series_id" in norms and "series_name" in norms:
                return i
    raise ValueError(f"no series_id/series_name header in {path}")


def iter_series_class_rows(path: Path | str):
    """Yield (series_id, series_name) from a yearly SEC series-class CSV."""
    path = Path(path)
    with open(path, encoding="utf-8", errors="replace") as fh:
        lines = fh.readlines()
    idx = find_csv_header_index(path)
    reader = csv.DictReader(lines[idx:])
    for row in reader:
        row = {_normalize_header(k): (v or "").strip() for k, v in row.items() if k}
        sid, name = row.get("series_id"), row.get("series_name")
        if not sid or not name or name in {"[NULL]", "NULL"}:
            continue
        if not re.fullmatch(r"S\d{9}", sid, re.I):
            continue
        yield sid.strip(), name


# Every Names refresh must load each yearly SEC series-class file 2010-2026.
# Older code skipped 2012/2015/2017 when those files had preamble rows above
# the header; a missing or zero-row year is now a hard error on the production
# load path.
EXPECTED_SERIES_CLASS_YEARS = tuple(range(2010, 2027))


class MissingSeriesClassYear(RuntimeError):
    """Raised when an expected yearly series-class file is missing or loads no series."""


def assert_expected_series_class_years(
    counts: dict[int, int],
    expected: tuple[int, ...] = EXPECTED_SERIES_CLASS_YEARS,
) -> None:
    """Raise if any expected year is absent from counts or loaded zero series."""
    missing = [year for year in expected if counts.get(year, 0) <= 0]
    if missing:
        raise MissingSeriesClassYear(
            "series-class cache is missing or skipped years "
            + ", ".join(str(year) for year in missing)
            + f"; expected every year {expected[0]}-{expected[-1]} "
            "to load with at least one series"
        )


def cache_year_row_counts(cache_dir: Path) -> dict[int, int]:
    """Unique series counts per yearly file (after header-offset load)."""
    counts: dict[int, int] = {}
    for path in sorted(Path(cache_dir).glob("series_class_*.csv")):
        m = re.search(r"(20\d{2})", path.name)
        if not m:
            continue
        year = int(m.group(1))
        counts[year] = len({sid for sid, _name in iter_series_class_rows(path)})
    return counts


def load_cache(cache_dir: Path, *, require_expected_years: bool = False) -> dict[str, dict[int, str]]:
    """Load series_id -> {year: series_name} from every yearly cache file.

    Some SEC yearly files (2012, 2015, 2017) have a title or blank row above
    the header, and 2012 also has a dash underline row. Find the header in
    each file rather than assuming it is on line 1.

    When require_expected_years is True (the production Names path), raise
    MissingSeriesClassYear if any year in EXPECTED_SERIES_CLASS_YEARS is
    missing or loaded with zero series. Fixture and unit tests leave the
    flag off so a partial sample directory can still load.
    """
    sn: dict[str, dict[int, str]] = defaultdict(dict)
    loaded_years: dict[int, int] = {}
    for path in sorted(Path(cache_dir).glob("series_class_*.csv")):
        m = re.search(r"(20\d{2})", path.name)
        if not m:
            continue
        year = int(m.group(1))
        n = 0
        for sid, name in iter_series_class_rows(path):
            sn[sid][year] = name
            n += 1
        loaded_years[year] = loaded_years.get(year, 0) + n
    if require_expected_years:
        assert_expected_series_class_years(loaded_years)
    return sn


def formerly_entries(history: dict[int, str], current_name: str) -> list[dict]:
    """Historical cache names that are not typography-equivalent to current_name."""
    if not history:
        return []
    latest_year = max(history)
    latest = history[latest_year]
    # Group by typography key, skip names equivalent to the latest official list name
    # and to the name we now display (so a lagging list name is not called "formerly").
    skip = {typography_key(latest), typography_key(current_name)}
    groups: dict[str, dict] = {}
    for year in sorted(history):
        name = history[year]
        key = typography_key(name)
        if not key or key in skip:
            continue
        rec = groups.setdefault(key, {"name": name, "years": []})
        rec["years"].append(year)
        # Prefer a later-year spelling (often has updated marks).
        rec["name"] = name
    out = []
    for rec in groups.values():
        out.append({"name": rec["name"], "years": format_years(rec["years"])})
    return out


def format_years(years: list[int]) -> str:
    years = sorted(set(years))
    ranges = []
    start = prev = years[0]
    for y in years[1:]:
        if y == prev + 1:
            prev = y
            continue
        ranges.append((start, prev))
        start = prev = y
    ranges.append((start, prev))
    parts = []
    for a, b in ranges:
        parts.append(str(a) if a == b else f"{a}–{b}")
    return ", ".join(parts)


def open_db(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True, timeout=5)
    con.execute("PRAGMA query_only=ON")
    con.execute("PRAGMA busy_timeout=5000")
    return con


def load_paths_and_tickers(con: sqlite3.Connection, accessions: list[str], series_ids: list[str]):
    paths = {}
    urls = {}
    for i in range(0, len(accessions), 400):
        chunk = accessions[i:i + 400]
        q = "SELECT accession, local_path, edgar_url FROM filings WHERE accession IN ({})".format(
            ",".join("?" * len(chunk))
        )
        for acc, path, url in con.execute(q, chunk):
            paths[acc] = path
            urls[acc] = url
    tickers = defaultdict(set)
    for i in range(0, len(series_ids), 400):
        chunk = series_ids[i:i + 400]
        q = "SELECT series_id, ticker FROM sec_class_years WHERE series_id IN ({}) AND ticker IS NOT NULL AND ticker != '' AND ticker != '[NULL]'".format(
            ",".join("?" * len(chunk))
        )
        for sid, tkr in con.execute(q, chunk):
            tickers[sid].add(tkr.strip())
        q2 = """SELECT f.series_id, sc.ticker
                FROM share_classes sc JOIN funds f ON sc.fund_id = f.fund_id
                WHERE f.series_id IN ({}) AND sc.ticker IS NOT NULL AND sc.ticker != '' AND sc.ticker != '[NULL]'""".format(
            ",".join("?" * len(chunk))
        )
        for sid, tkr in con.execute(q2, chunk):
            tickers[sid].add(tkr.strip())
    return paths, urls, tickers


def cik_from_url(url: str | None, accession: str) -> str | None:
    if not url:
        return None
    m = re.search(r"/data/(\d+)/", url)
    return m.group(1) if m else None


_SEC_GATE = None


def sec_gate() -> "sec_rate.SecGate":
    """The machine's SEC gate, taken at the first SEC request and held until the process ends (rule R59)."""
    global _SEC_GATE
    if _SEC_GATE is None:
        _SEC_GATE = sec_rate.SecGate().__enter__()
    return _SEC_GATE


def fetch_header_names(cik: str, accession: str, timeout: int = 20) -> tuple[dict[str, str] | None, str]:
    """Fair-access header fetch: declared identity from the environment (SEC_USER_AGENT or EDGAR_IDENTITY,
    never printed or written), at most 1 request per second through sec_rate. Never uses the SEC identity
    file. Returns (map or None, status); without an identity nothing is requested."""
    ident = (os.environ.get("SEC_USER_AGENT") or os.environ.get("EDGAR_IDENTITY") or "").strip()
    if not ident:
        return None, "skipped:no_identity"
    acc_flat = accession.replace("-", "")
    url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc_flat}/{accession}.hdr.sgml"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": ident,
            "Accept": "text/plain,text/html,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    sec_gate().wait()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
        names = sgml_series_names(body)
        return names, f"ok:{resp.status}"
    except urllib.error.HTTPError as e:
        return None, f"http:{e.code}"
    except Exception as e:
        return None, f"error:{type(e).__name__}"


def choose_spelling(list_name: str, filing_name: str) -> str:
    if spacing_is_broken(filing_name, list_name):
        return list_name
    return filing_name


def classify_and_pick(list_name: str, filing_name: str | None, source: str | None) -> dict:
    if not filing_name:
        return {
            "fund_name": list_name,
            "fund_name_source": "sec_series_list",
            "name_class": "unconfirmed",
            "name_note": "Filing name not confirmed in the stored document; SEC series list name shown.",
        }
    shown = choose_spelling(list_name, filing_name)
    if essentially_same(filing_name, list_name) or essentially_same(shown, list_name):
        same = shown == list_name
        return {
            "fund_name": shown,
            "fund_name_source": source or "filing_text",
            "name_class": "same" if same else "typography",
            "name_note": "",
        }
    return {
        "fund_name": shown,
        "fund_name_source": source or "filing_text",
        "name_class": "rename",
        "name_note": f"SEC series list shows: {list_name}",
    }



def _is_all_caps_name(value: str) -> bool:
    letters = [c for c in value if c.isalpha()]
    return bool(letters) and all(c.isupper() for c in letters)


def _punct_score(value: str) -> int:
    return sum(value.count(ch) for ch in "&®™©./-—–’'")


def prefer_same_fund_spelling(bound: str, in_filing: str) -> str:
    """Choose typography when a series heading and a document surface are the same fund.

    Prefer the surface form when the heading is all caps. Prefer the heading
    when the surface looks like an HTML artifact (S&P split into "S P",
    missing marks, or letter-spaced).
    """
    if spacing_is_broken(in_filing, bound):
        return bound
    singles_in = sum(1 for w in in_filing.split() if len(w) == 1)
    singles_bound = sum(1 for w in bound.split() if len(w) == 1)
    if singles_in >= singles_bound + 2:
        return bound
    if _punct_score(bound) >= _punct_score(in_filing) + 2 and singles_in > singles_bound:
        return bound
    if _punct_score(in_filing) >= _punct_score(bound) + 2 and singles_bound > singles_in:
        return in_filing
    if _is_all_caps_name(bound) and not _is_all_caps_name(in_filing):
        return in_filing
    if _is_all_caps_name(in_filing) and not _is_all_caps_name(bound):
        return bound
    # Keep richer punctuation (U.S., S&P, en dashes, registered marks).
    if _punct_score(bound) > _punct_score(in_filing):
        return bound
    if _punct_score(in_filing) > _punct_score(bound):
        return in_filing
    return in_filing


def extract_for_row(row: dict, raw: str, tickers: list[str]) -> tuple[str | None, str | None]:
    """Resolve the filing name for this series.

    Prefer a heading or SGML name bound to the Series ID. If the stored
    document has no series or class ID (typical of some 497s), bind first by
    this series' class tickers, then by a documented geography or name
    tie-break among cover candidates (as with the New York vs California
    Intermediate SAI).
    """
    sid = (row.get("series_id") or "").strip().upper()
    list_name = row["fund_name"]
    bound = None
    bound_src = None
    ix_lists = ixbrl_series_name_lists(raw)
    picked = pick_series_heading(
        list_name, ix_lists.get(sid, []), unique_headings_for_series(ix_lists, sid)
    )
    if picked:
        bound, bound_src = picked, "filing_ixbrl"
    if bound is None:
        sg = sgml_series_names(raw)
        if sid in sg and is_plausible_fund_name(sg[sid], list_name) and (
            heading_overlap_ok(list_name, sg[sid]) or token_suffix(sg[sid], list_name)
        ):
            bound, bound_src = sg[sid], "filing_sgml"

    text = visible_text(raw)
    surface = surface_form(raw, list_name, text=text)
    near = None if surface else find_near_name(raw, list_name)
    in_filing = _cleaned(surface or near)

    if bound and in_filing:
        if essentially_same(bound, list_name) or essentially_same(bound, in_filing):
            return prefer_same_fund_spelling(bound, in_filing), bound_src
        # A short section heading ("Global Value Fund") should not drop a family
        # prefix that the filing itself uses for this series.
        if token_suffix(bound, in_filing) or token_suffix(bound, list_name):
            if essentially_same(in_filing, list_name) or token_suffix(bound, in_filing):
                return in_filing, "filing_text"
        # Keep a bound heading only when it is this fund, not a sibling series.
        if heading_overlap_ok(list_name, bound):
            return bound, bound_src
        return in_filing, "filing_text"
    if bound:
        return bound, bound_src
    if in_filing:
        return in_filing, "filing_text"
    candidates = [_cleaned(c) or c for c in candidate_names(raw)]
    tmatch = _cleaned(ticker_name_match(raw, tickers, candidates))
    if tmatch and is_plausible_fund_name(tmatch, list_name):
        return tmatch, "filing_text"
    geo = _cleaned(geography_or_name_tiebreak(list_name, candidates))
    if geo:
        return geo, "filing_text"
    umatch = _cleaned(unique_document_match(list_name, candidates))
    if umatch and is_plausible_fund_name(umatch, list_name):
        return umatch, "filing_text"
    return None, None



NAME_SOURCES = ("graded_live", "new_clean", "changed_clean")


def row_identity(row: dict) -> tuple:
    """Stable key for a published Names row: series_id, plus class_id when present."""
    sid = (row.get("series_id") or "").strip().upper()
    cid = (row.get("class_id") or "").strip().upper()
    return (sid, cid) if cid else (sid,)


def index_graded_rows(rows: list[dict]) -> dict:
    """Map row_identity -> {accession: row} for the graded live file."""
    index: dict = {}
    for row in rows:
        key = row_identity(row)
        acc = (row.get("accession") or "").strip()
        index.setdefault(key, {})[acc] = row
    return index


def keep_live_status(row: dict, graded_index: dict | None) -> str:
    """Return graded_live, changed_clean, or new_clean."""
    if not graded_index:
        return "new_clean"
    matches = graded_index.get(row_identity(row)) or {}
    if not matches:
        return "new_clean"
    acc = (row.get("accession") or "").strip()
    if acc in matches:
        return "graded_live"
    return "changed_clean"


def apply(data: dict, db_path: Path, cache_dir: Path, fetch_gaps: bool = True, graded: dict | None = None) -> tuple[dict, dict]:
    rows = data["rows"]
    graded_index = index_graded_rows((graded or {}).get("rows") or [])
    statuses = [keep_live_status(r, graded_index) for r in rows]
    extract_rows = [r for r, st in zip(rows, statuses) if st != "graded_live"]
    accessions = sorted({r["accession"] for r in extract_rows})
    series_ids = sorted({r["series_id"] for r in extract_rows})
    paths, urls, tickers = {}, {}, {}
    cache = load_cache(cache_dir, require_expected_years=True)
    if extract_rows:
        con = open_db(db_path)
        try:
            paths, urls, tickers = load_paths_and_tickers(con, accessions, series_ids)
        finally:
            con.close()

    texts: dict[str, str] = {}
    for acc in accessions:
        path = paths.get(acc)
        if not path:
            texts[acc] = ""
            continue
        texts[acc] = read_filing(path)

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "counts": {},
        "gaps": [],
        "sec_fetches": [],
        "examples": {},
    }
    classes = defaultdict(int)
    sources = defaultdict(int)
    formerly_rows = 0
    changed_name = 0
    fetch_blocked = False
    fetch_status = None

    name_sources = defaultdict(int)
    new_rows = []
    for row, status in zip(rows, statuses):
        if status == "graded_live":
            live = graded_index[row_identity(row)][(row.get("accession") or "").strip()]
            updated = dict(row)
            updated["fund_name"] = live["fund_name"]
            for field in ("sec_list_name", "fund_name_source", "name_class", "name_note", "formerly_named"):
                if field in live:
                    updated[field] = live[field]
            if "sec_list_name" not in updated:
                updated["sec_list_name"] = row["fund_name"]
            updated["name_source"] = "graded_live"
            if updated.get("formerly_named"):
                formerly_rows += 1
            if updated["fund_name"] != row["fund_name"]:
                changed_name += 1
            classes[updated.get("name_class") or "same"] += 1
            sources[updated.get("fund_name_source") or "graded_live"] += 1
            name_sources["graded_live"] += 1
            new_rows.append(updated)
            continue
        raw = texts.get(row["accession"]) or ""
        list_name = row["fund_name"]
        filing_name, source = extract_for_row(row, raw, sorted(tickers.get(row["series_id"], [])))
        if filing_name is None and fetch_gaps and not fetch_blocked:
            cik = cik_from_url(urls.get(row["accession"]), row["accession"])
            if cik:
                names, status = fetch_header_names(cik, row["accession"])
                fetch_status = status
                report["sec_fetches"].append({
                    "accession": row["accession"],
                    "series_id": row["series_id"],
                    "status": status,
                })
                if status.startswith("http:403") or status.startswith("http:429"):
                    fetch_blocked = True
                elif names and row["series_id"].upper() in {k.upper() for k in names}:
                    # labeled source
                    key = row["series_id"].upper()
                    keymap = {k.upper(): v for k, v in names.items()}
                    filing_name, source = keymap[key], "sec_header"
        picked = classify_and_pick(list_name, filing_name, source)
        if picked["name_class"] == "unconfirmed":
            report["gaps"].append({
                "series_id": row["series_id"],
                "accession": row["accession"],
                "list_name": list_name,
                "fetch": fetch_status if fetch_gaps else "not_attempted",
            })
        formerly = formerly_entries(cache.get(row["series_id"], {}), picked["fund_name"])
        if formerly:
            formerly_rows += 1
        if picked["fund_name"] != list_name:
            changed_name += 1
        classes[picked["name_class"]] += 1
        sources[picked["fund_name_source"]] += 1
        updated = dict(row)
        updated["fund_name"] = picked["fund_name"]
        updated["sec_list_name"] = list_name
        updated["fund_name_source"] = picked["fund_name_source"]
        updated["name_class"] = picked["name_class"]
        updated["name_note"] = picked["name_note"]
        updated["formerly_named"] = formerly
        updated["name_source"] = status
        name_sources[status] += 1
        new_rows.append(updated)

    out = dict(data)
    meta = dict(data.get("meta") or {})
    meta["fund_name_source"] = (
        "Name used in the linked filing for that Series ID "
        "(iXBRL heading or document name); typography follows the filing. "
        "Where the filing name differs from the SEC yearly series list, the list name is noted. "
        "Earlier series-list names are labeled formerly named. "
        "If the filing name could not be confirmed, the SEC series list name is shown and labeled."
    )
    meta["name_fix_generated_at"] = report["generated_at"]
    review = dict(meta.get("review_score") or {})
    review["known_limitation"] = (
        "Fund names come from the linked filing. The SEC yearly series list can lag renames; "
        "those differences are labeled on the row."
    )
    meta["review_score"] = review
    out["meta"] = meta
    out["rows"] = new_rows
    report["counts"] = {
        "rows": len(new_rows),
        "by_class": dict(classes),
        "by_source": dict(sources),
        "name_text_changed": changed_name,
        "formerly_named_rows": formerly_rows,
        "formerly_named_series": len({r["series_id"] for r in new_rows if r["formerly_named"]}),
        "sec_fetches": len(report["sec_fetches"]),
        "sec_filled_gaps": sources.get("sec_header", 0),
        "unconfirmed_gaps": classes.get("unconfirmed", 0),
        "fetch_blocked": fetch_blocked,
        "fetch_status": fetch_status,
        "by_name_source": dict(name_sources),
        "graded_live": name_sources.get("graded_live", 0),
        "new_clean": name_sources.get("new_clean", 0),
        "changed_clean": name_sources.get("changed_clean", 0),
    }
    return out, report



def relabel_formerly(data: dict, cache_dir: Path) -> tuple[dict, dict]:
    """Rebuild formerly_named from the cache without re-extracting fund names."""
    cache = load_cache(cache_dir, require_expected_years=True)
    changed = 0
    new_rows = []
    for row in data["rows"]:
        formerly = formerly_entries(cache.get(row["series_id"], {}), row["fund_name"])
        updated = dict(row)
        if updated.get("formerly_named") != formerly:
            changed += 1
        updated["formerly_named"] = formerly
        new_rows.append(updated)
    out = dict(data)
    out["rows"] = new_rows
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "counts": {
            "rows": len(new_rows),
            "formerly_named_rows": sum(1 for r in new_rows if r["formerly_named"]),
            "formerly_named_series": len({r["series_id"] for r in new_rows if r["formerly_named"]}),
            "formerly_named_changed_rows": changed,
        },
    }
    return out, report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--in", dest="src", default=str(REPO / "names_policy80.json"))
    ap.add_argument("--out", dest="dest", default=str(REPO / "names_policy80.json"))
    ap.add_argument("--report", default="")
    ap.add_argument("--db", default=str(DB_DEFAULT))
    ap.add_argument("--cache-dir", default=str(CACHE_DEFAULT))
    ap.add_argument(
        "--no-fetch",
        action="store_true",
        help=(
            "do not attempt SEC header fetches for gaps; weekly refresh must "
            "pass this flag. Unconfirmed rows keep the series-list name. "
            "Weekly --no-fetch runs may not apply labeled header fills "
            "(no local header cache; no EDGAR)."
        ),
    )
    ap.add_argument(
        "--relabel-formerly",
        action="store_true",
        help="rebuild formerly_named from the yearly cache only; do not re-extract fund names",
    )
    ap.add_argument(
        "--graded",
        default="",
        help=(
            "published/graded Names JSON. Existing rows with the same series "
            "(and class_id when present) and the same accession keep the graded "
            "live name (name_source=graded_live). Only new or accession-changed "
            "rows are cleaned."
        ),
    )
    args = ap.parse_args(argv)
    data = json.loads(Path(args.src).read_text(encoding="utf-8"))
    if args.relabel_formerly:
        out, report = relabel_formerly(data, Path(args.cache_dir))
    else:
        graded = None
        if args.graded:
            graded = json.loads(Path(args.graded).read_text(encoding="utf-8"))
        out, report = apply(
            data,
            Path(args.db),
            Path(args.cache_dir),
            fetch_gaps=not args.no_fetch,
            graded=graded,
        )
    Path(args.dest).write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.report:
        Path(args.report).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report["counts"], indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
