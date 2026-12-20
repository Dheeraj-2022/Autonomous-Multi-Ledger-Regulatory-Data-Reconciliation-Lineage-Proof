"""safe_resolve and id validation: nothing outside an approved root is ever reachable."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from ledgerproof.api.errors import (
    ArtifactMalformedError,
    ArtifactUnavailableError,
    InvalidParameterError,
)
from ledgerproof.api.readers.paths import (
    BREAK_ID,
    DOC_ID,
    GOLDEN_ID,
    RUN_ID,
    check_id,
    repo_relpath,
    safe_resolve,
)


def _link_dir(link: Path, target: Path) -> None:
    """A directory link without admin rights: a junction on Windows, a symlink elsewhere."""
    if sys.platform == "win32":
        import _winapi  # noqa: PLC0415 (Windows-only stdlib module)

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    base = tmp_path / "root"
    (base / "sub").mkdir(parents=True)
    (base / "sub" / "ok.txt").write_text("ok", "utf-8")
    (tmp_path / "secret.txt").write_text("secret", "utf-8")
    return base


def test_api_paths_resolves_inside_root(root: Path) -> None:
    assert safe_resolve(root, "sub/ok.txt") == (root / "sub" / "ok.txt").resolve()


@pytest.mark.parametrize(
    "rel",
    [
        "../secret.txt",
        "sub/../../secret.txt",
        "sub/./ok.txt",
        "/etc/passwd",
        "C:/Windows/win.ini",
        "c:secret.txt",
        "sub\\ok.txt",
        "",
        "sub//ok.txt",
    ],
)
def test_api_paths_rejects_unsafe_relpaths(root: Path, rel: str) -> None:
    with pytest.raises(ArtifactMalformedError):
        safe_resolve(root, rel)


def test_api_paths_rejects_link_escaping_root(root: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "loot.txt").write_text("loot", "utf-8")
    _link_dir(root / "escape", outside)
    with pytest.raises(ArtifactMalformedError, match="link"):
        safe_resolve(root, "escape/loot.txt")


def test_api_paths_rejects_link_even_inside_root(root: Path) -> None:
    _link_dir(root / "alias", root / "sub")
    with pytest.raises(ArtifactMalformedError, match="link"):
        safe_resolve(root, "alias/ok.txt")


def test_api_paths_missing_file_is_unavailable(root: Path) -> None:
    with pytest.raises(ArtifactUnavailableError):
        safe_resolve(root, "sub/absent.txt")


def test_api_paths_missing_root_is_unavailable(tmp_path: Path) -> None:
    with pytest.raises(ArtifactUnavailableError):
        safe_resolve(tmp_path / "nope", "a.txt")


def test_api_paths_repo_relpath(root: Path) -> None:
    assert repo_relpath(root, root / "sub" / "ok.txt") == "sub/ok.txt"


@pytest.mark.parametrize(
    ("pattern", "good", "bad"),
    [
        (RUN_ID, "seed-42-rows-100000", ["", "-x", "Seed-42", "a/b", "..", "a" * 65, "a b"]),
        (BREAK_ID, "gt-000001", ["gt-1", "gt-0000001", "GT-000001", "gt-00000a"]),
        (DOC_ID, "DOC-00000003", ["DOC-3", "doc-00000003", "DOC-000000031", "DOC-0000000/"]),
        (GOLDEN_ID, "golden-v1-0001", ["golden-v2-0001", "golden-v1-001", "golden-v1-00001"]),
    ],
)
def test_api_paths_id_patterns(pattern: object, good: str, bad: list[str]) -> None:
    import re  # noqa: PLC0415

    assert isinstance(pattern, re.Pattern)
    assert check_id("id", good, pattern) == good
    for value in bad:
        with pytest.raises(InvalidParameterError):
            check_id("id", value, pattern)
