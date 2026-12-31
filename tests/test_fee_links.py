"""A link to one row of a fee table (scripts/build_fee_links.py): the row is found from a position in the filing's
source, the link must match that row first by the browser's own rule, and a real browser must highlight it."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import anchors  # noqa: E402
import build_fee_links as F  # noqa: E402
from test_landing_check import ACC, URL, landing  # noqa: E402,F401  (the real-browser fixture)

FILL = "".join(f"<p>Paragraph {n} of the prospectus says something about the fund and its risks.</p>" for n in range(60))


def table(fund: str, rows: list[tuple[str, list[str]]]) -> str:
    body = "".join("<tr><td>" + label + "</td>" + "".join(f"<td>{v}</td>" for v in vals) + "</tr>" for label, vals in rows)
    return f"<h3>{fund}</h3><p>Annual Fund Operating Expenses</p><table><tr><td></td><td>Class A</td><td>Class C</td></tr>{body}</table>"


def page(*tables: str) -> str:
    return "<html><head><meta charset='utf-8'></head><body>" + FILL + FILL.join(tables) + FILL + "</body></html>"


def at(doc: str, text: str, nth: int = 1) -> int:
    i = -1
    for _ in range(nth):
        i = doc.index(text, i + 1)
    return i


ALPHA = table("Alpha Fund", [("Management Fees", ["0.50%", "0.50%"]), ("Other Expenses", ["0.31%", "0.33%"]),
                             ("Total Annual Fund Operating Expenses", ["0.81%", "0.83%"])])
BETA = table("Beta Fund", [("Management Fees", ["0.50%", "0.50%"]), ("Other Expenses", ["0.42%", "0.44%"]),
                           ("Total Annual Fund Operating Expenses", ["0.92%", "0.94%"])])


def test_the_row_round_a_position_is_found_in_the_pages_visible_text():
    doc = page(ALPHA, BETA)
    pos = [at(doc, "0.33%"), at(doc, "0.42%"), at(doc, "0.94%")]
    hay, blocks, spans = F.rows_in_view(doc, pos)
    assert [hay[s:e] for s, e in (spans[p] for p in pos)] == [
        "Other Expenses 0.31% 0.33%", "Other Expenses 0.42% 0.44%", "Total Annual Fund Operating Expenses 0.92% 0.94%"]
    assert hay == anchors.visible_document(doc)[0]                     # the marks leave no trace in the text
    assert F.rows_in_view(doc, [at(doc, "Paragraph 3 ")])[2] == {}      # a position outside any table row
    assert F.row_bounds(doc, at(doc, "Alpha Fund")) is None


def test_a_row_printed_once_gets_a_link_to_the_whole_row_and_figures_in_one_row_share_it():
    doc = page(ALPHA, BETA)
    a, b = at(doc, "0.31%"), at(doc, "0.33%")
    jobs, stats = F.jobs_for(doc, ACC, URL, [a, b])
    assert jobs[a] is jobs[b] and stats == {"link to the row": 1}
    j = jobs[a]
    assert j["passage"] == j["row"] == "Other Expenses 0.31% 0.33%" and j["highlights"] == "row"
    hay, blocks = anchors.visible_document(doc)
    s = hay.index(j["passage"])
    assert anchors.fragment_matches(hay, j["fragment"], blocks=None)[0] == (s, s + len(j["passage"]))
    assert (j["passage_copy"], j["passage_copies"]) == (1, 1)


def test_a_later_funds_row_is_linked_by_its_figures_because_a_link_from_its_label_would_start_at_the_first_fund():
    """The browser takes the first place a link's first words are printed: "Other Expenses" under Alpha. So Beta's
    row is linked by its own figures, with the label as the words before them."""
    doc = page(ALPHA, BETA)
    pos = at(doc, "0.44%")
    jobs, stats = F.jobs_for(doc, ACC, URL, [pos])
    j = jobs[pos]
    assert stats == {"link to the figures": 1} and j["passage"] == "0.42% 0.44%" and j["row"] == "Other Expenses 0.42% 0.44%"
    hay, _ = anchors.visible_document(doc)
    s = hay.index(j["passage"])
    assert anchors.fragment_matches(hay, j["fragment"], blocks=None)[0] == (s, s + len(j["passage"]))
    assert "Other%20Expenses," not in j["fragment"]                    # it does not start at the label


def test_a_row_whose_label_and_figures_are_printed_for_an_earlier_fund_too_still_gets_a_link_that_matches_it_first():
    """Gamma prints the same "Other Expenses" figures as Alpha: a plain link would open on Alpha's row."""
    gamma = table("Gamma Fund", [("Management Fees", ["0.60%", "0.60%"]), ("Other Expenses", ["0.31%", "0.33%"]),
                                 ("Total Annual Fund Operating Expenses", ["0.91%", "0.93%"])])
    doc = page(ALPHA, gamma)
    pos = at(doc, "0.33%", 2)
    jobs, stats = F.jobs_for(doc, ACC, URL, [pos])
    j = jobs[pos]
    hay, _ = anchors.visible_document(doc)
    first = anchors.fragment_matches(hay, j["fragment"], blocks=None)[0]
    assert hay[first[0]:first[1]] == j["passage"] and first[0] > hay.index("Gamma Fund")
    assert j["passage"] in ("Other Expenses 0.31% 0.33%", "0.31% 0.33%", "Other Expenses")
    assert j["passage_copies"] >= 2 and j["passage_copy"] == j["passage_copies"]     # the later printed copy is the one meant


