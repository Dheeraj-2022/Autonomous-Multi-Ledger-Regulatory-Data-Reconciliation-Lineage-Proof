"""Safe path resolution and id validation.

No endpoint accepts a path. Ids are validated against strict patterns before any filesystem
use, and every relative path (allow-listed or read from a manifest) goes through
``safe_resolve``: it rejects absolute paths, drive letters, backslashes, ``.``/``..``
segments, and any symlink or junction on the way, and requires the result to stay under
the root.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Final

from ledgerproof.api.errors import (
    ArtifactMalformedError,
    ArtifactUnavailableError,
    InvalidParameterError,
)

RUN_ID: Final = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
BREAK_ID: Final = re.compile(r"^gt-[0-9]{6}$")
DOC_ID: Final = re.compile(r"^DOC-[0-9]{8}$")
GOLDEN_ID: Final = re.compile(r"^golden-v1-[0-9]{4}$")


def check_id(kind: str, value: str, pattern: re.Pattern[str]) -> str:
    if pattern.fullmatch(value) is None:
        msg = f"{kind} {value!r} is not a valid {kind}"
        raise InvalidParameterError(msg, f"expected {pattern.pattern}")
    return value


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def safe_resolve(root: Path, rel: str) -> Path:
    """Return the real path of ``root/rel``, which must exist and stay inside ``root``."""
    if (
        not rel
        or "\\" in rel
        or ":" in rel
        or rel.startswith("/")
        or any(part in {"", ".", ".."} for part in rel.split("/"))
    ):
        msg = f"unsafe relative path {rel!r}"
        raise ArtifactMalformedError(msg)
    if not root.is_dir():
        msg = f"{root.name}/ does not exist"
        raise ArtifactUnavailableError(msg)
    base = root.resolve(strict=True)
    current = base
    for part in rel.split("/"):
        current = current / part
        if _is_link(current):
            msg = f"{rel!r} passes through a link; links are never followed"
            raise ArtifactMalformedError(msg)
    if not current.exists():
        msg = f"{rel} does not exist"
        raise ArtifactUnavailableError(msg)
    resolved = current.resolve(strict=True)
    if not resolved.is_relative_to(base):
        msg = f"{rel!r} resolves outside its root"
        raise ArtifactMalformedError(msg)
    return resolved


def repo_relpath(repo_root: Path, path: Path) -> str:
    """POSIX path of ``path`` relative to the repository, for provenance labels."""
    return path.relative_to(repo_root.resolve()).as_posix()
