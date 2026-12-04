"""SEC fair access (rule R59): every SEC request from this repository goes through scripts/sec_rate.py,
at most 1 request per second, one SEC script per machine. With the pipeline's 7 (rule R7) the project
stays under the SEC's 10 requests per second even with such a script on two machines (7 + 1 + 1 = 9)."""
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import sec_rate  # noqa: E402


@pytest.mark.parametrize("rate", [2, 1.01, 4, 10, 0, -1, None])
def test_rates_above_one_per_second_are_refused(rate):
    with pytest.raises(sec_rate.SecRateError):
        sec_rate.check_rate(rate)


def test_one_per_second_or_slower_is_allowed():
    assert sec_rate.check_rate(1) == 1 and sec_rate.check_rate(0.5) == 0.5
    with pytest.raises(sec_rate.SecRateError):
        sec_rate.SecGate(per_second=5)


class Clock:
    def __init__(self):
        self.t, self.slept = 100.0, []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(round(s, 6))
        self.t += s


def test_requests_are_spaced_at_least_one_second(tmp_path):
    c = Clock()
    with sec_rate.SecGate(clock=c.now, sleep=c.sleep, lock_dir=tmp_path) as gate:
        gate.wait()                 # first request: no wait
        c.t += 0.3                  # the request took 0.3 s
        gate.wait()                 # waits the remaining 0.7 s
        c.t += 2.0                  # slow request: no extra wait needed
        gate.wait()
        gate.wait()                 # back to back: a full second
    assert c.slept == [0.7, 1.0]


def test_one_sec_script_per_machine(tmp_path):
    with sec_rate.SecGate(lock_dir=tmp_path):
        with pytest.raises(sec_rate.SecRateError, match="one at a time"):
            with sec_rate.SecGate(lock_dir=tmp_path):
                pass
    with sec_rate.SecGate(lock_dir=tmp_path) as gate:   # released when the first one ends
        gate.wait()


def test_wait_outside_the_gate_is_refused(tmp_path):
    with pytest.raises(sec_rate.SecRateError):
        sec_rate.SecGate(lock_dir=tmp_path).wait()


# ------------------------------------------------------------------ no script may bypass the gate

NETWORK = re.compile(r"urlopen\(|requests\.(get|post|Session)|httpx|aiohttp|http\.client|http_fetch\(|check_docs\(|"
                     r"check_urls\(|fetch_header_names\(|playwright|selenium")
SEC = re.compile(r"sec\.gov|SEC_USER_AGENT|EDGAR_IDENTITY|sec_identity|/Archives/edgar", re.I)
FAST = re.compile(r"per_second\s*=\s*(\d+(?:\.\d+)?)|PER_SECOND\s*=\s*(\d+(?:\.\d+)?)|"
                  r"EDGAR_RATE_LIMIT_PER_SEC\D+(\d+(?:\.\d+)?)")


def sec_scripts():
    out = []
    for p in sorted(list((ROOT / "scripts").glob("*.py")) + list((ROOT / "mcp_server").glob("*.py"))):
        if p.name == "sec_rate.py":
            continue
        text = p.read_text(encoding="utf-8")
        if NETWORK.search(text) and SEC.search(text):
            out.append((p, text))
    return out


def test_the_check_finds_the_known_sec_scripts():
    names = {p.name for p, _ in sec_scripts()}
    assert {"apply_names_filing_names.py", "check_names_highlights.py", "gfa_filing_urls.py",
            "check_live_filing_urls.py", "resolve_filing_ciks.py"} <= names


def test_every_script_that_contacts_the_sec_uses_the_gate():
    missing = [p.name for p, text in sec_scripts() if not re.search(r"^\s*import sec_rate\b", text, re.M)]
    assert not missing, f"contact the SEC without scripts/sec_rate.py: {missing}"


def test_no_script_asks_for_more_than_one_per_second():
    fast = []
    for p in sorted((ROOT / "scripts").glob("*.py")):
        for m in FAST.finditer(p.read_text(encoding="utf-8")):
            v = float(next(g for g in m.groups() if g))
            if v > sec_rate.MAX_PER_SECOND:
                fast.append(f"{p.name}: {m.group(0)}")
    assert not fast, fast
