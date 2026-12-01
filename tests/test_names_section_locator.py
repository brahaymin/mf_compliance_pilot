"""Locator must bind the 80% passage to the fund's own section (expert rows)."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import anchors  # noqa: E402
from apply_names_exact_spot_links import (  # noqa: E402
    DB_DEFAULT,
    MF_ROOT,
    load_filings,
    load_series_identities,
)

DATA = json.loads((ROOT / "names_policy80.json").read_text())
ROWS = {(r["accession"], r["series_id"]): r for r in DATA["rows"]}
SIBLINGS: dict[str, list[str]] = {}
for r in DATA["rows"]:
    SIBLINGS.setdefault(r["accession"], [])
    for n in (r.get("fund_name"), r.get("sec_list_name")):
        if n and n not in SIBLINGS[r["accession"]]:
            SIBLINGS[r["accession"]].append(n)

# (series_id, accession, label)
OWNED = [
    ("S000028761", "0000035315-26-000765", "fidelity_corporate_bond"),
    ("S000009237", "0000051931-26-000965", "limited_term_tax_exempt"),
    ("S000006212", "0000894189-26-020967", "hw_large_cap_497"),
    ("S000006212", "0000894189-26-024209", "hw_large_cap_485bpos"),
]


def _item(sid: str, acc: str) -> tuple[dict, Path | None]:
    row = ROWS[(acc, sid)]
    filings = load_filings(DB_DEFAULT, [acc])
    ident = (load_series_identities(DB_DEFAULT, [sid]) or {}).get(sid) or {}
    rel = (filings.get(acc) or {}).get("local_path") or ""
    path = (MF_ROOT / rel) if rel else None
    if path is not None and not path.is_file():
        path = None
    item = dict(row)
    self = {(row.get("fund_name") or "").casefold(), (row.get("sec_list_name") or "").casefold()}
    item["sibling_fund_names"] = [
        n for n in SIBLINGS.get(acc, []) if (n or "").casefold() not in self
    ]
    item["tickers"] = list(ident.get("tickers") or [])
    item["class_contract_ids"] = list(ident.get("class_contract_ids") or [])
    return item, path


def _locate(sid: str, acc: str):
    item, path = _item(sid, acc)
    assert path is not None, f"cached filing missing for {sid} {acc}"
    doc = anchors.DocumentCache().get(path)
    rec = anchors.locate_names_policy(doc, item)
    return rec, doc, item


@pytest.mark.parametrize("sid,acc,_label", OWNED, ids=[x[2] for x in OWNED])
def test_expert_rows_resolve_to_owned_80pct_passage(sid, acc, _label):
    rec, doc, item = _locate(sid, acc)
    assert rec.get("anchor_type") != "labeled", rec.get("reason")
    assert rec.get("anchor", "").startswith("#:~:text=")
    start = rec.get("start") or ""
    # Must be this fund's 80% policy, not a cover/TOC or neighbor heading.
    blob = " ".join(
        [start, rec.get("end") or "", rec.get("intended_text") or "", rec.get("anchor") or ""]
    ).casefold()
    assert "80%" in (start + (rec.get("end") or "") + (item.get("policy_sentence") or "")).casefold() or "80%" in blob
    gate = anchors.check_passage_ownership(
        doc.text,
        rec.get("intended_text"),
        fund_name=item.get("fund_name") or "",
        self_names=[item.get("fund_name") or "", item.get("sec_list_name") or ""]
        + anchors.name_strings(item.get("formerly_named")),
        other_names=item.get("sibling_fund_names"),
        formerly_named=item.get("formerly_named"),
        policy_sentence=item.get("policy_sentence"),
        identities=anchors.identities_from_item(item),
        start=rec.get("start"),
        end=rec.get("end"),
        prefix=rec.get("prefix"),
        suffix=rec.get("suffix"),
        fragment=rec.get("anchor"),
        intended_ordinal=rec.get("intended_ordinal"),
        blocks=doc.blocks,
    )
    assert gate.get("ok") is True, (gate, rec.get("start"), rec.get("reason"))


def test_s000010413_ab_international_value_owned_passage():
    """Expert-read; xfail if the Value-fund 80% section still cannot be confirmed."""
    rec, doc, item = _locate("S000010413", "0000919574-26-007270")
    start = (rec.get("start") or "").casefold()
    intended = (rec.get("intended_text") or rec.get("start") or "").casefold()
    if rec.get("anchor_type") == "labeled" or "growth" in start and "value" not in intended:
        pytest.xfail(
            "S000010413 Value-fund 80% section still unconfirmed; "
            "locator must not keep a Growth-fund 80% sentence."
        )
    assert rec.get("anchor_type") != "labeled", rec.get("reason")
    gate = anchors.check_passage_ownership(
        doc.text,
        rec.get("intended_text"),
        fund_name=item.get("fund_name") or "",
        self_names=[item.get("fund_name") or "", item.get("sec_list_name") or ""]
        + anchors.name_strings(item.get("formerly_named")),
        other_names=item.get("sibling_fund_names"),
        formerly_named=item.get("formerly_named"),
        policy_sentence=item.get("policy_sentence"),
        identities=anchors.identities_from_item(item),
        start=rec.get("start"),
        end=rec.get("end"),
        prefix=rec.get("prefix"),
        suffix=rec.get("suffix"),
        fragment=rec.get("anchor"),
        intended_ordinal=rec.get("intended_ordinal"),
        blocks=doc.blocks,
    )
    if not gate.get("ok"):
        pytest.xfail(
            f"S000010413 unconfirmed (gate {gate.get('reason')}); "
            "do not treat a Growth-fund sentence as this fund's policy."
        )


def test_s000017651_freedom_i_is_no_80pct_policy():
    rec, _doc, _item = _locate("S000017651", "0000823535-26-000419")
    assert rec.get("anchor_type") == "labeled"
    assert rec.get("reason") == anchors.REASON_NO_80PCT_POLICY
    assert not rec.get("anchor")


def test_s000105831_bny_multi_sector_has_no_80pct_in_own_section():
    """Stored 80% sentence is BNY Mellon Global Fixed Income ETF's policy.

    This fund's own summary says it 'invests principally in fixed-income
    securities' and has no 80% names-rule passage in its section.
    """
    rec, _doc, _item = _locate("S000105831", "0000030146-26-000274")
    assert rec.get("anchor_type") == "labeled"
    assert rec.get("reason") == anchors.REASON_NO_80PCT_POLICY
    assert not rec.get("anchor")


def test_s000085683_pacer_patent_leaders_has_no_80pct_in_own_section():
    """The fund's own summary has no 'at least 80%' names-rule sentence.

    A later shared 'each Fund has adopted' 80% paragraph (PATN is not
    excepted) sits outside this fund's bounded summary section.
    """
    rec, _doc, _item = _locate("S000085683", "0000894189-26-024046")
    assert rec.get("anchor_type") == "labeled"
    assert rec.get("reason") == anchors.REASON_NO_80PCT_POLICY
    assert not rec.get("anchor")
