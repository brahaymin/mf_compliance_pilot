"""The real-browser landing check (scripts/check_waiver_landing.mjs) and the link model (scripts/anchors.py).

A link counts as landed only when the browser really puts the reader on the passage. These tests try to fool the
check with links that open somewhere else: on an earlier look-alike sentence, nowhere at all, or on a filing that
prints the passage twice. They also hold the builder's model to the browser's own rule for a link that names a
start, an end and the word after the end.

The browser tests need node, Playwright and a Chromium that starts; where one is missing they are skipped.
"""
import gzip
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import anchors  # noqa: E402

ACC, CIK = "0000000001-26-000001", 1
URL = f"https://www.sec.gov/Archives/edgar/data/{CIK}/{ACC.replace('-', '')}/doc.htm"
FILL = "".join(f"<p>Filler paragraph number {i} about nothing in particular, so the page is long enough to scroll.</p>"
               for i in range(1, 121))

EARLY = ("required distributions from an IRA following the attainment of age 70-1/2 or from a custodial account "
         "under Section 403(b)(7)")
PASSAGE = ("required distributions from an Individual Retirement Account following the attainment of age 70½")
WAIVER = ("As described in the relevant prospectus under the Class A NAV Sales sub-heading, Class A shares may be sold "
          "at net asset value to current or former trustees and members of their families.")


def page(*parts: str) -> str:
    return '<html><head><meta charset="utf-8"></head><body>' + "".join(parts) + "</body></html>"


# The filing prints a look-alike sentence first (age "70-1/2"), then the passage (age "70½"), which itself follows a
# clause ending "attainment of age 70½);" - the real Alger layout that showed the fault.
LOOK_ALIKE = page(FILL, f"<p>The charge is waived for (i) plans; (ii) {EARLY}; and (iii) other payments.</p>", FILL,
                  f"<p>The charge is waived for (i) a plan participant following attainment of age 70½); (ii) {PASSAGE} "
                  "or from a custodial account.</p>", FILL)
IN_A_WORD = page(FILL, "<p>The adviser has described in the report how fees are set.</p>", FILL, f"<p>{WAIVER}</p>", FILL)
TWICE = page(FILL, f"<p>{WAIVER}</p>", FILL, f"<p>{WAIVER}</p>", FILL)
AT_THE_TOP = page(f"<p>{WAIVER}</p>", FILL, FILL)
SAME_LINE = page(FILL, f"<p>As described in the summary. {WAIVER}</p>", FILL)


def test_the_model_follows_the_browser_from_one_start_it_passes_over_an_end_the_suffix_does_not_follow():
    hay, blocks = anchors.visible_document(LOOK_ALIKE)
    first, intended = hay.index(EARLY), hay.index(PASSAGE)
    frag = anchors.build_fragment("required distributions from an", "attainment of age 70½", suffix="or")
    (hit, *_rest) = anchors.fragment_matches(hay, frag, blocks=None)
    # The browser starts at the FIRST "required distributions from an" and runs on to the passage's end: the end
    # term right after the first start is followed by ");", not "or", so the browser looks for a later end.
    assert hit == (first, intended + len(PASSAGE))
    assert hit != (intended, intended + len(PASSAGE))


def test_a_start_with_no_end_the_suffix_follows_is_still_given_up_and_plain_links_are_unchanged():
    hay, _ = anchors.visible_document(LOOK_ALIKE)
    intended = hay.index(PASSAGE)
    assert anchors.fragment_matches(hay, anchors.build_fragment("required distributions from an",
                                                                "attainment of age 70½", suffix="nowhere")) == []
    with_prefix = anchors.build_fragment("required distributions from an", "attainment of age 70½", prefix="70½); (ii)",
                                         suffix="or")
    assert anchors.fragment_matches(hay, with_prefix)[0] == (intended, intended + len(PASSAGE))
    plain = anchors.fragment_matches(hay, anchors.build_fragment("required distributions from an Individual"))
    assert plain == [(intended, intended + len("required distributions from an Individual"))]
    no_end = anchors.fragment_matches(hay, anchors.build_fragment("attainment of age 70½", suffix="or"))
    assert no_end == [(intended + len(PASSAGE) - len("attainment of age 70½"), intended + len(PASSAGE))]


