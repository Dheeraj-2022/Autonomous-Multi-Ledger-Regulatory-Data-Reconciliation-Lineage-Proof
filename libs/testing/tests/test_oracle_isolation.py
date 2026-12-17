"""The oracle sees ledgers only: never the manifest, the evidence or the generator's run."""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from ledgerproof.testing.oracle import run_oracle
from libs.testing.tests.oracle_dataset import World

# Not UTF-8, not JSON, not YAML and not CSV: any reader that opens it fails.
JUNK = b'\xef\xbb\xbf\xff\xfe\x00{"breaks": [\r'
OFF_LIMITS = (
    "manifest/manifest.json",
    "manifest/breaks.jsonl",
    "evidence/emails/0001.eml",
    "evidence/pdf/0001.pdf",
    "run.json",
    "run/generator.config.yaml",
)


def test_oracle_ignores_manifest_and_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = World()
    world.sale("SB00000001", "10000.00", journals=0)
    world.settle("SB00000001", lag=2)
    root = world.write(tmp_path)
    before = run_oracle(root)
    assert len(before) == 2

    for name in OFF_LIMITS:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(JUNK)

    opened: set[str] = set()
    original_open = io.open

    def recording_open(file, *args, **kwargs):  # type: ignore[no-untyped-def]
        path = Path(file)
        if path.is_relative_to(root):
            opened.add(path.relative_to(root).as_posix())
        return original_open(file, *args, **kwargs)

    monkeypatch.setattr(io, "open", recording_open)
    assert run_oracle(root) == before
    assert opened, "the recorder saw no file"
    assert not opened & set(OFF_LIMITS)
    assert all(
        name.startswith(("ledgers/", "reference/")) or name == "run/tolerances.config.yaml"
        for name in opened
    )
