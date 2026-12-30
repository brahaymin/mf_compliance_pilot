"""Add each passage's filing lineage to the page data: the older filings (all years) whose text has the passage word
for word. Only links a browser check confirmed land on the passage are added (landed_links from
check_waiver_landing.mjs); the rest are left out.

  python scripts/add_lineage.py waivers_sample.json all_years.json landed1.json [landed2.json ...]
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict


def main() -> int:
    page_path, all_path, *landed_paths = sys.argv[1:]
    page = json.load(open(page_path))
    every = json.load(open(all_path))
    landed = {l["link"] for p in landed_paths for l in json.load(open(p))["landed_links"]}
    older = defaultdict(list)
    for p in every["passages"]:
        older[(p["family"], p["trust"], p["quote"])].extend(p["cites"])
    added = 0
    for p in page["passages"]:
        have = {c["accession"] for c in p["cites"]}
        for c in older[(p["family"], p["trust"], p["quote"])]:
            if c["accession"] in have or c["url"] + c["fragment"] not in landed:
                continue
            have.add(c["accession"])
            p["cites"].append(c)
            added += 1
        p["cites"].sort(key=lambda c: c["date"], reverse=True)
    json.dump(page, open(page_path, "w"), ensure_ascii=False, separators=(",", ":"))
    print("older filings added:", added)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
