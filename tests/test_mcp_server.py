"""The older data set loader (mcp_server/datasets.py) still refuses a data file that does not match its definition.

The MCP server itself no longer uses it: since 31 Dec 2026 every tool asks an API contract and hands the answer
back unchanged (tests/test_mcp_contract_tools.py). The tests that were here covered the older general tools
(list_datasets, describe_dataset, query_dataset, get_record, get_methodology), which filtered the data sets in the
server and were retired that day; what they guaranteed is now guaranteed elsewhere:
  - the same answer as the site: test_mcp_contract_tools.py (the very address the tab asks) and the hourly
    scripts/same_answer_check.py against the live API;
  - every row with its quote, accession number and checked link, and the rows that fit each choice: the API
    repository's locked tests of the "names" contract (tests/test_contracts.py);
  - a refusal reaches the model in plain words: test_mcp_contract_tools.py.
"""
import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "mcp_server"))

import datasets as D  # noqa: E402

DEF = json.loads((ROOT / "datasets" / "names.json").read_text(encoding="utf-8"))
ROWS = json.loads((ROOT / DEF["data"]).read_text(encoding="utf-8"))["rows"]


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
