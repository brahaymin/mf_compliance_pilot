"""Every tab says how current it is, and the date is the API's (contract "freshness"): the page only writes it."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
import sys
sys.path.insert(0, str(ROOT / "scripts"))
import site_chrome as SC  # noqa: E402

PAGES = [name for name, _, _ in SC.PAGES]


def code(name: str) -> str:
    """A script without its comments."""
    return re.sub(r"^\s*//.*$", "", (ROOT / name).read_text(encoding="utf-8"), flags=re.M)


@pytest.mark.parametrize("page", PAGES)
def test_every_page_has_the_line_in_its_top_bar_and_loads_the_two_scripts_once(page):
    text = (ROOT / page).read_text(encoding="utf-8")
    header = text[text.index("<!-- site-chrome:header -->"):text.index("<!-- /site-chrome:header -->")]
    assert header.count('<span class="fresh" id="fresh"></span>') == 1 and text.count('id="fresh"') == 1
    footer = text[text.index("<!-- site-chrome:footer -->"):text.index("<!-- /site-chrome:footer -->")]
    assert footer.count(f'<script src="{SC.ASK}" defer></script>') == 1
    assert footer.index(SC.ASK) < footer.index("freshness.js"), "the asking script comes first"
    # A page that also names the asking script itself names the very same address, so it is fetched once.
    assert set(re.findall(r'src="(loadmap_api\.js[^"]*)"', text)) == {SC.ASK}


def test_the_asking_script_runs_once_however_many_tags_name_it():
    assert "if (root.LOADMAP) return;" in code("loadmap_api.js")


def test_the_line_and_the_coverage_table_only_write_what_the_api_answered():
    line = code("freshness.js")
    assert line.count('LOADMAP.ask("freshness")') == 1
    for banned in ("fetch(", "/api/", "new Date", "Date.now", ".sort(", ".reduce(", ".filter(", "Math.max", "Math.min"):
        assert banned not in line, f"freshness.js: {banned} is the API's work"
    assert "t.data_through" in line and "t.basis" in line and "t.page === page" in line
    assert "t.checked_through" in line, "the line says how far the new filings were checked, when the API says so"
    cov = code("coverage.js")
    card = cov[cov.index("function freshness(answer)"):cov.index("if (window.MF_FRESH)")]
    for banned in ("fetch(", "new Date", ".sort(", ".reduce(", ".filter(", "Math.max"):
        assert banned not in card, f"coverage.js freshness table: {banned} is the API's work"
    assert "answer.tabs.map(" in card and "lib.newest_filing" in card and "t.data_through" in card
    assert "t.checked_through" in card


def test_the_menu_addresses_are_the_pages_the_contract_names():
    """The line finds its tab by the menu's own address, so the two lists must be the same (API: engine/loadmap.py
    TABS; checked against the live answer every hour by the same-answer check)."""
    menu = [href for href, _, _ in SC.LINKS]
    assert menu == ["waivers.html#find", "waivers.html#calc", "waivers.html#changes", "waivers.html#firms", "library.html",
                    "index.html", "priorities.html", "family-contacts.html", "coverage.html", "fees.html", "etf.html"]


def test_a_tab_shows_one_date_never_two():
    """CEO, 31 Dec: "I don't think there should be two dates." Where the API says how far a tab's new filings have been
    read (checked_through) that day is the tab's date; the older date of the newest passage is not printed beside it."""
    line = code("freshness.js")
    checked = line[line.index("if (t.page === page && t.checked_through)"):line.index("spot.textContent")]
    assert '"Data through " + day(t.checked_through)' in checked and "t.data_through" not in checked
    under = code("waivers.js")
    stamp = under[under.index("function stamp()"):under.index('LOADMAP.ask("freshness")')]
    one, other = stamp[stamp.index("t.checked_through"):].split(":", 1)
    assert "fmtDate(t.checked_through)" in one and "t.data_through" not in one
    cov = code("coverage.js")
    card = cov[cov.index("function freshness(answer)"):cov.index("if (window.MF_FRESH)")]
    assert "New filings checked through" not in card and card.count('label: "Data through"') == 1
    for script in (line, under, card):
        assert "checked through" not in script.lower().replace("checked_through", "")
