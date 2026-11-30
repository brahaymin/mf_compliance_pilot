#!/usr/bin/env python3
"""Apply filing-first fund names and formerly-named labels to names_policy80.json.

DB-first and read-only (mode=ro, PRAGMA query_only=ON). For each Names row, the
displayed fund_name is the name the stored filing uses for that Series ID
(iXBRL / SGML SERIES-NAME, else a unique document match). SEC header fetches
are used only for remaining gaps and are labeled by source; if the fetch fails,
the gap is reported and the list name is kept with an unconfirmed label (never
guessed).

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
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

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
                extras += 1
                j += 1
            else:
                break
        if ti == m and (j - i) <= m + max_extra:
            parts = [re.escape(w) for w in words[i:j]]
            gap = r"[\s\-/,]*"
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


def surface_form(raw: str, name: str, text: str | None = None) -> str | None:
    """Return the filing's own spelling of name, or None if not present."""
    toks = tokens(name)
    if not toks:
        return None
    text = text if text is not None else visible_text(raw)
    gap = r"[\s\-/,®™©.'’]*"
    pat = re.compile(gap.join(re.escape(tok) for tok in toks), re.I)
    match = pat.search(text)
    if not match:
        return None
    surface = re.sub(r"\s+", " ", match.group(0)).strip()
    return surface or None


GENERIC_HEADINGS = {
    "fund summary", "summary", "summary section", "important information about the fund",
    "important information", "ticker", "the fund", "the funds", "prospectus",
    "additional information", "fund", "etf",
}

PREFIX_STRIP_RE = re.compile(
    r"^(?:fund\s+summary|summary(?:\s+(?:section|information))?|supplement(?:\s+dated)?|"
    r"prospectus|important information(?:\s+about\s+the\s+fund)?)(?:\s*[:.—–-]*)\s*",
    re.I,
)
SUFFIX_STRIP_RE = re.compile(
    r"\s*(?:[—–-]\s*)?(?:fund\s+summary|"
    r"class\s+[A-Z0-9]+(?:\s*\([^)]*\))?\s+shares|"
    r"\(the\s+.{0,3}fund.{0,3}\)|"
    r"ticker:\s*[A-Z]{2,5}|"
    r"(?:class\s+)?ticker\s*/\s*(?:stock\s+)?exchange\b.*|"
    r"ticker\s*/\s*exchange\b.*)\s*$",
    re.I,
)
FORMERLY_PAREN_RE = re.compile(
    r"\s*\(\s*(?:formerly|prior\s+to)\b[^)]*\)\s*$",
    re.I,
)
EXCHANGE_TAIL_RE = re.compile(
    r"(?i)\s*(?:[—–-]\s*)?(?:listed\s+on\s+)?(?:the\s+)?"
    r"(?:NYSE(?:\s+Arca|\s+American)?|Cboe(?:\s+BZX(?:\s+Exchange)?)?|"
    r"NASDAQ(?:\s+Stock\s+Market)?)\s*$",
)


def clean_fund_name(value: str) -> str | None:
    """Strip heading junk and reject generic or overlong strings."""
    text = visible_text(value)
    if not text:
        return None
    cut = re.split(
        r"(?:\s+[—–-]\s+)?(?:FUND SUMMARY|Fund Summary|Important Information|Principal Investment|THE “FUND” SEEKS|The Fund seeks)\b",
        text,
        maxsplit=1,
        flags=re.I,
    )[0]
    text = PREFIX_STRIP_RE.sub("", cut).strip(" :-—–")
    text = re.sub(r"(?i)^(?:risk/?return\s+summary(?:\s+information)?|summary(?:\s+section)?)\s*[:.\-—–]*\s*", "", text)
    text = SUFFIX_STRIP_RE.sub("", text).strip(" :-—–")
    text = re.sub(r"(?i)\s*(?:[—–-]\s*)?(?:summary(?:\s+(?:section|information))?|risk/?return\s+summary(?:\s+information)?)\s*$", "", text)
    text = re.sub(r"(?i)\s+nasdaq\s*$", "", text)
    text = EXCHANGE_TAIL_RE.sub("", text)
    text = FORMERLY_PAREN_RE.sub("", text).strip(" :-—–")
    text = re.sub(r"\s+", " ", text).strip(" :-—–")
    if len(text) > 160 or len(text) < 8:
        return None
    key = typography_key(text)
    if not key or key in GENERIC_HEADINGS:
        return None
    if key.startswith("ticker "):
        return None
    return text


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


def ixbrl_series_names(raw: str) -> dict[str, str]:
    """Map series_id -> RiskReturnHeading text bound to that series, following ix:continuation."""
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
    picked: dict[str, str] = {}
    for sid, names in found.items():
        named = [n for n in names if re.search(r"\b(Funds?|ETFs?|Portfolios?|Trust)\b", n, re.I) and len(n) <= 120]
        pool = named or [n for n in names if len(n) <= 120]
        if not pool:
            continue
        picked[sid] = max(pool, key=len)
    return picked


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


