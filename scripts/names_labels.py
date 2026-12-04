#!/usr/bin/env python3
"""Status labels and filing history for the Names page (rule-based, explainable).

Every label is defined in LABELS below and in the master list (mf_compliance
docs/rules-and-labels.md, section "Names page labels"). Each label is set by a fixed text rule,
never by model judgment, so it can be explained and re-run.

Reads names_policy80.json and the cached live documents; adds to each row:
  row_role     "policy" (the fund's 80% investment policy) or "notice" (a sentence that tells
               investors the policy will not be followed, e.g. a liquidation notice)
  labels       list of label ids from LABELS
  status_note  one plain-English line explaining the labels, with dates

  python scripts/names_labels.py --docs DIR [--today 2026-12-02] [--dry-run]
"""
from __future__ import annotations

import argparse
import collections
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import anchors  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
NAMES = REPO / "names_policy80.json"

# id -> (short label shown on the page, rule in plain English). Keep in step with the master list.
LABELS = {
    "liquidating": ("Liquidating",
                    "The filing is a supplement (short notice) that mentions liquidating the fund, or the "
                    "sentence itself does."),
    "may_deviate": ("May deviate from 80% policy",
                    "The sentence, or a supplement, says the fund may deviate from its investment "
                    "policy or strategies."),
    "merger": ("Merger / reorganization",
               "The filing is a supplement that announces a reorganization or merger of the fund."),
    "policy_change_pending": ("Policy change pending",
                              "A supplement announces a change to the fund's 80% policy with an effective "
                              "date that is still in the future."),
    "policy_change_effective": ("Policy change in effect",
                                "A supplement announced a change to the fund's 80% policy with an "
                                "effective date that has passed."),
    "same_text_as_earlier": ("Same text as earlier filing",
                             "The policy sentence is word for word the same as in an earlier filing shown "
                             "for this fund (a re-filed prospectus, not a change)."),
    "earlier_filing": ("Earlier filing",
                       "A later filing is shown for the same fund; the latest one is the current status."),
}

SUPPLEMENT_MAX_CHARS = 40_000          # visible text below this = a supplement-sized notice
# Phrases a fund uses to announce these events about ITSELF. Bare words ("liquidation", "merger",
# "deviation", "reorganization") also appear in strategy, risk and definition text, so they are not
# enough (tests/test_names_labels.py keeps the real false alarms found on 2 Dec 2026).
LIQ = re.compile(r"(plan of liquidation|liquidation of the (?:fund|portfolio)|liquidate the (?:fund|portfolio)|"
                 r"(?:fund|portfolio) (?:will|is expected to) (?:be )?liquidat|"
                 r"positioning the (?:fund|portfolio) for liquidation)", re.I)
DEV = re.compile(r"deviate from (?:its|the (?:fund|portfolio)['\u2019]s) (?:stated )?(?:investment objectives?|"
                 r"(?:principal )?investment strateg|80%|investment polic|names rule polic)", re.I)
MERGER = re.compile(r"(plan of (?:reorganization|merger)|agreement and plan of reorganization|"
                    r"reorganization of (?:the )?[\w\s.,&\u2019'-]{0,120}? into|reorganized into|"
                    r"merger of (?:the )?[\w\s.,&\u2019'-]{0,120}? into|merge[sd]? (?:with and )?into)", re.I)
CHANGE = re.compile(r"(change in (?:non-?fundamental )?investment polic|rule 35d-1|names rule|"
                    r"notice regarding change)", re.I)
EFFECTIVE = re.compile(r"(?:anticipated to be|on or about|effective(?: on| as of)?|will become effective on)\s+"
                       r"((?:January|February|March|April|May|June|July|August|September|October|November|"
                       r"December)\s+\d{1,2},\s+\d{4})", re.I)
FOLD = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
                      "‑": "-", " ": " "})


def norm(s: str) -> str:
    return " ".join((s or "").translate(FOLD).split()).lower()


def doc_path(docs: Path, url: str) -> Path:
    u = url.split("#")[0]
    return docs / f"{u.split('/')[-2]}__{u.split('/')[-1]}.gz"


def effective_date(text: str, filed: str) -> date | None:
    """First effective date in a change notice that is after the filing date."""
    filed_d = date.fromisoformat(filed)
    for m in EFFECTIVE.finditer(text):
        try:
            d = datetime.strptime(" ".join(m.group(1).replace(",", ", ").split()), "%B %d, %Y").date()
        except ValueError:
            continue
        if d > filed_d:
            return d
    return None


