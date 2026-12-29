#!/usr/bin/env python3
"""Keep only the links a real browser confirmed (scripts/check_waiver_landing.mjs) in the waiver sample.

A passage with no confirmed link is dropped; a change is dropped unless every side's link is confirmed.

  python scripts/filter_waiver_sample.py waivers_sample.json landing.json
"""
import json
import sys


def main() -> int:
    data_path, landing_path = sys.argv[1], sys.argv[2]
    data = json.load(open(data_path, encoding="utf-8"))
    landing = json.load(open(landing_path, encoding="utf-8"))
    good = {x["link"] for x in landing["landed_links"]}
    passages = []
    for p in data["passages"]:
        p["cites"] = [c for c in p["cites"] if c["url"] + c["fragment"] in good]
        if p["cites"]:
            passages.append(p)
    changes = [c for c in data["changes"]
               if all(c[s]["url"] + c[s]["fragment"] in good for s in ("old", "new") if c.get(s))]
    print(f"passages {len(data['passages'])} -> {len(passages)}; changes {len(data['changes'])} -> {len(changes)}")
    data["passages"], data["changes"] = passages, changes
    json.dump(data, open(data_path, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
