"""Regression tests from MDB's PR #34 waiver grade (11 FAIL + #2 control).

Snippets are public SEC 497K excerpts under tests/fixtures/fragment_cases/.
The old space-padded fragment must not match flush <SUP> footnotes; the
corrected flush fragment must match exactly once. #2 is the passing control
(the HTML already has a real space before <SUP>).
"""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import anchors  # noqa: E402

CASES = ROOT / "tests/fixtures/fragment_cases"


def _manifest():
    return json.loads((CASES / "manifest.json").read_text(encoding="utf-8"))


def test_fragment_cases_manifest_covers_mdb_11_and_control():
    man = _manifest()
    ids = {rec["id"] for rec in man}
    assert ids == {"2", "4", "6", "8", "10", "12", "14", "16", "18", "20", "26", "28"}
    control = next(r for r in man if r["id"] == "2")
    assert control["role"] == "control_pass"
    assert control["expect_old"] == 1 and control["expect_corrected"] == 1
    fails = [r for r in man if r["id"] != "2"]
    assert len(fails) == 11
    for rec in fails:
        assert rec["role"] == "fail_flush_sup"
        assert rec["expect_old"] == 0 and rec["expect_corrected"] == 1


def test_old_space_padded_fragments_fail_flush_sup_and_control_passes():
    for rec in _manifest():
        html = (CASES / rec["html"]).read_text(encoding="utf-8")
        text = anchors.visible_text(html)
        old_n = len(anchors.fragment_matches(text, rec["old_fragment"]))
        corr_n = len(anchors.fragment_matches(text, rec["corrected_fragment"]))
        assert old_n == rec["expect_old"], rec["id"]
        assert corr_n == rec["expect_corrected"], rec["id"]


def test_visible_text_joins_inline_sup_and_breaks_on_block_and_nbsp():
    assert anchors.visible_text("Reimbursement<sup>(2)</sup>") == "Reimbursement(2)"
    assert anchors.visible_text("Reimbursement <sup>(2)</sup>") == "Reimbursement (2)"
    assert anchors.visible_text("Fee&nbsp;Waiver") == "Fee Waiver"
    assert anchors.visible_text("<p>Fee</p><p>Waiver</p>") == "Fee Waiver"
    assert anchors.visible_text("A<br>B") == "A B"
    assert anchors.visible_text("A<span>B</span>C") == "ABC"


def test_visible_text_omits_display_none_and_hidden_wrappers():
    html = (
        '<div class="ix_hid_content" style="display:none;">'
        "$1,712 Portfolio Turnover</div>"
        "<p>Under normal circumstances, the Fund will invest at least "
        "80% of its net assets.</p>"
    )
    text = anchors.visible_text(html)
    assert "Portfolio Turnover" not in text
    assert "Under normal circumstances" in text
    assert anchors.visible_text('<div hidden>drop me</div><p>keep me</p>') == "keep me"
    assert anchors.visible_text(
        '<div aria-hidden="false">keep me</div><div aria-hidden="true">drop me</div>'
    ) == "keep me"


# Modeled on Vanguard EDV fee-table rows (nested divs inside each td).
ETF_FEE_ROW_HTML = """
<table>
<tr>
<td><div><div><span>Total Annual Fund Operating Expenses</span></div></div></td>
<td><div><div><span>0.05%</span></div></div></td>
</tr>
<tr>
<td><div><div><span>Total Annual Fund Operating Expenses</span></div></div></td>
<td><div><div><span>0.07%</span></div></div></td>
</tr>
</table>
"""


def test_etf_table_row_terms_do_not_cross_cells():
    text, blocks = anchors.visible_document(ETF_FEE_ROW_HTML)
    assert [text[s:e] for s, e in blocks] == [
        "Total Annual Fund Operating Expenses",
        "0.05%",
        "Total Annual Fund Operating Expenses",
        "0.07%",
    ]
    crossing = "Total Annual Fund Operating Expenses 0.05%"
    assert len(anchors.fragment_matches(text, crossing)) == 1
    assert len(anchors.fragment_matches(text, crossing, blocks=blocks)) == 0
    rng = anchors.build_fragment("Total Annual Fund Operating Expenses", "0.05%")
    hits = anchors.fragment_matches(text, rng, blocks=blocks)
    assert len(hits) == 1
    assert text[hits[0][0]:hits[0][1]] == crossing
    assert len(anchors.fragment_matches(
        text, "Total Annual Fund Operating Expenses", blocks=blocks,
    )) == 2


def test_unique_start_or_range_emits_label_then_amount_for_table_row():
    text, blocks = anchors.visible_document(ETF_FEE_ROW_HTML)
    rec = anchors.unique_start_or_range(
        text, "Total Annual Fund Operating Expenses 0.05%", (0, 42), 1, blocks=blocks,
    )
    # The label repeats in the next row, so a bare start+end range is not
    # allowed. A unique amount (0.05%) or a prefix is required.
    assert rec["anchor_type"] in {"unique_start", "range", "context"}
    if rec["start"] == "Total Annual Fund Operating Expenses":
        assert rec.get("prefix"), "repeating table label must be pinned with a prefix"
        assert rec.get("end") == "0.05%" or rec["anchor_type"] == "context"
    else:
        assert rec["start"] == "0.05%" or rec.get("prefix")
        assert anchors.count_directive_matches(text, rec["start"], blocks=blocks) == 1 or rec.get("prefix")
    assert rec.get("fragment_match_count") == 1
    hits = anchors.fragment_matches(
        text, rec["start"], end=rec.get("end"), prefix=rec.get("prefix"),
        suffix=rec.get("suffix"), blocks=blocks,
    )
    assert len(hits) == 1
    assert hits[0][0] <= 0 < hits[0][1] or 0 <= hits[0][0] < 42

