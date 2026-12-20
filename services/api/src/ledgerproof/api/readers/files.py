"""Reading allow-listed files with provenance."""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from ledgerproof.api.errors import ArtifactMalformedError
from ledgerproof.api.models.common import SourceKind, SourceRef
from ledgerproof.api.readers.paths import repo_relpath, safe_resolve
from ledgerproof.core.hashing import sha256_hex


@dataclass(frozen=True, slots=True)
class ReadFile:
    path: Path
    data: bytes
    source: SourceRef

    def text(self) -> str:
        try:
            return self.data.decode("utf-8")
        except UnicodeDecodeError as exc:
            msg = f"{self.source.path} is not UTF-8"
            raise ArtifactMalformedError(msg, str(exc)) from exc

    def json(self) -> object:
        """Parse JSON with every number that has a fraction as ``Decimal`` (I-1)."""
        try:
            value: object = json.loads(self.data, parse_float=Decimal)
        except ValueError as exc:
            msg = f"{self.source.path} is not valid JSON"
            raise ArtifactMalformedError(msg, str(exc)) from exc
        return value


def read_file(repo_root: Path, root: Path, rel: str, kind: SourceKind) -> ReadFile:
    """Read ``root/rel`` (safe-resolved) and label it with its repository path and sha256."""
    path = safe_resolve(root, rel)
    if not path.is_file():
        msg = f"{rel} is not a regular file"
        raise ArtifactMalformedError(msg)
    data = path.read_bytes()
    source = SourceRef(path=repo_relpath(repo_root, path), sha256=sha256_hex(data), kind=kind)
    return ReadFile(path=path, data=data, source=source)
