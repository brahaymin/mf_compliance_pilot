"""Coverage, Rules, and Priorities must share one snapshot date."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))


def test_shared_snapshot_date():
    coverage = _load("coverage_slices.json")
    rules = _load("structured_rules_sample.json")
    priorities = _load("priorities_demo_stats.json")
    snap = rules["meta"]["snapshot_date_america_chicago"]
    assert snap, "structured sample is missing snapshot_date_america_chicago"
    assert coverage["meta"]["snapshot_date_america_chicago"] == snap
    assert priorities["sample_meta"]["snapshot_date_america_chicago"] == snap
    assert priorities["sample_meta"]["sample_entry_count"] == rules["meta"]["sample_entry_count"]
    assert priorities["sample_meta"]["status_counts"]["current"] == rules["meta"]["status_counts"]["current"]
    assert priorities["current_rule_count"] == rules["meta"]["status_counts"]["current"]
    legacy = _load("sample_rules.json")
    assert legacy["meta"]["snapshot_date_america_chicago"] == snap
    assert legacy["meta"]["sample_count"] == 360


def test_coverage_js_says_when_the_database_was_counted():
    """The Coverage page no longer shows a file snapshot: its counts are counted from the database, and it says when."""
    src = (ROOT / "coverage.js").read_text(encoding="utf-8")
    assert "counted_at_utc" in src
    assert "Counted from the database on" in src
    assert "structured_rules" not in src and "snapshot_date_america_chicago" not in src
