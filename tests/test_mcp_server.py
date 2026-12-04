"""MCP server: every tool answers from the published files, with citations, matching the site."""
import asyncio
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
os.environ["MF_PILOT_SOURCE"] = str(ROOT)
sys.path.insert(0, str(ROOT / "mcp_server"))

pytest.importorskip("mcp.server.mcpserver")
import datasets as D  # noqa: E402
import server as S  # noqa: E402

DEF = json.loads((ROOT / "datasets" / "names.json").read_text(encoding="utf-8"))
ROWS = json.loads((ROOT / DEF["data"]).read_text(encoding="utf-8"))["rows"]


def call(name, **args):
    """Call a tool through the MCP layer (as a client would) and return its structured result."""
    res = asyncio.run(S.mcp.call_tool(name, args))
    assert not getattr(res, "is_error", False), res
    sc = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
    if sc is not None:
        return sc.get("result", sc) if isinstance(sc, dict) and set(sc) == {"result"} else sc
    return json.loads(res.content[0].text)


def keys(rows):
    return [f"{r['citation']['accession']}|{r['series_id']}" for r in rows]


def test_tools_are_listed():
    names = {t.name for t in asyncio.run(S.mcp.list_tools())}
    assert {"list_datasets", "describe_dataset", "query_dataset", "get_record", "get_methodology",
            "find_names_policy", "list_names_events"} <= names


def test_list_and_describe():
    ds = call("list_datasets")
    assert ds["datasets"][0]["id"] == "names" and ds["datasets"][0]["rows"] == len(ROWS)
    d = call("describe_dataset", dataset="names")
    assert {f["id"] for f in d["filters"]} == {f["id"] for f in DEF["filters"]}
    assert "liquidating" in d["labels"] and d["labels"]["liquidating"]["rule"]
    assert d["version"]["data_sha256"] == DEF["data_sha256"][:12]


def test_query_matches_the_shared_engine_and_cites():
    q = {"label": ["policy_change_pending", "merger"], "latest_only": True}
    r = call("query_dataset", dataset="names", filters=q, limit=200)
    want = [D.key_of(x, DEF) for x in D.apply(ROWS, DEF, q)]
    assert r["total_matching"] == len(want) and keys(r["rows"]) == want[:200]
    for row in r["rows"]:
        c = row["citation"]
        assert c["accession"] and c["filing_date"] and c["sec_filing_url"].startswith("https://www.sec.gov/")
        assert "#:~:text=" in c["sec_filing_url"]
    assert r["site_link"].startswith(DEF["page"] + "?") and "label=merger" in r["site_link"]


def test_paging():
    a = call("query_dataset", dataset="names", filters={"form": "497"}, limit=10, offset=0)
    b = call("query_dataset", dataset="names", filters={"form": "497"}, limit=10, offset=10)
    assert a["more"] and a["returned"] == 10 and not set(keys(a["rows"])) & set(keys(b["rows"]))


def test_friendly_tools_equal_query_dataset():
    a = call("find_names_policy", fund="Federated Hermes SDG", latest_only=False)
    b = call("query_dataset", dataset="names", filters={"q": "Federated Hermes SDG", "latest_only": False})
    assert keys(a["rows"]) == keys(b["rows"]) and a["total_matching"] >= 2
    top = a["rows"][0]
    assert top["row_role"] == "notice" and "Liquidating" in top["label_names"]
    e = call("list_names_events", label="liquidating")
    f = call("query_dataset", dataset="names", filters={"label": ["liquidating"], "latest_only": True}, limit=50)
    assert keys(e["rows"]) == keys(f["rows"])


def test_get_record_and_methodology():
    row = ROWS[0]
    r = call("get_record", dataset="names", key={"accession": row["accession"], "series_id": row["series_id"]})
    assert r["row"]["policy_sentence"] == row["policy_sentence"]
    m = call("get_methodology", dataset="names")
    assert m["quality"]["quote_check"] and m["labels"]["may_deviate"]["rule"]


def error_text(name, **args):
    """Call a tool that should refuse; return the message the model would see."""
    try:
        res = asyncio.run(S.mcp.call_tool(name, args))
    except Exception as e:  # some SDK versions raise the ToolError to the caller
        return str(e)
    assert getattr(res, "is_error", False) or getattr(res, "isError", False), res
    return " ".join(getattr(c, "text", "") for c in res.content)


def test_refusals_reach_the_model_with_what_is_available():
    msg = error_text("query_dataset", dataset="names", filters={"isin": "X"})
    assert "unknown filter: isin" in msg and "latest_only" in msg and "ticker" in msg
    msg = error_text("query_dataset", dataset="nope")
    assert "unknown dataset: nope" in msg and "names" in msg
    msg = error_text("find_names_policy")
    assert "give a fund name, a series_id or a ticker" in msg


def test_find_by_ticker_equals_query_dataset_and_carries_identifiers():
    a = call("find_names_policy", ticker="fhesx", latest_only=False)
    b = call("query_dataset", dataset="names", filters={"ticker": "fhesx", "latest_only": False})
    assert keys(a["rows"]) == keys(b["rows"]) and a["total_matching"] >= 2
    for row in a["rows"]:
        assert "FHESX" in row["tickers"] and row["trust"] and row["cik"].isdigit() and row["id_match"] == "header"
        assert any(c["ticker"] == "FHESX" for c in row["share_classes"])
    assert a["rows"][0]["row_role"] == "notice"          # same history as the name search
    assert "ticker=fhesx" in a["site_link"]
    several = call("find_names_policy", ticker="FHESX, BOAT")
    assert {"FHESX", "BOAT"} <= {t for r in several["rows"] for t in r["tickers"]}
    assert call("find_names_policy", ticker="ZZZZZ")["total_matching"] == 0
    d = call("describe_dataset", dataset="names")
    assert {"id": "ticker", "type": "token"}.items() <= next(f for f in d["filters"] if f["id"] == "ticker").items()
    assert "token" in d["filter_value_types"]


def test_refuses_data_that_does_not_match_its_definition(tmp_path):
    site = tmp_path / "site"
    (site / "datasets").mkdir(parents=True)
    for p in ("datasets/index.json", "datasets/names.json", DEF["data"]):
        shutil.copy(ROOT / p, site / p)
    data = json.loads((site / DEF["data"]).read_text(encoding="utf-8"))
    data["rows"][0]["policy_sentence"] = "tampered"
    (site / DEF["data"]).write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(D.DatasetError, match="does not match its definition"):
        D.Source(site).dataset("names")
    # the untouched copy loads fine
    assert len(D.Source(ROOT).dataset("names").rows) == len(ROWS)
