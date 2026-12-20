"""Explicit roots the API may read. Nothing outside them is ever opened."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

_MARKERS = ("docs/STATUS.md", "evals/golden/v1/golden.jsonl", "config/generator")


@dataclass(frozen=True, slots=True)
class ApiSettings:
    """``repo_root`` is the Ledgerproof checkout. Local artifacts live under ``out/``."""

    repo_root: Path

    @property
    def chaos_root(self) -> Path:
        return self.repo_root / "out" / "chaos"

    @property
    def gates_root(self) -> Path:
        return self.repo_root / "out" / "gates"

    @classmethod
    def for_repo(cls, root: Path) -> ApiSettings:
        """Resolve ``root`` and check it looks like the repository, or raise ``ValueError``."""
        resolved = root.resolve()
        missing = [m for m in _MARKERS if not (resolved / m).exists()]
        if missing:
            msg = f"{resolved} is not a Ledgerproof checkout (missing {', '.join(missing)})"
            raise ValueError(msg)
        return cls(repo_root=resolved)
