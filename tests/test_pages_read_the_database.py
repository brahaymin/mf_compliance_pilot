"""One website, fed by the database: a page that has been moved asks the API for its data (data.js) and reads no
data file of its own. Add each page here as it moves."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# page, its script, the data sets it asks for. A page that has gone one step further and asks an API contract
# (the Names rule tab, 31 Dec 2026) is covered by tests/test_tabs_ask_the_contract.py instead.
MOVED = [
    ("fees.html", "fees.js", ["fee_changes"]),
    ("etf.html", "etf.js", ["etf_lineage"]),
    ("family-contacts.html", "family-contacts.js", ["family_contacts"]),
    ("coverage.html", "coverage.js", ["coverage"]),
    ("priorities.html", "priorities.js", ["priorities_ideas"]),
]


@pytest.mark.parametrize("page, script, datasets", MOVED)
def test_a_moved_page_asks_the_api_and_reads_no_file(page, script, datasets):
    html = (ROOT / page).read_text(encoding="utf-8")
    js = (ROOT / script).read_text(encoding="utf-8")
    assert html.index('src="data.js') < html.index(f'src="{script}')       # data.js is loaded first
    for name in datasets:
        assert f'MF_DATA.get("{name}"' in js
    assert not re.search(r"fetch\(", js)                                    # no data request of its own
    assert not re.search(r"""["'][\w/.-]*\.json\b""", js)                   # and no data file named


def test_the_api_address_can_only_be_swapped_on_a_local_test_page():
    js = (ROOT / "data.js").read_text(encoding="utf-8")
    assert 'var base = "https://mf-api-ochre.vercel.app"' in js
    assert "localhost|127" in js and js.index("localhost|127") < js.index('get("api")')


def test_the_search_and_chat_services_ship_with_no_data_file():
    """The site's two services ship no data file. The older search address asks the API's "search" contract
    (tests/test_search.py), and so does the chat, which is switched off (tests/test_chat.py)."""
    import json
    functions = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))["functions"]
    for service in ("api/search.py", "api/chat.py"):
        assert ".json" not in functions[service]["includeFiles"] and "datasets/**" not in functions[service]["includeFiles"]
        assert functions[service]["includeFiles"] == "mcp_server/contract.py"
    assert 'C.ask("search", question)' in (ROOT / "api" / "search.py").read_text(encoding="utf-8")
    assert 'C.ask("search", C.search_question(' in (ROOT / "api" / "chat.py").read_text(encoding="utf-8")


def test_the_live_site_deploys_no_data_file():
    """Step 5: every data file in the site's folder is kept out of the deployment (.vercelignore), and no page
    script asks for one. Only vercel.json (the site's settings) is a JSON file the deployment needs."""
    import subprocess
    ignored = {line.strip().lstrip("/") for line in (ROOT / ".vercelignore").read_text(encoding="utf-8").splitlines()
               if line.strip() and not line.startswith("#")}
    tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    data_files = [f for f in tracked if f.endswith(".json") and ("/" not in f or f.startswith("datasets/")) and f != "vercel.json"]
    assert data_files
    for f in data_files:
        assert f in ignored or f.split("/")[0] in ignored, f + " would be served by the live site"
    assert {"rules.html", "pilot.js"} <= ignored                               # the retired page
    for script in ROOT.glob("*.js"):
        if script.name != "pilot.js":
            assert not re.search(r"""fetch\(\s*["'][^"']*\.json""", script.read_text(encoding="utf-8")), script.name


def test_coverage_says_when_the_database_was_counted():
    """The Coverage page shows no file snapshot: its counts are counted from the database, and it says when."""
    src = (ROOT / "coverage.js").read_text(encoding="utf-8")
    assert "counted_at_utc" in src
    assert "Counted from the database on" in src
    assert "structured_rules" not in src and "snapshot_date_america_chicago" not in src
