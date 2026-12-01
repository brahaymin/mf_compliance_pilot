"""Landing-checker infrastructure errors are untested, never landed or failed."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import check_landing  # noqa: E402

ACC = "0000000000-00-000001"


def test_crashed_driver_counts_untested_and_exits_nonzero(tmp_path, monkeypatch):
    html = tmp_path / "filing.htm"
    html.write_text(
        "<html><body><p>Total Annual Fund Operating Expenses 0.50%</p></body></html>",
        encoding="utf-8",
    )
    inp = tmp_path / "anchors.json"
    out = tmp_path / "landing.json"
    cache = tmp_path / "cache"
    cache.mkdir()
    n = 3
    inp.write_text(json.dumps({
        "rows": [
            {
                "key": {
                    "accession": ACC,
                    "tab": "ETF",
                    "data_point_id": f"S00000000{i}",
                    "rule_type": "etf_prospectus",
                },
                "anchor": "#:~:text=Total%20Annual%20Fund%20Operating%20Expenses",
                "anchor_type": "unique_start",
                "start": "Total Annual Fund Operating Expenses",
            }
            for i in range(n)
        ]
    }), encoding="utf-8")

    monkeypatch.setattr(check_landing, "MF_ROOT", tmp_path)
    monkeypatch.setattr(
        check_landing,
        "load_filings",
        lambda _db, _accs: {ACC: {"edgar_url": "", "local_path": "filing.htm"}},
    )
    monkeypatch.setenv("LANDING_DRIVER", f"{sys.executable} -c 'raise SystemExit(1)'")
    monkeypatch.setattr(sys, "argv", [
        "check_landing.py",
        "--tab", "ETF",
        "--input", str(inp),
        "--cache", str(cache),
        "--out", str(out),
        "--db", str(tmp_path / "unused.db"),
        "--port", "19971",
    ])

    code = check_landing.main()
    assert code != 0

    data = json.loads(out.read_text(encoding="utf-8"))
    rows = data["rows"] if isinstance(data, dict) else data
    assert len(rows) == n
    landed = sum(1 for r in rows if r["landing"].get("landed"))
    failed = sum(
        1
        for r in rows
        if not r["landing"].get("landed") and not r["landing"].get("untested")
    )
    untested = sum(1 for r in rows if r["landing"].get("untested"))
    assert landed == 0
    assert failed == 0
    assert untested == n
    assert all(
        "infrastructure error" in (r["landing"].get("reason") or "")
        for r in rows
    )


def test_wrong_occurrence_is_failed_not_untested():
    intended = {"intended_ordinal": 2, "intended_text": "second hit"}
    payload = {
        "landed": True,
        "landedOrdinal": 1,
        "landedText": "first hit",
        "scrollY": 10,
        "targetY": 10,
        "inView": True,
    }
    rec = check_landing.landing_record(payload, intended=intended)
    assert rec["landed"] is False
    assert not rec.get("untested")
    assert rec.get("reason", "").startswith("wrong occurrence")
