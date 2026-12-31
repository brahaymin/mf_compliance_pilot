# MF Feedback Pilot

The public website for mutual-fund rules quoted word for word from public SEC EDGAR filings.

## One website, fed by the database

The live site is https://mfcompliancepilot.vercel.app/ and it opens on **Loadmap** (`waivers.html`).

Every page reads the database (Supabase) through the API at `https://mf-api-ochre.vercel.app`. No page keeps a
data file, and the live site deploys none (`.vercelignore`; `tests/test_pages_read_the_database.py` guards it):

| Page | Reads |
| --- | --- |
| Loadmap (`waivers.html`, the home page): Find a passage, Breakpoints, What changed, Firms | the API's contracts, `/api/v1/summary`, `/passages`, `/changes`, `/breakpoints`, via `loadmap_api.js` |
| Search (`library.html`), the chat | the site's `api/search` and `api/chat`, which read `/api/site-data/…` |
| Names rule (`index.html`), Fee changes, MF to ETF, Family contacts, Free guide | `/api/site-data/<name>` via `data.js` |
| Coverage (`coverage.html`) | `/api/site-data/coverage`, counted from the database itself |

The data files in this repository (`names_policy80.json`, `rules_library.json`, `fee_changes.json`,
`etf_lineage.json`, `family_contacts.json`, `priorities_ideas.json`, `datasets/`) are what the database is loaded
from (mf_compliance: `pg_load.py site-data`, run by the "PC site data" job every 6 hours and by hand). After a
change to one of them reaches `main`, that job puts it in the database and the page shows it.

The old "Rules (sample)" page, its sample files and the old Coverage file were retired on 30 Dec 2026; `/rules.html`
goes to Loadmap. Some sections below still describe them and are kept only as history.

`names.html` redirects to the Names rule page. Merging to `main` deploys the live site; the branch
`claude/focused-hypatia-gqvf5r` is the test copy.

## What’s included

| File | Role |
| --- | --- |
| `theme.css` | The one look of every page: colours, fonts, top bar, dropdowns, buttons, boxes, tables |
| `index.html` / `names.js` | Names rule page (asks the API's "names" contract through `loadmap_api.js`) |
| `data.js` | Where every page gets its data: the API address of a data set, by name |
| `loadmap_api.js` | The one way Loadmap's four tabs ask the API. The questions and answers are the contracts (API repository, `contracts/`). The tabs show what comes back and work nothing out themselves (`tests/test_tabs_ask_the_contract.py`), so the website and the MCP server give the same answer |
| `freshness.js` | Writes "Data through <date>" in the top bar of every page and keeps the answer for the Coverage table. The date is the API's (contract `freshness`, one entry per tab of the menu); the script dates nothing itself (`tests/test_freshness_line.py`). |
| `priorities.html` / `priorities.css` / `priorities.js` | Compliance priorities and feature guide |
| `priorities_ideas.json` | The Free guide's list of ideas (loaded into the database) |
| `issue_map.json` | The list of regulatory issues with their FINRA/SEC sources. Not shown by any page and not deployed; the database loader reads it (mf_compliance: `pg_load.py extras`) |
| `family-contacts.html` / `family-contacts.css` / `family-contacts.js` | Prospectus contact types by family, linking to the public SEC source filing (no individual names, e-mails, phones, or mailing addresses) |
| `family_contacts.json` | Sanitized contact-type cards per sample family (counts and source filings; allowlisted institutional websites only) |
| `coverage.html` / `coverage.css` / `coverage.js` | Library coverage tables (counts by year, form type, and fund family) |
| `names.html` / `names.css` / `names.js` | Names Rule 80% policy pilot table (fund name, series ID, filing date, form, policy sentence, EDGAR link) |
| `names_policy80.json` | Pilot extract of 80% investment-policy rows from public SEC EDGAR filings |
| `scripts/refresh_pilot_data.py` | Read-only refresh: writes coverage slices, sanitizes contacts, runs the PII screen, and enforces the static size cap |
| `scripts/pii_screen.py` | Existing pilot privacy screen (same patterns as the private pipeline exporter) |
| `docs/` | GitHub Pages redirect stub to the Vercel site |
| `.nojekyll` | Serve files as plain static assets |

## Current vs historical

Every rule card shows a solid green **CURRENT** or red **HISTORICAL** badge. Open `?status=historical` or `?status=all` to change the default filter. Open `?issue=breakpoints` (or another issue id from `issue_map.json`) to start with that regulatory issue selected. Assets are cache-busted with `?v=` (see `data-asset-version` in `index.html`).

Rules from each ticker's latest 485BPOS are Current; earlier versions are Historical. A later 497 that changes the wording supersedes the 485BPOS version (shown as "Amended by" / "Superseded by"). The Status filter defaults to Current.

## Caveats

- The structured rule browser is still the Guggenheim family (including New Age Alpha successor filings) plus a Fidelity sample slice. Static sample for demos — **not** a complete live library. Library-wide counts on the coverage page come from the local database and will grow as backfill continues.
- Automated extraction is **unreviewed** and is **not legal advice**.
- Public regulatory fields and aggregates only. No live SQL, API, or authentication. Shipped data must stay under about 25 MB raw / 3 MB gzipped.
- Individual names, e-mails, phone numbers, and mailing addresses from filing contacts are not published.

## Refreshing the static slices

The live database stays on the local box and is opened read-only:

```bash
python3 scripts/refresh_pilot_data.py --db /path/to/mf_compliance.db
python3 -m pytest -q
```

The script is deterministic for a given database snapshot (sorted JSON, no wall-clock timestamp). It does not write the database, and it does not read credentials or identity files. Optional `--structured-exporter` can rebuild `structured_rules_sample.json` with the private pipeline exporter; that is off by default so the sample stays inside the size cap.

### Weekly Names update (part of the refresh)

The weekly Names job hands its new `names_policy80.json` to the refresh:

```bash
python3 scripts/refresh_pilot_data.py --skip-db --names-json /path/to/candidate/names_policy80.json
```

The candidate is published only if the Names shape gate (`scripts/names_gate.py`) and the PII screen both pass; otherwise the refresh exits non-zero and the published file is untouched. The refresh also re-renders the shared page chrome so the Names accuracy line always matches `meta.review_score`. CI runs the same gates on every PR and push.

## Shared chrome, accuracy and uptime

- `scripts/site_chrome.py` writes the shared head (fonts, `theme.css`), top bar, banner, accuracy status and footer into every page (`--check` fails when stale). The top bar is one row of tabs: the four views of the waivers page (Find a passage, Breakpoints, What changed, Firms; `waivers.html#find` and so on, one on screen at a time), then one tab per other page.
- **One look:** `theme.css` is the only place a colour, a font, a dropdown, a button, a box or a table style is set. A page's own style file holds layout only (`tests/test_site_chrome.py` fails if one sets a colour or a font, or if a page styles itself inline).
- `scripts/uptime_check.py` + `.github/workflows/uptime.yml`: hourly free check of every live tab (non-200 or missing content fails the run).
- Draft terms and privacy text are kept privately off-repo until lawyer review (not published).

## Local preview

```bash
python -m http.server 8765 --directory .
```

## Post-launch list

- SEC User-Agent: form-type lookup for fee_filing_forms.json used a generic UA without contact info; rerun through the pipeline's identity config is deferred.
