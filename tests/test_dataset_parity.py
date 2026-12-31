"""The site and the MCP server must give the same answer to the same question.

Every question runs through query.js (the site's filter engine, in Node) and mcp_server/datasets.py
(the MCP's engine), against the published files, and the matching rows must be identical. The
questions are fixed examples plus random combinations drawn from the filters the definition lists,
so a new filter is covered automatically. A last test opens the real page with filters in its address
and checks it shows the same rows. If any of these fail, the site and the MCP have drifted apart.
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


def test_every_filter_on_the_page_is_in_the_definition():
    """The page draws its controls from the definition; nothing filters outside it."""
    src = (ROOT / "names.js").read_text(encoding="utf-8")
    assert "DatasetQuery.apply(allRows, def, state)" in src
    assert "rowMatches" not in src


def _ensure_jsdom():
    jsdom = ROOT / "tests" / ".jsdom"
    if not (jsdom / "node_modules" / "jsdom").exists():
        jsdom.mkdir(parents=True, exist_ok=True)
        subprocess.check_call([shutil.which("npm") or "npm", "install", "jsdom@25", "--prefix", str(jsdom), "--no-audit", "--no-fund"],
                              cwd=ROOT)
    return jsdom


@pytest.mark.parametrize("address,question", [
    ("?label=liquidating", {"label": ["liquidating"]}),
    ("?q=federated&latest_only=1", {"q": "federated", "latest_only": True}),
    ("?form=497&filed_from=2026-10-01", {"form": "497", "filed_from": "2026-10-01"}),
    # several values of one filter, as the MCP's site_link writes them (list_names_events with a list)
    ("?label=policy_change_pending&label=merger&filed_to=2026-11-30",
     {"label": ["policy_change_pending", "merger"], "filed_to": "2026-11-30"}),
    ("?ticker=fhesx", {"ticker": "fhesx"}),
    ("?ticker=FHESX&ticker=BOAT&latest_only=1", {"ticker": ["FHESX", "BOAT"], "latest_only": True}),
])
def test_page_with_filters_in_address_shows_the_same_rows(address, question):
    jsdom = _ensure_jsdom()
    want = len(py_keys([question])[0])
    script = r"""
    const fs = require("fs"), path = require("path");
    const { JSDOM, VirtualConsole } = require("jsdom");
    const ROOT = process.cwd();
    const vc = new VirtualConsole(); const errors = [];
    vc.on("jsdomError", e => errors.push(String(e)));
    const html = fs.readFileSync(path.join(ROOT, "index.html"), "utf8");
    const dom = new JSDOM(html, { url: "https://pilot.test/index.html" + process.env.ADDRESS, runScripts: "outside-only",
                                  pretendToBeVisual: true, virtualConsole: vc });
    const w = dom.window;
    // The page asks the API for its data by name (data.js); the test stands in for the API and serves each
    // data set from the file it is built as (tests/site_data_files.json).
    const SITE_DATA = JSON.parse(fs.readFileSync(path.join(ROOT, "tests", "site_data_files.json"), "utf8"));
    w.fetch = (url) => {
      const asked = String(url).split("?")[0].match(/\/api\/site-data\/([a-z0-9_]+)$/);
      const rel = asked ? (SITE_DATA[asked[1]] || "no-such-data-set") : String(url).split("?")[0].replace(/^https?:\/\/[^/]+\//, "");
      const p = path.join(ROOT, rel);
      return Promise.resolve({ ok: fs.existsSync(p), status: fs.existsSync(p) ? 200 : 404,
                               json: () => Promise.resolve(JSON.parse(fs.readFileSync(p, "utf8"))) });
    };
    for (const s of ["data.js", "query.js", "names.js"]) w.eval(fs.readFileSync(path.join(ROOT, s), "utf8"));
    setTimeout(() => {
      const n = w.document.querySelectorAll("#names tbody tr").length;
      const shown = w.document.querySelector("#names .card-title");
      process.stdout.write(JSON.stringify({ rows: n, title: shown ? shown.textContent : "", errors,
                                            address: w.location.search }));
    }, 500);
    """
    env = dict(os.environ, NODE_PATH=str(jsdom / "node_modules"), ADDRESS=address)
    proc = subprocess.run(["node", "-e", script], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stderr
    got = json.loads(proc.stdout)
    assert not got["errors"], got["errors"]
    assert got["rows"] == want, (address, got, want)
    assert got["title"].startswith(f"Showing {want:,} of")
