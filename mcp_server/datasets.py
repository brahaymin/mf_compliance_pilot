"""Dataset loader and filter engine for the MCP server (the twin of query.js on the site).

The filters a person can use on a site page are listed in that page's dataset definition
(datasets/<id>.json). This module applies exactly those filters, with the same rules as query.js;
tests/test_dataset_parity.py runs the same questions through both and fails on any difference.

Data comes from the database, through the API (default: DATABASE below, the same address the site's
pages read), or from a local copy of the site's data files (tests). Every data set is checked against the
sha256 fingerprint in its definition before use, so the MCP can only serve the exact release the site
serves.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SITE = "https://mfcompliancepilot.vercel.app/"
# The database, through the API: one address per data set, by name (datasets/names.json -> datasets_names).
DATABASE = "https://mf-api-ochre.vercel.app/api/site-data/"
CACHE_SECONDS = 600


def data_set_name(rel: str) -> str:
    """The database's name for a data file: 'datasets/names.json' -> 'datasets_names'."""
    return re.sub(r"[^a-z0-9]+", "_", rel.lower().removesuffix(".json")).strip("_")


class DatasetError(ValueError):
    """A question the published data cannot answer (unknown dataset, filter or record)."""


# ---------------------------------------------------------------- filter engine (mirror of query.js)

def _js_str(v: Any) -> str:
    """String(v) as JavaScript would print it, for the value types found in the data."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float) and math.isfinite(v) and v == int(v):
        return str(int(v))
    if isinstance(v, list):
        return " ".join(_js_str(x) for x in v)
    return str(v)


def field_text(row: dict, spec: str, definition: dict) -> str:
    if "@" in spec:
        name = spec.split("@", 1)[0]
        labels = definition.get("labels") or {}
        ids = row.get(name)
        if not isinstance(ids, list):
            return ""
        return " ".join((labels.get(i) or {}).get("label") or i for i in ids)
    if "[]." in spec:
        name, sub = spec.split("[].", 1)
        items = row.get(name)
        if not isinstance(items, list):
            return ""
        return " ".join(_js_str(it.get(sub)) if isinstance(it, dict) else "" for it in items)
    return _js_str(row.get(spec))


def _as_list(v: Any) -> list[str]:
    if v is None or v == "":
        return []
    if isinstance(v, list):
        return [_js_str(x) for x in v if x not in ("", None)]
    return [_js_str(v)]


def _is_empty(v: Any) -> bool:
    return v is None or v == "" or v is False or (isinstance(v, list) and not v)


def _make_test(f: dict, value: Any, definition: dict):
    t = f["type"]
    if t == "text":
        q = _js_str(value).strip().lower()
        if not q:
            return None
        return lambda row: q in " ".join(field_text(row, s, definition) for s in f["fields"]).lower()
    if t == "any_of":
        wanted = _as_list(value)
        if not wanted:
            return None
        return lambda row: any(w in _as_list(row.get(f["field"])) for w in wanted)
    if t == "token":
        # whole-word match on a list field (e.g. tickers), ignoring case; "a, b c" asks for any of them
        tokens = [w.upper() for v in _as_list(value) for w in re.split(r"[ \t\r\n,]+", v) if w]
        if not tokens:
            return None
        return lambda row: any(w in [x.upper() for x in _as_list(row.get(f["field"]))] for w in tokens)
    if t == "equals":
        eq = _js_str(value)
        return lambda row: _js_str(row.get(f["field"])) == eq
    if t == "date_min":
        lo = _js_str(value)
        return lambda row: (d := _js_str(row.get(f["field"]))) != "" and d >= lo
    if t == "date_max":
        hi = _js_str(value)
        return lambda row: (d := _js_str(row.get(f["field"]))) != "" and d <= hi
    if t == "exclude_label":
        return lambda row: f["value"] not in _as_list(row.get(f["field"]))
    raise DatasetError(f"unknown filter type: {t}")


def apply(rows: list[dict], definition: dict, state: dict | None) -> list[dict]:
    """Rows matching every filter in state ({filter id: value}), in data order."""
    by_id = {f["id"]: f for f in definition.get("filters") or []}
    tests = []
    for fid, value in (state or {}).items():
        if fid not in by_id:
            raise DatasetError(f"unknown filter: {fid}. Filters for {definition.get('id')}: {sorted(by_id)}")
        if _is_empty(value):
            continue
        test = _make_test(by_id[fid], value, definition)
        if test:
            tests.append(test)
    return [r for r in rows if all(t(r) for t in tests)]


def key_of(row: dict, definition: dict) -> str:
    return "|".join(_js_str(row.get(k)) for k in definition.get("key") or [])


# ---------------------------------------------------------------- loading the published files

@dataclass
class Dataset:
    definition: dict
    rows: list[dict]
    meta: dict
    loaded_at: float = field(default_factory=time.time)

    @property
    def id(self) -> str:
        return self.definition["id"]


class Source:
    """The database (through the API), or a local copy of the site's data files (a folder laid out like the site)."""

    def __init__(self, base: str | Path = DATABASE, user_agent: str = "mf-pilot-mcp/1 (read-only)"):
        self.base = base
        self.ua = user_agent
        self._cache: dict[str, Dataset] = {}
        self._index: tuple[float, dict] | None = None

    def _read(self, rel: str) -> bytes:
        if isinstance(self.base, Path) or not str(self.base).startswith("http"):
            return (Path(self.base) / rel).read_bytes()
        if str(self.base).rstrip("/").endswith("/api/site-data"):
            url = str(self.base).rstrip("/") + "/" + data_set_name(rel)
        else:
            url = urllib.parse.urljoin(str(self.base), rel)
        req = urllib.request.Request(url, headers={"User-Agent": self.ua, "Cache-Control": "no-cache"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read()

    def index(self) -> dict:
        if self._index and time.time() - self._index[0] < CACHE_SECONDS:
            return self._index[1]
        idx = json.loads(self._read("datasets/index.json"))
        self._index = (time.time(), idx)
        return idx

    def dataset(self, dataset_id: str) -> Dataset:
        known = {d["id"]: d for d in self.index()["datasets"]}
        if dataset_id not in known:
            raise DatasetError(f"unknown dataset: {dataset_id}. Available: {sorted(known)}")
        cached = self._cache.get(dataset_id)
        if cached and time.time() - cached.loaded_at < CACHE_SECONDS:
            return cached
        definition = json.loads(self._read(known[dataset_id]["definition"]))
        raw = self._read(definition["data"])
        digest = hashlib.sha256(raw).hexdigest()
        if digest != definition["data_sha256"]:
            raise DatasetError(
                f"{dataset_id}: published data does not match its definition (sha256 {digest[:12]} vs "
                f"{definition['data_sha256'][:12]}); the site may be mid-deploy. Try again shortly.")
        data = json.loads(raw)
        rows = data
        for part in (definition.get("rows_path") or "").split("."):
            if part:
                rows = rows[part]
        ds = Dataset(definition=definition, rows=rows, meta=data.get("meta") or {})
        self._cache[dataset_id] = ds
        return ds


def page_link(definition: dict, state: dict | None) -> str:
    """Link to the site page showing the same filtered view (filters in the address)."""
    params = []
    for k, v in (state or {}).items():
        if _is_empty(v):
            continue
        if isinstance(v, list):
            params.extend((k, _js_str(x)) for x in v)
        elif v is True:
            params.append((k, "1"))
        else:
            params.append((k, _js_str(v)))
    q = urllib.parse.urlencode(params)
    return definition["page"] + ("?" + q if q else "")
