# Loadmap: MCP server

Ask the data on mfcompliancepilot.vercel.app from Claude (or any MCP client) and get the same answer
the site's pages give, with the proof: the exact quote, accession number, filing date, and a link that
opens the SEC filing at that sentence.

## How the site and the MCP stay in sync

**One answer, worked out once.** Loadmap's four tabs (Find a passage, Breakpoints, What changed, Firms), the Search
tab, the Names rule tab and the Coverage tab:

```
                    the API's contracts  (/api/v1/summary, /passages, /changes, /breakpoints, /freshness,
                    /search, /names, /coverage): every definition in one place; fields never renamed or removed; locked tests
                       /                                             \
   site tabs: loadmap_api.js                             MCP server: mcp_server/contract.py
   (ask, then draw the answer)                           (ask, then hand the answer back unchanged)
```

- Neither side filters, counts, names, orders or dates anything. What "current" means, which wording is a change,
  the one name a firm goes by, which Names rows fit a choice, the counts and the row an amount falls in are the
  API's answers. The contracts are written down in the API repository (`contracts/`).
- The server holds no data: every tool is one question to one contract.
- `tests/test_tabs_ask_the_contract.py` and `tests/test_mcp_contract_tools.py` fail if a tab or a tool works
  something out itself, and prove the MCP asks the very address the tab asks.
- `scripts/same_answer_check.py` runs every hour: it asks every choice the live answers offer through the site's
  route and through the MCP tools and fails on any difference.
- The older arrangement (one definition file per page, filtered by `query.js` on the page and its twin
  `mcp_server/datasets.py` in the server, with the general tools `list_datasets`, `describe_dataset`,
  `query_dataset`, `get_record` and `get_methodology`) was retired for the Names rule tab on 31 Dec 2026. Those
  tools are gone, and so are the files (removed 2 Jan 2027, with the 4 Dec sample they searched).

## Tools

| Tool | What it does |
|---|---|
| `loadmap_summary` | What Loadmap has on file: counts, the date the data runs through, and every fund family, situation, firm and charge to choose from. |
| `loadmap_freshness` | How current the data is: the date each tab of the website runs through, and the library's newest filing |
| `library_coverage` | How big the library of filings is and how much of each kind the website shows: the same answer as the Coverage tab. |
| `find_waiver_passages(situation, family, firm, benefit, q, when, offset, limit)` | Waiver passages word for word with their filing and a checked link: the same answer as the Find a passage tab. |
| `list_wording_changes(offset, limit)` | Wording before and after, each with its filing: the same answer as the What changed tab. |
| `get_breakpoints(table, amount)` | Sales charge tables as printed, and the printed row that holds an amount: the same answer as the Breakpoints tab. |
| `search_library(query, scope, when, limit, offset)` | Everything published, by words: the same answer as the Search tab. |
| `find_names_rule_rows(q, ticker, label, form, role, filed_from, filed_to, latest_only, series_id, accession, offset, limit)` | Rows of the Names rule tab that fit every choice given: the same answer as the Names rule tab. |
| `find_names_policy(fund, series_id or ticker, latest_only)` | A fund's 80% policy, word for word, by name, series ID or share-class ticker; `latest_only=False` gives its filing history. |
| `list_names_events(label, since)` | Funds liquidating, merging, changing their 80% policy, etc. |

Every Names row also carries the fund's SEC identifiers from the filing's own header: trust, CIK,
811- number, share classes and tickers (`id_match` says where they come from). Where the fund could only
be tied to its trust, trust and CIK are given without tickers; where it could not be tied at all they are
`null` (never guessed). A fund without tickers is found by name, not by ticker. A ticker is matched whole,
in any case, one or several (`"fifgx"`, `"FIFGX, FSKAX"`).

A question the API refuses (a choice that does not exist) reaches the model as the API's own sentence, which
says what can be asked, so the model can correct its question.

## Run it

Needs Python 3.11+ and `pip install mcp==2.3.0`.

```bash
python mcp_server/server.py                                  # asks the live API
MF_API=https://another-copy python mcp_server/server.py     # another copy of the same API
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

1. The API gets a contract for the page's question (API repository, `contracts/`), with locked answers.
2. The page asks that contract through `loadmap_api.js` and shows the answer unchanged; it filters, counts and
   sorts nothing itself.
3. Add one MCP tool that asks the very same address (`mcp_server/contract.py`), and its questions to
   `scripts/same_answer_check.py`.
4. `tests/test_tabs_ask_the_contract.py` and `tests/test_mcp_contract_tools.py` cover the new page and tool.
