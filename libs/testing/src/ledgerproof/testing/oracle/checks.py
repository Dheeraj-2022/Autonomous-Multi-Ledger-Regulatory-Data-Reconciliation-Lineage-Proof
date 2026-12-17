"""Checks A1-E1 of ADR-0002 section 3, on records that satisfy the contract. No I/O.

Each check yields at most one finding per key. All arithmetic runs in ``MONEY_CONTEXT``,
which raises instead of rounding; ``round_to_minor`` is the only rounding (section 3.1).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from typing import Final

from ledgerproof.core.currency import get_currency
from ledgerproof.core.money import MONEY_CONTEXT
from ledgerproof.core.taxonomy import SUBTYPE_CATEGORY, BreakSubtype, KeyKind
from ledgerproof.testing.oracle.index import Batch, LedgerIndex
from ledgerproof.testing.oracle.records import (
    HOME_CURRENCY,
    BankLine,
    FeeLine,
    GatewayRow,
    OracleDataset,
    OracleFinding,
    Reference,
    SettlementJournal,
    Tolerances,
    TxnJournal,
    TxnType,
    month_of,
    round_to_minor,
)

__all__ = ["Detected", "Detection", "run_checks"]

_STATUTORY_GST_BPS: Final = 1800
_ONE_BP: Final = Decimal("0.0001")
_BPS_PER_UNIT: Final = 10_000
_ZERO: Final = Decimal("0.00")
_INR_RESIDUAL: Final = "1999"
_FOREIGN_RESIDUAL: Final = "7100"


@dataclass(frozen=True, slots=True)
class Detected:
    """A finding and the key it belongs to: a transaction or a batch id."""

    key_kind: KeyKind
    reference: str
    finding: OracleFinding


@dataclass(frozen=True, slots=True)
class Detection:
    findings: tuple[Detected, ...]
    attributed: Mapping[str, str]
    """Check E: batch id to the unbatched refund its C5 finding is attributed to."""


def run_checks(dataset: OracleDataset) -> Detection:
    with localcontext(MONEY_CONTEXT):
        return _Checks(dataset, LedgerIndex.of(dataset)).run()


def _finding(
    check_id: str,
    subtype: BreakSubtype,
    delta: Decimal | None = None,
    currency: str | None = None,
    *,
    days: int | None = None,
    snapshot_id: str | None = None,
) -> OracleFinding:
    return OracleFinding(
        check_id, SUBTYPE_CATEGORY[subtype], subtype, delta, currency, days, snapshot_id
    )


def _unexplained(
    check_id: str, delta: Decimal | None = None, currency: str | None = None
) -> OracleFinding:
    return _finding(check_id, BreakSubtype.UNEXPLAINED_AMOUNT_DELTA, delta, currency)


def _differs(left: Decimal, right: Decimal, minor_units: int, currency: str) -> bool:
    """|left - right| > tolerance x unit(currency), exactly (section 3.2)."""
    unit = Decimal(1).scaleb(-get_currency(currency).minor_units)
    return abs(left - right) > minor_units * unit


def _bps_of(amount: Decimal, bps: int, currency: str) -> Decimal:
    return round_to_minor(amount * bps * _ONE_BP, currency)


def _statutory_gst(mdr: Decimal, currency: str) -> Decimal:
    return _bps_of(mdr, _STATUTORY_GST_BPS, currency)


@dataclass(frozen=True, slots=True)
class _Fees:
    """What a SALE row should have been charged, and how its charges compare."""

    contract_mdr: Decimal
    contract_gst: Decimal
    mdr_is_right: bool
    gst_off: Decimal
    """Charged GST minus the statutory GST of the charged MDR."""


class _Checks:
    def __init__(self, dataset: OracleDataset, index: LedgerIndex) -> None:
        self._reference: Reference = dataset.reference
        self._tolerances: Tolerances = dataset.tolerances
        self._index = index
        self._fees = {
            row.gateway_txn_id: self._fees_of(row)
            for row in dataset.rows
            if row.txn_type is TxnType.SALE
        }

    def run(self) -> Detection:
        index = self._index
        shortfalls = self._shortfalls()
        attributed = self._attribution(shortfalls)
        findings = [
            *(
                Detected(KeyKind.TXN, txn_id, finding)
                for txn_id, row in index.rows.items()
                for finding in (*self._txn_journal(row), *self._row_arithmetic(row))
            ),
            *(
                Detected(KeyKind.BATCH, batch_id, finding)
                for batch_id, batch in index.batches.items()
                for finding in (
                    *self._batch_fees(batch),
                    *self._bank_leg(batch),
                    *self._settlement_leg(batch),
                )
            ),
            *self._short_credits(shortfalls, attributed),
            *self._orphans(),
            *self._unattributed_refunds(set(attributed.values())),
        ]
        return Detection(tuple(findings), attributed)

    # ------------------------------------------------------ A: gateway row and journal

    def _txn_journal(self, row: GatewayRow) -> Iterator[OracleFinding]:
        journals = self._index.txn_journals.get(row.gateway_txn_id, [])
        if not journals:
            yield _finding("A1", BreakSubtype.MISSING_GL_LEG, -row.gross, row.currency)
            return
        if len(journals) > 1:
            extra = (len(journals) - 1) * row.gross
            yield _finding("A2", BreakSubtype.DUPLICATE_GL_POSTING, extra, row.currency)
        primary = journals[0]
        tolerance = self._tolerances.amount_tolerance_minor_units
        if _differs(primary.amount, row.gross, tolerance, row.currency):
            yield _unexplained("A3", primary.amount - row.gross, row.currency)
        elif not self._posted_as_expected(primary, row):
            yield _unexplained("A4")

    def _posted_as_expected(self, journal: TxnJournal, row: GatewayRow) -> bool:
        return (
            journal.posting_date == row.business_date
            and journal.currency == row.currency
            and journal.quote == self._reference.fx.valid_at(row.currency, row.business_date)
            and journal.functional_amount
            == round_to_minor(journal.amount * journal.quote.rate, HOME_CURRENCY)
        )

    # ---------------------------------------------------- B: fees, GST and arithmetic

    def _fees_of(self, row: GatewayRow) -> _Fees:
        bps = self._reference.rate_cards.mdr_bps(
            row.merchant_id, row.payment_method, row.business_date
        )
        contract_mdr = _bps_of(row.gross, bps, row.currency)
        tolerance = self._tolerances.fee_tolerance_minor_units
        return _Fees(
            contract_mdr=contract_mdr,
            contract_gst=_statutory_gst(contract_mdr, row.currency),
            mdr_is_right=row.mdr_rate_bps == bps
            and not _differs(row.mdr, contract_mdr, tolerance, row.currency),
            gst_off=row.gst - _statutory_gst(row.mdr, row.currency),
        )

    def _batch_fees(self, batch: Batch) -> Iterator[OracleFinding]:
        sales = [row for row in batch.rows if row.txn_type is TxnType.SALE]
        fees = [self._fees[row.gateway_txn_id] for row in sales]
        if not all(fee.mdr_is_right for fee in fees):
            charged = sum((row.mdr + row.gst for row in sales), _ZERO)
            due = sum((fee.contract_mdr + fee.contract_gst for fee in fees), _ZERO)
            subtype = BreakSubtype.MDR_RATE_CHANGE_UNANNOUNCED
            yield _finding("B1", subtype, charged - due, batch.currency)

    def _row_arithmetic(self, row: GatewayRow) -> Iterator[OracleFinding]:
        adds_up = row.net == row.gross - row.mdr - row.gst
        expected_net = row.gross
        if row.txn_type is TxnType.SALE:
            fees = self._fees[row.gateway_txn_id]
            expected_net -= fees.contract_mdr + fees.contract_gst
            band = self._tolerances.gst_rounding_band_minor_units
            if fees.mdr_is_right and fees.gst_off != 0:
                if _differs(fees.gst_off, _ZERO, band, row.currency):
                    adds_up = False
                else:
                    subtype = BreakSubtype.GST_ROUNDING
                    yield _finding("B2", subtype, fees.gst_off, row.currency)
        elif row.mdr_rate_bps != 0 or row.mdr != 0 or row.gst != 0:
            adds_up = False
        if not adds_up:
            yield _unexplained("B3", row.net - expected_net, row.currency)

    # -------------------------------------------------------------- C: batch and bank

    def _primary_line(self, batch: Batch) -> BankLine | None:
        lines = self._index.bank_lines.get(batch.batch_id)
        return lines[0] if lines else None

    def _bank_leg(self, batch: Batch) -> Iterator[OracleFinding]:
        line = self._primary_line(batch)
        if line is None:
            yield _finding("C1", BreakSubtype.MISSING_BANK_LEG, -batch.net, batch.currency)
            return
        duplicates = self._index.bank_lines[batch.batch_id][1:]
        if duplicates:
            extra = sum((duplicate.amount for duplicate in duplicates), _ZERO)
            yield _finding("C2", BreakSubtype.DUPLICATE_BANK_LINE, extra, HOME_CURRENCY)
        yield from self._timing(batch.expected_date, line.value_date)
        yield from self._fx_spread(line)
        if line.bank is not self._reference.merchants[batch.merchant_id].bank:
            yield _unexplained("C7")

    def _timing(self, expected: date, credited: date) -> Iterator[OracleFinding]:
        days = self._reference.calendar.business_days_between(expected, credited)
        if abs(days) > self._tolerances.settlement_date_tolerance_bd:
            same_month = month_of(expected) == month_of(credited)
            subtype = (
                BreakSubtype.SETTLEMENT_LAG_T_PLUS_2
                if same_month
                else BreakSubtype.SETTLEMENT_LAG_CROSS_MONTH
            )
            yield _finding("C3", subtype, days=days)

    def _fx_spread(self, line: BankLine) -> Iterator[OracleFinding]:
        original = line.original
        if original is None:  # an INR batch: the contract ties the two together
            return
        quote = self._reference.fx.valid_at(original.currency, line.value_date)
        at_mid = original.amount * quote.rate
        if abs(line.amount - at_mid) * _BPS_PER_UNIT > self._tolerances.fx_tolerance_bps * at_mid:
            delta = line.amount - round_to_minor(at_mid, HOME_CURRENCY)
            yield _finding("C4", BreakSubtype.FX_SPREAD_BEYOND_TOLERANCE, delta, HOME_CURRENCY)

    # ------------------------------------------------- C5 and E: credits and refunds

    def _shortfalls(self) -> dict[str, Decimal]:
        """C5: batch id to received - Σnet, where that is beyond the tolerance."""
        tolerance = self._tolerances.amount_tolerance_minor_units
        shortfalls: dict[str, Decimal] = {}
        for batch_id, batch in self._index.batches.items():
            line = self._primary_line(batch)
            if line is not None:
                received = line.amount if line.original is None else line.original.amount
                if _differs(received, batch.net, tolerance, batch.currency):
                    shortfalls[batch_id] = received - batch.net
        return shortfalls

    def _unbatched_refunds(self) -> list[GatewayRow]:
        return [row for row in self._index.rows.values() if row.settlement is None]

    def _attribution(self, shortfalls: Mapping[str, Decimal]) -> dict[str, str]:
        """Pair a shortfall with a refund when neither has another candidate."""
        refunds: dict[tuple[str, str, Decimal], list[str]] = {}
        for row in self._unbatched_refunds():
            key = (row.merchant_id, row.currency, row.gross)
            refunds.setdefault(key, []).append(row.gateway_txn_id)
        wanted = {
            batch_id: (batch.merchant_id, batch.currency, shortfalls[batch_id])
            for batch_id, batch in self._index.batches.items()
            if batch_id in shortfalls
        }
        demand = Counter(wanted.values())
        return {
            batch_id: refunds[key][0]
            for batch_id, key in wanted.items()
            if len(refunds.get(key, [])) == 1 and demand[key] == 1
        }

    def _short_credits(
        self, shortfalls: Mapping[str, Decimal], attributed: Mapping[str, str]
    ) -> Iterator[Detected]:
        for batch_id, delta in shortfalls.items():
            subtype = (
                BreakSubtype.PARTIAL_REFUND_NETTED
                if batch_id in attributed
                else BreakSubtype.UNEXPLAINED_AMOUNT_DELTA
            )
            currency = self._index.batches[batch_id].currency
            finding = _finding("C5", subtype, delta, currency)
            yield Detected(KeyKind.BATCH, batch_id, finding)

    def _unattributed_refunds(self, attributed: set[str]) -> Iterator[Detected]:
        for row in self._unbatched_refunds():
            if row.gateway_txn_id not in attributed:
                finding = _unexplained("E1", row.gross, row.currency)
                yield Detected(KeyKind.TXN, row.gateway_txn_id, finding)

    # ------------------------------------------------ D: batch and settlement journal

    def _settlement_leg(self, batch: Batch) -> Iterator[OracleFinding]:
        journals = self._index.settlement_journals.get(batch.batch_id, [])
        if not journals:
            yield _finding("D1", BreakSubtype.MISSING_GL_LEG, -batch.net, batch.currency)
            return
        primary, *duplicates = journals
        if duplicates:
            extra = sum((journal.bank_amount for journal in duplicates), _ZERO)
            yield _finding("D2", BreakSubtype.DUPLICATE_GL_POSTING, extra, HOME_CURRENCY)
        yield from self._fx_snapshot(primary, batch)
        if not self._settled_as_expected(primary, batch):
            yield _unexplained("D4")

    def _fx_snapshot(self, journal: SettlementJournal, batch: Batch) -> Iterator[OracleFinding]:
        if batch.currency == HOME_CURRENCY or journal.currency != batch.currency:
            return
        valid = self._reference.fx.valid_at(batch.currency, journal.posting_date)
        used = journal.mdr.quote.snapshot_id
        if used != valid.snapshot_id:
            delta = sum(
                (
                    line.functional_amount - round_to_minor(line.amount * valid.rate, HOME_CURRENCY)
                    for line in (journal.mdr, journal.gst)
                ),
                _ZERO,
            )
            subtype = BreakSubtype.FX_SNAPSHOT_MISMATCH
            yield _finding("D3", subtype, delta, HOME_CURRENCY, snapshot_id=used)

    def _settled_as_expected(self, journal: SettlementJournal, batch: Batch) -> bool:
        """D4: the expected settlement journal, except for the snapshot that D3 judges."""
        bank = self._reference.merchants[batch.merchant_id].bank
        residual = _INR_RESIDUAL if batch.currency == HOME_CURRENCY else _FOREIGN_RESIDUAL
        functional_gross = sum(
            (
                round_to_minor(
                    row.gross * self._reference.fx.valid_at(row.currency, row.business_date).rate,
                    HOME_CURRENCY,
                )
                for row in batch.rows
            ),
            _ZERO,
        )
        amounts = (
            (journal.mdr.amount, batch.mdr, batch.currency),
            (journal.gst.amount, batch.gst, batch.currency),
            (journal.clearing_amount, -batch.gross, batch.currency),
            (journal.clearing_functional_amount, -functional_gross, HOME_CURRENCY),
        )
        tolerance = self._tolerances.amount_tolerance_minor_units
        return (
            self._follows_the_credit(journal, self._primary_line(batch))
            and journal.bank_account_code == self._reference.accounts[bank].gl_account_code
            and journal.currency == batch.currency
            and not any(
                _differs(posted, due, tolerance, currency) for posted, due, currency in amounts
            )
            and journal.mdr.quote == journal.gst.quote
            and self._converted_at_its_snapshot(journal.mdr, journal.currency)
            and self._converted_at_its_snapshot(journal.gst, journal.currency)
            and journal.residual_account_code in (None, residual)
        )

    def _follows_the_credit(self, journal: SettlementJournal, line: BankLine | None) -> bool:
        tolerance = self._tolerances.amount_tolerance_minor_units
        return line is None or (
            journal.posting_date == line.value_date
            and not _differs(journal.bank_amount, line.amount, tolerance, HOME_CURRENCY)
        )

    def _converted_at_its_snapshot(self, line: FeeLine, currency: str) -> bool:
        """The rate is the named snapshot's (INR: 1, no snapshot), and was applied."""
        quote = line.quote
        return (
            (quote.snapshot_id is None) == (currency == HOME_CURRENCY)
            and quote == self._reference.fx.named(quote.snapshot_id)
            and line.functional_amount == round_to_minor(line.amount * quote.rate, HOME_CURRENCY)
        )

    # ------------------------------------------- A5, C6 and D5: keys of no gateway row

    def _orphans(self) -> Iterator[Detected]:
        index = self._index
        for txn_id, txn_journals in index.txn_journals.items():
            if txn_id not in index.rows:
                total = sum((journal.amount for journal in txn_journals), _ZERO)
                currencies = {journal.currency for journal in txn_journals}
                mixed = len(currencies) > 1
                finding = _unexplained("A5") if mixed else _unexplained("A5", total, *currencies)
                yield Detected(KeyKind.TXN, txn_id, finding)
        for batch_id, lines in index.bank_lines.items():
            if batch_id not in index.batches:
                total = sum((line.amount for line in lines), _ZERO)
                yield Detected(KeyKind.BATCH, batch_id, _unexplained("C6", total, HOME_CURRENCY))
        for batch_id, journals in index.settlement_journals.items():
            if batch_id not in index.batches:
                total = sum((journal.bank_amount for journal in journals), _ZERO)
                yield Detected(KeyKind.BATCH, batch_id, _unexplained("D5", total, HOME_CURRENCY))
