"""Every tab shares the same header, banner, accuracy status and footer."""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import site_chrome  # noqa: E402

PAGES = [p for p, _, _ in site_chrome.PAGES]


def _block(text, name):
    m = re.search(rf"<!-- site-chrome:{name} -->(.*?)<!-- /site-chrome:{name} -->", text, re.S)
    assert m, name
    return m.group(1)


def test_pages_are_up_to_date():
    assert site_chrome.apply(ROOT, check=True) == []


def test_all_tabs_share_banner_nav_footer():
    navs = set()
    for page in PAGES:
        text = (ROOT / page).read_text(encoding="utf-8")
        header = _block(text, "header")
        assert "Not legal advice" in header
        assert "Public SEC EDGAR data only" in header
        assert "2020 onward only" in header
        assert "automatically" in header
        assert f'href="{page}" aria-current="page"' in header
        navs.add(header.replace(' aria-current="page"', ""))
        assert "site.css" in text and "pilot.css?v=20261125-launch" in text
        assert _block(text, "footer").strip()
    assert len(navs) == 1


def test_accuracy_status_is_honest():
    meta = json.loads((ROOT / "names_policy80.json").read_text(encoding="utf-8"))["meta"]
    score = meta["review_score"]["score_both_correct"]
    for page in PAGES:
        acc = _block((ROOT / page).read_text(encoding="utf-8"), "accuracy")
        if page == "index.html":
            assert 'data-accuracy="graded"' in acc
            assert "Fund names are taken from the linked filing" in acc
            assert "formerly named" in acc
            if isinstance(meta.get("verification"), dict):
                # Since the 2 Dec 2026 rebuild: report this version's checks, not the Nov 18 grade.
                assert "checked word for word" in acc and "highlighted" in acc
                assert f"{meta['verification']['rows']:,}" in acc
                assert "Nov 18" not in acc
            else:
                assert "1.00" in acc and "Nov 18" in acc
            pr = (meta.get("verification") or {}).get("person_review")
            if isinstance(pr, dict):
                assert f"{pr['correct']} of {pr['n']} correct" in acc
            else:
                assert "not yet published as a score" in acc
            assert f"{score:.2f}" not in acc  # do not present the stale 0.90 names grade
        elif page == "library.html":
            assert 'data-accuracy="mixed"' in acc
            assert "not yet checked by a person" in acc and "sample checked by a person" in acc
        elif page == "fees.html":
            assert 'data-accuracy="supervised"' in acc
        elif page == "etf.html":
            assert 'data-accuracy="supervised"' in acc
            assert "lineage: unreviewed" in acc
            assert "288 of 297 active share classes" in acc
            assert "labeled net cap" in acc and "fee-update-pending" in acc
            assert "Inactive classes are hidden" in acc
            assert "Read the full filing" in acc
        else:
            assert 'data-accuracy="unreviewed"' in acc


def test_no_bare_098_on_site():
    for path in list(ROOT.glob("*.html")) + list(ROOT.glob("*.js")):
        assert "0.98" not in path.read_text(encoding="utf-8"), path.name


def test_the_old_rules_sample_page_is_retired_and_the_free_guide_stays():
    """One website, step 4: "Rules (sample)" is in no menu and its address sends people to Loadmap."""
    for page in ROOT.glob("*.html"):
        if page.name != "rules.html":
            text = page.read_text(encoding="utf-8")
            assert "Rules (sample)" not in text and 'href="rules.html"' not in text, page.name
    redirects = {r["source"]: r["destination"] for r in json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))["redirects"]}
    assert redirects["/rules.html"] == redirects["/rules"] == "/waivers.html"
    assert "Free guide" in (ROOT / "priorities.html").read_text(encoding="utf-8")


def test_check_mode_detects_stale_page(tmp_path):
    for page in PAGES + ["names_policy80.json"]:
        (tmp_path / page).write_bytes((ROOT / page).read_bytes())
    data = json.loads((tmp_path / "names_policy80.json").read_text(encoding="utf-8"))
    if isinstance(data["meta"].get("verification"), dict):
        data["meta"]["verification"]["rows"] = 12345
        data["meta"]["verification"]["highlight_checked"] = 12345
        expect = "12,345"
    else:
        data["meta"]["review_score"]["policy_sentence_score"] = 0.5
        expect = "0.50"
    (tmp_path / "names_policy80.json").write_text(json.dumps(data), encoding="utf-8")
    assert site_chrome.apply(tmp_path, check=True) == ["index.html"]
    site_chrome.apply(tmp_path)
    assert expect in (tmp_path / "index.html").read_text(encoding="utf-8")


def test_no_contact_address_or_form_anywhere():
    """CEO 2026-11-25: no contact address, mailto, or contact form."""
    files = list(ROOT.glob("*.html")) + list(ROOT.glob("*.js")) + list((ROOT / "docs" / "drafts").glob("*.md"))
    for path in files:
        text = path.read_text(encoding="utf-8").lower()
        assert "mailto:" not in text, path.name
        # Only search boxes; no contact or request form.
        for chunk in text.split("<form")[1:]:
            assert 'role="search"' in chunk.split(">", 1)[0], path.name
    for path in (ROOT / "docs" / "drafts").glob("*.md"):
        assert "@" not in path.read_text(encoding="utf-8"), path.name


def test_legal_drafts_not_in_repo():
    """CEO 2026-11-25 12:40: draft terms/privacy stay private, off-repo, until lawyer review."""
    assert not list((ROOT / "docs" / "drafts").glob("*.md"))


def test_external_links_open_in_new_tab():
    for page in PAGES:
        text = (ROOT / page).read_text(encoding="utf-8")
        assert 'src="site.js' in text, page
        for tag in re.findall(r'<a [^>]*href="https?://[^>]*>', text):
            assert 'target="_blank"' in tag and 'rel="noopener"' in tag, (page, tag)
    js = (ROOT / "site.js").read_text(encoding="utf-8")
    assert 'a[href^="http"]' in js and '"_blank"' in js and "MutationObserver" in js


def test_loadmap_is_in_every_menu_and_is_the_home_page():
    """One website: the Loadmap page is the first link of every page's menu and footer, it links back to the
    other pages, and the home address opens it."""
    for page in PAGES:
        text = (ROOT / page).read_text(encoding="utf-8")
        nav = re.search(r'<nav class="site-nav".*?</nav>', _block(text, "header"), re.S).group(0)
        assert nav.index('href="waivers.html"') < nav.index('href="library.html"')
        assert 'href="waivers.html"' in _block(text, "footer")
    loadmap = (ROOT / "waivers.html").read_text(encoding="utf-8")
    assert "site-chrome:" not in loadmap                      # it keeps its own header and footer
    for page in ("index.html", "library.html", "fees.html", "etf.html", "family-contacts.html", "coverage.html"):
        assert f'href="{page}"' in loadmap
    redirects = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))["redirects"]
    assert {"source": "/", "destination": "/waivers.html", "permanent": False} in redirects
