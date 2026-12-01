import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import gfa_review_rules as R  # noqa: E402

TEXT = "Joint accounts may be aggregated with other accounts"
HAY = f"The Growth Fund / Prospectus 36 intro {TEXT}. later The Growth Fund / Prospectus 90 other {TEXT}."


def test_page_and_locate():
    first, second = R.occurrences(HAY, TEXT)
    assert R.page_at(HAY, first[0]) == 36 and R.page_at(HAY, second[0]) == 90
    assert R.locate_intended(HAY, TEXT, 36) == first
    assert R.locate_intended(HAY, TEXT, 90) == second
    assert R.locate_intended(HAY, TEXT, 12) is None


def test_duplicate_intended_first_is_accepted():
    spans = R.occurrences(HAY, TEXT)  # anchor matches both copies; Chrome takes the first
    assert R.first_occurrence_verdict(spans, R.locate_intended(HAY, TEXT, 36), True) == ("landed", None)


def test_duplicate_intended_second_is_untested():
    spans = R.occurrences(HAY, TEXT)
    status, why = R.first_occurrence_verdict(spans, R.locate_intended(HAY, TEXT, 90), True)
    assert status == "untested" and "not the intended copy" in why


def test_no_match_is_untested():
    status, why = R.first_occurrence_verdict([], R.locate_intended(HAY, TEXT, 36), True)
    assert status == "untested" and "nowhere" in why


def test_not_landed_fails_and_unlocatable_is_untested():
    spans = R.occurrences(HAY, TEXT)
    assert R.first_occurrence_verdict(spans, (0, 5), False)[0] == "failed"
    assert R.first_occurrence_verdict(spans, None, True)[0] == "untested"


def test_own_start_requires_start_inside_passage():
    s, e = R.locate_intended(HAY, TEXT, 36)
    assert R.first_occurrence_verdict([(s - 20, e)], (s, e), True, own_start=True)[0] == "untested"
    assert R.first_occurrence_verdict([(s, e)], (s, e), True, own_start=True)[0] == "landed"


def test_odd_page_maps_to_preceding_even_header():
    hay = f"x Prospectus 34 a {TEXT} b Prospectus 36 c {TEXT}"
    first, second = R.occurrences(hay, TEXT)
    assert R.locate_intended(hay, TEXT, 35) == first
    assert R.locate_intended(hay, TEXT, 36) == second
