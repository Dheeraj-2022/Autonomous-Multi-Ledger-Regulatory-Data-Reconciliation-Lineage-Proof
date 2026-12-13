"""Gateway rows of one settlement batch (clean: fees exactly as contracted).

Each batch draws from its own stream ``(seed, "gateway", batch_id)``, so a batch's rows do
not depend on any other batch. Rows get distinct seconds of the IST business day, in time
order. A row is a REFUND with probability ``refund_ppm``/10^6 when an earlier, not yet
refunded SALE of the batch exists; it returns part or all of that sale's gross.

Why every batch net is positive with the default config: at most one row in
``REFUND_ROWS_PER_REFUND`` is a refund, so at least 80 % of rows are unrefunded sales,
each with net >= 97.05 % of gross (MDR <= 250 bps plus 18 % GST on it). A refunded sale
nets to no less than -2.95 % of its gross. With hi <= 100 x lo per currency, the
unrefunded sales outweigh the refunded ones; any config that breaks this fails loudly
with ``GenerationError`` instead of writing a debit settlement.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta, timezone
from decimal import Decimal
from typing import Final

from ledgerproof.core.currency import get_currency
from ledgerproof.core.money import HALF_EVEN, Money
from ledgerproof.testing.chaos_generator import fees, ids
from ledgerproof.testing.chaos_generator.config import GeneratorConfig
from ledgerproof.testing.chaos_generator.model import GatewayTxn, GenerationError, TxnType
from ledgerproof.testing.chaos_generator.plan import BatchPlan
from ledgerproof.testing.chaos_generator.reference import Merchant, ReferenceData
from ledgerproof.testing.chaos_generator.rng import derive_rng

#: The config's only allowed offset (``timezone_offset: "+05:30"``).
IST: Final = timezone(timedelta(hours=5, minutes=30))
SECONDS_PER_DAY: Final = 86_400
PPM: Final = 1_000_000
#: At most one refund per this many rows of a batch.
REFUND_ROWS_PER_REFUND: Final = 10


def from_minor(minor: int, currency: str) -> Money:
    """``minor`` minor units of ``currency`` as exact Money (e.g. 12345 INR -> 123.45)."""
    places = get_currency(currency).minor_units
    return Money.of(Decimal(f"{minor}e-{places}"), currency)


def _sale(
    rng: random.Random, plan: BatchPlan, cfg: GeneratorConfig, bps: int
) -> tuple[int, Money, Money, Money]:
    lo, hi = cfg.gross_minor_range.ranges()[plan.currency]
    minor = rng.randint(lo, hi)
    gross = from_minor(minor, plan.currency)
    mdr = fees.mdr_fee(gross, bps, HALF_EVEN)
    return minor, gross, mdr, fees.gst(mdr, cfg.gst_bps, HALF_EVEN)


@dataclass(frozen=True, slots=True)
class _RowFactory:
    """Builds rows of one batch; only the per-row fields vary."""

    plan: BatchPlan
    merchant_name: str
    midnight: datetime

    def row(
        self,
        number: int,
        second: int,
        *,
        order_id: str,
        txn_type: TxnType,
        original_txn_id: str | None,
        gross: Money,
        mdr_rate_bps: int,
        mdr_fee: Money,
        gst_on_mdr: Money,
    ) -> GatewayTxn:
        return GatewayTxn(
            gateway_txn_id=ids.gateway_txn_id(number),
            merchant_id=self.plan.merchant_id,
            merchant_name=self.merchant_name,
            order_id=order_id,
            txn_type=txn_type,
            original_txn_id=original_txn_id,
            payment_method=self.plan.payment_method,
            txn_time_utc=(self.midnight + timedelta(seconds=second)).astimezone(UTC),
            business_date=self.plan.business_date,
            gross=gross,
            mdr_rate_bps=mdr_rate_bps,
            mdr_fee=mdr_fee,
            gst_on_mdr=gst_on_mdr,
            net=fees.net(gross, mdr_fee, gst_on_mdr),
            settlement_batch_id=self.plan.batch_id,
            expected_settlement_date=self.plan.expected_settlement_date,
        )


def batch_rows(
    plan: BatchPlan, merchant: Merchant, ref: ReferenceData, cfg: GeneratorConfig, seed: int
) -> list[GatewayTxn]:
    """The batch's gateway rows in time order; fees follow the rate card exactly."""
    rng = derive_rng(seed, "gateway", plan.batch_id)
    seconds = sorted(rng.sample(range(SECONDS_PER_DAY), plan.size))
    factory = _RowFactory(
        plan, merchant.merchant_name, datetime.combine(plan.business_date, time(0), tzinfo=IST)
    )
    bps = ref.rate_card.mdr_bps(plan.merchant_id, plan.payment_method, plan.business_date)
    zero = Money.zero(plan.currency).rounded(HALF_EVEN)
    max_refunds = plan.size // REFUND_ROWS_PER_REFUND
    refunds = 0
    open_sales: list[tuple[GatewayTxn, int]] = []  # (sale, gross in minor units)
    rows: list[GatewayTxn] = []
    for number, second in zip(plan.txn_numbers, seconds, strict=True):
        roll = rng.randrange(PPM)
        if open_sales and refunds < max_refunds and roll < cfg.refund_ppm:
            pick = rng.randrange(len(open_sales))
            sale, sale_minor = open_sales[pick]
            open_sales[pick] = open_sales[-1]
            open_sales.pop()
            refunds += 1
            row = factory.row(
                number,
                second,
                order_id=sale.order_id,
                txn_type="REFUND",
                original_txn_id=sale.gateway_txn_id,
                gross=-from_minor(rng.randint(1, sale_minor), plan.currency),
                mdr_rate_bps=0,
                mdr_fee=zero,
                gst_on_mdr=zero,
            )
        else:
            minor, gross, mdr, gst = _sale(rng, plan, cfg, bps)
            row = factory.row(
                number,
                second,
                order_id=ids.order_id(number),
                txn_type="SALE",
                original_txn_id=None,
                gross=gross,
                mdr_rate_bps=bps,
                mdr_fee=mdr,
                gst_on_mdr=gst,
            )
            open_sales.append((row, minor))
        rows.append(row)
    net = Money.total((row.net for row in rows), plan.currency)
    if net.amount <= 0:
        msg = (
            f"batch {plan.batch_id} nets to {net.amount} {plan.currency}: the configured "
            "MDR, refund and amount ranges are too extreme for a credit settlement"
        )
        raise GenerationError(msg)
    return rows
