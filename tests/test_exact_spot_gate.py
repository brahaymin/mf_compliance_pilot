"""exact_spot_anchor_missing: unit cases and Fee Changes-enforced site check."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import source_gate as g  # noqa: E402

ACC = "0001398344-26-020219"
PRIMARY = "https://www.sec.gov/Archives/edgar/data/889284/000139834426020219/fp0101663-12_497.htm"
INDEX = "https://www.sec.gov/Archives/edgar/data/889284/000139834426020219/0001398344-26-020219-index.htm"
FRAG = "#:~:text=Under%20normal%20circumstances"
BROWSE = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=S000111289"


def item(**kw):
    base = dict(
        tab="Names",
        item="Sterling",
        link=PRIMARY + FRAG,
        accession=ACC,
        data_point_id="S000111289",
        rule_type="names_policy",
        labeled=False,
    )
    base.update(kw)
    return base


def rec(**kw):
    row = {
        "key": {"accession": ACC, "tab": "Names", "data_point_id": "S000111289", "rule_type": "names_policy"},
        "anchor": FRAG,
        "match_count": 1,
        "anchor_type": "unique_start",
        "doc_sha256": "abc",
    }
    row.update(kw)
    return row


def idx(*rows):
    out = {}
    for r in rows:
        k = r["key"]
        out[(k["accession"], k["tab"], k["data_point_id"], k["rule_type"])] = r
    return out


def fails(findings):
    return [f for f in findings if f["severity"] == "fail"]


def infos(findings):
    return [f for f in findings if f["severity"] == "info"]


# Unit cases keep Names enforced even though this PR leaves Names off in EXACT_SPOT_TABS.
UNIT_TABS = {"Names": True, "Fee Changes": True, "ETF": False, "Rules": False}


def check(items, index, tab_enforced=None):
    return g.exact_spot_findings(items, index, tab_enforced=tab_enforced or UNIT_TABS)


def test_index_link_fails():
    f = fails(check([item(link=INDEX)], idx(rec())))
    assert f and f[0]["check"] == "exact_spot_anchor_missing"
    assert "index" in (f[0]["shown"] or "").lower() or "index" in (f[0]["expected"] or "").lower() or "primary" in (f[0]["expected"] or "").lower()


def test_missing_fragment_fails():
    f = fails(check([item(link=PRIMARY)], idx(rec())))
    assert f and "#:~:text=" in f[0]["expected"]


def test_zero_match_anchor_fails():
    f = fails(check([item()], idx(rec(match_count=0))))
    assert f and "match_count" in f[0]["expected"]


def test_non_unique_unique_start_fails():
    f = fails(check([item()], idx(rec(match_count=2, anchor_type="unique_start"))))
    assert f and "unique" in f[0]["expected"].lower()


def test_missing_fixture_row_fails():
    f = fails(check([item()], {}))
    assert f and "fixture" in f[0]["expected"].lower()


def test_labeled_link_passes():
    it = item(link=PRIMARY, labeled=True)
    assert fails(check([it], idx(rec(anchor=None, anchor_type="labeled", match_count=2)))) == []
    assert fails(check([it], {})) == []  # labeled does not require a fixture row


def test_labeled_index_is_still_a_failure():
    it = item(link=INDEX, labeled=True)
    f = fails(check([it], {}))
    assert f and "index" in f[0]["expected"].lower() or "primary" in f[0]["expected"].lower()


def test_labeled_companion_with_no_exact_link_fails():
    companion = item(
        link=INDEX, labeled=True, index_companion=True,
        companion_group="g1", item="fee new (index)",
    )
    f = fails(check([companion], {}))
    assert f and "companion" in f[0]["expected"].lower()


def test_labeled_companion_next_to_valid_exact_spot_passes():
    exact = item(companion_group="g1", item="fee new (doc)")
    companion = item(
        link=INDEX, labeled=True, index_companion=True,
        companion_group="g1", item="fee new (index)",
    )
    assert fails(check([exact, companion], idx(rec()))) == []


def test_disabled_tab_produces_only_info():
    # Same defects that would fail on Names, but Fee Changes is off.
    bad = item(tab="Fee Changes", link=INDEX)
    findings = g.exact_spot_findings(
        [bad], {}, tab_enforced={"Names": True, "Fee Changes": False, "ETF": False, "Rules": False},
    )
    assert fails(findings) == []
    info = [f for f in infos(findings) if f["tab"] == "Fee Changes"]
    assert len(info) == 1
    assert info[0]["item"] == "not yet enforced"
    assert info[0]["shown"] == "1 filing links"
    # Each listed-but-off tab gets a counted info line, even with 0 links.
    etf = [f for f in infos(findings) if f["tab"] == "ETF"]
    rules = [f for f in infos(findings) if f["tab"] == "Rules"]
    assert etf and etf[0]["item"] == "not yet enforced" and etf[0]["shown"] == "0 filing links"
    assert rules and rules[0]["item"] == "not yet enforced"


def test_range_anchor_may_have_match_count_above_one():
    it = item(link=PRIMARY + "#:~:text=start,end")
    fx = idx(rec(anchor="#:~:text=start,end", anchor_type="range", match_count=4))
    assert fails(check([it], fx)) == []


def test_check_anchors_file_round_trip(tmp_path):
    payload = {
        "rows": [
            rec(),
            rec(
                key={"accession": "0000000000-26-000001", "tab": "Names", "data_point_id": "S000000001", "rule_type": "names_policy"},
                anchor=None, anchor_type="labeled", match_count=0,
            ),
        ]
    }
    path = tmp_path / "anchors.json"
    path.write_text(json.dumps(payload))
    assert fails(g.check_anchors_file(path, tab_enforced={"Names": True})) == []
    bad = {"rows": [rec(match_count=0, anchor_type="unique_start")]}
    path.write_text(json.dumps(bad))
    assert fails(g.check_anchors_file(path, tab_enforced={"Names": True}))


def test_enforced_fee_changes_on_published_tree_has_zero_failures():
    findings = g.exact_spot_findings(g.adapt_fees(), g.load_anchor_index())
    assert fails(findings) == []
    # Off tabs still report info when using the default config on all triples.
    all_f = g.exact_spot_findings(g.all_triples(), g.load_anchor_index())
    assert fails(all_f) == []
    by = {(f["tab"], f["item"]): f for f in infos(all_f) if f["check"] == "exact_spot_anchor_missing"}
    assert by[("ETF", "not yet enforced")]["shown"].endswith("filing links")
    assert by[("Rules", "not yet enforced")]["shown"].endswith("filing links")
    # Names is enforced since the 2 Dec 2026 rebuild, like Fee Changes: no "not yet enforced" line.
    assert "Names" not in {t for t, _ in by}
    assert "Fee Changes" not in {t for t, _ in by}
    assert fails(g.exact_spot_findings(g.adapt_names(), g.load_anchor_index())) == []
    fee_f = g.exact_spot_findings(g.adapt_fees(), g.load_anchor_index())
    assert fails(fee_f) == []


def test_exact_spot_anchor_missing_stays_in_the_gate():
    """A merge that drops exact_spot_anchor_missing from the gate must fail CI."""
    import inspect
    import source_gate as g
    assert hasattr(g, "exact_spot_findings"), "exact_spot_findings is missing from source_gate"
    src = inspect.getsource(g)
    assert "exact_spot_anchor_missing" in src
    run = inspect.getsource(g.run_checks)
    assert "exact_spot_findings" in run, "run_checks no longer calls exact_spot_findings"
