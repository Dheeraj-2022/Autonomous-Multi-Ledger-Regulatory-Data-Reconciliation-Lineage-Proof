"""The ruff wall-clock ban (TID251, I-3 Clock interface) must fire outside core/clock.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

WALL_CLOCK_SOURCE = """\
import datetime as dt
import time
from datetime import UTC, date, datetime

a = datetime.now(UTC)
b = dt.datetime.utcnow()
c = date.today()
d = time.time()
e = time.time_ns()
f = time.monotonic()
"""


def _ruff_tid251(rel: str) -> list[int]:
    """Run ruff (repo config) on WALL_CLOCK_SOURCE placed at repo-relative ``rel``."""
    exe = Path(sys.executable).parent / ("ruff.exe" if os.name == "nt" else "ruff")
    proc = subprocess.run(
        [
            str(exe),
            "check",
            "--config",
            str(ROOT / "pyproject.toml"),
            "--select",
            "TID251",
            "--output-format",
            "json",
            "--stdin-filename",
            str(ROOT / rel),
            "-",
        ],
        input=WALL_CLOCK_SOURCE,
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return sorted(item["location"]["row"] for item in json.loads(proc.stdout))


def test_wall_clock_reads_banned_in_domain_code() -> None:
    rows = _ruff_tid251("libs/core/src/ledgerproof/core/some_domain_module.py")
    # now, utcnow, today, time, time_ns; monotonic() (not a wall clock) is allowed.
    assert rows == [5, 6, 7, 8, 9]


def test_clock_module_is_the_one_sanctioned_exception() -> None:
    assert _ruff_tid251("libs/core/src/ledgerproof/core/clock.py") == []
