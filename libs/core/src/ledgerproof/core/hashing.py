"""SHA-256 helpers: the one digest used for content addresses and the audit chain (I-5).

Hash ``canonical_bytes(...)`` output or raw blob bytes, never ``str``: an implicit text
encoding is exactly the kind of silent variation that breaks a hash chain.
"""

from __future__ import annotations

import hashlib
from os import PathLike
from pathlib import Path

__all__ = ["sha256_file_hex", "sha256_hex"]


def sha256_hex(data: bytes) -> str:
    """Return the lowercase hex SHA-256 of immutable ``bytes``."""
    given: object = data  # runtime guard: callers at boundaries may be untyped
    if not isinstance(given, bytes):
        msg = f"sha256_hex needs immutable bytes, got {type(given).__name__}"
        raise TypeError(msg)
    return hashlib.sha256(given).hexdigest()


def sha256_file_hex(path: str | PathLike[str]) -> str:
    """Return the lowercase hex SHA-256 of a file's bytes, streamed."""
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()
