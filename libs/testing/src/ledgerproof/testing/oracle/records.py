"""Records of one dataset as the oracle's checks see them (ledger-files.v1, ADR-0002).

The readers build these only after the contract has been checked, so facts the contract
guarantees are in the types: a row either has a whole ``Settlement`` or none, a bank line a
whole ``Original`` or none, and a journal is not a list of lines but named amounts.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from ledgerproof.core.currency import get_currency
from ledgerproof.core.money import HALF_EVEN, Money
from ledgerproof.core.taxonomy import BreakCategory, BreakSubtype, KeyKind

__all__ = [
    "FOREIGN_CURRENCIES",
    "HOME_CURRENCY",
    "INR_QUOTE",
    "Bank",
    "BankAccount",
    "BankLine",
    "BusinessCalendar",
    "ContractViolationError",
    "FeeLine",
    "FxSnapshot",
    "FxTable",
    "GatewayRow",
    "Merchant",
    "OracleBreak",
    "OracleDataset",
    "OracleFinding",
    "Original",
    "Quote",
    "RateCardEntry",
    "RateCards",
    "Reference",
    "Settlement",
    "SettlementJournal",
    "Tolerances",
    "TxnJournal",
    "TxnType",
    "month_of",
    "round_to_minor",
]

HOME_CURRENCY: Final = "INR"
FOREIGN_CURRENCIES: Final = ("AED", "EUR", "USD")
_LEAD_DAYS: Final = 14  # the period starts this many days after the calendar's first day


class ContractViolationError(ValueError):
    """The dataset breaks ``ledger-files.v1`` (ADR-0002 section 2); it is not classified."""

    def __init__(self, file: str, record: str, rule: str) -> None:
        super().__init__(f"{file}: {record}: {rule}")
        self.file = file
        self.record = record
        self.rule = rule


def round_to_minor(amount: Decimal, currency: str) -> Decimal:
    """*rhe(x, c)* of ADR-0002 section 3: half-even at the currency's minor units."""
    return Money(amount, get_currency(currency)).rounded(HALF_EVEN).amount


def month_of(day: date) -> str:
    return day.isoformat()[:7]


# ---------------------------------------------------------------------- reference data


class Bank(StrEnum):
    A_MT940 = "A_MT940"
    B_CSV = "B_CSV"


@dataclass(frozen=True, slots=True)
class Merchant:
    merchant_id: str
    name: str
    bank: Bank
    settlement_cycle_bd: int


@dataclass(frozen=True, slots=True)
class BankAccount:
    account_id: str
    bank: Bank
    gl_account_code: str
    opening_balance: Decimal


@dataclass(frozen=True, slots=True)
class FxSnapshot:
    snapshot_id: str
    currency: str
    valid_date: date
    mid_rate: Decimal


@dataclass(frozen=True, slots=True)
class Quote:
    """A rate to INR and the snapshot it comes from (none for INR itself)."""

    rate: Decimal
    snapshot_id: str | None


INR_QUOTE: Final = Quote(Decimal("1.000000"), None)


