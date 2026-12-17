"""The 12 injections of ADR-0002 section 5, applied to one clean batch at a time.

``Injector.apply`` takes a batch's clean gateway rows and returns its ``BatchOutcome``. Bank
lines and journals are then posted from the outcome, so every derived record follows the
injected one (G2): batch totals, the credit, balances and the settlement journal are all
computed after the edit.

Every draw comes from the break's own stream ``(seed, "inject", sub-type, reference)``.
"""

from __future__ import annotations

import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Final

from ledgerproof.core.money import HALF_EVEN, Money
from ledgerproof.core.taxonomy import BreakSubtype
from ledgerproof.testing.chaos_generator import fees, fmt, ids
from ledgerproof.testing.chaos_generator.calendar import CalendarRangeError
from ledgerproof.testing.chaos_generator.config import GeneratorConfig, TolerancesConfig
from ledgerproof.testing.chaos_generator.gateway import IST, SECONDS_PER_DAY, from_minor
from ledgerproof.testing.chaos_generator.inject.allocation import Targets, lag_options
from ledgerproof.testing.chaos_generator.inject.outcome import (
    BatchOutcome,
    BreakCause,
    TxnBreak,
)
from ledgerproof.testing.chaos_generator.model import BatchTotals, GatewayTxn, GenerationError
from ledgerproof.testing.chaos_generator.plan import BatchPlan, statement_window
from ledgerproof.testing.chaos_generator.postings import (
    FUNCTIONAL,
    batch_totals,
    clean_spread,
    settle,
    to_functional,
)
from ledgerproof.testing.chaos_generator.reference import ReferenceData
from ledgerproof.testing.chaos_generator.rng import derive_rng

_S = BreakSubtype

#: Sizes of ADR-0002 section 5.
MDR_EXTRA_BPS: Final = (15, 60)
BROKEN_SPREAD_BPS: Final = (75, 300)
SNAPSHOT_LOOKBACK_BD: Final = 5
REFUND_PERCENT: Final = (10, 90)
UNEXPLAINED_MINOR: Final = (100, 500_000)  # 1.00 .. 5000.00


def require_detectable(cfg: GeneratorConfig, tolerances: TolerancesConfig) -> None:
    """The run's tolerances must accept clean data and reject every injected size."""
    problems = []
    if cfg.fx_clean_spread_bps[1] >= tolerances.fx_tolerance_bps:
        problems.append("fx_clean_spread_bps must stay below fx_tolerance_bps")
    if cfg.injection_rate != 0:
        if tolerances.fx_tolerance_bps >= BROKEN_SPREAD_BPS[0]:
            problems.append(f"fx_tolerance_bps must be below {BROKEN_SPREAD_BPS[0]}")
        if tolerances.gst_rounding_band_minor_units < 1:
            problems.append("gst_rounding_band_minor_units must be at least 1")
        if tolerances.amount_tolerance_minor_units:
            problems.append("amount_tolerance_minor_units must be 0")
        if tolerances.settlement_date_tolerance_bd:
            problems.append("settlement_date_tolerance_bd must be 0")
    if problems:
        msg = "the tolerances do not fit the generated data: " + "; ".join(problems)
        raise GenerationError(msg)


def _text(money: Money) -> str:
    return f"{fmt.amount(money)} {money.currency.code}"


def _to_minor(amount: Money) -> int:
    """``123.45`` INR -> 12345: the inverse of ``gateway.from_minor``."""
    return int(amount.amount.scaleb(amount.currency.minor_units))


def _fee_totals(plan: BatchPlan, rows: Sequence[GatewayTxn]) -> tuple[Money, Money]:
    """The batch's MDR and GST: what its settlement journal books to 5100 and 1300."""
    return (
        Money.total((row.mdr_fee for row in rows), plan.currency),
        Money.total((row.gst_on_mdr for row in rows), plan.currency),
    )


@dataclass(slots=True)
class _Draft:
    """A batch while its break is applied; the defaults are the clean batch."""

    plan: BatchPlan
    rows: list[GatewayTxn]
    value_date: date
    fx_date: date
    spread_bps: int
    bank_lines: int = 1
    refund: GatewayTxn | None = None


#: Injects into the draft, and explains itself once the batch's final numbers are known.
_Explain = Callable[[BatchTotals, Money], BreakCause]  # (totals, credited INR) -> cause


