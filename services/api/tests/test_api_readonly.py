"""The API package is read-only by construction (ADR-0006 decision 1).

An AST scan of every module except ``cli.py`` (which writes the OpenAPI snapshot on request)
forbids process execution, file writes, deletes, renames and directory creation.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src" / "ledgerproof" / "api"
EXEMPT = {"cli.py"}
FORBIDDEN_IMPORTS = {"subprocess", "shutil", "socket", "sqlite3", "tempfile"}
FORBIDDEN_ATTRS = {
    "system",
    "popen",
    "spawn",
    "write_text",
    "write_bytes",
    "unlink",
    "rmdir",
    "mkdir",
    "rename",
    "replace",
    "remove",
    "touch",
    "chmod",
    "symlink_to",
}
WRITE_MODES = ("w", "a", "x", "+")


def _modules() -> list[Path]:
    return sorted(p for p in SRC.rglob("*.py") if p.name not in EXEMPT)


def _violations(tree: ast.AST) -> list[str]:
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found += [a.name for a in node.names if a.name.split(".")[0] in FORBIDDEN_IMPORTS]
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            if node.module.split(".")[0] in FORBIDDEN_IMPORTS:
                found.append(node.module)
        elif isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_ATTRS:
            found.append(f".{node.attr}")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name | ast.Attribute):
            name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr
            if name == "open":
                modes = [*node.args[1:2], *(k.value for k in node.keywords if k.arg == "mode")]
                for mode in modes:
                    if not (isinstance(mode, ast.Constant) and isinstance(mode.value, str)):
                        found.append("open(<non-literal mode>)")
                    elif any(m in mode.value for m in WRITE_MODES):
                        found.append(f"open(mode={mode.value!r})")
    return found


@pytest.mark.parametrize("path", _modules(), ids=lambda p: p.relative_to(SRC).as_posix())
def test_api_module_is_read_only(path: Path) -> None:
    assert _violations(ast.parse(path.read_text("utf-8"))) == []


def test_api_readonly_scan_bites() -> None:
    bad = "import subprocess\nopen('x', 'w')\nfrom pathlib import Path\nPath('x').unlink()\n"
    assert _violations(ast.parse(bad)) == ["subprocess", "open(mode='w')", ".unlink"]
