"""Finding a rule's whole paragraph in the filing when the filing prints list marks, a fraction sign or a page
break inside it; and never accepting a quote that leaves the filing's own words out."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import anchors  # noqa: E402
import build_waiver_sample as B  # noqa: E402


def fold(t: str) -> str:
    return t.translate(B.FOLD).lower()


def test_list_marks_between_joined_items():
    doc = fold("Waivers: ■ shares sold to pay fees. ◾ Rights of accumulation which entitle shareholders. • Letters of intent.")
    quote = "shares sold to pay fees. Rights of accumulation which entitle shareholders. Letters of intent."
    (s, e), = B.spans_of(doc, quote)
    assert doc[s:e].startswith("shares sold") and doc[s:e].endswith("letters of intent.")


def test_fraction_written_either_way():
    doc = fold("accounts due to the shareholder reaching age 70½ as described in the prospectus.")
    assert B.spans_of(doc, "reaching age 701⁄2 as described in the prospectus.")
    assert B.spans_of(fold("reaching age 70 1/2 as described"), "reaching age 70 ½ as described")
    assert not B.spans_of(doc, "reaching age 72 as described in the prospectus.")


def test_quote_across_a_page_break():
    doc = fold("the shares being purchased are held by a Prospectus February 1, 2022 19 Investing in the Fund "
               "Table of Contents bank or registered investment adviser that has an agreement with the distributor.")
    quote = "the shares being purchased are held by a bank or registered investment adviser that has an agreement with the distributor."
    (s, e), = B.spans_of(doc, quote)
    assert doc[s:e].startswith("the shares being purchased") and doc[s:e].endswith("with the distributor.")


def test_quote_across_a_page_break_with_the_page_of_pages_at_its_foot():
    # Alger prints "Prospectus 61/ 88" at the foot of a page; the stored quote is the sentence without it.
    quote = ("provided that the redemption is requested within one year after the death or initial determination "
             "of disability of the shareholder.")
    for foot in ("Prospectus 61/ 88", "Prospectus 38/52", "43"):
        doc = fold("The charge is waived, provided that the redemption is requested within one year after the "
                   f"{foot} death or initial determination of disability of the shareholder. Next sentence.")
        (s, e), = B.spans_of(doc, quote)
        assert doc[s:e].startswith("provided that") and doc[s:e].endswith("of the shareholder.")
    # a fraction or a ratio in the filing's own words is not a page's line
    doc = fold("provided that the redemption is requested within one year after the 1/2 of 3/4 share death or "
               "initial determination of disability of the shareholder.")
    assert not B.spans_of(doc, quote)
    doc = fold("provided that the redemption is requested within one year after the 1/2 death or "
               "initial determination of disability of the shareholder.")
    assert not B.spans_of(doc, quote)
    assert not B.spans_of(fold("reaching age 70 1/2 as described in the prospectus."), "reaching age 70 as described in the prospectus.")
    doc = fold("provided that the redemption is requested within one year after the Class 61/88 shares' death or "
               "initial determination of disability of the shareholder.")
    assert not B.spans_of(doc, quote)


def test_heading_marks_in_a_stored_quote_are_not_words():
    doc = fold("Rights of Accumulation (\"ROA\") ■ The applicable sales charge on a purchase of Class A shares is determined by "
               "taking into account all share classes of the funds held by the shareholder.")
    assert B.spans_of(doc, "## Rights of Accumulation (\"ROA\") The applicable sales charge on a purchase of Class A shares is "
                           "determined by taking into account all share classes of the funds held by the shareholder.")


def test_filing_words_left_out_of_the_quote_are_refused():
    # A table, or any other words of the filing, between two pieces is not a page break.
    doc = fold("The public offering price is net asset value plus a sales charge Amount of Purchase Under $50,000 5.75% "
               "as set forth below in the table that follows here.")
    assert not B.spans_of(doc, "The public offering price is net asset value plus a sales charge as set forth below in the "
                               "table that follows here.")
    doc = fold("shares purchased by (16) BB&T Investment Services Inc. (17) Berthel, Fisher & Company Inc. "
               "(24) Cetera Advisor Networks LLC and their clients in fee accounts.")
    assert not B.spans_of(doc, "shares purchased by (24) Cetera Advisor Networks LLC and their clients in fee accounts.")


def test_changed_wording_is_refused():
    doc = fold("as described in the prospectus of the fund). Front-end load discounts available at Merrill")
    assert not B.spans_of(doc, "as described in the prospectus of the fund. Front-end load discounts available at Merrill")


def test_second_chance_fragments_all_match_the_same_spot():
    html = ("<html><body><p>(16) exchanging an investment in Class A shares of another fund for an investment in the fund.</p>"
            "<p>(17) exchanging an investment in Class C shares of the fund for an investment in Class A shares of the "
            "same fund pursuant to one of the exchange privileges described in the prospectus.</p>"
            "<p>(18) exchanging an investment in Class S shares for something else entirely.</p></body></html>")
    hay, blocks = anchors.visible_document(html)
    folded = fold(hay)
    quote = ("exchanging an investment in Class C shares of the fund for an investment in Class A shares of the same fund "
             "pursuant to one of the exchange privileges described in the prospectus.")
    span, = B.spans_of(folded, quote)
    first = B.fragment_for(hay, blocks, span)
    others: list[str] = []
    B.fragment_for(hay, blocks, span, others)
    assert first in others and len(others) > 1
    for f in others:
        assert anchors.fragment_matches(hay, f, blocks=None)[0] == span
    # the plainest (no words borrowed from before or after the passage) come first
    assert "-," not in others[0] and ",-" not in others[0]


def test_footnote_number_tight_against_the_first_word(tmp_path):
    import gzip, json
    html = ("<html><body><p>Some text about classes first.</p><p>1Investments of $1,000,000 or more may be eligible to buy "
            "Class A shares without a sales charge (load), but may be subject to a contingent deferred sales charge.</p>"
            "<p>2The table shows other things.</p></body></html>")
    d = tmp_path / "0000000000-26-000001"
    d.mkdir()
    (d / "documents.json").write_text(json.dumps(["a.htm"]))
    (d / "a.htm.gz").write_bytes(gzip.compress(html.encode()))
    quote = ("Investments of $1,000,000 or more may be eligible to buy Class A shares without a sales charge (load), but "
             "may be subject to a contingent deferred sales charge.")
    loc = B.locate(B.Docs(tmp_path), quote, "", {"accession": "0000000000-26-000001", "cik": 1})
    assert loc["status"] == "ok" and loc["passage"].startswith("1Investments of $1,000,000")
    assert B.to_word_breaks("abc 1Investments x", (5, 16)) == (4, 16)
    assert B.to_word_breaks("abc Investments x", (4, 15)) == (4, 15)


def _filing(tmp_path, html: str) -> "B.Docs":
    import gzip, json
    d = tmp_path / "0000000000-26-000002"
    d.mkdir()
    (d / "documents.json").write_text(json.dumps(["a.htm"]))
    (d / "a.htm.gz").write_bytes(gzip.compress(html.encode()))
    return B.Docs(tmp_path)


def test_passage_whose_opening_repeats_starts_at_the_line_above(tmp_path):
    """Each firm's list opens with the same sentence, in a block of its own behind a list mark: only the firm's
    heading above tells the browser which copy is meant."""
    def firm(name: str) -> str:
        return (f"<p>Front-end Sales Charge Discounts Available at {name}: Breakpoints and Rights of Accumulation</p>"
                "<p>■</p><p>Breakpoints as described in this prospectus.</p>"
                f"<p>■</p><p>Rights of accumulation which entitle shareholders to breakpoint discounts at {name}.</p>")
    html = "<html><body><p>Intro.</p>" + firm("Alpha Securities") + firm("Baird") + "<p>End.</p></body></html>"
    quote = ("Breakpoints as described in this prospectus. Rights of accumulation which entitle shareholders to breakpoint "
             "discounts at Baird.")
    loc = B.locate(_filing(tmp_path, html), quote, "", {"accession": "0000000000-26-000002", "cik": 1})
    assert loc["status"] == "ok" and loc["starts_line_above"]
    assert loc["passage"].startswith("Front-end Sales Charge Discounts Available at Baird")
    assert loc["passage"].endswith("breakpoint discounts at Baird.")
    hay, blocks = anchors.visible_document(html)
    (s, e) = anchors.fragment_matches(hay, loc["fragment"], blocks=None)[0]
    assert hay[s:e] == loc["passage"]


def test_line_above_is_not_added_when_the_passage_can_be_singled_out(tmp_path):
    html = ("<html><body><p>Waivers at Baird</p><p>Shares bought through a Baird wrap account are sold without a sales "
            "charge.</p><p>Other things.</p></body></html>")
    quote = "Shares bought through a Baird wrap account are sold without a sales charge."
    loc = B.locate(_filing(tmp_path, html), quote, "", {"accession": "0000000000-26-000002", "cik": 1})
    assert loc["status"] == "ok" and not loc["starts_line_above"] and loc["passage"] == quote


def test_table_cell_marks_in_a_stored_quote_are_not_words():
    doc = fold("Class A sales charge Amount of purchase As a percentage of offering price As a percentage of net asset "
               "value Less than $50,000 5.75% 6.10% $50,000 but less than $100,000 4.50% 4.71%")
    quote = ("Amount of purchase | As a percentage of offering price | As a percentage of net asset value | "
             "| --- | --- | --- | Less than $50,000 | 5.75% | 6.10% | $50,000 but less than $100,000 | 4.50% | 4.71%")
    (s, e), = B.spans_of(doc, quote)
    assert doc[s:e].startswith("amount of purchase") and doc[s:e].endswith("4.71%")
    # a different figure is still refused
    assert not B.spans_of(doc, quote.replace("5.75%", "5.50%"))


def test_spacing_inside_quotation_marks_and_after_a_hyphen():
    doc = fold('This is the " reinstatement feature. " With it, a step- daughter may buy shares.')
    assert B.spans_of(doc, 'This is the "reinstatement feature." With it, a step-daughter may buy shares.')
    # punctuation is still the filing's own
    assert not B.spans_of(doc, 'This is the "reinstatement feature". With it, a step-daughter may buy shares.')
    assert not B.spans_of(fold("shares acquired through reinstatement shares redeemed"), "shares acquired through reinstatement.")


def test_link_never_starts_at_another_item_of_the_list(tmp_path):
    """Two firms' lists hold the same item behind the same opening; the line above it is another waiver of the list,
    not a heading, so no link is built rather than one that highlights the neighbour too."""
    def firm(name: str) -> str:
        return (f"<p>Waivers at {name}</p><p>■</p><p>Shares sold upon the death or disability of the shareholder.</p>"
                "<p>■</p><p>Shares purchased through rights of reinstatement.</p>")
    html = "<html><body>" + firm("Alpha Securities") + firm("Baird") + "</body></html>"
    hay, blocks = anchors.visible_document(html)
    spans = B.spans_of(fold(hay), "Shares purchased through rights of reinstatement.")
    assert len(spans) == 2
    assert B.from_line_above(hay, blocks, spans[1]) is None
    # the first item of a list does sit under its heading
    first = B.spans_of(fold(hay), "Shares sold upon the death or disability of the shareholder.")[1]
    wide = B.from_line_above(hay, blocks, first)
    assert hay[wide[0]:wide[1]].startswith("Waivers at Baird")
    # a numbered item and a line ending a sentence are not headings; the rule's own stored lead-in is
    html2 = ("<html><body><p>This CDSC is waived under certain circumstances described below.</p>"
             "<p>(1) redemptions after death;</p><p>(2) redemptions under a withdrawal plan.</p></body></html>")
    hay2, blocks2 = anchors.visible_document(html2)
    one = B.spans_of(fold(hay2), "(1) redemptions after death;")[0]
    two = B.spans_of(fold(hay2), "(2) redemptions under a withdrawal plan.")[0]
    assert B.from_line_above(hay2, blocks2, two) is None and B.from_line_above(hay2, blocks2, one) is None
    assert B.from_line_above(hay2, blocks2, one, "This CDSC is waived under certain circumstances described below.")


def test_closing_marks_may_differ_only_where_the_passage_ends():
    """A list item the filing prints without its full stop, or with a bracket the quote lacks, is the same passage;
    a sentence the filing carries on with more words is not."""
    html = ("<html><body><p>Waivers at Edward Jones</p><ul><li>Shares acquired through NAV reinstatement</li>"
            "<li>Shares exchanged for a lower cost share class of the same mutual fund).</li>"
            "<li>Shares purchased by reinvesting dividends of the same fund (but not any other fund within the fund family).</li>"
            "</ul></body></html>")
    hay, blocks = anchors.visible_document(html)
    f = fold(hay)
    got = B.spans_closing_marks_aside(hay, blocks, f, "Shares acquired through NAV reinstatement.")
    assert [hay[a:b] for a, b in got] == ["Shares acquired through NAV reinstatement"]
    got = B.spans_closing_marks_aside(hay, blocks, f, "Shares exchanged for a lower cost share class of the same mutual fund.")
    assert [hay[a:b] for a, b in got] == ["Shares exchanged for a lower cost share class of the same mutual fund)."]
    # the filing goes on to limit the waiver: not the same passage
    assert B.spans_closing_marks_aside(hay, blocks, f, "Shares purchased by reinvesting dividends of the same fund.") == []
    # nothing to set aside when the quote has no closing mark, and too few words to be safe
    assert B.spans_closing_marks_aside(hay, blocks, f, "Shares acquired through NAV reinstatement") == []
    assert B.spans_closing_marks_aside(hay, blocks, f, "NAV reinstatement.") == []


def test_quote_across_a_page_break_with_a_revised_date_in_the_foot():
    # DWS prints "Prospectus March 1, 2022, as revised May 16, 2022 87 Investing in the Funds" at a page break.
    quote = ("Class C shares convert to Class A shares on the basis of the relative net asset values of the two classes "
             "without the imposition of any sales charges.")
    doc = fold("Class C shares convert to Class A shares on the Prospectus March 1, 2022, as revised May 16, 2022 87 "
               "Investing in the Funds basis of the relative net asset values of the two classes without the imposition "
               "of any sales charges. Next.")
    (s, e), = B.spans_of(doc, quote)
    assert doc[s:e].startswith("class c shares convert") and doc[s:e].endswith("sales charges.")
    # the same words in the filing's own sentence are not a page's line
    for own in ("as revised", "as revised from time to time", ", as revised May 16, 2022", "as revised in May",
                "Prospectus, as revised May 16, 2022", "Prospectus March 1, 2022, as revised", "March 1, 2022 as revised"):
        assert not B.spans_of(fold(f"Class C shares convert to Class A shares on the {own} basis of the relative net asset "
                                   "values of the two classes without the imposition of any sales charges."), quote), own


def test_two_wordings_of_one_paragraph_that_start_and_end_alike_each_get_their_own_link():
    """A combined statement prints one paragraph for two groups of funds: same first and last sentences, one
    sentence different in the middle. A link naming only the first and last words opens on the first of them."""
    start = "Class A to Class S in the Same Fund Exchange Privilege. Investors who have invested in Class A shares through a fee-based program"
    filler = " ".join(f"may, subject to condition number {i}, become eligible to invest in Class S shares;" for i in range(1, 9))
    end = "Shareholders generally will not recognize a gain or loss upon the exchange of Class A shares for Class S shares of the same fund."
    first = f"{start} {filler} Exchanges are processed only for accounts that are not subject to a CDSC and only through the firm. {filler} {end}"
    second = f"{start} {filler} Exchanges are processed only as part of a pre-arranged transaction. {filler} {end}"
    hay = f"Heading. {first} Between the two. {second} After."
    for passage in (first, second):
        s = hay.index(passage)
        span = (s, s + len(passage))
        frag = B.fragment_for(hay, None, span)
        assert frag and anchors.fragment_matches(hay, frag)[0] == span


def test_list_marks_in_the_quote_that_the_filing_draws_instead_of_printing():
    # One filing prints "● Breakpoints ... ● Rights of accumulation ..."; another draws the marks, so its text has none.
    quote = ("● Breakpoints as described in the fund's Prospectus. ● Rights of accumulation, which entitle shareholders "
             "to breakpoint discounts, will be automatically calculated.")
    plain = "Breakpoints as described in the fund's Prospectus. Rights of accumulation, which entitle shareholders to breakpoint discounts, will be automatically calculated."
    for doc in (f"Discounts available at Janney: {plain} Next.",
                f"Discounts available at Janney: {plain.replace('Rights', '■ Rights')} Next.",
                f"Discounts available at Janney: ● {plain.replace('Rights', '● Rights')} Next."):
        (s, e), = B.spans_of(fold(doc), quote)
        assert fold(doc)[s:e].endswith("automatically calculated.") and "breakpoints as described" in fold(doc)[s:e][:30]
    # a mark is not a word: a word of the filing left out of the quote is still refused
    assert not B.spans_of(fold(f"Discounts: {plain.replace('Rights', 'Further rights')} Next."), quote)
    # and a sign fixed to a word (a footnote's star) is the filing's own print, not a list mark
    assert not B.spans_of(fold("Front-end sales charge discounts available at Janney."), "Front-end sales charge* discounts available at Janney.")
    assert not B.spans_of(fold("as described in the note. Next sentence."), "as described in the note*")