@dataclass(frozen=True, slots=True)
class FxTable:
    """``fx_snapshots.csv``, in ascending ``valid_date`` order within each currency."""

    snapshots: tuple[FxSnapshot, ...]
    _by_id: dict[str, Quote] = field(init=False, repr=False, compare=False)
    _days: dict[str, list[date]] = field(init=False, repr=False, compare=False)
    _quotes: dict[str, list[Quote]] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        by_id: dict[str, Quote] = {}
        days: dict[str, list[date]] = {}
        quotes: dict[str, list[Quote]] = {}
        for snapshot in self.snapshots:
            quote = Quote(snapshot.mid_rate, snapshot.snapshot_id)
            by_id[snapshot.snapshot_id] = quote
            days.setdefault(snapshot.currency, []).append(snapshot.valid_date)
            quotes.setdefault(snapshot.currency, []).append(quote)
        object.__setattr__(self, "_by_id", by_id)
        object.__setattr__(self, "_days", days)
        object.__setattr__(self, "_quotes", quotes)

    def valid_at(self, currency: str, day: date) -> Quote:
        """The quote valid at ``day``: the latest ``valid_date <= day`` (INR: 1)."""
        if currency == HOME_CURRENCY:
            return INR_QUOTE
        position = bisect_right(self._days.get(currency, []), day)
        if position == 0:
            msg = f"no {currency} FX snapshot on or before {day}"
            raise LookupError(msg)
        return self._quotes[currency][position - 1]

    def named(self, snapshot_id: str | None) -> Quote:
        """The quote a ledger names by id; no id means INR."""
        return INR_QUOTE if snapshot_id is None else self._by_id[snapshot_id]

    def __contains__(self, snapshot_id: str) -> bool:
        return snapshot_id in self._by_id


@dataclass(frozen=True, slots=True)
class RateCardEntry:
    merchant_id: str
    payment_method: str
    effective_from: date
    mdr_bps: int


@dataclass(frozen=True, slots=True)
class RateCards:
    """``rate_cards.csv``, ascending by ``effective_from`` within merchant and method."""

    entries: tuple[RateCardEntry, ...]
    _index: dict[tuple[str, str], tuple[list[date], list[int]]] = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        index: dict[tuple[str, str], tuple[list[date], list[int]]] = {}
        for entry in self.entries:
            days, bps = index.setdefault((entry.merchant_id, entry.payment_method), ([], []))
            days.append(entry.effective_from)
            bps.append(entry.mdr_bps)
        object.__setattr__(self, "_index", index)

    def mdr_bps(self, merchant_id: str, payment_method: str, day: date) -> int:
        days, bps = self._index.get((merchant_id, payment_method), ([], []))
        position = bisect_right(days, day)
        if position == 0:
            msg = f"no rate-card row for {merchant_id} {payment_method} on or before {day}"
            raise LookupError(msg)
        return bps[position - 1]


@dataclass(frozen=True, slots=True)
class BusinessCalendar:
    """``business_calendar.csv``: every day from ``first`` to ``last``, and the windows."""

    first: date
    last: date
    business_days: tuple[date, ...]

    @property
    def window_start(self) -> date:
        """First day of both the period and the statement window."""
        return self.first + timedelta(days=_LEAD_DAYS)

    @property
    def window_end(self) -> date:
        """Last day of the statement window."""
        return self.last - timedelta(days=1)

    @property
    def window_months(self) -> tuple[str, ...]:
        """Every ``YYYY-MM`` the statement window touches, in order."""
        ordinals = range(self.window_start.toordinal(), self.window_end.toordinal() + 1)
        return tuple(sorted({month_of(date.fromordinal(ordinal)) for ordinal in ordinals}))

    def is_business_day(self, day: date) -> bool:
        position = bisect_right(self.business_days, day)
        return position > 0 and self.business_days[position - 1] == day

    def add(self, day: date, count: int) -> date:
        """``day`` + ``count`` (>= 1) business days; LookupError past the calendar."""
        position = bisect_right(self.business_days, day) + count - 1
        if position >= len(self.business_days):
            msg = f"{day} + {count} business days is outside business_calendar.csv"
            raise LookupError(msg)
        return self.business_days[position]

    def business_days_between(self, start: date, end: date) -> int:
        """Business days *d* with start < d <= end; negative when ``end`` < ``start``."""
        return bisect_right(self.business_days, end) - bisect_right(self.business_days, start)


@dataclass(frozen=True, slots=True)
class Reference:
    merchants: Mapping[str, Merchant]
    rate_cards: RateCards
    fx: FxTable
    calendar: BusinessCalendar
    accounts: Mapping[Bank, BankAccount]
    chart: Mapping[str, str] = field(default=MappingProxyType({}))
    """Account code to account name."""


