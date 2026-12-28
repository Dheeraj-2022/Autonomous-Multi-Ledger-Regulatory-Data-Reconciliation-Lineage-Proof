"""The RFC 9162 Merkle tree (SHA-256): root, inclusion path and inclusion check.

``merkle_root`` takes leaf *entries* and hashes them itself. ``inclusion_path`` and
``verify_inclusion`` take leaf *hashes*.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Sequence
from typing import Final

from ledgerproof.ingestion.proof.errors import ProofError, ProofReason

_HASH_BYTES: Final = 32


def leaf_hash(entry: bytes) -> bytes:
    """``SHA256(0x00 || entry)``."""
    return hashlib.sha256(b"\x00" + entry).digest()


def merkle_root(entries: Iterable[bytes]) -> bytes:
    """The tree head of the entries, in order, read once. No entries gives ``SHA256("")``."""
    return _tree_head(map(leaf_hash, entries))


def tree_head(leaf_hashes: Iterable[bytes]) -> bytes:
    """The same root from leaf hashes already made, in order, read once."""
    return _tree_head(leaf_hashes)


def inclusion_path(leaf_hashes: Sequence[bytes], index: int) -> list[bytes]:
    """The sibling hashes from leaf ``index`` up to the root (RFC 9162 section 2.1.3.1)."""
    if not 0 <= index < len(leaf_hashes):
        raise ProofError(ProofReason.LEAF_INDEX)
    path: list[bytes] = []
    start, end = 0, len(leaf_hashes)
    while end - start > 1:
        # The left subtree takes the largest power of two smaller than the node's size.
        split = start + (1 << ((end - start - 1).bit_length() - 1))
        if index < split:
            sibling, end = range(split, end), split
        else:
            sibling, start = range(start, split), split
        path.append(_tree_head(leaf_hashes[i] for i in sibling))
    path.reverse()
    return path


def verify_inclusion(
    leaf_hash: bytes, index: int, size: int, path: list[bytes] | tuple[bytes, ...], root: bytes
) -> bool:
    """RFC 9162 section 2.1.3.2. Anything wrong or malformed is ``False``, never an error.

    The arguments may come from unchecked input, so their types are checked too.
    ``size`` and ``root`` must come from the signed tree head: the same path fits many
    sizes, so a successful check does not prove the size.
    """
    if type(index) is not int or type(size) is not int or not 0 <= index < size:
        return False
    given: object = path
    if not isinstance(given, list | tuple):
        return False
    nodes = [_as_hash(node) for node in (leaf_hash, root, *path)]
    hashes = [node for node in nodes if node is not None]
    if len(hashes) != len(nodes):
        return False
    result, expected, *siblings = hashes
    fn, sn = index, size - 1
    for sibling in siblings:
        if sn == 0:
            return False
        if fn & 1 or fn == sn:
            result = _node_hash(sibling, result)
            while not fn & 1 and fn:
                fn, sn = fn >> 1, sn >> 1
        else:
            result = _node_hash(result, sibling)
        fn, sn = fn >> 1, sn >> 1
    return sn == 0 and result == expected


def _as_hash(value: object) -> bytes | None:
    """The 32 bytes of a byte buffer, or ``None``. Length is counted in bytes, not elements."""
    if not isinstance(value, bytes | bytearray | memoryview):
        return None
    try:
        view = memoryview(value)
    except ValueError:  # a released memoryview
        return None
    return view.tobytes() if view.nbytes == _HASH_BYTES else None


def _node_hash(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + left + right).digest()


def _tree_head(leaf_hashes: Iterable[bytes]) -> bytes:
    """Fold leaf hashes into the root, holding at most one hash per tree level."""
    peaks: list[bytes] = []  # roots of the complete subtrees so far, largest first
    for count, node in enumerate(leaf_hashes, start=1):
        head, pairs = node, count
        while not pairs & 1:  # each trailing zero bit of the count completes one subtree
            head, pairs = _node_hash(peaks.pop(), head), pairs >> 1
        peaks.append(head)
    if not peaks:
        return hashlib.sha256(b"").digest()
    root = peaks.pop()
    while peaks:
        root = _node_hash(peaks.pop(), root)
    return root
