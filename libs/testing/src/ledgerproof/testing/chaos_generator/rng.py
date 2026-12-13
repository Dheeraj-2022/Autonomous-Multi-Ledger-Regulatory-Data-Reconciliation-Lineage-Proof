"""Named, order-independent RNG streams with integer-only draws.

``derive_rng(seed, *labels)`` seeds ``random.Random`` from
``sha256(canonical_bytes([seed, *labels]))``. Each stream depends only on its own labels,
so adding, removing or reordering other draws never shifts it, and parallel workers get
the same values as a single process. Only integer methods (``randrange``, ``randint``,
``getrandbits``, ``shuffle``, ``sample``) are used: no float draw ever reaches the data.
"""

from __future__ import annotations

import bisect
import itertools
import random
from collections.abc import Sequence
from typing import Final

from ledgerproof.core.canonical import MAX_SAFE_INTEGER, canonical_bytes
from ledgerproof.core.hashing import sha256_hex

#: Seeds must be exact in every JSON implementation (RFC 8785 / I-JSON).
MAX_SEED: Final = MAX_SAFE_INTEGER


def derive_rng(seed: int, *labels: str | int) -> random.Random:
    """An independent stream for ``(seed, *labels)``."""
    given: object = seed
    if isinstance(given, bool) or not isinstance(given, int):
        msg = f"seed must be an int, got {type(given).__name__}"
        raise TypeError(msg)
    if not 0 <= seed <= MAX_SEED:
        msg = f"seed must be within 0..{MAX_SEED}, got {seed}"
        raise ValueError(msg)
    for label in labels:
        value: object = label
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            msg = f"label must be str or int, got {type(value).__name__}"
            raise TypeError(msg)
    digest = sha256_hex(canonical_bytes([seed, *labels]))
    return random.Random(int(digest, 16))  # noqa: S311 -- deterministic test data, not crypto


def weighted_index(rng: random.Random, weights: Sequence[int]) -> int:
    """Pick an index with probability ``weights[i] / sum(weights)``, using integers only."""
    for weight in weights:
        value: object = weight
        if isinstance(value, bool) or not isinstance(value, int):
            msg = f"weights must be ints, got {type(value).__name__}"
            raise TypeError(msg)
        if weight < 0:
            msg = f"weights must be >= 0, got {weight}"
            raise ValueError(msg)
    cumulative = list(itertools.accumulate(weights))
    if not cumulative or cumulative[-1] == 0:
        msg = "weights must contain at least one positive weight"
        raise ValueError(msg)
    return bisect.bisect_right(cumulative, rng.randrange(cumulative[-1]))
