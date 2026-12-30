"""One website, fed by the database: a page that has been moved asks the API for its data (data.js) and reads no
data file of its own. Add each page here as it moves."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# page, its script, the data sets it asks for
MOVED = [
    ("index.html", "names.js", ["names_policy80", "datasets_names"]),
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


@pytest.mark.parametrize("service", ["api/search.py", "api/chat.py"])
def test_the_search_and_chat_services_ship_with_no_data_file(service):
    """The Search page and the chat ask the site's own services; each service reads the database through the API
    (tests/test_search.py), so no data file is deployed with it."""
    import json
    bundled = json.loads((ROOT / "vercel.json").read_text(encoding="utf-8"))["functions"][service]["includeFiles"]
    assert ".json" not in bundled and "datasets/**" not in bundled
    assert 'D.Source(os.environ.get("MF_PILOT_SOURCE") or D.DATABASE)' in (ROOT / service).read_text(encoding="utf-8")
