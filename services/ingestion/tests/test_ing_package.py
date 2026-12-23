"""The ingestion package stays cheap to import (import contract l01-verify-standalone)."""

from __future__ import annotations

import ast
from pathlib import Path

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
