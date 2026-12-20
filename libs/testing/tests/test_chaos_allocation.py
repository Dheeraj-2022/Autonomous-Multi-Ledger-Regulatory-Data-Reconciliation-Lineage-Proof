"""How many breaks of each sub-type, and on which batches and rows (amendments A1-A3)."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ledgerproof.core.taxonomy import SUBTYPE_KEY_KIND, BreakSubtype, KeyKind
from ledgerproof.testing.chaos_generator.config import GeneratorConfig, load_generator_config
from ledgerproof.testing.chaos_generator.inject.allocation import (
    InjectionCapacityError,
    Targets,
    allocate,
    lag_options,
    select_targets,
)
from ledgerproof.testing.chaos_generator.plan import (
    MIN_BATCH,
    BatchPlan,
    PlanError,
    plan_batches,
    statement_window,
    take_rows,
)
from ledgerproof.testing.chaos_generator.reference import ReferenceData, build_reference

ROOT = Path(__file__).resolve().parents[3]
CFG = load_generator_config(ROOT / "config" / "generator" / "default.v1.yaml")
BATCH_LEVEL = [s for s in BreakSubtype if SUBTYPE_KEY_KIND[s] is KeyKind.BATCH]
TXN_LEVEL = [s for s in BreakSubtype if SUBTYPE_KEY_KIND[s] is KeyKind.TXN]
S = BreakSubtype


def config(**overrides: object) -> GeneratorConfig:
    return GeneratorConfig.model_validate({**CFG.model_dump(), **overrides})


def planned(
    cfg: GeneratorConfig, rows: int, seed: int = 42
) -> tuple[ReferenceData, list[BatchPlan]]:
    ref = build_reference(cfg, seed)
    return ref, plan_batches(cfg, ref, seed, rows)


def targets(cfg: GeneratorConfig, rows: int, seed: int = 42) -> tuple[ReferenceData, Targets]:
    ref, plans = planned(cfg, rows, seed)
    return ref, select_targets(plans, rows, cfg, ref.calendar, seed)


# ---------------------------------------------------------------- allocation, A1


def test_allocation_defaults_100k_shape() -> None:
    counts = allocate(rows=100_000, batches=347, cfg=CFG)
    assert {counts[s] for s in BATCH_LEVEL} == {10}
    assert {counts[s] for s in TXN_LEVEL} == {105}
    assert sum(counts.values()) == 500


def test_minimum_comes_before_the_rate_and_ignores_the_batch_cap() -> None:
    # rate x rows = 5 < 12 x 6, and 25 % of 60 batches is 15 < 8 x 6.
    counts = allocate(rows=1_000, batches=60, cfg=CFG)
    assert set(counts.values()) == {6}


def test_batch_cap_binds_the_remainder_only_and_overflow_goes_to_txn_level() -> None:
    cfg = config(injection_rate=Decimal("0.01"), min_per_subtype=2)
    counts = allocate(rows=10_000, batches=80, cfg=cfg)
    # 100 events; cap 20 batches = 16 minimum + 4, not enough for one more each of 8.
    assert {counts[s] for s in BATCH_LEVEL} == {2}
    assert sum(counts[s] for s in TXN_LEVEL) == 84
    assert max(counts[s] for s in TXN_LEVEL) - min(counts[s] for s in TXN_LEVEL) <= 1


def test_remainder_is_spread_evenly_when_the_cap_is_slack() -> None:
    counts = allocate(rows=24_000, batches=100_000, cfg=config(min_per_subtype=1))
    assert set(counts.values()) == {10}


def test_rate_times_rows_rounds_half_even() -> None:
    cfg = config(min_per_subtype=1, only_subtypes=("gst_rounding",))
    assert allocate(rows=500, batches=5, cfg=cfg)[S.GST_ROUNDING] == 2  # 2.5 -> 2
    assert allocate(rows=700, batches=5, cfg=cfg)[S.GST_ROUNDING] == 4  # 3.5 -> 4


def test_rate_zero_means_a_clean_dataset() -> None:
    cfg = config(injection_rate=Decimal(0))
    assert allocate(rows=100_000, batches=347, cfg=cfg) == {}
    _, chosen = targets(cfg, 5_000)
    assert (chosen.counts, chosen.batch_level, chosen.txn_level) == ({}, {}, {})


def test_only_subtypes_restricts_the_allocation() -> None:
    cfg = config(only_subtypes=("duplicate_bank_line",), min_per_subtype=3)
    assert allocate(rows=1_000, batches=20, cfg=cfg) == {S.DUPLICATE_BANK_LINE: 5}


@pytest.mark.parametrize("value", [(), ("gst_rounding", "gst_rounding")])
def test_only_subtypes_must_be_null_or_distinct_names(value: tuple[str, ...]) -> None:
    with pytest.raises(ValueError, match="only_subtypes"):
        config(only_subtypes=value)


# ---------------------------------------------------------------- eligibility


def test_lag_options_follow_the_adr() -> None:
    ref, plans = planned(CFG, 5_000)
    last = statement_window(CFG)[1]

    def options(expected: date) -> tuple[tuple[int, ...], tuple[int, ...]]:
        plan = replace(plans[0], expected_settlement_date=expected)
        return (
            lag_options(S.SETTLEMENT_LAG_T_PLUS_2, plan, ref.calendar, last),
            lag_options(S.SETTLEMENT_LAG_CROSS_MONTH, plan, ref.calendar, last),
        )

    assert options(date(2026, 1, 14)) == ((2,), ())  # mid-month
    assert options(date(2026, 1, 28)) == ((2,), (3,))  # Wed: +2 Fri 30, +3 Mon Feb 2
    assert options(date(2026, 1, 29)) == ((), (2, 3))  # Thu: +1 Fri 30, +2 Mon Feb 2
    assert options(date(2026, 1, 30)) == ((), (1, 2, 3))
    assert options(last) == ((), ())  # any lag leaves the statement window


# ---------------------------------------------------------------- targets, A1 and A2


def test_targets_meet_the_allocation_and_never_share_a_batch() -> None:
    rows = 100_000
    ref, plans = planned(CFG, rows)
    chosen = select_targets(plans, rows, CFG, ref.calendar, 42)
    assert chosen.counts == allocate(rows=rows, batches=len(plans), cfg=CFG)
    per_batch = Counter(chosen.batch_level.values())
    per_txn = Counter(s for slots in chosen.txn_level.values() for _, s in slots)
    assert per_batch + per_txn == Counter(chosen.counts)
    assert not set(chosen.batch_level) & set(chosen.txn_level)  # A2


def test_batch_level_targets_are_eligible() -> None:
    ref, chosen = targets(CFG, 100_000)
    last = statement_window(CFG)[1]
    plans = {p.batch_id: p for p in chosen.plans}
    for batch_id, subtype in chosen.batch_level.items():
        plan = plans[batch_id]
        if subtype in (S.FX_SPREAD_BEYOND_TOLERANCE, S.FX_SNAPSHOT_MISMATCH):
            assert plan.currency != "INR"
        if subtype in (S.MDR_RATE_CHANGE_UNANNOUNCED, S.PARTIAL_REFUND_NETTED):
            assert plan.currency == "INR"
        if subtype in (S.SETTLEMENT_LAG_T_PLUS_2, S.SETTLEMENT_LAG_CROSS_MONTH):
            assert lag_options(subtype, plan, ref.calendar, last)


def test_txn_slots_are_distinct_and_within_the_guaranteed_sales() -> None:
    _, chosen = targets(CFG, 100_000)
    size = {p.batch_id: p.size for p in chosen.plans}
    for batch_id, slots in chosen.txn_level.items():
        numbers = [slot for slot, _ in slots]
        assert len(set(numbers)) == len(numbers)
        assert max(numbers) < size[batch_id] - size[batch_id] // 10


def test_refund_rows_are_taken_out_of_the_batches_so_rows_stays_exact() -> None:
    rows = 100_000
    _, plans = planned(CFG, rows)
    _, chosen = targets(CFG, rows)
    refunds = chosen.counts[S.PARTIAL_REFUND_NETTED]
    assert sum(p.size for p in chosen.plans) + refunds == rows
    assert min(p.size for p in chosen.plans) >= MIN_BATCH
    attributes = [(p.batch_id, p.merchant_id, p.currency, p.business_date) for p in plans]
    assert attributes == [
        (p.batch_id, p.merchant_id, p.currency, p.business_date) for p in chosen.plans
    ]
    assert chosen.plans[0].first_txn_number == 1
    for earlier, later in zip(chosen.plans, chosen.plans[1:], strict=False):
        assert later.first_txn_number == earlier.first_txn_number + earlier.size


def test_targets_are_deterministic_and_depend_on_the_seed() -> None:
    assert targets(CFG, 60_000)[1] == targets(CFG, 60_000)[1]
    assert targets(CFG, 60_000)[1] != targets(CFG, 60_000, seed=43)[1]


# ---------------------------------------------------------------- capacity


def test_allocation_capacity_error_names_subtype() -> None:
    inr_only = {"INR": 10_000, "USD": 0, "EUR": 0, "AED": 0}
    cfg = config(currency_mix_bps=inr_only, only_subtypes=("fx_snapshot_mismatch",))
    with pytest.raises(InjectionCapacityError, match="fx_snapshot_mismatch") as caught:
        targets(cfg, 5_000)
    assert (caught.value.subtype, caught.value.needed, caught.value.eligible) == (
        S.FX_SNAPSHOT_MISMATCH,
        6,
        0,
    )


def test_default_minimums_do_not_fit_a_small_dataset() -> None:
    with pytest.raises(InjectionCapacityError):
        targets(CFG, 5_000)


def test_take_rows_refuses_to_go_below_the_minimum_batch() -> None:
    _, plans = planned(config(batch_size_buckets=((50, 50, 1),)), 500)
    assert take_rows(plans, 0) == plans
    with pytest.raises(PlanError, match="cannot take 1"):
        take_rows(plans, 1)


def test_constrained_subtypes_are_not_starved_by_others() -> None:
    """Exactly as many foreign batches as the two FX sub-types need: the any-batch
    sub-types must give them up, whatever order the draws came in."""
    cfg = config(
        min_per_subtype=2,
        injection_rate=Decimal("0.0001"),
        batch_size_buckets=((50, 60, 1),),
        only_subtypes=("duplicate_bank_line", "missing_bank_leg", "fx_spread_beyond_tolerance"),
    )
    ref, plans = planned(cfg, 600)
    plans = [replace(p, currency="USD" if i < 2 else "INR") for i, p in enumerate(plans)]
    for seed in range(30):
        chosen = select_targets(plans, 600, cfg, ref.calendar, seed)
        assert Counter(chosen.batch_level.values()) == Counter(dict.fromkeys(chosen.counts, 2))


def test_extra_breaks_a_full_pool_cannot_take_overflow_to_txn_level() -> None:
    """One foreign batch: the FX sub-type gets its minimum there, and its share of the
    remainder goes to the transaction-level sub-type (A1)."""
    cfg = config(
        min_per_subtype=1,
        injection_rate=Decimal("0.01"),
        max_broken_batch_fraction=Decimal(1),
        batch_size_buckets=((50, 60, 1),),
        only_subtypes=("fx_snapshot_mismatch", "missing_gl_leg"),
    )
    ref, plans = planned(cfg, 1_000)
    plans = [replace(p, currency="USD" if i == 0 else "INR") for i, p in enumerate(plans)]
    chosen = select_targets(plans, 1_000, cfg, ref.calendar, 1)
    assert allocate(rows=1_000, batches=len(plans), cfg=cfg) == {
        S.FX_SNAPSHOT_MISMATCH: 5,
        S.MISSING_GL_LEG: 5,
    }
    assert chosen.counts == {S.FX_SNAPSHOT_MISMATCH: 1, S.MISSING_GL_LEG: 9}
    assert sum(len(slots) for slots in chosen.txn_level.values()) == 9


def test_txn_level_minimum_needs_enough_sale_rows() -> None:
    cfg = config(
        min_per_subtype=30,
        batch_size_buckets=((50, 50, 1),),
        only_subtypes=("gst_rounding", "missing_gl_leg"),
    )
    with pytest.raises(InjectionCapacityError, match="missing_gl_leg") as caught:
        targets(cfg, 50)  # one batch: 45 sure SALE rows for 2 x 30
    assert caught.value.eligible == 15


def test_txn_level_breaks_never_exceed_the_sale_rows() -> None:
    cfg = config(min_per_subtype=1, injection_rate=Decimal(1), only_subtypes=("gst_rounding",))
    with pytest.raises(ValueError, match="do not fit"):
        targets(cfg, 1_000)


@settings(max_examples=40)
@given(
    rows=st.integers(min_value=1_000, max_value=400_000),
    batches=st.integers(min_value=1, max_value=4_000),
    minimum=st.integers(min_value=1, max_value=20),
)
def test_allocation_properties(rows: int, batches: int, minimum: int) -> None:
    cfg = config(min_per_subtype=minimum)
    counts = allocate(rows=rows, batches=batches, cfg=cfg)
    events = (Decimal(rows) * cfg.injection_rate).quantize(Decimal(1))  # default: HALF_EVEN
    assert sum(counts.values()) == max(int(events), 12 * minimum)
    assert min(counts.values()) >= minimum
    broken = sum(counts[s] for s in BATCH_LEVEL)
    cap = int(batches * cfg.max_broken_batch_fraction)
    assert broken <= max(8 * minimum, cap)


def test_rate_times_rows_is_exact_beyond_28_digits() -> None:
    """A11 review: the default context rounded 0.4999...9 (31 digits) x 3 up to 1.5 -> 2."""
    rate = Decimal("0.4999999999999999999999999999999")
    cfg = config(injection_rate=rate, min_per_subtype=1, only_subtypes=("gst_rounding",))
    assert allocate(rows=3, batches=5, cfg=cfg)[S.GST_ROUNDING] == 1
