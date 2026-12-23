"""RFC 9162 Merkle tree, checked against public vectors and a tree written out by hand."""

from __future__ import annotations

import hashlib
import json
import tracemalloc
from pathlib import Path
from typing import TypedDict

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ledgerproof.ingestion.proof.errors import ProofError
from ledgerproof.ingestion.proof.merkle import (
    inclusion_path,
    leaf_hash,
    merkle_root,
    verify_inclusion,
)

# Certificate Transparency vectors; the file names its source and commit.
CT = json.loads((Path(__file__).parent / "vectors" / "rfc6962_ct.json").read_text(encoding="utf-8"))
LEAF_INPUTS = [bytes.fromhex(h) for h in CT["leaf_inputs"]]
ROOTS = [bytes.fromhex(h) for h in CT["roots_by_size"]]


class Probe(TypedDict):
    file: str
    leaf_index: int
    tree_size: int
    root: str
    leaf_hash: str
    path: list[str]
    valid: bool


def _sha(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def _flip(data: bytes) -> bytes:
    return bytes([data[0] ^ 1]) + data[1:]


def _sides(index: int, size: int) -> list[str]:
    """Which side each sibling is on, leaf upward: the recursion of RFC 9162 2.1.3.1."""
    if size == 1:
        return []
    k = 1
    while k * 2 < size:
        k *= 2
    if index < k:
        return [*_sides(index, k), "right"]
    return [*_sides(index - k, size - k), "left"]


def test_empty_root() -> None:
    assert merkle_root([]) == hashlib.sha256(b"").digest()


def test_leaf_hash_has_the_leaf_prefix() -> None:
    assert leaf_hash(b"entry") == _sha(b"\x00entry")


def test_known_shape_of_five() -> None:
    a, b, c, d, e = (_sha(b"\x00" + x) for x in (b"a", b"b", b"c", b"d", b"e"))
    ab = _sha(b"\x01" + a + b)
    cd = _sha(b"\x01" + c + d)
    abcd = _sha(b"\x01" + ab + cd)
    root = _sha(b"\x01" + abcd + e)
    assert merkle_root([b"a", b"b", b"c", b"d", b"e"]) == root
    hashes = [a, b, c, d, e]
    assert inclusion_path(hashes, 2) == [d, ab, e]
    assert inclusion_path(hashes, 4) == [abcd]


@pytest.mark.parametrize("size", range(9))
def test_public_roots(size: int) -> None:
    assert merkle_root(iter(LEAF_INPUTS[:size])) == ROOTS[size]


@pytest.mark.parametrize("probe", CT["inclusion_probes"], ids=lambda p: p["file"])
def test_public_inclusion_probes(probe: Probe) -> None:
    index, size = probe["leaf_index"], probe["tree_size"]
    path = [bytes.fromhex(h) for h in probe["path"]]
    node, root = bytes.fromhex(probe["leaf_hash"]), bytes.fromhex(probe["root"])
    assert verify_inclusion(node, index, size, path, root) is probe["valid"]
    # The happy paths come from the 8-leaf tree, so the path can be built as well as checked.
    if probe["file"].endswith("/happy-path.json"):
        hashes = [leaf_hash(x) for x in LEAF_INPUTS[:size]]
        assert hashes[index] == node
        assert inclusion_path(hashes, index) == path


@pytest.mark.parametrize(("index", "size"), [(i, n) for n in range(1, 9) for i in range(n)])
def test_every_path_reaches_the_public_root(index: int, size: int) -> None:
    hashes = [leaf_hash(x) for x in LEAF_INPUTS[:size]]
    path = inclusion_path(hashes, index)
    assert verify_inclusion(hashes[index], index, size, path, ROOTS[size])


@settings(max_examples=100, deadline=1000)
@given(st.integers(1, 200), st.data())
def test_every_leaf_proves_and_nothing_else_does(size: int, data: st.DataObject) -> None:
    hashes = [leaf_hash(i.to_bytes(2, "big")) for i in range(size)]
    root = merkle_root(i.to_bytes(2, "big") for i in range(size))
    index = data.draw(st.integers(0, size - 1), label="index")
    path = inclusion_path(hashes, index)
    leaf = hashes[index]
    assert verify_inclusion(leaf, index, size, path, root)

    assert not verify_inclusion(_flip(leaf), index, size, path, root)
    other_index = data.draw(st.sampled_from([i for i in range(-1, size + 2) if i != index]))
    assert not verify_inclusion(leaf, other_index, size, path, root)
    assert not verify_inclusion(leaf, index, size, path, _flip(root))
    if path:
        at = data.draw(st.integers(0, len(path) - 1))
        changed = [*path[:at], _flip(path[at]), *path[at + 1 :]]
        assert not verify_inclusion(leaf, index, size, changed, root)

    # A size is told apart only when it moves a sibling; see test_size_is_not_proved_by_a_path.
    other_size = data.draw(st.integers(0, 400).map(lambda n: n if n < size else n + 1))
    same_shape = index < other_size and _sides(index, other_size) == _sides(index, size)
    assert verify_inclusion(leaf, index, other_size, path, root) is same_shape
    assert not verify_inclusion(leaf, index, 2 * size + 1, path, root)


def test_size_is_not_proved_by_a_path() -> None:
    """RFC 9162 2.1.3.2 takes the size from the signed tree head, never from the proof.

    Leaf 0 has two right-hand siblings in a tree of 3 and of 4, so one path fits both.
    """
    hashes = [leaf_hash(x) for x in (b"a", b"b", b"c", b"d")]
    root = merkle_root([b"a", b"b", b"c", b"d"])
    path = inclusion_path(hashes, 0)
    assert verify_inclusion(hashes[0], 0, 4, path, root)
    assert verify_inclusion(hashes[0], 0, 3, path, root)


@pytest.mark.parametrize(
    ("index", "size", "path_length"),
    [(-1, 4, 2), (4, 4, 2), (0, 0, 0), (0, -1, 0), (0, 4, 1), (0, 4, 3), (0, 1, 1), (0, 10**30, 2)],
)
def test_wrong_index_size_or_length_is_false(index: int, size: int, path_length: int) -> None:
    hashes = [leaf_hash(x) for x in (b"a", b"b", b"c", b"d")]
    root = merkle_root([b"a", b"b", b"c", b"d"])
    path = [*inclusion_path(hashes, 0), hashes[3]][:path_length]
    assert verify_inclusion(hashes[0], index, size, path, root) is False


@pytest.mark.parametrize("bad", [b"", b"\x00" * 31, b"\x00" * 33])
def test_wrong_length_hashes_are_false(bad: bytes) -> None:
    hashes = [leaf_hash(x) for x in (b"a", b"b")]
    root = merkle_root([b"a", b"b"])
    assert verify_inclusion(bad, 0, 2, [hashes[1]], root) is False
    assert verify_inclusion(hashes[0], 0, 2, [bad], root) is False
    assert verify_inclusion(hashes[0], 0, 2, [hashes[1]], bad) is False
    assert verify_inclusion(bad, 0, 1, [], bad) is False


@pytest.mark.parametrize(("count", "index"), [(0, 0), (3, -1), (3, 3)])
def test_no_path_for_a_leaf_that_is_not_there(count: int, index: int) -> None:
    with pytest.raises(ProofError, match=r"^leaf index is outside the tree$"):
        inclusion_path([leaf_hash(b"x")] * count, index)


def test_leaf_cannot_pose_as_node() -> None:
    pair = leaf_hash(b"a") + leaf_hash(b"b")
    assert merkle_root([b"a", b"b"]) == _sha(b"\x01" + pair)
    assert merkle_root([pair]) == _sha(b"\x00" + pair)
    assert merkle_root([pair]) != merkle_root([b"a", b"b"])


def test_root_is_streamed() -> None:
    """A list of the 20,000 leaf hashes would take over 1 MB."""
    tracemalloc.start()
    try:
        merkle_root(i.to_bytes(4, "big") for i in range(20_000))
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 200_000
