from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEST = "https://mfcompliancepilot.vercel.app/"

def test_docs_stub_has_meta_refresh_and_link():
    for name in ("index.html", "404.html"):
        text = (ROOT / "docs" / name).read_text(encoding="utf-8")
        assert 'http-equiv="refresh"' in text
        assert 'url=https://mfcompliancepilot.vercel.app/' in text
        assert f'href="{DEST}"' in text
        assert "This GitHub Pages copy is retired" in text
        assert "location.replace" in text


def test_root_site_is_not_the_stub():
    """Vercel serves the repo root; the full pilot must stay there."""
    text = (ROOT / "index.html").read_text(encoding="utf-8")
    assert "Names Rule (80% policy)" in text
    assert "December 11, 2026" in text
    assert 'http-equiv="refresh"' not in text
    assert not (ROOT / "rules.html").exists()          # the old Rules (sample) page is retired (30 Dec 2026)


def test_names_html_redirects_to_front_page():
    text = (ROOT / "names.html").read_text(encoding="utf-8")
    assert 'location.replace("index.html" + window.location.search' in text


def test_front_page_forwards_old_rule_links():
    text = (ROOT / "index.html").read_text(encoding="utf-8")
    assert '"rules.html" + q' in text


def _forwarder_regex():
    """The pattern index.html uses to send old Rules-page links to rules.html (JS regex, Python-compatible)."""
    import re
    text = (ROOT / "index.html").read_text(encoding="utf-8")
    m = re.search(r"if \(/(.+?)/\.test\(q\)\)", text)
    assert m, "forwarder pattern not found in index.html"
    return re.compile(m.group(1))


def test_front_page_keeps_every_names_filter_link():
    """A Names link (any filter in the definition, e.g. the MCP's site_link) must stay on the Names page.
    Regression: ?q= used to forward to rules.html, so every Names search link opened the Rules page."""
    pattern = _forwarder_regex()
    # every choice a Names link can carry (the "names" contract's questions, and the older links people may have kept)
    for f in ("q", "ticker", "label", "form", "role", "filed_from", "filed_to", "latest_only", "series_id"):
        for address in (f"?{f}=x", f"?latest_only=1&{f}=x"):
            assert not pattern.search(address), f"{address} would leave the Names page"


def test_front_page_still_forwards_rules_only_links():
    pattern = _forwarder_regex()
    for word in ("issue", "status", "family", "category", "tab"):
        assert pattern.search(f"?{word}=x") and pattern.search(f"?a=1&{word}=x")
