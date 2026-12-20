"""Scale (plan Task 14): 1M rows stream in bounded memory. Run with ``make test-slow``."""

from __future__ import annotations

import sys
import tracemalloc
from pathlib import Path

import pytest

from ledgerproof.testing.chaos_generator.cli import main

GIB = 1 << 30


@pytest.mark.slow
def test_chaos_1m_rows_peak_memory_bounded(tmp_path: Path) -> None:
    tracemalloc.start()
    try:
        code = main(
            [
                "generate",
                "--seed",
                "42",
                "--rows",
                "1000000",
                "--evidence",
                "none",
                "--out",
                str(tmp_path / "out"),
            ]
        )
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    sys.stdout.write(f"1M rows: peak traced memory {peak // (1 << 20)} MiB\n")
    assert code == 0
    assert peak < GIB