def test_the_builder_no_longer_makes_the_link_that_opens_on_the_look_alike():
    import build_waiver_sample as B
    hay, blocks = anchors.visible_document(LOOK_ALIKE)
    s = hay.index(PASSAGE)
    frag = B.fragment_for(hay, blocks, (s, s + len(PASSAGE)))
    assert frag and anchors.fragment_matches(hay, frag, blocks=None)[0] == (s, s + len(PASSAGE))
    assert frag != anchors.build_fragment("required distributions from an", "attainment of age 70½", suffix="or")


# ------------------------------------------------------------------ in a real browser

def _browser_ready() -> bool:
    if not shutil.which("node"):
        return False
    probe = ("const p=require('playwright');p.chromium.launch(process.env.LANDING_CHANNEL?{channel:process.env.LANDING_CHANNEL}:{})"
             ".then(b=>b.close()).then(()=>process.exit(0)).catch(()=>process.exit(3))")
    try:
        return subprocess.run(["node", "-e", probe], cwd=ROOT, capture_output=True, timeout=90).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


@pytest.fixture(scope="module")
def landing(tmp_path_factory):
    if not _browser_ready():
        pytest.skip("needs node, Playwright and a Chromium that starts")

    def check(html: str, passage: str, fragment: str, ordinal: int, copy: tuple[int, int] | None = None):
        d = tmp_path_factory.mktemp("landing")
        (d / ACC).mkdir()
        (d / ACC / "doc.htm.gz").write_bytes(gzip.compress(html.encode("utf-8")))
        start = anchors.parse_text_fragment(fragment)["start"]
        (d / "jobs.json").write_text(json.dumps({"browser_jobs": [
            {"accession": ACC, "quote": passage, "url": URL, "fragment": fragment, "start": start, "ordinal": ordinal,
             "passage": passage, **({"passage_copy": copy[0], "passage_copies": copy[1]} if copy else {})}]}),
            encoding="utf-8")
        p = subprocess.run(["node", str(ROOT / "scripts" / "check_waiver_landing.mjs"), str(d / "jobs.json"), str(d),
                            str(d / "out.json")], cwd=ROOT, capture_output=True, text=True, timeout=180)
        assert (d / "out.json").exists(), p.stderr[-400:]
        out = json.loads((d / "out.json").read_text(encoding="utf-8"))
        assert out["checked"] == 1
        landed = out["landed"] == 1
        assert landed == (len(out["landed_links"]) == 1) and landed == (len(out["not_landed"]) == 0)
        assert out["highlight_check"] is True          # this browser paints what a link matched, and the check sees it
        return landed, (out["not_landed"][0] if out["not_landed"] else out["rows"][0] if "rows" in out else {})

    return check


def _ordinal(html: str, fragment: str, passage: str) -> int:
    """The number the builder gives a link: which word-bounded copy of the start term begins the passage."""
    hay, _ = anchors.visible_document(html)
    start = anchors.parse_text_fragment(fragment)["start"]
    return sum(1 for s, _ in anchors.fragment_matches(hay, start, blocks=None) if s <= hay.index(passage))


def test_a_plain_link_to_the_passage_lands(landing):
    frag = anchors.build_fragment("As described in the relevant prospectus", "members of their families.")
    assert landing(IN_A_WORD, WAIVER, frag, 1)[0]


def test_a_start_term_also_printed_inside_another_word_no_longer_hides_a_link_that_lands(landing):
    # "has described in the" holds the start term in plain text, so the plain count calls the passage copy 2 while
    # the builder (word-bounded, like the browser) calls it copy 1. The browser lands on the passage.
    frag = anchors.build_fragment("As described in the", "members of their families.")
    assert _ordinal(IN_A_WORD, frag, WAIVER) == 1
    assert landing(IN_A_WORD, WAIVER, frag, 1)[0]


def test_a_link_that_opens_on_an_earlier_look_alike_sentence_is_not_landed(landing):
    # the very link the old model made: the browser starts at the look-alike and the passage is far below
    bad = anchors.build_fragment("required distributions from an", "attainment of age 70½", suffix="or")
    landed, why = landing(LOOK_ALIKE, PASSAGE, bad, 2)
    assert not landed and why["highlight"]["why"] == "the highlight is not exactly on the passage"
    assert why["highlight"]["edges"][0]["first"] == "painted" and why["highlight"]["edges"][0]["before"] == "painted"


def test_the_link_the_corrected_builder_makes_for_that_passage_lands(landing):
    import build_waiver_sample as B
    hay, blocks = anchors.visible_document(LOOK_ALIKE)
    s = hay.index(PASSAGE)
    frag = B.fragment_for(hay, blocks, (s, s + len(PASSAGE)))
    assert landing(LOOK_ALIKE, PASSAGE, frag, _ordinal(LOOK_ALIKE, frag, PASSAGE))[0]


