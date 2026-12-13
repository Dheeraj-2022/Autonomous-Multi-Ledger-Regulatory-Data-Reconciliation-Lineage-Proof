"""Deterministic, order-independent RNG streams with integer-only draws."""

from __future__ import annotations

import hashlib
import random
from collections import Counter

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgerproof.testing.chaos_generator.rng import MAX_SEED, derive_rng, weighted_index


def test_derive_rng_follows_the_documented_recipe() -> None:
    # Recipe: random.Random(int(sha256(RFC 8785 JSON of [seed, *labels]))), written out
    # here by hand so the test does not trust the implementation's own canonicalisation.
    expected = random.Random(  # noqa: S311 -- reproduces the documented seeding recipe
        int.from_bytes(hashlib.sha256(b'[42,"fx","USD"]').digest(), "big")
    ).getrandbits(64)
    assert derive_rng(42, "fx", "USD").getrandbits(64) == expected


def test_derive_rng_is_pinned_across_platforms_and_versions() -> None:
    # Golden values: a change here means every generated dataset changes. Bump the
    # generator version (and record why) rather than editing these numbers.
    assert derive_rng(42, "fx", "USD").getrandbits(64) == PINNED_FX_USD
    assert derive_rng(42, "batch", 7).randrange(10**9) == PINNED_BATCH_7


def test_streams_do_not_depend_on_creation_or_draw_order() -> None:
    a1 = derive_rng(42, "a")
    b1 = derive_rng(42, "b")
    first = ([a1.getrandbits(32) for _ in range(5)], [b1.getrandbits(32) for _ in range(5)])
    b2 = derive_rng(42, "b")
    b_draws = [b2.getrandbits(32) for _ in range(5)]
    a2 = derive_rng(42, "a")
    a_draws = [a2.getrandbits(32) for _ in range(5)]
    assert first == (a_draws, b_draws)


def test_labels_seed_and_label_types_all_separate_streams() -> None:
    def draw(seed: int, *labels: str | int) -> int:
        return derive_rng(seed, *labels).getrandbits(64)

    values = {
        draw(42, "x"),
        draw(43, "x"),
        draw(42, "y"),
        draw(42, 1),
        draw(42, "1"),  # int 1 and str "1" are different labels
        draw(42, "x", "y"),
        draw(42, "xy"),
    }
    assert len(values) == 7


@pytest.mark.parametrize("seed", [-1, MAX_SEED + 1])
def test_seed_must_be_a_safe_non_negative_integer(seed: int) -> None:
    with pytest.raises(ValueError, match="seed"):
        derive_rng(seed)


def test_seed_must_not_be_a_bool() -> None:
    with pytest.raises(TypeError, match="seed"):
        derive_rng(True)


def test_label_must_be_str_or_int() -> None:
    with pytest.raises(TypeError, match="label"):
        derive_rng(1, b"bytes")  # type: ignore[arg-type]


def test_weighted_index_is_deterministic_and_reaches_every_positive_weight() -> None:
    weights = [40, 30, 15, 10, 5]
    rng = derive_rng(7, "w")
    draws = [weighted_index(rng, weights) for _ in range(2000)]
    replay = derive_rng(7, "w")
    assert draws == [weighted_index(replay, weights) for _ in range(2000)]
    counts = Counter(draws)
    assert set(counts) == {0, 1, 2, 3, 4}
    assert counts[0] > counts[4]  # 40 vs 5 out of 2000: not a near thing


@given(
    weights=st.lists(st.integers(min_value=0, max_value=50), min_size=1, max_size=8).filter(
        lambda ws: sum(ws) > 0
    ),
    seed=st.integers(min_value=0, max_value=MAX_SEED),
)
def test_weighted_index_never_picks_a_zero_weight(weights: list[int], seed: int) -> None:
    rng = derive_rng(seed, "zero-weights")
    for _ in range(20):
        index = weighted_index(rng, weights)
        assert 0 <= index < len(weights)
        assert weights[index] > 0


def test_weighted_index_with_one_weight_always_returns_it() -> None:
    rng = derive_rng(1)
    assert {weighted_index(rng, [0, 0, 3, 0]) for _ in range(50)} == {2}


@pytest.mark.parametrize(
    ("weights", "error"),
    [
        ([], ValueError),
        ([0, 0], ValueError),
        ([1, -1, 3], ValueError),
        ([1, True], TypeError),
        ([1, "2"], TypeError),
    ],
)
def test_weighted_index_rejects_bad_weights(weights: list[object], error: type[Exception]) -> None:
    with pytest.raises(error):
        weighted_index(derive_rng(1), weights)  # type: ignore[arg-type]


# Computed once (CPython 3.12) from the hand-written recipe above, then frozen.
PINNED_FX_USD = 2747222303541139569
PINNED_BATCH_7 = 912469282
