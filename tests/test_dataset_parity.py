"""The older filter engine and its twin still agree (kept until both are removed).

Until 31 Dec 2026 the Names rule page filtered its rows itself (query.js) and the MCP server did the same with a
twin (mcp_server/datasets.py); this file proved them equal. Since then the page and the MCP both ask the API's
"names" contract and neither filters anything (tests/test_tabs_ask_the_contract.py, tests/test_mcp_contract_tools.py,
scripts/same_answer_check.py), so nothing on the site or in the MCP uses these two engines any more. The tests stay
while the files do: the data set definitions are still built and loaded by the daily jobs.
"""
import json
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))
sys.path.insert(0, str(ROOT / "scripts"))

import build_datasets  # noqa: E402
import datasets as D  # noqa: E402

DEF = json.loads((ROOT / "datasets" / "names.json").read_text(encoding="utf-8"))
ROWS = json.loads((ROOT / DEF["data"]).read_text(encoding="utf-8"))["rows"]

FIXED = [
    {},
    {"q": "federated"},
    {"q": "  ETF  "},
    {"q": "Liquidating"},                     # label text is searchable
    {"q": "QuantShares"},                     # former names are searchable
    {"q": "2026-08-17"},
    {"q": "S000063461"},
    {"series_id": "S000063461"},
    {"label": ["liquidating"]},
    {"label": ["policy_change_pending", "merger"]},
    {"label": []},
    {"form": "497"},
    {"form": "485BPOS", "latest_only": True},
    {"role": "notice"},
    {"filed_from": "2026-10-01"},
    {"filed_to": "2026-06-30"},
    {"filed_from": "2026-06-01", "filed_to": "2026-06-30", "q": "federated"},
    {"latest_only": True},
    {"latest_only": True, "label": ["same_text_as_earlier"]},
    {"latest_only": False},
    {"q": "no fund has this name zzz"},
    # tickers (SEC identifiers, since 4 Dec 2026)
    {"ticker": "FHESX"},
    {"ticker": "fheSX"},                      # any case
    {"ticker": "FHESX, hfhax"},               # several, comma separated
    {"ticker": " FHERX  BOAT "},              # several, space separated
    {"ticker": ["FHEQX", "BOAT"]},            # several, as a list (address / MCP)
    {"ticker": "FHES"},                       # part of a ticker is not a ticker
    {"ticker": "ZZZZZ"},
    {"ticker": " , "},                        # nothing asked: no filter
    {"ticker": "FHESX", "latest_only": True},
    {"q": "fhesx"},                           # tickers are searchable
    {"q": "Federated Hermes Adviser Series"},  # trust is searchable
    {"q": "811-0"},
]


TICKERS = sorted({t for r in ROWS for t in r.get(next((f["field"] for f in DEF["filters"] if f["type"] == "token"),
                                                       "tickers")) or []})


def random_questions(n=300, seed=20261204):
    rng = random.Random(seed)
    words = ["fund", "etf", "growth", "bond", "federated", "trust", "80%", "net assets", "income", "s0000",
             "2026-0", "497", "liquidat", "policy change", "équity", "™"]
    dates = sorted({r["filing_date"] for r in ROWS})
    out = []
    for _ in range(n):
        q = {}
        for f in DEF["filters"]:
            if rng.random() > 0.35:
                continue
            t = f["type"]
            if t == "text":
                q[f["id"]] = rng.choice(words)
            elif t == "any_of":
                q[f["id"]] = rng.sample(sorted(DEF["labels"]), rng.randint(1, 3))
            elif t == "equals":
                opts = f.get("options") or sorted({str(r.get(f["field"])) for r in ROWS})[:50]
                q[f["id"]] = rng.choice(opts)
            elif t in ("date_min", "date_max"):
                q[f["id"]] = rng.choice(dates)
            elif t == "exclude_label":
                q[f["id"]] = rng.random() < 0.7
            elif t == "token":
                pick = rng.sample(TICKERS, rng.randint(1, 3)) + (["NOSUCH"] if rng.random() < 0.2 else [])
                pick = [x.lower() if rng.random() < 0.3 else x for x in pick]
                q[f["id"]] = pick if rng.random() < 0.5 else rng.choice([", ", " ", ","]).join(pick)
        out.append(q)
    return out


def js_keys(questions):
    script = r"""
    const fs = require("fs");
    const Q = require(process.argv[1] + "/query.js");
    const def = JSON.parse(fs.readFileSync(process.argv[1] + "/datasets/names.json", "utf8"));
    const rows = JSON.parse(fs.readFileSync(process.argv[1] + "/" + def.data, "utf8")).rows;
    const questions = JSON.parse(fs.readFileSync(0, "utf8"));
    const out = questions.map(q => {
      try { return Q.apply(rows, def, q).map(r => Q.keyOf(r, def)); }
      catch (e) { return "ERROR " + e.message.split(".")[0]; }
    });
    process.stdout.write(JSON.stringify(out));
    """
    proc = subprocess.run(["node", "-e", script, str(ROOT)], input=json.dumps(questions),
                          capture_output=True, text=True, timeout=300)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def py_keys(questions):
    out = []
    for q in questions:
        try:
            out.append([D.key_of(r, DEF) for r in D.apply(ROWS, DEF, q)])
        except D.DatasetError as e:
            out.append("ERROR " + str(e).split(".")[0])
    return out


def test_definition_is_up_to_date():
    """datasets/*.json must be regenerated whenever the data or the labels change."""
    for name, obj in build_datasets.build().items():
        assert (ROOT / "datasets" / f"{name}.json").read_text(encoding="utf-8") == build_datasets.render(obj), name


def test_fixed_questions_same_rows_on_site_and_mcp():
    js, py = js_keys(FIXED), py_keys(FIXED)
    for q, a, b in zip(FIXED, js, py):
        assert a == b, q
    # sanity: the examples are not all trivially empty
    assert len(py[FIXED.index({"label": ["liquidating"]})]) >= 1
    assert len(py[0]) == len(ROWS)
    one = py[FIXED.index({"ticker": "FHESX"})]
    assert one and one == py[FIXED.index({"ticker": "fheSX"})]
    assert not py[FIXED.index({"ticker": "FHES"})] and not py[FIXED.index({"ticker": "ZZZZZ"})]
    assert len(py[FIXED.index({"ticker": " , "})]) == len(ROWS)


def test_random_questions_same_rows_on_site_and_mcp():
    qs = random_questions()
    js, py = js_keys(qs), py_keys(qs)
    diffs = [q for q, a, b in zip(qs, js, py) if a != b]
    assert not diffs, diffs[:5]
    assert sum(1 for x in py if isinstance(x, list) and 0 < len(x) < len(ROWS)) > 50


def test_unknown_filter_refused_by_both():
    js, py = js_keys([{"isin": "US0000000000"}]), py_keys([{"isin": "US0000000000"}])
    assert js[0].startswith("ERROR unknown filter") and py[0].startswith("ERROR unknown filter")