def test_a_link_the_browser_cannot_match_is_not_landed_even_when_the_passage_is_the_first_thing_on_the_page(landing):
    nowhere = anchors.build_fragment("As described in the", "words this filing never prints")
    landed, why = landing(AT_THE_TOP, WAIVER, nowhere, 1)
    assert not landed and why["highlight"]["edges"][0]["first"] == "plain"
    assert why["by_position"] is True          # where the passage sits says "landed"; only the highlight tells the truth
    good = anchors.build_fragment("As described in the relevant prospectus", "members of their families.")
    assert landing(AT_THE_TOP, WAIVER, good, 1)[0]            # a real link to the same passage, same place: landed


def test_where_a_filing_prints_the_passage_twice_the_painted_copy_must_be_the_one_meant(landing):
    frag = anchors.build_fragment("As described in the relevant prospectus", "members of their families.")
    hay, _ = anchors.visible_document(TWICE)
    import build_waiver_sample as B
    first, second = hay.index(WAIVER), hay.rindex(WAIVER)
    assert B.copy_number(hay, (first, first + len(WAIVER))) == (1, 2)
    assert B.copy_number(hay, (second, second + len(WAIVER))) == (2, 2)
    assert B.copy_number(hay, (first + 3, first + 40)) == (1, 2) and B.copy_number(hay, (0, 30))[1] >= 1
    # the browser opens the first copy
    assert landing(TWICE, WAIVER, frag, 1, copy=(1, 2))[0]
    landed, why = landing(TWICE, WAIVER, frag, 1, copy=(2, 2))              # the builder meant the second
    assert not landed and "more than once" in why["highlight"]["why"]
    assert not landing(TWICE, WAIVER, frag, 1, copy=(1, 3))[0]              # the page and the builder disagree on the copies
    # with no copy number on the job, the start term's number has to pick the painted copy out
    assert landing(TWICE, WAIVER, frag, 1)[0]
    assert not landing(TWICE, WAIVER, frag, 2)[0]


def test_a_start_term_on_the_passages_own_line_does_not_fool_the_check(landing):
    # the browser opens on "As described in the summary." at the start of the line; the passage begins later on it
    frag = anchors.build_fragment("As described in the")
    landed, why = landing(SAME_LINE, WAIVER, frag, 9)
    assert not landed and why["highlight"]["edges"][0]["first"] == "plain"


COLUMNS = page("<table><tr><td style='vertical-align:top;width:50%'>", FILL,
               "<p>The automatic conversion of Class C shares</p></td><td style='vertical-align:top'>"
               "<p>into Class A shares happens without sales charges or other charges.</p>", FILL, "</td></tr></table>", FILL)
SPLIT = "The automatic conversion of Class C shares into Class A shares happens without sales charges or other charges."


def test_a_passage_that_starts_at_the_foot_of_one_column_lands_when_its_highlighted_part_is_on_screen(landing):
    # the browser shows the top of the next column, highlighted; the passage's first line is a column-foot above
    frag = anchors.build_fragment("The automatic conversion", "or other charges.")
    assert landing(COLUMNS, SPLIT, frag, 1)[0]
    # ... and a link that paints nothing there is still not landed
    assert not landing(COLUMNS, SPLIT, anchors.build_fragment("The automatic conversion", "never printed"), 1)[0]


def test_a_highlight_the_reader_is_not_taken_to_is_not_a_landing(landing):
    # the browser paints the passage, but the page ends up showing its top (here: the page scrolls itself back)
    jumps_back = IN_A_WORD.replace("</body>", "<script>addEventListener('load',()=>setTimeout(()=>scrollTo(0,0),60))</script></body>")
    frag = anchors.build_fragment("As described in the relevant prospectus", "members of their families.")
    landed, why = landing(jumps_back, WAIVER, frag, 1)
    assert not landed and why["highlight"]["why"] == "no painted part of the passage is on screen as the page opens"
    assert why["highlight"]["edges"][0]["exact"] is True


