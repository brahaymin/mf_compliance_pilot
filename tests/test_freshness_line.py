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
    assert "t.current_through" in line and "t.current_basis" in line and "t.page === page" in line
    cov = code("coverage.js")
    card = cov[cov.index("function freshness(answer)"):cov.index("if (window.MF_FRESH)")]
    for banned in ("fetch(", "new Date", ".sort(", ".reduce(", ".filter(", "Math.max"):
        assert banned not in card, f"coverage.js freshness table: {banned} is the API's work"
    assert "answer.tabs.map(" in card and "lib.newest_filing" in card and "t.current_through" in card


def test_the_menu_addresses_are_the_pages_the_contract_names():
    """The line finds its tab by the menu's own address, so the two lists must be the same (API: engine/loadmap.py
    TABS; checked against the live answer every hour by the same-answer check)."""
    menu = [href for href, _, _ in SC.LINKS]
    assert menu == ["waivers.html#find", "waivers.html#calc", "waivers.html#changes", "waivers.html#firms", "library.html",
                    "index.html", "priorities.html", "family-contacts.html", "coverage.html", "fees.html", "etf.html"]


def test_a_tab_shows_one_date_never_two_and_the_api_picks_it():
    """CEO, 31 Dec: "I don't think there should be two dates." The API's freshness answer gives the one date a tab
    shows (current_through) and what it is (current_basis); the top bar, the line under the waiver tabs and the
    Coverage table write those and choose nothing between the two dates it is picked from."""
    line = code("freshness.js")
    under = code("waivers.js")
    stamp = under[under.index("function stamp()"):under.index('LOADMAP.ask("freshness")')]
    cov = code("coverage.js")
    card = cov[cov.index("function freshness(answer)"):cov.index("if (window.MF_FRESH)")]
    for script in (line, stamp, card):
        assert "t.current_through" in script and "t.current_basis" in script
        assert "t.checked_through" not in script and "t.data_through" not in script and "t.basis" not in script
        assert "checked through" not in script.lower()
    assert card.count('label: "Data through"') == 1
