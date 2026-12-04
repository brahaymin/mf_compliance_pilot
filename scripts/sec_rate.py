#!/usr/bin/env python3
"""The SEC request limit for every script in this repository (fair access, rule R59).

The SEC allows at most 10 requests per second per user, counted over every machine together. The
project splits that: the download pipeline on the pipeline machine has 7 (rule R7, its own hard cap);
every other script that contacts the SEC, here or in mf_compliance, makes at most 1 request per second,
and only one such script runs at a time on a machine. Even with a script running on two machines next
to the pipeline, the total is 7 + 1 + 1 = 9.

Use:
    with sec_rate.SecGate() as gate:        # refuses if another SEC script holds the machine's gate
        for url in urls:
            gate.wait()                     # at most MAX_PER_SECOND; call before every SEC request
            ...request...

tests/test_sec_rate.py fails if a script requests sec.gov without importing this module.
"""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

MAX_PER_SECOND = 1.0
LOCK_NAME = "mf_sec_gate.lock"


class SecRateError(RuntimeError):
    pass


def check_rate(per_second: float) -> float:
    """The rate a caller asks for, refused above MAX_PER_SECOND (there is no override)."""
    if not per_second or per_second <= 0 or per_second > MAX_PER_SECOND:
        raise SecRateError(f"SEC rate {per_second!r}/s is not allowed: at most {MAX_PER_SECOND:g} request per "
                           f"second outside the download pipeline (rule R59)")
    return per_second


def _lock(fh) -> bool:
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


class SecGate:
    """At most `per_second` SEC requests per second from this process, and one SEC script per machine.

    The machine-wide part is an OS file lock in the temp folder: the OS releases it when the process ends,
    so a crashed script never leaves it stuck."""

    def __init__(self, per_second: float = MAX_PER_SECOND, clock=time.monotonic, sleep=time.sleep,
                 lock_dir: str | os.PathLike | None = None):
        self.interval = 1.0 / check_rate(per_second)
        self.clock, self.sleep = clock, sleep
        self.lock_path = Path(lock_dir or tempfile.gettempdir()) / LOCK_NAME
        self._fh = None
        self._last = None

    def __enter__(self) -> "SecGate":
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.lock_path, "a+b")
        if not _lock(fh):
            fh.close()
            raise SecRateError("another script is contacting the SEC from this machine; run one at a time "
                               f"(rule R59; lock {self.lock_path})")
        self._fh = fh
        return self

    def __exit__(self, *exc) -> None:
        if self._fh is not None:
            self._fh.close()          # closing the file releases the lock
            self._fh = None

    def wait(self) -> None:
        """Call immediately before every SEC request."""
        if self._fh is None:
            raise SecRateError("use SecGate as a context manager (with SecGate() as gate)")
        now = self.clock()
        if self._last is not None:
            gap = self.interval - (now - self._last)
            if gap > 0:
                self.sleep(gap)
                now = self.clock()
        self._last = now
