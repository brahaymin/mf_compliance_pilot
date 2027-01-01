import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import uptime_check  # noqa: E402

# The home page opens on Loadmap (a redirect on the live site). The Names page's rows come from the API's "names"
# contract; here a locked answer of that contract stands in, written the compact way the API writes it.
import json  # noqa: E402

LOCAL = {"": "waivers.html"}
NAMES = next(path for path, _ in uptime_check.CHECKS if "/api/v1/names" in path)


def _local_fetch(url):
    if url == NAMES:
        answer = json.loads((ROOT / "tests" / "fixtures" / "names_contract_answer.json").read_text(encoding="utf-8"))
        return 200, json.dumps(answer, separators=(",", ":"))
    if "/api/v1/fee_changes" in url:
        answer = json.loads((ROOT / "tests" / "fixtures" / "fee_changes_contract_answer.json").read_text(encoding="utf-8"))
        return 200, json.dumps(answer, separators=(",", ":"))
    if "/api/v1/etf_classes" in url:
        answer = json.loads((ROOT / "tests" / "fixtures" / "etf_classes_contract_answer.json").read_text(encoding="utf-8"))
        return 200, json.dumps(answer, separators=(",", ":"))
    if url.endswith("/api/v1/coverage"):
        answer = json.loads((ROOT / "tests" / "fixtures" / "coverage_contract_answer.json").read_text(encoding="utf-8"))
        return 200, json.dumps(answer, separators=(",", ":"))
    name = url if url in LOCAL else url.replace(uptime_check.BASE, "")
    return 200, (ROOT / LOCAL.get(name, name)).read_text(encoding="utf-8")


def test_repo_pages_satisfy_uptime_content_checks():
    assert uptime_check.run(fetcher=_local_fetch) == []


def test_non_200_and_missing_content_fail():
    def bad(url):
        if url.endswith("coverage.html"):
            return 503, ""
        if url.endswith("priorities.html"):
            raise OSError("down")
        return 200, "nothing here"
    failures = uptime_check.run(fetcher=bad)
    assert len(failures) == len(uptime_check.CHECKS)
    assert any("HTTP 503" in f for f in failures)
    assert any("OSError" in f for f in failures)