class Injector:
    """Applies a run's ``Targets`` to its batches. Batches must arrive in plan order."""

    def __init__(
        self, ref: ReferenceData, cfg: GeneratorConfig, targets: Targets, seed: int
    ) -> None:
        self._ref = ref
        self._cfg = cfg
        self._targets = targets
        self._seed = seed
        self._last_statement_day = statement_window(cfg)[1]
        # Refund rows get the transaction numbers after every planned row, in batch order.
        planned = sum(plan.size for plan in targets.plans)
        refunded = [b for b, s in targets.batch_level.items() if s is _S.PARTIAL_REFUND_NETTED]
        self._refund_numbers = {b: planned + n for n, b in enumerate(sorted(refunded), 1)}
        self._refunds_seen: set[tuple[str, Money]] = set()  # (merchant, amount)
        self._inject: Mapping[BreakSubtype, Callable[[_Draft, random.Random], _Explain]] = {
            _S.SETTLEMENT_LAG_T_PLUS_2: self._lag_t2,
            _S.SETTLEMENT_LAG_CROSS_MONTH: self._lag_cross_month,
            _S.MDR_RATE_CHANGE_UNANNOUNCED: self._mdr_rate_change,
            _S.FX_SPREAD_BEYOND_TOLERANCE: self._fx_spread,
            _S.FX_SNAPSHOT_MISMATCH: self._fx_snapshot,
            _S.DUPLICATE_BANK_LINE: self._duplicate_bank_line,
            _S.MISSING_BANK_LEG: self._missing_bank_leg,
            _S.PARTIAL_REFUND_NETTED: self._partial_refund,
        }

    def apply(self, plan: BatchPlan, clean_rows: Sequence[GatewayTxn]) -> BatchOutcome:
        draft = _Draft(
            plan=plan,
            rows=list(clean_rows),
            value_date=plan.expected_settlement_date,
            fx_date=plan.expected_settlement_date,
            spread_bps=clean_spread(plan, self._cfg, self._seed),
        )
        txn_breaks = self._txn_breaks(draft)
        subtype = self._targets.batch_level.get(plan.batch_id)
        explain: _Explain | None = None
        if subtype is not None:
            rng = derive_rng(self._seed, "inject", subtype.value, plan.batch_id)
            explain = self._inject[subtype](draft, rng)
        totals = batch_totals(plan, draft.rows, self._ref)
        received = totals.net if draft.refund is None else totals.net + draft.refund.net
        if received.amount <= 0:
            msg = f"batch {plan.batch_id}: {_text(received)} left to credit after its break"
            raise GenerationError(msg)
        settlement = settle(
            plan, received, self._ref, value_date=draft.value_date, spread_bps=draft.spread_bps
        )
        return BatchOutcome(
            plan=plan,
            rows=tuple(draft.rows),
            refund=draft.refund,
            totals=totals,
            settlement=settlement,
            bank_lines=draft.bank_lines,
            fx_date=draft.fx_date,
            txn_breaks=txn_breaks,
            batch_break=None if explain is None else explain(totals, settlement.amount),
        )

    # ---------------------------------------------------------------- transaction level

    def _txn_breaks(self, draft: _Draft) -> dict[str, TxnBreak]:
        sales = [i for i, row in enumerate(draft.rows) if row.txn_type == "SALE"]
        breaks = {}
        for slot, subtype in self._targets.txn_level.get(draft.plan.batch_id, ()):
            row = draft.rows[sales[slot]]
            rng = derive_rng(self._seed, "inject", subtype.value, row.gateway_txn_id)
            injected = self._txn_break(subtype, row, rng)
            draft.rows[sales[slot]] = injected.txn
            breaks[row.gateway_txn_id] = injected
        return breaks

    def _txn_break(self, subtype: BreakSubtype, row: GatewayTxn, rng: random.Random) -> TxnBreak:
        if subtype is _S.GST_ROUNDING:
            return self._gst_rounding(row, rng)
        if subtype is _S.UNEXPLAINED_AMOUNT_DELTA:
            return self._unexplained(row, rng)
        txn_id, gross = row.gateway_txn_id, row.gross
        if subtype is _S.DUPLICATE_GL_POSTING:
            text = f"The ERP posted the journal of {txn_id} twice: {_text(gross)} too much."
            return TxnBreak(row, 2, gross, BreakCause(subtype, {"journals": 2}, text, gross))
        text = f"The ERP never posted the journal of {txn_id}: {_text(gross)} is missing."
        return TxnBreak(row, 0, gross, BreakCause(subtype, {"journals": 0}, text, -gross))

    @staticmethod
    def _gst_rounding(row: GatewayTxn, rng: random.Random) -> TxnBreak:
        statutory = row.gst_on_mdr
        unit = from_minor(1, row.gross.currency.code)
        if statutory < unit:
            msg = f"{row.gateway_txn_id}: GST of {_text(statutory)} is too small to misround"
            raise GenerationError(msg)
        delta = unit if rng.randrange(2) else -unit
        gst = statutory + delta
        charged = replace(row, gst_on_mdr=gst, net=fees.net(row.gross, row.mdr_fee, gst))
        cause = BreakCause(
            _S.GST_ROUNDING,
            {"statutory_gst": fmt.amount(statutory), "charged_gst": fmt.amount(gst)},
            f"The gateway charged {_text(gst)} GST on the MDR of {row.gateway_txn_id}; the "
            f"statutory rate, rounded half-even, gives {_text(statutory)}.",
            delta,
        )
        return TxnBreak(charged, 1, row.gross, cause)

    @staticmethod
    def _unexplained(row: GatewayTxn, rng: random.Random) -> TxnBreak:
        fee_shaped = {row.mdr_fee, row.gst_on_mdr, row.mdr_fee + row.gst_on_mdr}
        while True:  # ends: at most 3 sizes are fee-shaped, and adding is always possible
            size = from_minor(rng.randint(*UNEXPLAINED_MINOR), row.gross.currency.code)
            delta = size if rng.randrange(2) else -size
            booked = row.gross + delta
            if size not in fee_shaped and booked.amount > 0:
                break
        cause = BreakCause(
            _S.UNEXPLAINED_AMOUNT_DELTA,
            {"booked": fmt.amount(booked), "delta": fmt.amount(delta)},
            f"The ERP booked {row.gateway_txn_id} at {_text(booked)} instead of "
            f"{_text(row.gross)}; no record explains the {_text(delta)}.",
            delta,
        )
        return TxnBreak(row, 1, booked, cause)

    # ---------------------------------------------------------------- batch level

    def _lag_t2(self, draft: _Draft, rng: random.Random) -> _Explain:
        return self._lag(_S.SETTLEMENT_LAG_T_PLUS_2, draft, rng)

    def _lag_cross_month(self, draft: _Draft, rng: random.Random) -> _Explain:
        return self._lag(_S.SETTLEMENT_LAG_CROSS_MONTH, draft, rng)

    def _lag(self, subtype: BreakSubtype, draft: _Draft, rng: random.Random) -> _Explain:
        calendar = self._ref.calendar
        options = lag_options(subtype, draft.plan, calendar, self._last_statement_day)
        days = options[rng.randrange(len(options))]
        expected = draft.plan.expected_settlement_date
        draft.value_date = draft.fx_date = calendar.add_business_days(expected, days)
        cause = BreakCause(
            subtype,
            {
                "lag_business_days": days,
                "expected_date": expected.isoformat(),
                "value_date": draft.value_date.isoformat(),
            },
            f"The bank credited batch {draft.plan.batch_id} on {draft.value_date}, {days} "
            f"business day(s) after the promised {expected}.",
            delta_days=days,
        )
        return lambda _totals, _credited: cause

    def _mdr_rate_change(self, draft: _Draft, rng: random.Random) -> _Explain:
        plan = draft.plan
        contracted = Money.total(_fee_totals(plan, draft.rows), plan.currency)
        contract_bps = max(row.mdr_rate_bps for row in draft.rows)  # refunds carry 0
        charged_bps = contract_bps + rng.randint(*MDR_EXTRA_BPS)
        for index, row in enumerate(draft.rows):
            if row.txn_type == "SALE":
                mdr = fees.mdr_fee(row.gross, charged_bps, HALF_EVEN)
                gst = fees.gst(mdr, self._cfg.gst_bps, HALF_EVEN)
                draft.rows[index] = replace(
                    row,
                    mdr_rate_bps=charged_bps,
                    mdr_fee=mdr,
                    gst_on_mdr=gst,
                    net=fees.net(row.gross, mdr, gst),
                )
        delta = Money.total(_fee_totals(plan, draft.rows), plan.currency) - contracted
        cause = BreakCause(
            _S.MDR_RATE_CHANGE_UNANNOUNCED,
            {"contract_bps": contract_bps, "charged_bps": charged_bps},
            f"The gateway charged batch {plan.batch_id} {charged_bps} bps MDR; the rate card "
            f"says {contract_bps} bps. Overcharged, with GST: {_text(delta)}.",
            delta,
        )
        return lambda _totals, _credited: cause

    def _fx_spread(self, draft: _Draft, rng: random.Random) -> _Explain:
        plan = draft.plan
        draft.spread_bps = spread = rng.randint(*BROKEN_SPREAD_BPS)
        snapshot = self._ref.fx.valid_at(plan.currency, draft.value_date)
        rate = fees.apply_spread(snapshot.mid_rate, spread)

        def explain(totals: BatchTotals, credited: Money) -> BreakCause:
            return BreakCause(
                _S.FX_SPREAD_BEYOND_TOLERANCE,
                {
                    "spread_bps": spread,
                    "snapshot_id": snapshot.snapshot_id,
                    "mid_rate": fmt.fixed(snapshot.mid_rate, 6),
                    "rate_applied": fmt.fixed(rate, 10),
                },
                f"The bank converted batch {plan.batch_id} at {fmt.fixed(rate, 10)}, {spread} "
                f"bps below the mid {fmt.fixed(snapshot.mid_rate, 6)}.",
                credited - to_functional(totals.net, snapshot.mid_rate),
            )

        return explain

    def _fx_snapshot(self, draft: _Draft, rng: random.Random) -> _Explain:
        plan, fx = draft.plan, self._ref.fx
        valid = fx.valid_at(plan.currency, draft.value_date)
        fee_totals = _fee_totals(plan, draft.rows)
        options = []
        for days in range(1, SNAPSHOT_LOOKBACK_BD + 1):
            try:
                day = self._ref.calendar.add_business_days(draft.value_date, -days)
            except CalendarRangeError:
                break
            used = fx.valid_at(plan.currency, day)
            delta = Money.total(
                (
                    to_functional(fee, used.mid_rate) - to_functional(fee, valid.mid_rate)
                    for fee in fee_totals
                ),
                FUNCTIONAL,
            )
            options.append((days, day, used, delta))
        # Prefer a snapshot that moves the booked fees; the wrong id alone is a break too.
        moving = [option for option in options if option[3].amount != 0] or options
        if not moving:
            msg = f"batch {plan.batch_id}: no earlier FX snapshot to book by mistake"
            raise GenerationError(msg)
        days, draft.fx_date, used, delta = moving[rng.randrange(len(moving))]
        cause = BreakCause(
            _S.FX_SNAPSHOT_MISMATCH,
            {
                "lookback_business_days": days,
                "snapshot_id_used": used.snapshot_id,
                "snapshot_id_valid": valid.snapshot_id,
            },
            f"The ERP booked the fees of batch {plan.batch_id} at {used.snapshot_id} instead "
            f"of {valid.snapshot_id}.",
            delta,
            fx_snapshot_id=used.snapshot_id,
        )
        return lambda _totals, _credited: cause

    @staticmethod
    def _duplicate_bank_line(draft: _Draft, _rng: random.Random) -> _Explain:
        draft.bank_lines = 2
        batch_id = draft.plan.batch_id
        return lambda _totals, credited: BreakCause(
            _S.DUPLICATE_BANK_LINE,
            {"bank_lines": 2},
            f"The bank credited batch {batch_id} twice: {_text(credited)} too much.",
            credited,
        )

    @staticmethod
    def _missing_bank_leg(draft: _Draft, _rng: random.Random) -> _Explain:
        draft.bank_lines = 0
        batch_id = draft.plan.batch_id
        return lambda totals, _credited: BreakCause(
            _S.MISSING_BANK_LEG,
            {"bank_lines": 0},
            f"The bank never credited batch {batch_id}: {_text(totals.net)} is missing.",
            -totals.net,
        )

    def _partial_refund(self, draft: _Draft, rng: random.Random) -> _Explain:
        plan = draft.plan
        refunded = {row.original_txn_id for row in draft.rows}
        sales = [
            row
            for row in draft.rows
            if row.txn_type == "SALE" and row.gateway_txn_id not in refunded
        ]
        low, high = REFUND_PERCENT
        while True:  # a repeat needs the same merchant, so there are few to avoid
            sale = sales[rng.randrange(len(sales))]
            gross = _to_minor(sale.gross)
            amount = from_minor(
                rng.randint(-(-gross * low // 100), gross * high // 100), plan.currency
            )
            if (plan.merchant_id, amount) not in self._refunds_seen:
                break
        self._refunds_seen.add((plan.merchant_id, amount))
        sold_at = sale.txn_time_utc.astimezone(IST)
        second = sold_at.hour * 3600 + sold_at.minute * 60 + sold_at.second
        wait = rng.randint(0, SECONDS_PER_DAY - 1 - second)  # the same business day
        zero = Money.zero(plan.currency).rounded(HALF_EVEN)
        refund_id = ids.gateway_txn_id(self._refund_numbers[plan.batch_id])
        draft.refund = replace(
            sale,
            gateway_txn_id=refund_id,
            txn_type="REFUND",
            original_txn_id=sale.gateway_txn_id,
            txn_time_utc=sale.txn_time_utc + timedelta(seconds=wait),
            gross=-amount,
            mdr_rate_bps=0,
            mdr_fee=zero,
            gst_on_mdr=zero,
            net=-amount,
            settlement_batch_id=None,
            expected_settlement_date=None,
        )
        cause = BreakCause(
            _S.PARTIAL_REFUND_NETTED,
            {
                "refund_txn_id": refund_id,
                "original_txn_id": sale.gateway_txn_id,
                "refund_amount": fmt.amount(amount),
            },
            f"The credit of batch {plan.batch_id} is {_text(amount)} short: it nets refund "
            f"{refund_id}, which the gateway lists in no batch.",
            -amount,
        )
        return lambda _totals, _credited: cause
