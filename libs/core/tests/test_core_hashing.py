"""sha256 helpers (FIPS 180-4 known answers)."""

from __future__ import annotations

from pathlib import Path

import pytest

from ledgerproof.core.hashing import sha256_file_hex, sha256_hex

EMPTY = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
ABC = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
TWO_BLOCK = "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"


@pytest.mark.parametrize(
    ("data", "digest"),
    [
        (b"", EMPTY),
        (b"abc", ABC),
        (b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq", TWO_BLOCK),
    ],
)
def test_sha256_known_answers(data: bytes, digest: str) -> None:
    assert sha256_hex(data) == digest


@pytest.mark.parametrize("value", ["abc", bytearray(b"abc"), memoryview(b"abc"), 123, None])
def test_sha256_hex_requires_immutable_bytes(value: object) -> None:
    with pytest.raises(TypeError, match="bytes"):
        sha256_hex(value)  # type: ignore[arg-type]


def test_sha256_file_matches_in_memory(tmp_path: Path) -> None:
    path = tmp_path / "blob with space & amp.bin"
    data = bytes(range(256)) * 9000  # > 2 MiB: spans several read buffers
    path.write_bytes(data)
    assert sha256_file_hex(path) == sha256_hex(data)
    assert sha256_file_hex(str(path)) == sha256_hex(data)


def test_sha256_file_empty_and_missing(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.write_bytes(b"")
    assert sha256_file_hex(empty) == EMPTY
    with pytest.raises(FileNotFoundError):
        sha256_file_hex(tmp_path / "absent")
