"""Bank credits and GL journals derived from gateway rows.

The rules are the contract's. An injected break changes an argument (the value date, the
spread, the booked amount, the FX date), never a rule.

* Txn journal: Dr 1200 Clearing / Cr 4000 Revenue at ``gross``; functional INR is
  ``round_half_even(gross x mid, 2)`` with the snapshot valid on the business date.
* Bank credit: INR batches are credited their net;
  foreign batches ``round_half_even(net x mid x (1 - spread), 2)`` with the mid valid on
  the value date and a per-batch spread drawn from ``fx_clean_spread_bps``.
* Settlement journal: Dr bank, Dr 5100 MDR, Dr 1300 GST, Cr 1200 Clearing (the functional
  total of the batch's gateway rows), and any functional residual to 7100 FX
  gain/loss (foreign) or 1999 Suspense (INR). Every journal balances to 0.00 INR.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import Final

from ledgerproof.core.currency import get_currency
from ledgerproof.core.money import HALF_EVEN, Money
from ledgerproof.testing.chaos_generator import fees
from ledgerproof.testing.chaos_generator.config import GeneratorConfig
from ledgerproof.testing.chaos_generator.model import (
    BankLine,
    BatchTotals,
    GatewayTxn,
    GlLine,
    JournalType,
    Settlement,
)
from ledgerproof.testing.chaos_generator.plan import BatchPlan
from ledgerproof.testing.chaos_generator.reference import ReferenceData
from ledgerproof.testing.chaos_generator.rng import derive_rng

FUNCTIONAL: Final = "INR"
CLEARING: Final = "1200"
REVENUE: Final = "4000"
MDR_EXPENSE: Final = "5100"
GST_INPUT: Final = "1300"
FX_GAIN_LOSS: Final = "7100"
SUSPENSE: Final = "1999"


def to_functional(amount: Money, rate: Decimal) -> Money:
    """``round_half_even(amount x rate, 2)`` in INR; an INR amount is returned as is."""
    if amount.currency.code == FUNCTIONAL:
        return amount
    return fees.convert(amount, rate, get_currency(FUNCTIONAL), HALF_EVEN)


def _account_name(ref: ReferenceData, code: str) -> str:
    return next(a.account_name for a in ref.chart_of_accounts if a.account_code == code)


def _journal(
    ref: ReferenceData,
    *,
    journal_id: str,
    journal_type: JournalType,
    posting_date: date,
    reference: str,
    description: str,
    lines: Sequence[tuple[str, Money, Money, Decimal | None, str | None]],
) -> tuple[GlLine, ...]:
    return tuple(
        GlLine(
            journal_id=journal_id,
            line_no=n,
            journal_type=journal_type,
            posting_date=posting_date,
            account_code=code,
            account_name=_account_name(ref, code),
            amount=amount,
            functional=functional,
            fx_rate=rate,
            fx_snapshot_id=snapshot_id,
            reference=reference,
            description=description,
        )
        for n, (code, amount, functional, rate, snapshot_id) in enumerate(lines, 1)
    )


def txn_journal(
    txn: GatewayTxn, booked: Money, journal_id: str, ref: ReferenceData
) -> tuple[GlLine, ...]:
    """The row's journal, posting ``booked`` (clean: the row's gross)."""
    rate, snapshot_id = ref.fx.rate_to_inr(booked.currency.code, txn.business_date)
    functional = to_functional(booked, rate)
    return _journal(
        ref,
        journal_id=journal_id,
        journal_type="GATEWAY_TXN",
        posting_date=txn.business_date,
        reference=txn.gateway_txn_id,
        description=f"Gateway {txn.txn_type} {txn.gateway_txn_id} order {txn.order_id}",
        lines=[
            (CLEARING, booked, functional, rate, snapshot_id),
            (REVENUE, -booked, -functional, rate, snapshot_id),
        ],
    )


def batch_totals(plan: BatchPlan, rows: Sequence[GatewayTxn], ref: ReferenceData) -> BatchTotals:
    """Sums over the batch's rows; ``functional`` converts each gross before adding."""
    rate, _ = ref.fx.rate_to_inr(plan.currency, plan.business_date)
    return BatchTotals(
        batch_id=plan.batch_id,
        gross=Money.total((r.gross for r in rows), plan.currency),
        mdr=Money.total((r.mdr_fee for r in rows), plan.currency),
        gst=Money.total((r.gst_on_mdr for r in rows), plan.currency),
        net=Money.total((r.net for r in rows), plan.currency),
        functional=Money.total((to_functional(r.gross, rate) for r in rows), FUNCTIONAL),
    )


def clean_spread(plan: BatchPlan, cfg: GeneratorConfig, seed: int) -> int:
    """The bank's spread on the batch, in bps (no effect on an INR batch)."""
    lo, hi = cfg.fx_clean_spread_bps
    return derive_rng(seed, "bank", plan.batch_id).randint(lo, hi)


def settle(
    plan: BatchPlan, received: Money, ref: ReferenceData, *, value_date: date, spread_bps: int
) -> Settlement:
    """The bank credits ``received`` (clean: the batch net) on ``value_date``."""
    if plan.currency == FUNCTIONAL:
        amount, orig, rate = received, None, None
    else:
        mid = ref.fx.valid_at(plan.currency, value_date).mid_rate
        rate = fees.apply_spread(mid, spread_bps)
        amount = to_functional(received, rate)
        orig = received
    return Settlement(
        batch_id=plan.batch_id,
        merchant_id=plan.merchant_id,
        bank=plan.bank,
        value_date=value_date,
        amount=amount,
        orig=orig,
        rate_applied=rate,
    )


def bank_line(settlement: Settlement, bank_ref: str, account_id: str) -> BankLine:
    return BankLine(
        bank_ref=bank_ref,
        account_id=account_id,
        bank=settlement.bank,
        value_date=settlement.value_date,
        amount=settlement.amount,
        batch_id=settlement.batch_id,
        merchant_id=settlement.merchant_id,
        orig=settlement.orig,
        rate_applied=settlement.rate_applied,
    )


def settlement_journal(
    plan: BatchPlan,
    totals: BatchTotals,
    settlement: Settlement,
    journal_id: str,
    ref: ReferenceData,
    *,
    fx_date: date,
) -> tuple[GlLine, ...]:
    """Posted on the value date, at the snapshot valid on ``fx_date`` (clean: the same day)."""
    rate, snapshot_id = ref.fx.rate_to_inr(plan.currency, fx_date)
    one = Decimal(1)
    lines: list[tuple[str, Money, Money, Decimal | None, str | None]] = [
        (
            ref.bank_account(plan.bank).gl_account_code,
            settlement.amount,
            settlement.amount,
            one,
            None,
        ),
        (MDR_EXPENSE, totals.mdr, to_functional(totals.mdr, rate), rate, snapshot_id),
        (GST_INPUT, totals.gst, to_functional(totals.gst, rate), rate, snapshot_id),
        (CLEARING, -totals.gross, -totals.functional, None, None),
    ]
    residual = -Money.total((line[2] for line in lines), FUNCTIONAL)
    if residual.amount != 0:
        account = SUSPENSE if plan.currency == FUNCTIONAL else FX_GAIN_LOSS
        lines.append((account, residual, residual, one, None))
    return _journal(
        ref,
        journal_id=journal_id,
        journal_type="SETTLEMENT",
        posting_date=settlement.value_date,
        reference=plan.batch_id,
        description=f"Settlement {plan.batch_id} {plan.merchant_id} via {plan.bank}",
        lines=lines,
    )
