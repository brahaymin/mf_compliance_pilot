"""Published Names links land on the primary document with an exact-spot highlight."""
import json
import re
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parent.parent
INDEX_RE = re.compile(r"-index\.html?($|[?#])", re.I)
PRIMARY_RE = re.compile(
    r"^https://www\.sec\.gov/Archives/edgar/data/\d+/\d{18}/[A-Za-z0-9._-]+\.(?:htm|html)$",
    re.I,
)
STERLING = "S000111289"
LABEL_SNIPPET = "No exact-spot anchor is possible"


def _data():
    return json.loads((ROOT / "names_policy80.json").read_text(encoding="utf-8"))


def _fixture():
    return json.loads((ROOT / "tests/fixtures/names_link_anchors.json").read_text(encoding="utf-8"))


def test_no_index_pages_and_every_row_is_primary_or_labeled():
    rows = _data()["rows"]
    assert len(rows) == 1397
    for r in rows:
        url = r["sec_filing_url"]
        base = url.split("#", 1)[0]
        assert not INDEX_RE.search(base), r["series_id"]
        assert PRIMARY_RE.match(base), base
        if "#:~:text=" in url:
            assert LABEL_SNIPPET not in (r.get("link_note") or "")
        else:
            assert LABEL_SNIPPET in (r.get("link_note") or ""), r["series_id"]


def test_anchor_fixture_shape_and_counts_match_published_rows():
    data, fx = _data(), _fixture()
    assert "timing" in fx and fx["timing"]["docs"] >= 1
    assert "parse_seconds_median" in fx["timing"] and "parse_seconds_max" in fx["timing"]
    assert len(fx["rows"]) == len(data["rows"]) == 1397
    counts = {"unique_start": 0, "range": 0, "context": 0, "labeled": 0}
    by_key = {}
    for rec in fx["rows"]:
        key = rec["key"]
        assert set(key) == {"accession", "tab", "data_point_id", "rule_type"}
        assert key["tab"] == "Names"
        assert key["rule_type"] == "names_policy"
        assert rec["anchor_type"] in counts
        counts[rec["anchor_type"]] += 1
        if rec["anchor_type"] == "labeled":
            assert rec["anchor"] in (None, "")
            assert rec.get("reason")
        else:
            assert rec["anchor"].startswith("#:~:text=")
            assert rec["doc_sha256"] and len(rec["doc_sha256"]) == 64
            if rec["anchor_type"] == "context":
                assert "-," in rec["anchor"] or ",-" in rec["anchor"]
        by_key[(key["accession"], key["data_point_id"])] = rec
    assert counts == {k: fx["counts"][k] for k in counts}
    assert data["meta"]["link_fix_counts"]["unique_start"] == counts["unique_start"]
    for r in data["rows"]:
        rec = by_key[(r["accession"], r["series_id"])]
        if rec["anchor_type"] == "labeled":
            assert not rec.get("anchor")
            assert "#:~:text=" not in r["sec_filing_url"]
            assert LABEL_SNIPPET in r["link_note"]
            assert r.get("link_reason")
            assert rec.get("reason") == r.get("link_reason")
        else:
            assert r["sec_filing_url"].endswith(rec["anchor"])
            assert not r.get("link_reason")


def test_sterling_view_link_is_primary_with_policy_highlight():
    row = next(r for r in _data()["rows"] if r["series_id"] == STERLING)
    url = row["sec_filing_url"]
    base, _, frag = url.partition("#")
    assert base.endswith("fp0101663-12_497.htm")
    assert "000139834426020219" in base
    assert not INDEX_RE.search(base)
    assert frag.startswith(":~:text=")
    text = unquote(frag.split("text=", 1)[1].split(",", 1)[0]).casefold()
    assert "80%" in (row["policy_sentence"] or "")
    policy = row["policy_sentence"].casefold()
    assert text in policy or any(w in text for w in ("80%", "net assets", "bdcs"))


def test_short_generic_start_s000085970_is_rejected():
    """A short start with no fund-specific words, e.g. S000085970's
    'The Fund has adopted a policy', is rejected. Threshold: no token from
    the fund's name/ticker/IDs and at most 8 words (see is_short_generic_start).
    """
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    import anchors  # noqa: E402

    item = {
        "fund_name": "Innovator U.S. Small Cap Power Buffer ETF™ – November",
        "sec_list_name": "Innovator U.S. Small Cap Power Buffer ETF - November",
        "series_id": "S000085970",
        "formerly_named": [],
        "tickers": [],
        "class_contract_ids": [],
    }
    assert anchors.is_short_generic_start("The Fund has adopted a policy", item)
    # Longer distinctive start is not rejected by this rule alone.
    assert not anchors.is_short_generic_start(
        "The Fund has adopted a policy pursuant to Rule 35d-1 under the 1940 Act to",
        item,
    )
    # A short start that includes a fund-specific token is kept.
    assert not anchors.is_short_generic_start("The Innovator Fund invests", item)
    rec = {
        "anchor_type": "context",
        "anchor": "#:~:text=Fund.-,The%20Fund%20has%20adopted%20a%20policy",
        "start": "The Fund has adopted a policy",
        "prefix": "Fund.",
        "end": None,
        "suffix": None,
        "reason": None,
    }
    out, detail = anchors.accept_names_pin(rec, "dummy hay", item)
    assert detail == "short_generic_start"
    assert out["anchor_type"] == "labeled"
    assert out["anchor"] is None
    assert out["reason"] == anchors.LANDING_PENDING_REASON
