"""Settlement-batch planning: sizes always 50..2000, exact row totals, deterministic ids."""

from __future__ import annotations

from collections import Counter
from datetime import timedelta
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgerproof.testing.chaos_generator.config import load_generator_config
from ledgerproof.testing.chaos_generator.plan import (
    MAX_BATCH,
    MIN_BATCH,
    BatchPlan,
    PlanError,
    batch_sizes,
    period_days,
    plan_batches,
)
from ledgerproof.testing.chaos_generator.reference import build_reference
from ledgerproof.testing.chaos_generator.rng import derive_rng

ROOT = Path(__file__).resolve().parents[3]
CFG = load_generator_config(ROOT / "config" / "generator" / "default.v1.yaml")
REF = build_reference(CFG, seed=42)

_bucket = st.integers(MIN_BATCH, MAX_BATCH).flatmap(
    lambda lo: st.tuples(st.just(lo), st.integers(lo, MAX_BATCH), st.integers(1, 50))
)


@given(rows=st.integers(MIN_BATCH, 200_000), buckets=st.lists(_bucket, min_size=1, max_size=6))
def test_chaos_batch_sizes_always_50_to_2000(
    rows: int, buckets: list[tuple[int, int, int]]
) -> None:
    sizes = batch_sizes(derive_rng(1, "sizes"), buckets, rows)
    assert sum(sizes) == rows
    assert all(MIN_BATCH <= size <= MAX_BATCH for size in sizes)


@given(rows=st.integers(MIN_BATCH, 200_000))
def test_chaos_batch_sizes_with_default_buckets(rows: int) -> None:
    sizes = batch_sizes(derive_rng(7, "sizes"), CFG.batch_size_buckets, rows)
    assert sum(sizes) == rows
    assert all(MIN_BATCH <= size <= MAX_BATCH for size in sizes)


@pytest.mark.parametrize("rows", [2049, 2050, 4000, 4001])
def test_batch_sizes_remainder_edges_with_only_full_batches(rows: int) -> None:
    sizes = batch_sizes(derive_rng(1, "edge"), [(2000, 2000, 1)], rows)
    assert sum(sizes) == rows
    assert all(MIN_BATCH <= size <= MAX_BATCH for size in sizes)


@pytest.mark.parametrize("rows", [0, 1, 49])
def test_fewer_than_50_rows_cannot_form_a_batch(rows: int) -> None:
    with pytest.raises(PlanError, match="at least 50"):
        batch_sizes(derive_rng(1, "sizes"), CFG.batch_size_buckets, rows)
    with pytest.raises(PlanError, match="at least 50"):
        plan_batches(CFG, REF, 42, rows)


def test_batch_sizes_rejects_buckets_outside_50_to_2000() -> None:
    with pytest.raises(PlanError, match=r"50\.\.2000"):
        batch_sizes(derive_rng(1, "sizes"), [(10, 60, 1)], 100)


def test_period_days_cover_the_configured_period() -> None:
    days = period_days(CFG)
    assert days[0] == CFG.start_date
    assert len(days) == CFG.days
    assert days[-1] == CFG.start_date + timedelta(days=CFG.days - 1)


@pytest.fixture(scope="module")
def plans() -> list[BatchPlan]:
    return plan_batches(CFG, REF, 42, 100_000)


def test_plan_totals_and_shape(plans: list[BatchPlan]) -> None:
    assert sum(p.size for p in plans) == 100_000
    # Mean bucket size is ~288, so ~347 batches at 100K rows (plan D1).
    assert 300 <= len(plans) <= 400
    assert [p.batch_id for p in plans] == [f"SB{n:08d}" for n in range(1, len(plans) + 1)]


def test_plan_txn_numbers_are_contiguous_in_batch_order(plans: list[BatchPlan]) -> None:
    expected = 1
    for plan in plans:
        assert plan.first_txn_number == expected
        expected += plan.size


def test_plan_batches_are_ordered_by_business_date(plans: list[BatchPlan]) -> None:
    dates = [p.business_date for p in plans]
    assert dates == sorted(dates)
    period = set(period_days(CFG))
    assert set(dates) <= period


def test_plan_attributes_come_from_reference_and_config(plans: list[BatchPlan]) -> None:
    merchants = {m.merchant_id: m for m in REF.merchants}
    for plan in plans:
        merchant = merchants[plan.merchant_id]
        assert plan.bank == merchant.bank
        assert plan.currency in {"INR", "USD", "EUR", "AED"}
        assert plan.payment_method in {"CARD", "NETBANKING", "WALLET"}
        assert plan.expected_settlement_date == REF.calendar.add_business_days(
            plan.business_date, merchant.settlement_cycle_bd
        )
        assert REF.calendar.is_business_day(plan.expected_settlement_date)


def test_plan_currency_mix_follows_the_config_weights(plans: list[BatchPlan]) -> None:
    counts = Counter(p.currency for p in plans)
    assert set(counts) == {"INR", "USD", "EUR", "AED"}
    # 70 % INR by batch: a loose band, the exact draw is pinned by determinism tests.
    assert 6 * len(plans) <= 10 * counts["INR"] <= 8 * len(plans)


def test_plan_is_deterministic_per_seed(plans: list[BatchPlan]) -> None:
    assert plan_batches(CFG, REF, 42, 100_000) == plans
    assert plan_batches(CFG, REF, 43, 100_000) != plans
