"""Keep semgrep on its primary Python parser (ADR-0001 addendum 2).

semgrep 1.189 parses files containing PEP 695 syntax (``type X = ...`` or ``def f[T]``)
through a fallback in which string-literal *contents* bind to expression metavariables.
In that mode lp-float-ban flags ``"1.5"`` and ``"0."`` as float literals. The obvious rule
hardening (``pattern-not-inside: "..."``) instead stops it seeing ``f"{2.5}"``. Both were
measured in L00 Task 4. The ban stays exact only if every scanned file avoids PEP 695
syntax, so this test enforces that.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tools.semgrep import SCAN_TARGETS

ROOT = Path(__file__).resolve().parents[2]


def pep695_sites(source: str, filename: str) -> list[int]:
    lines: list[int] = []
    for node in ast.walk(ast.parse(source, filename=filename)):
        if isinstance(node, ast.TypeAlias) or (
            isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
            and node.type_params
        ):
            lines.append(node.lineno)
    return lines


@pytest.mark.parametrize(
    "source",
    [
        "type Alias = int | None\n",
        "def f[T](x: T) -> T:\n    return x\n",
        "async def f[T](x: T) -> T:\n    return x\n",
        "class Box[T]:\n    pass\n",
    ],
)
def test_detector_finds_pep695_syntax(source: str) -> None:
    assert pep695_sites(source, "probe.py") == [1]


def test_detector_ignores_classic_aliases_and_generics() -> None:
    source = (
        "from typing import Generic, TypeAlias, TypeVar\n"
        "T = TypeVar('T')\n"
        "Alias: TypeAlias = 'int | None'\n"
        "class Box(Generic[T]):\n    pass\n"
    )
    assert pep695_sites(source, "probe.py") == []


def test_semgrep_scanned_code_has_no_pep695_syntax() -> None:
    offenders = [
        f"{path.relative_to(ROOT).as_posix()}:{line}"
        for target in SCAN_TARGETS
        for path in sorted((ROOT / target).rglob("*.py"))
        for line in pep695_sites(path.read_text(encoding="utf-8"), str(path))
    ]
    assert offenders == [], (
        "PEP 695 syntax degrades semgrep parsing (see module docstring); "
        f"use typing.TypeAlias / TypeVar instead: {offenders}"
    )
