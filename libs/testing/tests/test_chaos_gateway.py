"""Gateway rows of one batch, at the edges of the refund rules."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from ledgerproof.core.money import Money
from ledgerproof.testing.chaos_generator.config import GeneratorConfig, load_generator_config
from ledgerproof.testing.chaos_generator.gateway import REFUND_ROWS_PER_REFUND, batch_rows
from ledgerproof.testing.chaos_generator.plan import BatchPlan, plan_batches
from ledgerproof.testing.chaos_generator.reference import build_reference

ROOT = Path(__file__).resolve().parents[3]
CFG = load_generator_config(ROOT / "config" / "generator" / "default.v1.yaml")
EVERY_ROW = GeneratorConfig.model_validate({**CFG.model_dump(), "refund_ppm": 1_000_000})
REF = build_reference(CFG, seed=42)


def one_batch(rows: int) -> BatchPlan:
    """A real planned batch, resized to exactly ``rows`` rows."""
    return replace(plan_batches(CFG, REF, 42, 50)[0], size=rows)


@pytest.mark.parametrize("rows", [50, 2000])
def test_refunds_at_the_maximum_rate_are_capped_and_never_repeat_a_sale(rows: int) -> None:
    plan = one_batch(rows)
    merchant = next(m for m in REF.merchants if m.merchant_id == plan.merchant_id)
    txns = batch_rows(plan, merchant, REF, EVERY_ROW, 42)

    refunds = [t for t in txns if t.txn_type == "REFUND"]
    assert len(refunds) == plan.size // REFUND_ROWS_PER_REFUND
    originals = Counter(t.original_txn_id for t in refunds)
    assert max(originals.values()) == 1  # a sale is refunded at most once
    position = {t.gateway_txn_id: i for i, t in enumerate(txns)}
    for refund in refunds:
        assert refund.original_txn_id is not None
        sale = txns[position[refund.original_txn_id]]
        assert sale.txn_type == "SALE"
        assert position[sale.gateway_txn_id] < position[refund.gateway_txn_id]
        assert -sale.gross <= refund.gross < Money.zero(plan.currency)
    assert Money.total((t.net for t in txns), plan.currency).amount > 0


def test_rows_are_in_strict_time_order_with_contiguous_ids() -> None:
    plan = one_batch(2000)
    merchant = next(m for m in REF.merchants if m.merchant_id == plan.merchant_id)
    txns = batch_rows(plan, merchant, REF, CFG, 42)
    times = [t.txn_time_utc for t in txns]
    assert times == sorted(set(times))  # distinct seconds, ascending
    assert [t.gateway_txn_id for t in txns] == [f"GTX{n:010d}" for n in plan.txn_numbers]
