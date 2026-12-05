"""The R57 live check compares a re-downloaded filing with the stored copy. sec.gov adds its own loader
script, with a path that changes on every request, to each document it serves: that tag alone must not
count as a change, and any other difference still must."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import check_names_highlights as C  # noqa: E402

DOC = b'<P>Under normal circumstances, the Fund invests at least 80%.</P>\n\nTAG</BODY>\n</HTML>\n'
A = DOC.replace(b"TAG", b'<script type="text/javascript"  src="/h2X02R9q/Pyy/SKf/DjJI80qQuO/3X5fhtGfXhkG0S/JRo_AQI/VGQufUsz/PSM"></script>')
B = DOC.replace(b"TAG", b'<script type="text/javascript"  src="/oGqfob/N/N/YKuqNB9QfqFE/w91VSX/aBc-d_e"></script>')


def test_the_sec_loader_script_is_not_a_change():
    assert A != B and C.filing_bytes(A) == C.filing_bytes(B)


def test_a_real_change_still_counts():
    assert C.filing_bytes(A.replace(b"80%", b"70%")) != C.filing_bytes(B)


def test_other_scripts_are_kept():
    own = b'<script type="text/javascript" src="https://example.com/x.js"></script>'
    assert C.filing_bytes(own) == own
