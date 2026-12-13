"""Records of the three ledgers, as written to disk (docs/contracts/ledger-files.v1.md)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, TypeAlias

from ledgerproof.core.money import Money

TxnType: TypeAlias = Literal["SALE", "REFUND"]  # noqa: UP040 -- ADR-0001 addendum 2
JournalType: TypeAlias = Literal["GATEWAY_TXN", "SETTLEMENT"]  # noqa: UP040


class GenerationError(RuntimeError):
    """The configuration produced data that would break the ledger contract."""


@dataclass(frozen=True, slots=True)
class GatewayTxn:
    """One gateway row. Money fields are in the batch currency."""

    gateway_txn_id: str
    merchant_id: str
    merchant_name: str
    order_id: str
    txn_type: TxnType
    original_txn_id: str | None
    payment_method: str
    txn_time_utc: datetime
    business_date: date
    gross: Money
    mdr_rate_bps: int
    mdr_fee: Money
    gst_on_mdr: Money
    net: Money
    settlement_batch_id: str | None
    expected_settlement_date: date | None


@dataclass(frozen=True, slots=True)
class BatchTotals:
    """Sums over a batch's gateway rows; ``functional`` sums their txn journals (INR)."""

    batch_id: str
    gross: Money
    mdr: Money
    gst: Money
    net: Money
    functional: Money


@dataclass(frozen=True, slots=True)
class Settlement:
    """The bank credit for one batch, before it gets a bank reference."""

    batch_id: str
    merchant_id: str
    bank: str
    value_date: date
    amount: Money  # INR credited
    orig: Money | None  # batch net in the batch currency (foreign batches only)
    rate_applied: Decimal | None  # INR per unit, as applied by the bank


@dataclass(frozen=True, slots=True)
class BankLine:
    bank_ref: str
    account_id: str
    bank: str
    value_date: date
    amount: Money
    batch_id: str
    merchant_id: str
    orig: Money | None
    rate_applied: Decimal | None


@dataclass(frozen=True, slots=True)
class GlLine:
    journal_id: str
    line_no: int
    journal_type: JournalType
    posting_date: date
    account_code: str
    account_name: str
    amount: Money  # signed: + debit, - credit
    functional: Money  # INR, signed like amount
    fx_rate: Decimal | None
    fx_snapshot_id: str | None
    reference: str
    description: str
