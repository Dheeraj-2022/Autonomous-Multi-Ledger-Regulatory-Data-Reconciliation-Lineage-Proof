"""The migration files themselves. Pure text checks: no stack needed."""

from __future__ import annotations

import re
from pathlib import Path

STORE = Path(__file__).resolve().parents[1] / "src" / "ledgerproof" / "ingestion" / "store"
MIGRATIONS = STORE / "migrations"
_COMMENT = re.compile(r"--[^\n]*")
_FLOAT_TYPES = re.compile(r"\b(float[48]?|real|double\s+precision|money)\b", re.IGNORECASE)
_FUNCTION = re.compile(r"CREATE\s+(?:OR\s+REPLACE\s+)?FUNCTION\b.*?\$\$.*?\$\$", re.DOTALL)


def statements() -> dict[str, str]:
    return {
        path.name: _COMMENT.sub("", path.read_text(encoding="utf-8"))
        for path in sorted(MIGRATIONS.iterdir())
    }


def test_migration_files_are_numbered_without_gaps() -> None:
    names = sorted(statements())
    assert names[0] == "0001_ingest.sql"
    for number, name in enumerate(names, start=1):
        assert re.fullmatch(rf"{number:04d}_[a-z0-9_]+\.sql", name), name


def test_no_migration_uses_a_binary_float_type() -> None:
    assert {name: _FLOAT_TYPES.findall(text) for name, text in statements().items()} == {
        name: [] for name in statements()
    }


def test_every_security_definer_function_fixes_its_search_path() -> None:
    definers = [
        match[0]
        for text in statements().values()
        for match in _FUNCTION.finditer(text)
        if "SECURITY DEFINER" in match[0]
    ]
    assert definers, "audit.append is SECURITY DEFINER: the check would be vacuous"
    assert all(re.search(r"SET\s+search_path\s*=\s*pg_catalog\b", body) for body in definers)
    total = sum(text.count("SECURITY DEFINER") for text in statements().values())
    assert total == len(definers), "a SECURITY DEFINER outside a recognised function body"
