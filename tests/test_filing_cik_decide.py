"""R57 disagreement rule + no-regression fallback, synthetic fixtures (no network)."""
import json
import filing_cik as F

F_, E_, MAIN = 100, 200, 300


def test_agree_uses_fund_cik_when_it_passes():
    assert F.decide(F_, {F_}, MAIN, {F_, MAIN}) == (F_, "agree")


def test_disagree_exactly_one_passing_is_chosen():
    assert F.decide(F_, {E_}, E_, {E_}) == (E_, "disagree_one_passes")
    assert F.decide(F_, {E_}, MAIN, {F_}) == (F_, "disagree_one_passes")


def test_disagree_none_passing_is_pending():
    assert F.decide(F_, {E_}, MAIN, set()) == (None, "disagree_none_pass_pending")


def test_disagree_both_passing_keeps_main_never_regresses_else_pending():
    assert F.decide(F_, {E_}, E_, {F_, E_}) == (E_, "disagree_both_pass_main_kept")
    assert F.decide(F_, {E_}, MAIN, {F_, E_}) == (None, "disagree_both_pass_ambiguous_pending")


def test_regression_fallback_main_kept_when_rewrite_fails_and_main_passes():
    assert F.decide(F_, {F_}, MAIN, {MAIN}) == (MAIN, "agree_but_fund_cik_fails_main_kept")
    assert F.decide(F_, {E_}, MAIN, {MAIN}) == (MAIN, "disagree_none_pass_main_kept")
    assert F.decide(F_, {F_}, MAIN, set()) == (None, "agree_but_fails_live_pending")


def test_tracked_resolution_log_is_consistent():
    d = json.loads((F.ROOT / "cik_resolution_log.json").read_text())
    assert d["summary"]["pending"] == 0 and d["summary"]["rewritten_that_fail_while_main_passes"] == 0
    cmap = json.loads(F.MAP_PATH.read_text())
    for e in d["log"]:
        assert e["chosen"] in e["candidates"] and e["chosen"] in e["passing"]
        assert cmap[e["accession"]] == e["chosen"]


def test_every_displayed_url_cik_equals_the_resolved_map_cik():
    cmap = json.loads(F.MAP_PATH.read_text())
    bad = [(f, F._acc(m.group(2))) for f in F.site_files() for m in F.URL_RE.finditer((F.ROOT / f).read_text(encoding="utf-8"))
           if cmap.get(F._acc(m.group(2))) != int(m.group(1))]
    assert not bad, bad[:5]