@dataclass(frozen=True, slots=True)
class Tolerances:
    """``run/tolerances.config.yaml`` (ADR-0002 section 4.4)."""

    config_id: str
    version: int
    fx_tolerance_bps: int
    amount_tolerance_minor_units: int
    settlement_date_tolerance_bd: int
    gst_rounding_band_minor_units: int
    fee_tolerance_minor_units: int


# ---------------------------------------------------------------------------- ledgers


class TxnType(StrEnum):
    SALE = "SALE"
    REFUND = "REFUND"


@dataclass(frozen=True, slots=True)
class Settlement:
    batch_id: str
    expected_date: date


@dataclass(frozen=True, slots=True)
class GatewayRow:
    gateway_txn_id: str
    merchant_id: str
    order_id: str
    txn_type: TxnType
    original_txn_id: str | None
    payment_method: str
    txn_time_utc: datetime
    business_date: date
    currency: str
    gross: Decimal
    mdr_rate_bps: int
    mdr: Decimal
    gst: Decimal
    net: Decimal
    settlement: Settlement | None
    """None for an unbatched refund."""


@dataclass(frozen=True, slots=True)
class Original:
    """The batch's own-currency side of a foreign bank credit."""

    currency: str
    amount: Decimal
    rate: Decimal


@dataclass(frozen=True, slots=True)
class BankLine:
    bank_ref: str
    bank: Bank
    value_date: date
    amount: Decimal
    batch_id: str
    merchant_id: str
    original: Original | None


@dataclass(frozen=True, slots=True)
class TxnJournal:
    """A ``GATEWAY_TXN`` journal, read from its ``1200`` line (``4000`` mirrors it)."""

    journal_id: str
    posting_date: date
    reference: str
    currency: str
    amount: Decimal
    functional_amount: Decimal
    quote: Quote

    @property
    def line_count(self) -> int:
        return 2


@dataclass(frozen=True, slots=True)
class FeeLine:
    """The ``5100`` or ``1300`` line of a ``SETTLEMENT`` journal."""

    amount: Decimal
    functional_amount: Decimal
    quote: Quote


@dataclass(frozen=True, slots=True)
class SettlementJournal:
    journal_id: str
    posting_date: date
    reference: str
    bank_account_code: str
    bank_amount: Decimal
    currency: str
    """Of the ``5100``, ``1300`` and ``1200`` lines."""
    mdr: FeeLine
    gst: FeeLine
    clearing_amount: Decimal
    clearing_functional_amount: Decimal
    residual_account_code: str | None

    @property
    def line_count(self) -> int:
        return 4 if self.residual_account_code is None else 5


@dataclass(frozen=True, slots=True)
class OracleDataset:
    tolerances: Tolerances
    reference: Reference
    rows: tuple[GatewayRow, ...]
    bank_lines: tuple[BankLine, ...]
    txn_journals: tuple[TxnJournal, ...]
    settlement_journals: tuple[SettlementJournal, ...]


# ---------------------------------------------------------------------------- results


@dataclass(frozen=True, slots=True)
class OracleFinding:
    check_id: str
    category: BreakCategory
    subtype: BreakSubtype
    delta_amount: Decimal | None
    delta_currency: str | None
    delta_days: int | None
    fx_snapshot_id: str | None


@dataclass(frozen=True, slots=True)
class OracleBreak:
    break_key: str
    key_kind: KeyKind
    category: BreakCategory
    subtype: BreakSubtype
    batch_id: str | None
    valid_date: date
    gateway_txn_ids: tuple[str, ...]
    bank_line_refs: tuple[str, ...]
    gl_line_refs: tuple[str, ...]
    delta_amount: Decimal | None
    delta_currency: str | None
    delta_days: int | None
    fx_snapshot_id: str | None
    contributing_findings: tuple[OracleFinding, ...]
