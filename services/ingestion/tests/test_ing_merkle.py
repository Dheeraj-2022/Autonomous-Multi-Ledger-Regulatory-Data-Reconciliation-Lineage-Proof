"""RFC 9162 Merkle tree, checked against public vectors and a tree written out by hand."""

from __future__ import annotations

import hashlib
import json
import tracemalloc
from array import array
from collections.abc import Callable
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
CT_FILE = Path(__file__).parent / "vectors" / "rfc6962" / "rfc6962_ct.json"
CT = json.loads(CT_FILE.read_text(encoding="utf-8"))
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


def _split(n: int) -> int:
    """The largest power of two smaller than ``n``."""
    k = 1
    while k * 2 < n:
        k *= 2
    return k


# RFC 9162 sections 2.1.1 and 2.1.3.1 written as the recursions they are: the oracle.
def _mth(entries: list[bytes]) -> bytes:
    if len(entries) == 1:
        return _sha(b"\x00" + entries[0])
    k = _split(len(entries))
    return _sha(b"\x01" + _mth(entries[:k]) + _mth(entries[k:]))


def _path(m: int, entries: list[bytes]) -> list[bytes]:
    if len(entries) == 1:
        return []
    k = _split(len(entries))
    if m < k:
        return [*_path(m, entries[:k]), _mth(entries[k:])]
    return [*_path(m - k, entries[k:]), _mth(entries[:k])]


def _sides(index: int, size: int) -> list[str]:
    """Which side each sibling of ``_path`` is on, leaf upward."""
    if size == 1:
        return []
    k = _split(size)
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
    entries = [i.to_bytes(2, "big") for i in range(size)]
    hashes = [leaf_hash(entry) for entry in entries]
    root = merkle_root(iter(entries))
    index = data.draw(st.integers(0, size - 1), label="index")
    path = inclusion_path(hashes, index)
    leaf = hashes[index]
    assert root == _mth(entries)
    assert path == _path(index, entries)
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

    Leaf 0 has two right-hand siblings in a tree of 3 and of 4, so one path fits both, and
    leaf 0 of 5 has three in every tree of 5 to 8.
    """
    hashes = [leaf_hash(x) for x in (b"a", b"b", b"c", b"d")]
    root = merkle_root([b"a", b"b", b"c", b"d"])
    path = inclusion_path(hashes, 0)
    assert verify_inclusion(hashes[0], 0, 4, path, root)
    assert verify_inclusion(hashes[0], 0, 3, path, root)

    five = [b"a", b"b", b"c", b"d", b"e"]
    path = inclusion_path([leaf_hash(x) for x in five], 0)
    fits = [n for n in range(1, 40) if verify_inclusion(hashes[0], 0, n, path, merkle_root(five))]
    assert fits == [5, 6, 7, 8]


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


def _verify_untyped(**changed: object) -> bool:
    """A good proof for leaf 0 of 2, with some arguments replaced as unchecked JSON might."""
    hashes = [leaf_hash(x) for x in (b"a", b"b")]
    given: dict[str, object] = {
        "leaf_hash": hashes[0],
        "index": 0,
        "size": 2,
        "path": [hashes[1]],
        "root": merkle_root([b"a", b"b"]),
    }
    return verify_inclusion(**{**given, **changed})  # type: ignore[arg-type]


@pytest.mark.parametrize("bad", [None, "a" * 32, 32, [0] * 32, array("I", range(32))])
def test_hash_of_the_wrong_type_is_false(bad: object) -> None:
    assert _verify_untyped() is True
    assert _verify_untyped(leaf_hash=bad) is False
    assert _verify_untyped(path=[bad]) is False
    assert _verify_untyped(root=bad) is False


def test_wide_memoryview_is_measured_in_bytes() -> None:
    """32 elements of four bytes each are 128 bytes, not one hash."""
    wide = memoryview(array("I", range(32)))
    assert len(wide) == 32
    assert _verify_untyped(leaf_hash=wide) is False
    assert _verify_untyped(path=[wide]) is False
    assert verify_inclusion(wide, 0, 1, [], wide) is False  # type: ignore[arg-type]


@pytest.mark.parametrize("view", [bytearray, memoryview, lambda h: memoryview(h).cast("I")])
def test_other_byte_buffers_are_compared_as_bytes(
    view: Callable[[bytes], bytearray | memoryview],
) -> None:
    a, b = leaf_hash(b"a"), leaf_hash(b"b")
    root = merkle_root([b"a", b"b"])
    assert _verify_untyped(leaf_hash=view(a), path=[view(b)], root=view(root)) is True
    assert verify_inclusion(view(a), 0, 1, [], view(a)) is True  # type: ignore[arg-type]


@pytest.mark.parametrize("name", ["index", "size"])
@pytest.mark.parametrize("bad", [None, "0", 0.0, 2.0, True, False])
def test_index_or_size_of_the_wrong_type_is_false(name: str, bad: object) -> None:
    assert _verify_untyped(**{name: bad}) is False


def test_true_is_not_index_one() -> None:
    hashes = [leaf_hash(x) for x in (b"a", b"b")]
    root = merkle_root([b"a", b"b"])
    assert verify_inclusion(hashes[1], 1, 2, [hashes[0]], root) is True
    assert verify_inclusion(hashes[1], True, 2, [hashes[0]], root) is False


@pytest.mark.parametrize("path", [None, 7, "a" * 32, {}])
def test_path_that_is_not_a_list_is_false(path: object) -> None:
    assert _verify_untyped(path=path) is False
    assert _verify_untyped(path=path, size=1, root=leaf_hash(b"a")) is False


def _released() -> memoryview:
    view = memoryview(bytes(32))
    view.release()
    return view


def test_released_buffer_is_false() -> None:
    assert _verify_untyped(leaf_hash=_released()) is False
    assert _verify_untyped(path=[_released()]) is False
    assert _verify_untyped(root=_released()) is False


@pytest.mark.parametrize(
    "path",
    [
        (node for node in [leaf_hash(b"b")]),
        memoryview(leaf_hash(b"b")).cast("B", shape=[1, 32]),
        range(1),
    ],
    ids=["generator", "2-D memoryview", "range"],
)
def test_path_of_another_kind_is_false(path: object) -> None:
    assert _verify_untyped(path=path) is False


def test_path_may_be_a_tuple() -> None:
    assert _verify_untyped(path=(leaf_hash(b"b"),)) is True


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
