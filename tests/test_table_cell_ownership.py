"""Regression tests for check_table_cell_ownership (ETF class fee-table cells)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import anchors  # noqa: E402

FIXTURE = json.loads(
    (ROOT / "tests/fixtures/etf_table_ownership_excerpt.json").read_text()
)
HAY = FIXTURE["excerpt"]
TARGET = FIXTURE["target"]
# C000268966 (DFA U.S. Core Equity 2, ETF Class / DFAC): the published range.
BAD_RANGE = "#:~:text=ETF%20Class%20%E2%80%93%200.14%25,ETF%20Class%20%E2%80%93%200.17%25"
# Known-good pin: the same class's own 0.17% cell.
GOOD_START = "#:~:text=ETF%20Class%20%E2%80%93%200.17%25"


def _gate(fragment: str, **extra):
    kwargs = dict(TARGET)
    kwargs.update(extra)
    return anchors.check_table_cell_ownership(HAY, fragment=fragment, **kwargs)


def test_c000268966_range_fails_neighbor_row_start():
    """Current C000268966 range starts on Core Equity 1's 0.14% ETF cell."""
    rec = _gate(BAD_RANGE)
    assert rec["ok"] is False
    assert rec["reason"] == "neighbor_row_start"


def test_c000268966_own_etf_cell_passes():
    """A pin that starts and ends on Core Equity 2's own ETF 0.17% cell passes."""
    rec = _gate(GOOD_START)
    assert rec == {"ok": True, "reason": None}


def test_range_ending_on_vector_equity_fails_neighbor_row_end():
    rec = _gate("#:~:text=ETF%20Class%20%E2%80%93%200.17%25,ETF%20Class%20%E2%80%93%200.24%25")
    assert rec["ok"] is False
    assert rec["reason"] == "neighbor_row_end"


def test_cell_owner_undetermined_without_fund_headings():
    rec = anchors.check_table_cell_ownership(
        "ETF Class – 0.17%",
        fund_name="U.S. CORE EQUITY 2 PORTFOLIO",
        class_name="ETF Class",
        fragment=GOOD_START,
        other_names=["U.S. Core Equity 1 Portfolio"],
    )
    assert rec["ok"] is False
    assert rec["reason"] == "cell_owner_undetermined"