def test_an_em_space_or_other_odd_space_inside_the_passage_does_not_hide_it_from_the_check(landing):
    # a page footer printed inside the paragraph, its words set apart by an em space (real DWS filings do this)
    odd = WAIVER.replace("Class A NAV Sales sub-heading,", "Class A NAV Sales\u2003sub-heading,\u200b").replace("net asset", "net\u00a0asset")
    html = page(FILL, f"<p>{odd}</p>", FILL)
    hay, _ = anchors.visible_document(html)
    frag = anchors.build_fragment("As described in the relevant prospectus", "members of their families.")
    (s, e), = anchors.fragment_matches(hay, frag, blocks=None)
    assert landing(html, hay[s:e], frag, 1)[0]


def test_tightly_set_lines_above_and_below_the_passage_are_not_mistaken_for_highlighted_text(landing):
    # with lines set closer than the letters are tall, the highlight's paint laps a little over the neighbouring lines
    tight = page(FILL, "<div style='line-height:0.8;width:420px;font-size:18px'>The sentence printed just before it ends here. "
                 f"{WAIVER} And the sentence printed just after it starts here and runs on for a while.</div>", FILL)
    frag = anchors.build_fragment("As described in the relevant prospectus", "members of their families.")
    assert landing(tight, WAIVER, frag, 1)[0]
    wider = anchors.build_fragment("The sentence printed just before", "members of their families.")
    assert not landing(tight, WAIVER, wider, 1)[0]            # a highlight that starts a sentence early is still caught


def test_small_bold_print_and_square_bullets_round_the_passage_can_still_be_read(landing):
    # a list set in small bold print with solid square bullets in a column of their own (real DWS and Alger lists)
    rows = "".join(f"<tr><td style='width:14px'>\u25a0</td><td>{t}</td></tr>" for t in
                   ["Shares bought by the item printed just before this one.", WAIVER, "Shares acquired through a right of reinstatement."])
    listed = page(FILL, f"<table style='font:bold 9px Arial;width:330px'>{rows}</table>", FILL)
    frag = anchors.build_fragment("As described in the relevant prospectus", "members of their families.")
    assert landing(listed, WAIVER, frag, 1)[0]
    early = anchors.build_fragment("Shares bought by the item", "members of their families.")
    assert not landing(listed, WAIVER, early, 1)[0]           # a highlight that takes in the item before is still caught
    late = anchors.build_fragment("As described in the relevant prospectus", "a right of reinstatement.")
    assert not landing(listed, WAIVER, late, 1)[0]            # and one that runs on into the item after


HEAD = "The automatic conversion of Class C shares " + " ".join(
    f"is described in item {n} of the account application and" for n in range(1, 29)) + " in every case"
TAIL = "into Class A shares happens without sales charges or other charges."
LONG_COLUMNS = page(FILL, "<table><tr><td style='vertical-align:top;width:50%'>", FILL, FILL, f"<p>{HEAD}</p></td>"
                    f"<td style='vertical-align:top'><p>{TAIL}</p>", FILL, FILL, "</td></tr></table>", FILL)


def test_a_long_passage_whose_only_part_on_screen_is_its_last_lines_is_still_seen_to_be_highlighted(landing):
    # more than 1,200 characters at the foot of one column and two lines at the top of the next, which is what the
    # browser shows: the check has to look at the passage's last characters too (real DWS page, found by the audit)
    assert 1200 < len("".join(HEAD.split())) and len("".join((HEAD + TAIL).split())) < 1600
    frag = anchors.build_fragment("The automatic conversion", "or other charges.")
    assert landing(LONG_COLUMNS, HEAD + " " + TAIL, frag, 1)[0]
    assert not landing(LONG_COLUMNS, HEAD + " " + TAIL, anchors.build_fragment("The automatic conversion", "never printed"), 1)[0]


def test_a_footnote_whose_first_character_is_a_small_raised_number_lands(landing):
    note = ("<p style='font:10px Arial'><sup style='font-size:5px'>1</sup>Investments of $1,000,000 or more may be eligible "
            "to buy Class A shares without a sales charge, and may be subject to a charge of 1.00% if redeemed within "
            "the following six months.</p>")
    text = ("1Investments of $1,000,000 or more may be eligible to buy Class A shares without a sales charge, and may be "
            "subject to a charge of 1.00% if redeemed within the following six months.")
    doc = page(FILL, note, FILL)
    assert text in anchors.visible_document(doc)[0]
    frag = anchors.build_fragment("1Investments of $1,000,000 or", "the following six months.")
    assert landing(doc, text, frag, 1)[0]
    assert not landing(doc, text, anchors.build_fragment("1Investments of $1,000,000 or", "a charge of 1.00%"), 1)[0]