def label_row(row: dict, text: str, today: date) -> tuple[str, list[str], list[str]]:
    sent = row["policy_sentence"]
    supplement = len(text) < SUPPLEMENT_MAX_CHARS
    labels, notes = [], []
    filed = row["filing_date"]
    if LIQ.search(sent) or (supplement and LIQ.search(text)):
        labels.append("liquidating")
    if DEV.search(sent) or (supplement and DEV.search(text)):
        labels.append("may_deviate")
    if supplement and MERGER.search(text):
        labels.append("merger")
    if supplement and CHANGE.search(text):
        eff = effective_date(text, filed)
        if eff and eff > today:
            labels.append("policy_change_pending")
            notes.append(f"Policy change announced {filed}, effective about {eff.isoformat()}.")
        elif eff:
            labels.append("policy_change_effective")
            notes.append(f"Policy change announced {filed}, effective {eff.isoformat()}.")
    if "liquidating" in labels:
        notes.insert(0, f"Liquidation notice filed {filed}"
                        + (": the fund may deviate from its 80% policy." if "may_deviate" in labels else "."))
    elif "may_deviate" in labels:
        notes.insert(0, f"Notice filed {filed}: the fund may deviate from its 80% policy.")
    if "merger" in labels:
        notes.append(f"Reorganization or merger notice filed {filed} (this fund may be the one acquired or the "
                     f"one acquiring; see the filing).")
    role = "notice" if (LIQ.search(sent) or DEV.search(sent)) else "policy"
    return role, labels, notes


HISTORY = ("same_text_as_earlier", "earlier_filing")


def add_history(rows: list[dict]) -> None:
    """History labels per fund (rows carry labels and a _notes list): latest filing first; earlier ones
    labeled "earlier_filing"; a policy sentence word for word as in an older filing "same_text_as_earlier"."""
    by_series = collections.defaultdict(list)
    for r in rows:
        by_series[r["series_id"]].append(r)
    for group in by_series.values():
        group.sort(key=lambda r: (r["filing_date"], r["accession"]), reverse=True)
        for i, r in enumerate(group):
            older = group[i + 1:]
            same = next((o for o in older if o["row_role"] == "policy" and r["row_role"] == "policy"
                         and norm(o["policy_sentence"]) == norm(r["policy_sentence"])), None)
            if same:
                r["labels"].append("same_text_as_earlier")
                r["_notes"].append(f"Same policy text as the {same['filing_date']} {same['form']} filing.")
            if i > 0:
                r["labels"].append("earlier_filing")
                r["_notes"].append(f"A later filing ({group[0]['filing_date']} {group[0]['form']}) is shown "
                                   f"for this fund.")


HISTORY_NOTE = re.compile(r"\s*(?:Same policy text as the \d{4}-\d{2}-\d{2} \S+ filing\.|"
                          r"A later filing \(\d{4}-\d{2}-\d{2} \S+\) is shown for this fund\.)")
PENDING_NOTE = re.compile(r"Policy change announced (\d{4}-\d{2}-\d{2}), effective about (\d{4}-\d{2}-\d{2})\.")


def without_history(row: dict) -> tuple[list[str], list[str]]:
    """(labels, notes) of a published row without its history part, for add_history to redo."""
    labels = [x for x in row["labels"] if x not in HISTORY]
    note = HISTORY_NOTE.sub("", row.get("status_note") or "").strip()
    return labels, ([note] if note else [])


def roll_pending(row: dict, today: date) -> bool:
    """A pending policy change whose effective date has passed becomes "in effect" (no document needed:
    the date is in the row's own note). Returns True if the row changed."""
    m = PENDING_NOTE.search(row.get("status_note") or "")
    if "policy_change_pending" not in row["labels"] or not m or date.fromisoformat(m.group(2)) > today:
        return False
    row["labels"] = ["policy_change_effective" if x == "policy_change_pending" else x for x in row["labels"]]
    row["status_note"] = row["status_note"].replace(
        m.group(0), f"Policy change announced {m.group(1)}, effective {m.group(2)}.")
    return True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--docs", required=True)
    ap.add_argument("--today", default=date.today().isoformat())
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    today = date.fromisoformat(a.today)
    data = json.loads(NAMES.read_text(encoding="utf-8"))
    rows = data["rows"]
    cache = anchors.DocumentCache()
    for r in rows:
        text = cache.get(doc_path(Path(a.docs), r["sec_filing_url"])).text
        r["row_role"], r["labels"], notes = label_row(r, text, today)
        r["_notes"] = notes

    add_history(rows)
    counts = collections.Counter()
    for r in rows:
        r["status_note"] = " ".join(r.pop("_notes"))
        counts[f"role:{r['row_role']}"] += 1
        for lab in r["labels"]:
            assert lab in LABELS, lab
            counts[lab] += 1
    rows.sort(key=lambda r: (r["fund_name"].casefold(), r["series_id"], r["filing_date"]), reverse=False)
    by_key = collections.defaultdict(list)
    for r in rows:
        by_key[(r["fund_name"].casefold(), r["series_id"])].append(r)
    data["rows"] = [r for k in sorted(by_key) for r in sorted(by_key[k], key=lambda r: r["filing_date"], reverse=True)]
    data["meta"]["labels"] = {k: {"label": v[0], "rule": v[1]} for k, v in LABELS.items()}
    data["meta"]["labels_as_of"] = today.isoformat()
    print(json.dumps(dict(sorted(counts.items())), indent=1))
    if not a.dry_run:
        NAMES.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