def test_two_funds_printing_the_very_same_rows_round_it_get_no_link_rather_than_a_link_to_the_wrong_fund():
    twin = ALPHA.replace("Alpha Fund", "Delta Fund")
    doc = page(ALPHA, twin)
    pos = at(doc, "0.33%", 2)
    jobs, stats = F.jobs_for(doc, ACC, URL, [pos])
    assert jobs == {} and stats == {"no link singles the row out": 1}
    first, _ = F.jobs_for(doc, ACC, URL, [at(doc, "0.33%")])           # the first fund's row is the first match: fine
    assert list(first.values())[0]["passage_copy"] == 1


# ------------------------------------------------------------------ in a real browser

def many_funds(n: int) -> tuple[str, list[str]]:
    """n funds; every one prints 0.00% above "Other Expenses", so only the figure after the label tells them apart."""
    figs = [f"{1 + k}.{17 + k}%" for k in range(n)]
    tables = [table(f"Fund {k}", [("Distribution and Service (12b-1) Fees", ["0.00%"]), ("Other Expenses", [figs[k]]),
                                  ("Acquired Fund Fees and Expenses", ["0.24%"])]).replace("<td>Class C</td>", "")
              for k in range(n)]
    return page(*tables), figs


def test_every_built_link_is_highlighted_on_its_own_row_in_a_real_browser(landing):  # noqa: F811
    gamma = table("Gamma Fund", [("Management Fees", ["0.60%", "0.60%"]), ("Other Expenses", ["0.31%", "0.33%"]),
                                 ("Total Annual Fund Operating Expenses", ["0.91%", "0.93%"])])
    doc = page(ALPHA, BETA, gamma)
    pos = [at(doc, "0.33%"), at(doc, "0.44%"), at(doc, "0.94%"), at(doc, "0.33%", 2), at(doc, "0.93%")]
    jobs, _ = F.jobs_for(doc, ACC, URL, pos)
    assert sorted(jobs) == sorted(pos)
    for p in pos:
        j = jobs[p]
        assert landing(doc, j["passage"], j["fragment"], j["ordinal"], (j["passage_copy"], j["passage_copies"]))[0], j["fragment"]


def test_a_label_printed_for_nine_funds_lands_on_the_eighth_and_a_link_to_another_copy_is_not_taken_for_it(landing):  # noqa: F811
    doc, figs = many_funds(9)
    pos = at(doc, figs[7])
    jobs, stats = F.jobs_for(doc, ACC, URL, [pos])
    j = jobs[pos]
    assert j["highlights"] == "label" and (j["passage_copy"], j["passage_copies"]) == (8, 9)     # "1.24%" alone is too short
    assert landing(doc, j["passage"], j["fragment"], j["ordinal"], (j["passage_copy"], j["passage_copies"]))[0]
    if True:
        other = F.jobs_for(doc, ACC, URL, [at(doc, figs[6])])[0]
        wrong = list(other.values())[0]                                # a link that highlights the seventh copy
        assert not landing(doc, j["passage"], wrong["fragment"], wrong["ordinal"], (8, 9))[0]
        assert not landing(doc, j["passage"], j["fragment"], j["ordinal"], (8, 12))[0]      # the count must agree too
