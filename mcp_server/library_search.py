"""One search across every published dataset: the engine behind the site's Search page (api/search.py) and
the MCP tool search_library. Both call search() on the same published files, so they always agree.

A row matches when every word of the question (or "quoted phrase") appears in the fields the dataset's own
Search box covers (its "q" filter). Rows are ranked by where the words are found: fund name and tickers first,
then the rule's text, then other fields; ties go to the newest filing. Optional filters are the dataset's own
(datasets/<id>.json), applied exactly as its page applies them.
"""
from __future__ import annotations

import re
from typing import Any

import datasets as D

MAX_LIMIT = 100
SNIPPET = 320


def terms(q: str) -> list[str]:
    q = (q or "").lower()
    phrases = re.findall(r'"([^"]+)"', q)
    rest = re.sub(r'"[^"]*"', " ", q)
    return [p.strip() for p in phrases if p.strip()] + [w for w in re.split(r"[\s,;]+", rest) if w]


def _text_filter(definition: dict) -> dict | None:
    return next((f for f in definition.get("filters") or [] if f["id"] == "q" and f["type"] == "text"), None)


def snippet(text: str, words: list[str], size: int = SNIPPET) -> str:
    text = " ".join((text or "").split())
    if len(text) <= size:
        return text
    low = text.lower()
    hits = [low.find(w) for w in words if low.find(w) >= 0]
    start = max(0, min(hits) - size // 4) if hits else 0
    start = text.rfind(" ", 0, start) + 1 if start else 0
    out = text[start:start + size]
    return ("… " if start else "") + out.rsplit(" ", 1)[0] + " …"


def _score(row: dict, words: list[str], ds: D.Dataset, fields: list[str]) -> int | None:
    s = ds.definition.get("search") or {}
    title = D.field_text(row, s.get("title", ""), ds.definition).lower() if s.get("title") else ""
    tickers = [t.lower() for t in D._as_list(row.get("tickers"))]
    body = D.field_text(row, s.get("text", ""), ds.definition).lower() if s.get("text") else ""
    everything = " ".join(D.field_text(row, f, ds.definition) for f in fields).lower()
    score = 0
    for w in words:
        if w not in everything:
            return None
        score += 6 if w in tickers else 4 if w in title else 2 if w in body else 1
    return score


def item(row: dict, ds: D.Dataset, words: list[str], score: int) -> dict:
    d = ds.definition
    s = d.get("search") or {}
    cite = {k: row.get(k) for k in d.get("citation_fields") or []}
    return {
        "dataset": d["id"], "dataset_title": d["title"], "score": score,
        "title": D.field_text(row, s.get("title", ""), d),
        "kind": row.get(s["kind_field"]) if s.get("kind_field") else s.get("kind"),
        "status": s.get("status"),
        "snippet": snippet(D.field_text(row, s.get("text", ""), d), words),
        "summary": row.get("summary"),
        "trust": row.get("trust"), "tickers": row.get("tickers") or [],
        "filing_date": row.get("filing_date"), "form": row.get("form"), "accession": row.get("accession"),
        "sec_filing_url": row.get("sec_filing_url"), "citation": cite,
        "key": {k: row.get(k) for k in d.get("key") or []},
    }


def search(source: D.Source, q: str, dataset: str | None = None, filters: dict | None = None,
           limit: int = 20, offset: int = 0) -> dict:
    """Search the published datasets. filters apply only with one dataset (they are that dataset's own)."""
    words = terms(q)
    if not words and not filters:
        raise D.DatasetError("type at least one word to search for")
    ids = [dataset] if dataset else [d["id"] for d in source.index()["datasets"]]
    if filters and not dataset:
        raise D.DatasetError("filters need a dataset (each dataset has its own filters; see describe_dataset)")
    hits, versions, counts = [], {}, {}
    for i in ids:
        ds = source.dataset(i)
        tf = _text_filter(ds.definition)
        if not tf:
            continue
        rows = D.apply(ds.rows, ds.definition, filters or {}) if filters else ds.rows
        n = 0
        for r in rows:
            sc = _score(r, words, ds, tf["fields"]) if words else 1
            if sc is not None:
                hits.append((sc, r.get("filing_date") or "", item(r, ds, words, sc)))
                n += 1
        counts[i] = n
        versions[i] = {"generated_at": ds.definition.get("generated_at"),
                       "data_sha256": ds.definition["data_sha256"][:12], "rows": ds.definition.get("row_count")}
    hits.sort(key=lambda h: (-h[0], tuple(-ord(c) for c in h[1])))
    limit = max(1, min(int(limit), MAX_LIMIT))
    offset = max(0, int(offset))
    page = [h[2] for h in hits[offset:offset + limit]]
    return {"query": q, "terms": words, "dataset": dataset, "filters": filters or {},
            "total_matching": len(hits), "by_dataset": counts, "offset": offset, "returned": len(page),
            "more": offset + len(page) < len(hits), "versions": versions, "results": page,
            "not_advice": "Pilot data from public SEC EDGAR filings; not legal or compliance advice."}
