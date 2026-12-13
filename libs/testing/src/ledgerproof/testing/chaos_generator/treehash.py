"""Content hash of a directory tree: independent of OS, path separator and walk order.

``tree_sha256 = sha256(canonical_bytes([[posix_relpath, sha256(file)], ...]))`` with the
pairs sorted by relpath. Only file bytes and relative paths count: no timestamps, modes
or absolute paths.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.core.hashing import sha256_file_hex, sha256_hex


def file_hashes(root: Path, include: Callable[[str], bool]) -> dict[str, str]:
    """``{posix_relpath: sha256}`` of every file under ``root`` that ``include`` accepts."""
    found: dict[str, str] = {}
    for path in root.rglob("*"):
        relpath = path.relative_to(root).as_posix()
        if path.is_file() and include(relpath):
            found[relpath] = sha256_file_hex(path)
    return dict(sorted(found.items()))


def tree_sha256(root: Path, include: Callable[[str], bool]) -> str:
    pairs = [[relpath, digest] for relpath, digest in file_hashes(root, include).items()]
    return sha256_hex(canonical_bytes(pairs))
