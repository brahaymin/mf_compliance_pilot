#!/usr/bin/env python3
"""Independent check of every Names link: does the highlight land on the policy sentence shown?

For each row of names_policy80.json:
  - the link is a primary document (not an -index page) in the row's accession folder;
  - its #:~:text= fragment parses, and its FIRST match in the document's browser-visible text
    (the one Chrome, Edge and Safari scroll to and highlight) is exactly the row's
    policy_sentence (whitespace-normalized);
  - the match count is recorded (1 = unique).
Documents come from a local cache of live sec.gov documents (<accession-folder>__<file>.gz).
With --live N, N random documents are fetched again from sec.gov (SEC_USER_AGENT, at most
1 request per second, scripts/sec_rate.py) and must return HTTP 200 with the same content as the cache (R57).
The identity value is never printed or written.

  python scripts/check_names_highlights.py --docs DIR [--live 25] [--only-new] --out publish/names_highlight_check.json
Exit 0 only if every row passes.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import random
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import anchors  # noqa: E402
import sec_rate  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
FOLD = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
                      "‑": "-", "‐": "-", "−": "-"})
PRIMARY = re.compile(r"^https://www\.sec\.gov/Archives/edgar/data/\d+/(\d{18})/(?![^/]*-index\.html?$)"
                     r"[A-Za-z0-9._-]+\.(?:htm|html|txt)$", re.I)


# sec.gov adds its own loader script to every document it serves, with a path that changes on each
# request: <script type="text/javascript"  src="/h2X02R9q/Pyy/..."></script>. It is not part of the filing.
SEC_LOADER = re.compile(rb'<script type="text/javascript"\s+src="/[A-Za-z0-9_/-]+"></script>')


def filing_bytes(raw: bytes) -> bytes:
    """A served document without the sec.gov loader script, for comparing two downloads."""
    return SEC_LOADER.sub(b"", raw)


def norm(s: str) -> str:
    return anchors.norm_space(s).translate(FOLD).lower()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--docs", required=True)
    ap.add_argument("--live", type=int, default=0)
    ap.add_argument("--out", required=True)
    ap.add_argument("--only-new", action="store_true",
                    help="check only the rows the last daily update added (publish/names_daily_new_rows.json)")
    a = ap.parse_args(argv)
    rows = json.loads((REPO / "names_policy80.json").read_text(encoding="utf-8"))["rows"]
    if a.only_new:
        new = {tuple(k) for k in json.loads((REPO / "publish" / "names_daily_new_rows.json")
                                            .read_text(encoding="utf-8"))["rows"]}
        rows = [r for r in rows if (r["series_id"], r["accession"]) in new]
        if len(rows) != len(new):
            raise SystemExit(f"{len(new) - len(rows)} new rows are missing from names_policy80.json")
    cache = anchors.DocumentCache()
    fails, counts, per_doc = [], {"unique": 0, "first_of_several": 0}, {}
    for r in rows:
        url, _, frag = r["sec_filing_url"].partition("#")
        m = PRIMARY.match(url)
        if not m or m.group(1) != r["accession"].replace("-", ""):
            fails.append({"series_id": r["series_id"], "why": "not a primary document in the accession folder"})
            continue
        path = Path(a.docs) / f"{url.split('/')[-2]}__{url.split('/')[-1]}.gz"
        if not path.exists():
            fails.append({"series_id": r["series_id"], "why": "document not in cache"})
            continue
        per_doc[url] = path
        doc = cache.get(path)
        spans = anchors.fragment_matches(doc.text, "#" + frag, blocks=doc.blocks)
        if not spans:
            fails.append({"series_id": r["series_id"], "why": "highlight matches nothing"})
            continue
        s, e = spans[0]
        if norm(doc.text[s:e]) != norm(r["policy_sentence"]):
            fails.append({"series_id": r["series_id"], "why": "first highlight is not the policy sentence"})
            continue
        counts["unique" if len(spans) == 1 else "first_of_several"] += 1

    live = {"checked": 0, "http_200": 0, "same_as_cache": 0, "failed": []}
    if a.live:
        ua = os.environ.get("SEC_USER_AGENT", "").strip() or os.environ.get("EDGAR_IDENTITY", "").strip()
        if not ua:
            raise SystemExit("set SEC_USER_AGENT (never printed) for --live")
        sample = random.Random(20261202).sample(sorted(per_doc), min(a.live, len(per_doc)))
        with sec_rate.SecGate() as gate:  # SEC fair access: 1 request per second, one SEC script per machine
            fetched = {}
            for url in sample:
                gate.wait()
                try:
                    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": ua}),
                                                timeout=120) as resp:
                        fetched[url] = (resp.read(), resp.status)
                except Exception as ex:  # noqa: BLE001
                    fetched[url] = ex
        for url in sample:
            live["checked"] += 1
            if isinstance(fetched[url], Exception):
                live["failed"].append({"url": url, "why": type(fetched[url]).__name__})
                continue
            body, code = fetched[url]
            live["http_200"] += code == 200
            cached = gzip.decompress(per_doc[url].read_bytes())
            if hashlib.sha256(filing_bytes(body)).digest() == hashlib.sha256(filing_bytes(cached)).digest():
                live["same_as_cache"] += 1
            else:
                live["failed"].append({"url": url, "why": "live document differs from cache"})

    result = {"checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "rows": len(rows),
              "pass": len(rows) - len(fails), "fail": len(fails), "highlight": counts, "fails": fails[:200],
              "live_r57_sample": live}
    Path(a.out).write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "fails"}, indent=1))
    return 0 if not fails and not live["failed"] else 1


if __name__ == "__main__":
    sys.exit(main())
