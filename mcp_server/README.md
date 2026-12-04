# MF Feedback Pilot: MCP server

Ask the data on mfcompliancepilot.vercel.app from Claude (or any MCP client) and get the same answer
the site's pages give, with the proof: the exact quote, accession number, filing date, and a link that
opens the SEC filing at that sentence.

## How the site and the MCP stay in sync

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
