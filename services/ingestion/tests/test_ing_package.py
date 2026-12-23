"""The ingestion package stays cheap to import (import contract l01-verify-standalone)."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "ledgerproof" / "ingestion"


def test_package_init_imports_nothing() -> None:
    """Importing ``ingestion.proof`` runs ``ingestion/__init__.py``.

    A re-export there would load drivers into the offline verifier, and the import
    contract would not see it, so the file holds its docstring and nothing else.
    """
    body = ast.parse((PACKAGE / "__init__.py").read_text(encoding="utf-8")).body
    assert len(body) == 1
    [docstring] = body
    assert isinstance(docstring, ast.Expr)
    assert isinstance(docstring.value, ast.Constant)
    assert isinstance(docstring.value.value, str)


@pytest.mark.parametrize("module", ["types", "states", "errors"])
def test_pure_modules_load_no_heavy_library(module: str) -> None:
    """A fresh interpreter: this process has already imported the drivers."""
    heavy = ("cryptography", "pyarrow", "duckdb", "psycopg", "boto3", "botocore", "oracledb")
    code = (
        f"import sys, ledgerproof.ingestion.{module}\n"
        f"print(sorted({{name.split('.')[0] for name in sys.modules}} & set({heavy!r})))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60
    )
    assert proc.stdout.strip() == "[]"
