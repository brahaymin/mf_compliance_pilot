#!/usr/bin/env python3
"""Build gfa_review.json from the pilot waiver TSV and CEO review markdown.

SEC filing text only. Usage: build_gfa_review.py [TSV] [MD] [OUT]
"""
import csv, json, re, sqlite3, sys
from collections import Counter
from pathlib import Path

D = Path("/workspace/mf_pilot_private/waiver_pilot")
TSV = Path(sys.argv[1]) if len(sys.argv) > 1 else D / "af_core_items.tsv"
MD = Path(sys.argv[2]) if len(sys.argv) > 2 else D / "af_ceo_review.md"
OUT = Path(sys.argv[3]) if len(sys.argv) > 3 else Path(__file__).resolve().parent.parent / "gfa_review.json"
SERIES, ACCESSION = "S000009228", "0000051931-26-001095"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from gfa_filing_urls import fund_urls  # noqa: E402

_con = sqlite3.connect("file:/workspace/mf_compliance/data/mf_compliance.db?mode=ro", uri=True)
_con.execute("PRAGMA query_only=ON")
INDEX, DOC = fund_urls(_con, SERIES, ACCESSION)  # fund (registrant) CIK from the DB, never the accession prefix
_con.close()
FIELDS = ["page", "rule_type", "classes", "charge_type", "plan_types", "summary", "exact_text", "anchor_fragment"]


TIER_RE = re.compile(r"^(.*?)\s+(\d+(?:\.\d+)?%?|none)\s+(\d+(?:\.\d+)?%?|none)\s+(\d+(?:\.\d+)?%?|none|see below)$")


def tier(text):
    m = TIER_RE.match(text.strip())
    assert m, text
    return {"range": m.group(1), "offering": m.group(2), "net": m.group(3), "dealer": m.group(4)}


rows = []
for i, r in enumerate(csv.DictReader(open(TSV, encoding="utf-8"), delimiter="\t"), 1):
    cls = r["share_classes_included"] + (f" (excluded: {r['share_classes_excluded']})" if r["share_classes_excluded"] else "")
    pt = r["plan_types"] + (f" (plan term: {r['plan_term']})" if r["plan_term"] else "")
    rows.append({"row": i, "page": int(r["page"]), "rule_type": r["rule_type"], "classes": cls,
                 "charge_type": r["charge_type"], "plan_types": pt, "summary": r["summary"],
                 "exact_text": r["exact_text"], "anchor_fragment": r["anchor_fragment"],
                 "issue": r["regulator_issue"], "cite": r["regulator_cite"]})
OV = Path(__file__).resolve().parent.parent / "gfa_review_overrides.json"
for k, o in (json.loads(OV.read_text()) if OV.exists() else {}).items():  # preview-only overrides; the TSV is never edited
    r = rows[int(k) - 1]
    r["tsv_anchor_fragment"] = r["anchor_fragment"]
    r["anchor_fragment"] = o.get("anchor_fragment", "")
    r["pending_reason"] = o.get("pending_reason", "")
cnt = Counter(r["issue"] for r in rows)
groups = []
for issue, n in sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0])):
    items = sorted((r for r in rows if r["issue"] == issue), key=lambda r: (r["page"], r["row"]))
    groups.append({"issue": issue, "cite": items[0]["cite"], "rows": items})
tiers = [dict(tier(r["exact_text"]), classes=r["classes"], row=r["row"], page=r["page"], anchor_fragment=r["anchor_fragment"])
         for r in rows if r["rule_type"] == "breakpoint_tier"]
# Open questions: sections and bullets of the md, verbatim.
md = MD.read_text(encoding="utf-8").split("\n## Open questions", 1)[1]
oq, cur = [], None
for line in md.splitlines():
    if line.startswith("### "):
        cur = {"title": line[4:].strip(), "items": []}; oq.append(cur)
    elif line.startswith("- ") and cur:
        cur["items"].append(line[2:].strip())
data = {"fund": "Growth Fund of America", "series_id": "S000009228", "accession": "0000051931-26-001095",
        "filing_date": "2026-10-30", "index_url": INDEX, "doc_url": DOC, "banner": "Pilot review: ungraded, not published.",
        "row_count": len(rows), "groups": groups, "tiers": tiers, "open_questions": oq}
OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
missing = {f: [r["row"] for r in rows if not str(r.get(f, "")).strip()] for f in FIELDS}
print(len(rows), "rows;", len(groups), "groups;", len(tiers), "tiers;", sum(len(s["items"]) for s in oq), "open items")
for f, v in missing.items():
    if v: print("blank", f, len(v), v if len(v) < 20 else v[:20])
