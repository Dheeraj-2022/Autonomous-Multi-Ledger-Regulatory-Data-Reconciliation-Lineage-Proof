"""Settlement-batch planning: how many gateway rows each batch gets, and its attributes.

Every gateway row of clean data belongs to exactly one batch of 50..2000 rows. Sizes are
drawn from the configured buckets, and a draw that would leave an unbatchable remainder
(1..49 rows) is adjusted (``batch_sizes``). Each batch then gets a merchant, currency,
payment method and business date from its own RNG stream. Batches are sorted by business
date and numbered: ``SB00000001`` holds gateway transaction numbers ``1..size``, and each
later batch continues the count. Ids therefore follow from the plan alone, before any row
is generated.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Final

from ledgerproof.testing.chaos_generator import ids
from ledgerproof.testing.chaos_generator.config import GeneratorConfig
from ledgerproof.testing.chaos_generator.reference import PAYMENT_METHODS, ReferenceData
from ledgerproof.testing.chaos_generator.rng import derive_rng, weighted_index

MIN_BATCH: Final = 50
MAX_BATCH: Final = 2000


class PlanError(ValueError):
    """The requested rows or buckets cannot be split into 50..2000-row batches."""


@dataclass(frozen=True, slots=True)
class BatchPlan:
    batch_id: str
    merchant_id: str
    currency: str
    payment_method: str
    business_date: date
    expected_settlement_date: date
    size: int
    bank: str
    first_txn_number: int

    @property
    def txn_numbers(self) -> range:
        """The gateway transaction numbers of this batch's rows."""
        return range(self.first_txn_number, self.first_txn_number + self.size)


def period_days(cfg: GeneratorConfig) -> list[date]:
    """Every calendar day of the business period: gateway business dates."""
    return [cfg.start_date + timedelta(days=i) for i in range(cfg.days)]


def statement_window(cfg: GeneratorConfig) -> tuple[date, date]:
    """First and last day covered by bank statements and the GL: period + buffer."""
    return cfg.start_date, cfg.start_date + timedelta(days=cfg.days + cfg.statement_buffer_days - 1)


def batch_sizes(
    rng: random.Random, buckets: Sequence[tuple[int, int, int]], rows: int
) -> list[int]:
    """Batch sizes summing to ``rows``, each within 50..2000.

    Invariant: the rows still to place are either 0 or at least 50. A draw that would
    break it takes all remaining rows (if they fit one batch) or leaves exactly 50.
    """
    if rows < MIN_BATCH:
        msg = f"rows must be at least {MIN_BATCH} (one batch), got {rows}"
        raise PlanError(msg)
    for lo, hi, _ in buckets:
        if not MIN_BATCH <= lo <= hi <= MAX_BATCH:
            msg = f"bucket [{lo}, {hi}] is outside {MIN_BATCH}..{MAX_BATCH}"
            raise PlanError(msg)
    weights = [weight for _, _, weight in buckets]
    sizes: list[int] = []
    remaining = rows
    while remaining:
        lo, hi, _ = buckets[weighted_index(rng, weights)]
        size = rng.randint(lo, hi)
        if remaining - size < MIN_BATCH:
            # remaining > MAX_BATCH here implies remaining < size + 50 <= 2050.
            size = remaining if remaining <= MAX_BATCH else remaining - MIN_BATCH
        sizes.append(size)
        remaining -= size
    return sizes


def plan_batches(cfg: GeneratorConfig, ref: ReferenceData, seed: int, rows: int) -> list[BatchPlan]:
    """The batches holding exactly ``rows`` gateway rows, ordered and numbered by date."""
    sizes = batch_sizes(derive_rng(seed, "plan", "sizes"), cfg.batch_size_buckets, rows)
    days = period_days(cfg)
    currency_weights = cfg.currency_mix_bps.weights()
    currencies = list(currency_weights)
    drafts = []
    for index, size in enumerate(sizes):
        rng = derive_rng(seed, "plan", "batch", index)
        merchant = ref.merchants[rng.randrange(len(ref.merchants))]
        currency = currencies[weighted_index(rng, [currency_weights[c] for c in currencies])]
        method = PAYMENT_METHODS[rng.randrange(len(PAYMENT_METHODS))]
        business_date = days[rng.randrange(len(days))]
        drafts.append((business_date, index, merchant, currency, method, size))
    drafts.sort(key=lambda draft: (draft[0], draft[1]))

    plans: list[BatchPlan] = []
    next_txn = 1
    for number, (business_date, _, merchant, currency, method, size) in enumerate(drafts, 1):
        plans.append(
            BatchPlan(
                batch_id=ids.batch_id(number),
                merchant_id=merchant.merchant_id,
                currency=currency,
                payment_method=method,
                business_date=business_date,
                expected_settlement_date=ref.calendar.add_business_days(
                    business_date, merchant.settlement_cycle_bd
                ),
                size=size,
                bank=merchant.bank,
                first_txn_number=next_txn,
            )
        )
        next_txn += size
    return plans


def take_rows(plans: Sequence[BatchPlan], rows: int) -> list[BatchPlan]:
    """The same batches holding ``rows`` fewer rows, taken from the largest ones.

    Only sizes and transaction numbers change. Injected refunds add rows outside any batch;
    this keeps the dataset's row count exact.
    """
    spare = sum(plan.size - MIN_BATCH for plan in plans)
    if rows > spare:
        msg = f"cannot take {rows} rows: the batches hold only {spare} above {MIN_BATCH} each"
        raise PlanError(msg)
    sizes = [plan.size for plan in plans]
    left = rows
    while left:
        largest = max(sizes)
        for index, size in enumerate(sizes):
            if left and size == largest:
                sizes[index] -= 1
                left -= 1
    taken: list[BatchPlan] = []
    next_txn = 1
    for plan, size in zip(plans, sizes, strict=True):
        taken.append(replace(plan, size=size, first_txn_number=next_txn))
        next_txn += size
    return taken
