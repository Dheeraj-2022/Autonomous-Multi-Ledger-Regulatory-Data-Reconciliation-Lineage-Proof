"""Reads ``ledgers/erp/`` and checks the journal rules of ADR-0002 section 2."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Final

from ledgerproof.testing.oracle.fields import (
    BATCH_ID,
    CURRENCIES,
    JOURNAL_ID,
    TXN_ID,
    Ascending,
    Fields,
    expect_names,
    read_csv,
)
from ledgerproof.testing.oracle.records import (
    HOME_CURRENCY,
    INR_QUOTE,
    ContractViolationError,
    FeeLine,
    Quote,
    Reference,
    SettlementJournal,
    TxnJournal,
    month_of,
)
from ledgerproof.testing.oracle.reference import MID_RATE

__all__ = ["read_journals"]

_DIRECTORY: Final = "ledgers/erp"
_GATEWAY_TXN: Final = "GATEWAY_TXN"
_SETTLEMENT: Final = "SETTLEMENT"
_CLEARING: Final = "1200"
_REVENUE: Final = "4000"
_FEE_ACCOUNTS: Final = ("5100", "1300", _CLEARING)
_RESIDUAL_ACCOUNTS: Final = ("1999", "7100")
_SETTLEMENT_LINES: Final = 4  # without the optional residual
_COLUMNS: Final = (
    "journal_id",
    "line_no",
    "journal_type",
    "posting_date",
    "account_code",
    "account_name",
    "currency",
    "amount",
    "functional_currency",
    "functional_amount",
    "fx_rate",
    "fx_snapshot_id",
    "reference",
    "description",
)


@dataclass(frozen=True, slots=True)
class _Line:
    account_code: str
    currency: str
    amount: Decimal
    functional_amount: Decimal
    quote: Quote | None
    """None when ``fx_rate`` is empty."""


@dataclass(frozen=True, slots=True)
class _Journal:
    """A journal as filed: one header, and its lines in ``line_no`` order."""

    journal_id: str
    journal_type: str
    posting_date: date
    reference: str
    lines: list[_Line]

    def require(self, condition: bool, rule: str) -> None:
        if not condition:
            raise ContractViolationError(
                _file_of(month_of(self.posting_date)), self.journal_id, rule
            )


def read_journals(
    root: Path, reference: Reference
) -> tuple[tuple[TxnJournal, ...], tuple[SettlementJournal, ...]]:
    txn_journals: list[TxnJournal] = []
    settlement_journals: list[SettlementJournal] = []
    bank_codes = {account.gl_account_code for account in reference.accounts.values()}
    for journal in _read_lines(root, reference):
        balance = sum((line.functional_amount for line in journal.lines), Decimal(0))
        journal.require(balance == 0, f"does not balance: functional amounts sum to {balance}")
        if journal.journal_type == _GATEWAY_TXN:
            txn_journals.append(_txn_journal(journal))
        else:
            settlement_journals.append(_settlement_journal(journal, bank_codes, reference))
    return tuple(txn_journals), tuple(settlement_journals)


def _file_of(month: str) -> str:
    return f"{_DIRECTORY}/gl_journal_lines_{month}.csv"


def _read_lines(root: Path, reference: Reference) -> list[_Journal]:
    months = reference.calendar.window_months
    expect_names(root, _DIRECTORY, [f"gl_journal_lines_{month}.csv" for month in months])
    journals: dict[str, _Journal] = {}
    for month in months:
        order = Ascending()
        for record in read_csv(root, _file_of(month), _COLUMNS):
            _add_line(record, journals, reference, month, order)
    return list(journals.values())


def _add_line(
    record: Fields,
    journals: dict[str, _Journal],
    reference: Reference,
    month: str,
    order: Ascending,
) -> None:
    journal_id = record.id("journal_id", JOURNAL_ID)
    line_no = record.integer("line_no")
    posting_date = record.day("posting_date")
    journal_type = record.one_of("journal_type", (_GATEWAY_TXN, _SETTLEMENT))
    ledger_ref = record.id("reference", TXN_ID if journal_type == _GATEWAY_TXN else BATCH_ID)
    order.follow(record, (posting_date.isoformat(), journal_id, f"{line_no:010d}"))
    record.require(month_of(posting_date) == month, "posting_date is not in the file's month")
    calendar = reference.calendar
    record.require(
        calendar.window_start <= posting_date <= calendar.window_end,
        "posting_date is outside the statement window",
    )
    journal = journals.setdefault(
        journal_id, _Journal(journal_id, journal_type, posting_date, ledger_ref, [])
    )
    record.require(
        (journal.journal_type, journal.posting_date, journal.reference)
        == (journal_type, posting_date, ledger_ref),
        "disagrees with its journal on journal_type, posting_date or reference",
    )
    record.require(line_no == len(journal.lines) + 1, f"line_no {line_no} repeats or leaves a gap")
    journal.lines.append(_line(record, reference))


def _line(record: Fields, reference: Reference) -> _Line:
    code = record.text("account_code")
    record.require(code in reference.chart, "account_code is not in chart_of_accounts.csv")
    record.require(
        record.text("account_name") == reference.chart[code],
        "account_name differs from chart_of_accounts.csv",
    )
    record.one_of("functional_currency", (HOME_CURRENCY,))
    currency = record.one_of("currency", CURRENCIES)
    return _Line(
        code,
        currency,
        record.amount("amount", currency),
        record.amount("functional_amount", HOME_CURRENCY),
        _quote(record, currency, reference),
    )


def _quote(record: Fields, currency: str, reference: Reference) -> Quote | None:
    snapshot_id = None if record.is_empty("fx_snapshot_id") else record.text("fx_snapshot_id")
    if snapshot_id is not None:
        record.require(snapshot_id in reference.fx, "fx_snapshot_id is not in fx_snapshots.csv")
    if record.is_empty("fx_rate"):
        record.require(snapshot_id is None, "has an fx_snapshot_id but no fx_rate")
        return None
    if currency != HOME_CURRENCY:
        record.require(snapshot_id is not None, f"a {currency} rate has no fx_snapshot_id")
    return Quote(record.rate("fx_rate", MID_RATE), snapshot_id)


def _txn_journal(journal: _Journal) -> TxnJournal:
    accounts = [line.account_code for line in journal.lines]
    journal.require(accounts == [_CLEARING, _REVENUE], "is not two lines, 1200 then 4000")
    clearing, revenue = journal.lines
    journal.require(clearing.amount == -revenue.amount, "its two amounts are not opposite")
    journal.require(
        (clearing.currency, clearing.quote) == (revenue.currency, revenue.quote),
        "its lines differ in currency, fx_rate or fx_snapshot_id",
    )
    return TxnJournal(
        journal.journal_id,
        journal.posting_date,
        journal.reference,
        clearing.currency,
        clearing.amount,
        clearing.functional_amount,
        _required_quote(journal, clearing),
    )


def _settlement_journal(
    journal: _Journal, bank_codes: set[str], reference: Reference
) -> SettlementJournal:
    accounts = tuple(line.account_code for line in journal.lines)
    residuals = journal.lines[_SETTLEMENT_LINES:]
    journal.require(
        accounts[:1] != ()
        and accounts[0] in bank_codes
        and accounts[1:_SETTLEMENT_LINES] == _FEE_ACCOUNTS
        and len(residuals) <= 1
        and all(line.account_code in _RESIDUAL_ACCOUNTS for line in residuals),
        "its lines are not a bank account, 5100, 1300, 1200 and an optional 1999 or 7100",
    )
    bank, mdr, gst, clearing = journal.lines[:_SETTLEMENT_LINES]
    for line in (bank, *residuals):
        journal.require(
            line.currency == HOME_CURRENCY
            and line.quote == INR_QUOTE
            and line.functional_amount == line.amount,
            f"its {line.account_code} line is not INR at 1.000000 without a snapshot",
        )
    journal.require(all(line.amount != 0 for line in residuals), "its residual line is 0.00")
    journal.require(
        mdr.currency == gst.currency == clearing.currency,
        "its 5100, 1300 and 1200 lines are not in one currency",
    )
    journal.require(clearing.quote is None, "its 1200 line has an fx_rate or fx_snapshot_id")
    try:
        reference.fx.valid_at(mdr.currency, journal.posting_date)
    except LookupError as exc:
        raise ContractViolationError(
            _file_of(month_of(journal.posting_date)), journal.journal_id, str(exc)
        ) from exc
    return SettlementJournal(
        journal_id=journal.journal_id,
        posting_date=journal.posting_date,
        reference=journal.reference,
        bank_account_code=bank.account_code,
        bank_amount=bank.amount,
        currency=mdr.currency,
        mdr=FeeLine(mdr.amount, mdr.functional_amount, _required_quote(journal, mdr)),
        gst=FeeLine(gst.amount, gst.functional_amount, _required_quote(journal, gst)),
        clearing_amount=clearing.amount,
        clearing_functional_amount=clearing.functional_amount,
        residual_account_code=residuals[0].account_code if residuals else None,
    )


def _required_quote(journal: _Journal, line: _Line) -> Quote:
    if line.quote is None:
        file = _file_of(month_of(journal.posting_date))
        rule = f"its {line.account_code} line has no fx_rate"
        raise ContractViolationError(file, journal.journal_id, rule)
    return line.quote
