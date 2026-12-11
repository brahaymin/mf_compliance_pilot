#!/usr/bin/env python3
"""Build the published dataset definitions the site and the MCP server both read.

One definition per tab, in datasets/<id>.json, plus datasets/index.json listing them. A definition
holds everything needed to answer a question the same way the page does:
  - the data file and a sha256 fingerprint of its exact bytes (the MCP refuses data that does not
    match, so it can only ever serve what the site serves);
  - the fields (name, type, meaning);
  - the labels and the rule behind each (generated from scripts/names_labels.py, never retyped);
  - the filters a person can use on the page (query.js on the site and mcp/datasets.py in the MCP
    both apply them, and tests/test_dataset_parity.py proves they return the same rows).

  python scripts/build_datasets.py          # write
  python scripts/build_datasets.py --check  # exit 1 if a definition is out of date (CI)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import names_labels  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "datasets"
SITE = "https://mfcompliancepilot.vercel.app/"

NAMES_FIELDS = [
    ("fund_name", "text", "Fund name as the linked filing prints it."),
    ("series_id", "text", "SEC series ID of the fund (S000...)."),
    ("sec_list_name", "text", "Fund name on the SEC's yearly series list, when it differs."),
    ("filing_date", "date", "Date the filing was made (YYYY-MM-DD)."),
    ("form", "text", "SEC form: 485BPOS (prospectus) or 497 (supplement or re-filed prospectus)."),
    ("accession", "text", "SEC accession number of the filing."),
    ("policy_sentence", "text", "The fund's 80% investment policy, or a notice about it, word for word from the filing."),
    ("sec_filing_url", "url", "Link to the filing document with the sentence highlighted (exact spot)."),
    ("row_role", "text", "'policy' (the 80% policy) or 'notice' (e.g. a liquidation notice; not the policy itself)."),
    ("labels", "list", "Status labels (see labels)."),
    ("status_note", "text", "One plain-English line explaining the labels, with dates."),
    ("note", "text", "Other note on the row."),
    ("name_note", "text", "Note on the fund name (e.g. the SEC list shows a different name)."),
    ("formerly_named", "list", "Earlier SEC series-list names, with years."),
    ("other_funds_count", "number", "Other funds described in the same filing document."),
    ("name_class", "text", "How the shown name relates to the SEC list name (same / typography / rename)."),
    ("trust", "text", "Registrant (trust) of the fund, from the filing's SEC header. Blank if not known (see id_match)."),
    ("cik", "text", "SEC CIK of the trust (digits). Blank if not known (see id_match)."),
    ("file_no_811", "text", "Investment Company Act file number of the trust (811-...). Blank if not matched or not in the filing header."),
    ("share_classes", "list", "Share classes of the fund: class_contract_id (C000...), class_name, ticker (blank if none), source (header or sec_ticker_file)."),
    ("tickers", "list", "Tickers of the fund's share classes (uppercase). Empty if none or not known (see id_match)."),
    ("id_match", "text", "Where the identifiers come from: 'header' (fund tied to its series by the filing's SEC header) or 'sec_list' (exact name on the SEC fund list): all identifiers; 'header_filer' (the filing's SEC header lists the series and has a single filer): trust, CIK and 811- only, no share classes or tickers; 'header_series' (the same, plus the share classes and tickers the header lists under that series ID); blank: none (never guessed)."),
]

NAMES_FILTERS = [
    {"id": "q", "type": "text", "label": "Search",
     "help": "Fund name, ticker, trust, CIK, series ID, date, form, policy wording, label or note.",
     "fields": ["fund_name", "sec_list_name", "series_id", "filing_date", "form", "policy_sentence", "note",
                "name_note", "formerly_named[].name", "formerly_named[].years", "labels@label", "status_note",
                "tickers", "trust", "cik", "file_no_811"]},
    {"id": "ticker", "type": "token", "label": "Ticker", "field": "tickers",
     "help": "One or more tickers (any case, separated by commas or spaces); rows of funds with any of them."},
    {"id": "label", "type": "any_of", "label": "Label", "field": "labels", "options_from": "labels",
     "help": "Rows that carry any of these labels."},
    {"id": "form", "type": "equals", "label": "Form", "field": "form", "options": ["485BPOS", "497"]},
    {"id": "role", "type": "equals", "label": "Row type", "field": "row_role", "options": ["policy", "notice"]},
    {"id": "filed_from", "type": "date_min", "label": "Filed on or after", "field": "filing_date"},
    {"id": "filed_to", "type": "date_max", "label": "Filed on or before", "field": "filing_date"},
    {"id": "latest_only", "type": "exclude_label", "label": "Latest filing per fund only", "field": "labels",
     "value": "earlier_filing"},
    {"id": "series_id", "type": "equals", "label": "Series ID", "field": "series_id"},
]


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def names_definition() -> dict:
    data_file = REPO / "names_policy80.json"
    data = json.loads(data_file.read_text(encoding="utf-8"))
    meta = data.get("meta") or {}
    ver = meta.get("verification") or {}
    return {
        "schema": "mf_pilot.dataset/1",
        "id": "names",
        "title": "Names Rule: 80% investment policies",
        "page": SITE + "index.html",
        "data": "names_policy80.json",
        "rows_path": "rows",
        "data_sha256": sha256_file(data_file),
        "generated_at": meta.get("generated_at"),
        "row_count": len(data.get("rows") or []),
        "key": ["accession", "series_id"],
        "citation_fields": ["accession", "filing_date", "form", "sec_filing_url"],
        "fields": [{"name": n, "type": t, "description": d} for n, t, d in NAMES_FIELDS],
        "labels": {k: {"label": v[0], "rule": v[1]} for k, v in names_labels.LABELS.items()},
        "filters": NAMES_FILTERS,
        "default_sort": [{"field": "fund_name", "order": "asc"}, {"field": "series_id", "order": "asc"},
                         {"field": "filing_date", "order": "desc"}],
        "quality": {
            "quote_check": "Every policy sentence appears in its filing word for word.",
            "exact_spot_links": "Every link opens the filing with that sentence highlighted (checked for every row).",
            "person_review": ver.get("person_review"),
            "rows_checked": ver.get("rows"),
            "checked_at": ver.get("checked_at"),
        },
        "search": {"title": "fund_name", "text": "policy_sentence", "kind": "Names Rule: 80% policy",
                   "status": "Quote and link checked against the filing"},
        "methodology": "Every rule and label: mf_compliance docs/rules-and-labels.md (master list).",
        "not_advice": "Pilot data from public SEC EDGAR filings; not legal or compliance advice.",
    }


LIBRARY_FIELDS = [
    ("kind", "text", "'waivers' (sales-charge waiver), 'breakpoints' (sales-charge breakpoint) or 'privileges' (discount privilege such as rights of accumulation or a letter of intent)."),
    ("kind_label", "text", "Plain name of the kind."),
    ("fund_name", "text", "Fund the row is about, as the filing names it; 'All funds of <trust>' when the filing says it applies to all its funds."),
    ("trust", "text", "Registrant (trust) that made the filing."),
    ("class_scope", "text", "Share classes the row applies to, as the filing says ('all' when not limited)."),
    ("series_ids", "list", "SEC series IDs of the funds the row applies to."),
    ("tickers", "list", "Tickers of the share classes the row applies to (uppercase), when known."),
    ("accession", "text", "SEC accession number of the filing."),
    ("form", "text", "SEC form of the filing (485BPOS or 497)."),
    ("filing_date", "date", "Date the filing was made (YYYY-MM-DD)."),
    ("quote", "text", "The filing's own words, word for word."),
    ("summary", "text", "One line built from the fields read from the quote (who qualifies, conditions, limits, or the breakpoint range)."),
    ("section_heading", "text", "Heading of the filing section the quote is under."),
    ("charge_type", "text", "Sales charge the waiver applies to: front_end, cdsc or other."),
    ("category", "text", "Kind of waiver or privilege (e.g. retirement_plan, employee, rights_of_accumulation)."),
    ("sec_filing_url", "url", "Link to the filing; opens at the quoted sentence when exact_spot is true."),
    ("exact_spot", "boolean", "True when the link highlights the quote (one sentence); false for table rows."),
    ("labels", "list", "Status labels (see labels)."),
]

LIBRARY_FILTERS = [
    {"id": "q", "type": "text", "label": "Search",
     "help": "Fund name, trust, ticker, series ID, words of the filing, category or date.",
     "fields": ["fund_name", "trust", "tickers", "series_ids", "quote", "summary", "section_heading", "category",
                "kind_label", "accession", "filing_date"]},
    {"id": "kind", "type": "any_of", "label": "Kind", "field": "kind",
     "options": ["waivers", "breakpoints", "privileges"]},
    {"id": "ticker", "type": "token", "label": "Ticker", "field": "tickers",
     "help": "One or more tickers (any case, separated by commas or spaces)."},
    {"id": "series_id", "type": "any_of", "label": "Series ID", "field": "series_ids"},
    {"id": "filed_from", "type": "date_min", "label": "Filed on or after", "field": "filing_date"},
    {"id": "filed_to", "type": "date_max", "label": "Filed on or before", "field": "filing_date"},
]


def library_definition() -> dict:
    data_file = REPO / "rules_library.json"
    data = json.loads(data_file.read_text(encoding="utf-8"))
    meta = data.get("meta") or {}
    return {
        "schema": "mf_pilot.dataset/1",
        "id": "library",
        "title": "Sales-charge waivers, breakpoints and discount privileges",
        "page": SITE + "library.html",
        "data": "rules_library.json",
        "rows_path": "rows",
        "data_sha256": sha256_file(data_file),
        "generated_at": meta.get("generated_at"),
        "row_count": len(data.get("rows") or []),
        "key": ["accession", "kind", "quote"],
        "citation_fields": ["accession", "filing_date", "form", "sec_filing_url"],
        "fields": [{"name": n, "type": t, "description": d} for n, t, d in LIBRARY_FIELDS],
        "labels": {"unchecked": {"label": "Not yet checked by a person",
                                 "rule": "Every row until a person has checked a random sample of this dataset."}},
        "filters": LIBRARY_FILTERS,
        "default_sort": [{"field": "fund_name", "order": "asc"}, {"field": "kind", "order": "asc"},
                         {"field": "filing_date", "order": "asc"}],
        "quality": {
            "quote_check": "Every quote appears in its filing word for word.",
            "fund_tie": "Every row is tied to SEC series IDs by the fund's exact SEC list name or an all-funds statement.",
            "person_review": None,
            "filings": meta.get("filings"),
        },
        "search": {"title": "fund_name", "text": "quote", "kind_field": "kind_label",
                   "status": "Quote matched word for word; not yet checked by a person"},
        "methodology": meta.get("method"),
        "not_advice": "Pilot data from public SEC EDGAR filings; not legal or compliance advice.",
    }


def build() -> dict[str, dict]:
    defs = {"names": names_definition(), "library": library_definition()}
    index = {"schema": "mf_pilot.datasets/1",
             "datasets": [{"id": k, "title": v["title"], "definition": f"datasets/{k}.json",
                           "data_sha256": v["data_sha256"], "row_count": v["row_count"]}
                          for k, v in defs.items()]}
    return {"index": index, **defs}


def render(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    stale = []
    for name, obj in build().items():
        p = OUT / f"{name}.json"
        text = render(obj)
        if a.check:
            if not p.exists() or p.read_text(encoding="utf-8") != text:
                stale.append(str(p.relative_to(REPO)))
        else:
            OUT.mkdir(exist_ok=True)
            p.write_text(text, encoding="utf-8", newline="\n")
    if a.check:
        print(json.dumps({"stale": stale}))
        return 1 if stale else 0
    print(json.dumps({"written": sorted(build())}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
