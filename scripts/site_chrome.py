#!/usr/bin/env python3
"""Shared head, top bar, banner, accuracy status, and footer for every page: one look (theme.css), one menu.
The menu is one row of tabs: the four views of the waivers page, then every other page.

Each page carries generated blocks between ``<!-- site-chrome:NAME -->`` and
``<!-- /site-chrome:NAME -->`` markers. Run this script after editing the
chrome or refreshing ``names_policy80.json``; ``--check`` exits non-zero
when any page is stale (the test suite and the refresh both use it).

The Names accuracy line is rendered from ``meta.review_score`` in
``names_policy80.json`` so the published score cannot drift from the data.
All other tabs say "unreviewed" until they are graded.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

SITE = "Loadmap"            # the one name of the site, on every page (CEO, 30 Dec 2026)
HOME = "waivers.html#find"
LOOK = "20261230-tabs"      # version stamp of theme.css: change it when the look changes
ASK = "loadmap_api.js?v=20270101-fees"   # the one script that asks the API's contracts, on every page
FRESH = "20261231d"         # version stamp of freshness.js (the "Data through" line in the top bar)

# (file, tab label, accuracy kind). Every page is its own tab, in this order, on every page (CEO, 30 Dec 2026).
# A page with no accuracy kind carries no accuracy box.
PAGES = (
    ("waivers.html", "Waivers", None),
    ("library.html", "Search", "library"),
    ("index.html", "Names rule", "names"),
    ("priorities.html", "Free guide", "unreviewed"),
    ("family-contacts.html", "Family contacts", "unreviewed"),
    ("coverage.html", "Coverage", "unreviewed"),
    ("fees.html", "Fee changes", "fees"),
    ("etf.html", "MF to ETF", "etf"),
)
# The waivers page holds four views, and each is a tab of its own in the top bar of every page (CEO, 30 Dec 2026:
# "make those four their own tabs too"). The page shows one view at a time (waivers.js); the address says which.
VIEWS = {
    "waivers.html": (("find", "Find a passage"), ("calc", "Breakpoints"), ("changes", "What changed"),
                     ("firms", "Firms")),
}
# Every tab of the menu, in order: (address, label, the page file it opens).
LINKS = tuple(
    link
    for name, label, _ in PAGES
    for link in ([(f"{name}#{view}", vlabel, name) for view, vlabel in VIEWS[name]] if name in VIEWS
                 else [(name, label, name)])
)

BANNER = (
    "Not legal advice. Public SEC EDGAR data only. "
    "v1 covers filings from 2020 onward only. "
    "Built automatically from filings; check the linked SEC document."
)

FOOTER = (
    f"{SITE}. Free and automated. Not legal advice. "
    "Public SEC EDGAR data only; v1 covers 2020 onward."
)

FEES = (
    "Accuracy: automated, no AI. Every figure is the one the fund tagged in its own prospectus update, and both "
    "links of every row were opened in a real browser and seen to highlight that row of the fee table. Not "
    "checked by a person. A change that could not be settled from the two filings themselves is held back, so "
    "the list is not complete. Check the linked SEC document."
)

ETF = (
    "Accuracy: lineage: unreviewed; fees: 288 of 297 active share classes with Total and Net; "
    "7 active Dimensional ETF classes with a labeled net cap (not an exact Net); "
    "8 Dimensional classes keep their February 2026 figures with a fee-update-pending note "
    "(included in the 288), because a later filing is not yet tied to the share class by ID or ticker. "
    "Two active ETF classes that are not yet effective, and four closed-series older classes, have "
    "no usable fee (reason shown). Inactive classes are hidden. Supervised pilot. Read the full "
    "filing; check each item against the linked SEC document."
)

LIBRARY = (
    "Accuracy: depends on the result. 80% name policies: checked word for word against each filing, every "
    "link checked, and a random sample checked by a person. Sales-charge waivers and breakpoints (DWS and "
    "Alger): each quote matched word for word in its filing and each link checked to open the filing at those "
    "words; built automatically, and not every passage has been checked by a person. Check the linked SEC document."
)

UNREVIEWED = (
    "Accuracy: unreviewed. This tab has not been graded yet; "
    "check each item against the linked SEC filing."
)


class ChromeError(RuntimeError):
    pass


def _person_review_line(ver: dict) -> str:
    pr = ver.get("person_review")
    if isinstance(pr, dict) and isinstance(pr.get("n"), int) and isinstance(pr.get("correct"), int):
        return "A person checked {} random rows against the filings on {}: {} of {} correct.".format(
            pr["n"], pr.get("checked_at", ""), pr["correct"], pr["n"])
    return "A 20-row review of this version by a person is pending and is not yet published as a score."


def names_accuracy(names_json: Path) -> str:
    data = json.loads(names_json.read_text(encoding="utf-8"))
    review = (data.get("meta") or {}).get("review_score")
    if not isinstance(review, dict) or not isinstance(review.get("score_both_correct"), (int, float)):
        raise ChromeError("names_policy80.json meta.review_score.score_both_correct is missing")
    # Do not present the Nov 18 fund-name score (0.90) as the current grade;
    # the published names have changed and a new sample is being graded.
    names_line = (
        "Fund names are taken from the linked filing. Where the SEC yearly series list "
        "still differs, that list name is noted on the row. Earlier series-list names "
        "are shown as “formerly named.” "
    )
    ver = (data.get("meta") or {}).get("verification")
    if isinstance(ver, dict) and isinstance(ver.get("rows"), int):
        # Since the 2 Dec 2026 rebuild the Nov 18 sentence grade describes earlier data; report the
        # automated checks of this version instead, and say a person's review is still pending.
        return (
            names_line
            + "Every policy sentence on this page was checked word for word against its filing, "
            "and every link was checked to open the filing with that sentence highlighted "
            "({} of {}, {}). ".format(
                f"{ver.get('highlight_checked', 0):,}", f"{ver['rows']:,}", ver.get("checked_at", "")
            )
            + _person_review_line(ver)
        )
    policy = review.get("policy_sentence_score")
    policy_bit = (
        "Policy sentences were graded {:.2f} on a {}-row sample (Nov 18). ".format(
            policy, review.get("n", "20")
        )
        if isinstance(policy, (int, float))
        else ""
    )
    return (
        "Fund names are taken from the linked filing. Where the SEC yearly series list "
        "still differs, that list name is noted on the row. Earlier series-list names "
        "are shown as “formerly named.” "
        + policy_bit
        + "A new 20-row sample of the changed names is being graded and is not yet published as a score."
    )


STATUS_LABEL = {"graded": "Checked against the filings", "supervised": "Supervised pilot",
                "automated": "Automated, every link checked",
                "unreviewed": "Not yet graded", "mixed": "Shown on each result"}

# The fonts and the one shared style file, the same on every page. A page's own style file comes after it.
HEAD = (
    '<link rel="preconnect" href="https://fonts.googleapis.com">\n'
    '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>\n'
    '<link href="https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@500;600;700'
    '&family=Inter:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500&display=swap" rel="stylesheet">\n'
    f'<link rel="stylesheet" href="theme.css?v={LOOK}">'
)


def blocks_for(page: str, kind: str | None, names_text: str) -> dict:
    """The parts every page shares: the head (fonts, the shared style file), the top bar with one tab per page,
    the accuracy box where the page has one, and the footer. The empty "Advertisement" boxes of 11 Dec 2026 were
    taken off on 30 Dec 2026 (CEO)."""
    links, marked = [], False
    for href, label, file in LINKS:
        # A page with several views marks its first; the page's script moves the mark to the view on screen.
        cur = ' aria-current="page"' if file == page and not marked else ""
        marked = marked or bool(cur)
        links.append(f'      <a href="{href}"{cur}>{html.escape(label)}</a>')
    header = (
        '<div class="navbar" id="navbar">\n'
        '  <div class="wrap bar">\n'
        f'    <a class="brand" href="{HOME}">{SITE}</a>\n'
        '    <nav aria-label="Pages">\n'
        + "\n".join(links) + "\n"
        "    </nav>\n"
        "  </div>\n"
        "</div>\n"
        f'<div class="site-banner" role="note"><div class="wrap"><span>{html.escape(BANNER)}</span>'
        # How current the tab on screen is: written by freshness.js from the API's answer (contract "freshness").
        '<span class="fresh" id="fresh"></span></div></div>'
    )
    blocks = {"head": HEAD, "header": header}
    if kind is not None:
        text = {"names": names_text, "fees": FEES, "etf": ETF, "library": LIBRARY}.get(kind, UNREVIEWED)
        status = {"names": "graded", "fees": "automated", "etf": "supervised", "library": "mixed"}.get(kind, "unreviewed")
        blocks["accuracy"] = (
            f'<details class="accuracy-box" data-accuracy="{status}">'
            f'<summary><span class="acc-dot" aria-hidden="true"></span>Accuracy: {STATUS_LABEL[status]}'
            f'<span class="acc-more">How we check</span></summary>'
            f'<p class="accuracy-status" data-accuracy="{status}">{html.escape(text)}</p></details>')
    pages = "".join(f'<li><a href="{n}">{html.escape(l)}</a></li>' for n, l, _ in LINKS)
    blocks["footer"] = (
        '<footer class="site-footer">\n'
        '  <div class="foot-grid">\n'
        f'    <div><p class="foot-brand">{SITE}</p>'
        "<p>Free, automated tables built from public SEC EDGAR filings. Every row links to the filing it "
        "came from. New filings are added every business day.</p></div>\n"
        f'    <div><p class="foot-head">Pages</p><ul class="foot-links">{pages}</ul></div>\n'
        '    <div><p class="foot-head">Source</p><ul class="foot-links">'
        '<li><a href="https://www.sec.gov/edgar/search/" target="_blank" rel="noopener">SEC EDGAR full-text search</a></li>'
        '<li><a href="https://www.sec.gov/newsroom/press-releases/2025-54" target="_blank" rel="noopener">SEC Names Rule dates</a></li>'
        "</ul></div>\n"
        "  </div>\n"
        f"  <p class=\"foot-fine\">{html.escape(FOOTER)}</p>\n"
        "</footer>\n"
        f'<script src="site.js?v={LOOK}" defer></script>\n'
        f'<script src="{ASK}" defer></script>\n'
        f'<script src="freshness.js?v={FRESH}" defer></script>\n'
        f'<script src="chat.js?v={LOOK}" defer></script>'
    )
    return blocks


def wrap(name: str, body: str) -> str:
    return f"<!-- site-chrome:{name} -->\n{body}\n<!-- /site-chrome:{name} -->"


def render(text: str, blocks: dict) -> str:
    """Rewrite each shared part between its markers. A page must carry the markers for every part it gets."""
    for name, body in blocks.items():
        pat = re.compile(rf"<!-- site-chrome:{name} -->.*?<!-- /site-chrome:{name} -->", re.S)
        if not pat.search(text):
            raise ChromeError(f"no <!-- site-chrome:{name} --> markers on the page")
        text = pat.sub(lambda _m: wrap(name, body), text, count=1)
    return text


def apply(root: Path = REPO, check: bool = False) -> list:
    names_text = names_accuracy(root / "names_policy80.json")
    stale = []
    for page, _label, kind in PAGES:
        path = root / page
        old = path.read_text(encoding="utf-8")
        new = render(old, blocks_for(page, kind, names_text))
        if new != old:
            stale.append(page)
            if not check:
                path.write_text(new, encoding="utf-8", newline="\n")   # Unix line ends on every OS
    return stale


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(REPO))
    ap.add_argument("--check", action="store_true", help="Fail if any page is stale; write nothing")
    args = ap.parse_args(argv)
    stale = apply(Path(args.root), check=args.check)
    if args.check and stale:
        print("stale site chrome: " + ", ".join(stale) + " (run scripts/site_chrome.py)", file=sys.stderr)
        return 1
    print(json.dumps({"updated" if not args.check else "checked": stale or "none"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