def load_cache(cache_dir: Path) -> dict[str, dict[int, str]]:
    """Load series_id -> {year: series_name} from every yearly cache file.

    Some SEC yearly files (2012, 2015, 2017) have a title or blank row above
    the header, and 2012 also has a dash underline row. Find the header in
    each file rather than assuming it is on line 1.
    """
    sn: dict[str, dict[int, str]] = defaultdict(dict)
    for path in sorted(Path(cache_dir).glob("series_class_*.csv")):
        m = re.search(r"(20\d{2})", path.name)
        if not m:
            continue
        year = int(m.group(1))
        for sid, name in iter_series_class_rows(path):
            sn[sid][year] = name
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


def fetch_header_names(cik: str, accession: str, timeout: int = 20) -> tuple[dict[str, str] | None, str]:
    """Fair-access header fetch. Returns (map or None, status). Never uses the SEC identity file."""
    acc_flat = accession.replace("-", "")
    url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc_flat}/{accession}.hdr.sgml"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "MFCompliancePilot/1.0 (research; filing-header read-only)",
            "Accept": "text/plain,text/html,application/xml;q=0.9,*/*;q=0.8",
        },
    )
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
    ix = ixbrl_series_names(raw)
    if sid in ix and is_plausible_fund_name(ix[sid], list_name):
        bound, bound_src = ix[sid], "filing_ixbrl"
    if bound is None:
        sg = sgml_series_names(raw)
        if sid in sg and is_plausible_fund_name(sg[sid], list_name):
            bound, bound_src = sg[sid], "filing_sgml"

    text = visible_text(raw)
    surface = surface_form(raw, list_name, text=text)
    near = None if surface else find_near_name(raw, list_name)
    in_filing = surface or near

    if bound and in_filing:
        if essentially_same(bound, list_name) or essentially_same(bound, in_filing):
            return bound, bound_src
        # If the list name itself appears, only keep a bound heading that still
        # shares most of the list tokens (a real rename, not a wrong series).
        want, have = set(tokens(list_name)), set(tokens(bound))
        overlap = len(want & have)
        if overlap >= max(3, int(0.7 * len(want))):
            return bound, bound_src
        return in_filing, "filing_text"
    if bound:
        return bound, bound_src
    if in_filing:
        return in_filing, "filing_text"
    candidates = candidate_names(raw)
    tmatch = ticker_name_match(raw, tickers, candidates)
    if tmatch and is_plausible_fund_name(tmatch, list_name):
        return tmatch, "filing_text"
    geo = geography_or_name_tiebreak(list_name, candidates)
    if geo:
        return geo, "filing_text"
    umatch = unique_document_match(list_name, candidates)
    if umatch and is_plausible_fund_name(umatch, list_name):
        return umatch, "filing_text"
    return None, None


def apply(data: dict, db_path: Path, cache_dir: Path, fetch_gaps: bool = True) -> tuple[dict, dict]:
    rows = data["rows"]
    accessions = sorted({r["accession"] for r in rows})
    series_ids = sorted({r["series_id"] for r in rows})
    con = open_db(db_path)
    try:
        paths, urls, tickers = load_paths_and_tickers(con, accessions, series_ids)
    finally:
        con.close()
    cache = load_cache(cache_dir)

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

    new_rows = []
    for row in rows:
        raw = texts.get(row["accession"]) or ""
        list_name = row["fund_name"]
        filing_name, source = extract_for_row(row, raw, sorted(tickers.get(row["series_id"], [])))
        if filing_name is None and fetch_gaps and not fetch_blocked:
            cik = cik_from_url(urls.get(row["accession"]), row["accession"])
            if cik:
                time.sleep(0.5)  # fair access, well under 2 req/s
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
    }
    return out, report



def relabel_formerly(data: dict, cache_dir: Path) -> tuple[dict, dict]:
    """Rebuild formerly_named from the cache without re-extracting fund names."""
    cache = load_cache(cache_dir)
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
    ap.add_argument("--no-fetch", action="store_true", help="do not attempt SEC header fetches for gaps")
    ap.add_argument(
        "--relabel-formerly",
        action="store_true",
        help="rebuild formerly_named from the yearly cache only; do not re-extract fund names",
    )
    args = ap.parse_args(argv)
    data = json.loads(Path(args.src).read_text(encoding="utf-8"))
    if args.relabel_formerly:
        out, report = relabel_formerly(data, Path(args.cache_dir))
    else:
        out, report = apply(data, Path(args.db), Path(args.cache_dir), fetch_gaps=not args.no_fetch)
    Path(args.dest).write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.report:
        Path(args.report).write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report["counts"], indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
