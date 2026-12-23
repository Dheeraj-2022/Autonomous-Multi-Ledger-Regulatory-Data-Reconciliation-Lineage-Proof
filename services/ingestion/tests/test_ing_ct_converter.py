"""The CT vector converter must give an auditor the committed file on any operating system."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

import pytest

FOLDER = Path(__file__).parent / "vectors" / "rfc6962"
SPEC = importlib.util.spec_from_file_location("ct_convert", FOLDER / "convert.py")
assert SPEC is not None
assert SPEC.loader is not None
CONVERT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CONVERT)
COMMITTED = [
    probe["file"]
    for probe in json.loads((FOLDER / "rfc6962_ct.json").read_text("utf-8"))["inclusion_probes"]
]


@pytest.mark.parametrize("flavour", [PurePosixPath, PureWindowsPath])
def test_probe_order_is_the_committed_order_on_every_platform(flavour: type[PurePath]) -> None:
    repository = flavour("checkout")
    paths = [repository / name for name in sorted(COMMITTED, reverse=True)]
    ordered = CONVERT.probe_order(paths, repository)
    assert [path.relative_to(repository).as_posix() for path in ordered] == COMMITTED


@pytest.mark.parametrize("flavour", [PurePosixPath, PureWindowsPath])
def test_probe_order_ignores_case_and_sorts_by_folder(flavour: type[PurePath]) -> None:
    repository = flavour("checkout")
    names = ["a-b/x.json", "a/leafIdx-XOR.json", "a/leafIdx-plus.json", "B/x.json"]
    ordered = CONVERT.probe_order([repository / name for name in names], repository)
    assert [path.relative_to(repository).as_posix() for path in ordered] == [
        "a/leafIdx-plus.json",
        "a/leafIdx-XOR.json",
        "a-b/x.json",
        "B/x.json",
    ]
