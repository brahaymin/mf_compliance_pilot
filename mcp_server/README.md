# Loadmap: MCP server

Ask the data on mfcompliancepilot.vercel.app from Claude (or any MCP client) and get the same answer
the site's pages give, with the proof: the exact quote, accession number, filing date, and a link that
opens the SEC filing at that sentence.

## How the site and the MCP stay in sync

**Loadmap's four tabs (Find a passage, Breakpoints, What changed, Firms): one answer, worked out once.**

```
                    the API's contracts  (/api/v1/summary, /passages, /changes, /breakpoints)
                    every definition in one place; fields never renamed or removed; locked tests
                       /                                             \
   site tabs: loadmap_api.js                             MCP server: mcp_server/contract.py
   (ask, then draw the answer)                           (ask, then hand the answer back unchanged)
```

- Neither side filters, counts, names, orders or dates anything. What "current" means, which wording is a change,
  the one name a firm goes by, the counts and the row an amount falls in are the API's answers. The contracts are
  written down in the API repository (`contracts/`).
- `tests/test_tabs_ask_the_contract.py` and `tests/test_mcp_contract_tools.py` fail if a tab or a tool works
  something out itself, and prove the MCP asks the very address the tab asks.
- `scripts/same_answer_check.py` runs every hour: it asks every choice the live summary offers through the site's
  route and through the MCP tools and fails on any difference.

**The older pages (Names rule, Search, ...): one definition, two engines proven equal.**

```
              datasets/<id>.json  (fields, filters, labels + rules, fingerprint of the data)
                 /                                      \
   site page: query.js                         MCP server: mcp_server/datasets.py
   (draws its filter controls                  (offers exactly those filters as
    from the definition)                        tool arguments)
```

- **One definition per page.** `scripts/build_datasets.py` writes `datasets/<id>.json` from the data
  and the label rules (`scripts/names_labels.py`). CI fails if a definition is out of date.
- **Same filters, two engines, proven equal.** `query.js` (site) and `mcp_server/datasets.py` (MCP)
  apply only the filters in the definition. `tests/test_dataset_parity.py` runs fixed and 300 random
  questions through both, and opens the real page with filters in its address; any difference fails
  the build.
- **The MCP serves only what the site serves.** By default it reads the published files from the live
  site and refuses data whose sha256 does not match its definition (e.g. mid-deploy). A successful site
  release is therefore also the MCP release; there is no second publish step.
- **Every answer says which data it used** (`version`: generated_at, data fingerprint) and links to the
  same filtered view on the site (`site_link`).
- **Learning from mistakes** happens through the same release path: a wrong label or a refused question
  becomes a real example in the tests (`tests/test_names_labels.py`), the rule is fixed once, and both
  the site and the MCP pick it up in the next release. The MCP never changes data or rules on its own.

## Tools

| Tool | What it does |
|---|---|
| `loadmap_summary` | What Loadmap has on file: counts, the date the data runs through, and every fund family, situation, firm and charge to choose from. |
| `loadmap_freshness` | How current the data is: the date each tab of the website runs through, and the library's newest filing |
| `find_waiver_passages(situation, family, firm, benefit, q, when, offset, limit)` | Waiver passages word for word with their filing and a checked link: the same answer as the Find a passage tab. |
| `list_wording_changes(offset, limit)` | Wording before and after, each with its filing: the same answer as the What changed tab. |
| `get_breakpoints(table, amount)` | Sales charge tables as printed, and the printed row that holds an amount: the same answer as the Breakpoints tab. |
| `list_datasets` | The datasets (site pages) available, with size and data version. |
| `describe_dataset(dataset)` | Fields, the filters (same as the page), every label and its rule, quality checks. |
| `query_dataset(dataset, filters, limit, offset)` | Rows matching the filters, exactly as the page shows them, with citations and a site link. |
| `get_record(dataset, key)` | One row by its key. |
| `get_methodology(dataset)` | Labels and rules, quality checks, the person-review result. |
| `find_names_policy(fund, series_id or ticker, latest_only)` | A fund's 80% policy, word for word, by name, series ID or share-class ticker; `latest_only=False` gives its filing history. |
| `list_names_events(label, since)` | Funds liquidating, merging, changing their 80% policy, etc. |

Every Names row also carries the fund's SEC identifiers from the filing's own header: trust, CIK,
811- number, share classes and tickers (`id_match` says where they come from). Where the fund could only
be tied to its trust (the filing has a single filer, `header_filer`), trust and CIK are given without
tickers; where the header also lists share classes under the fund's series ID (`header_series`), those
classes and tickers are given too; otherwise they are blank (never guessed). A fund without tickers is found by name, not by ticker. The `ticker` filter
matches whole tickers, any case, one or several (`{"ticker": "fifgx"}`, `{"ticker": "FIFGX, FSKAX"}`).

A question the data cannot answer (unknown filter, unknown dataset) is refused with a message listing
what is available, so the model can correct its question.

## Run it

Needs Python 3.11+ and `pip install mcp==2.3.0`.

```bash
python mcp_server/server.py                                  # reads the live site
MF_PILOT_SOURCE=/path/to/mf_compliance_pilot python mcp_server/server.py   # a local copy
```

Claude Desktop (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "mf-pilot": {
      "command": "python",
      "args": ["/absolute/path/to/mf_compliance_pilot/mcp_server/server.py"]
    }
  }
}
```

Read-only: no model calls, no writes, public data only. Pilot data, not legal or compliance advice.

## Adding a page

1. Add its definition to `scripts/build_datasets.py` (fields, filters, labels, citation fields) and run it.
2. Make the page draw its controls from `datasets/<id>.json` and filter with `query.js`.
3. Add its questions to `tests/test_dataset_parity.py` (random questions are generated automatically).
4. The general tools serve it at once; add friendly tools only where they help.
