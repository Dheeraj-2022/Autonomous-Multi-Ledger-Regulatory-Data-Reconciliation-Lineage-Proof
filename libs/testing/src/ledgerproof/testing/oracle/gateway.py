"""Reads ``ledgers/gateway/`` and checks the gateway rules of ADR-0002 section 2."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path
from typing import Final

from ledgerproof.testing.oracle.fields import (
    BATCH_ID,
    CURRENCIES,
    MERCHANT_ID,
    ORDER_ID,
    PAYMENT_METHODS,
    TXN_ID,
    Ascending,
    Fields,
    names_in,
    read_csv,
)
from ledgerproof.testing.oracle.records import (
    BusinessCalendar,
    ContractViolationError,
    GatewayRow,
    Merchant,
    Reference,
    Settlement,
    TxnType,
)

__all__ = ["read_gateway"]

_DIRECTORY: Final = "ledgers/gateway"
_FILE_NAME: Final = re.compile(r"gateway_txns_([0-9]{4}-[0-9]{2}-[0-9]{2})\.csv")
_TIMESTAMP: Final = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_IST: Final = timezone(timedelta(hours=5, minutes=30))
_COLUMNS: Final = (
    "gateway_txn_id",
    "merchant_id",
    "merchant_name",
    "order_id",
    "txn_type",
    "original_txn_id",
    "payment_method",
    "txn_time_utc",
    "business_date",
    "currency",
    "gross_amount",
    "mdr_rate_bps",
    "mdr_fee",
    "gst_on_mdr",
    "net_amount",
    "settlement_batch_id",
    "expected_settlement_date",
)


def read_gateway(root: Path, reference: Reference) -> tuple[GatewayRow, ...]:
    rows: dict[str, GatewayRow] = {}
    for day in _period(root, reference.calendar):
        order = Ascending()
        for record in read_csv(root, _file_of(day), _COLUMNS):
            row = _row(record, reference)
            order.follow(record, (row.txn_time_utc.isoformat(), row.gateway_txn_id))
            record.require(row.business_date == day, "business_date is not the file's date")
            record.require(row.gateway_txn_id not in rows, "gateway_txn_id repeats")
            rows[row.gateway_txn_id] = row
    _check_refunds(rows)
    _check_batches(rows.values())
    return tuple(rows.values())


def _file_of(day: date) -> str:
    return f"{_DIRECTORY}/gateway_txns_{day.isoformat()}.csv"


def _violation(row: GatewayRow, rule: str) -> ContractViolationError:
    return ContractViolationError(_file_of(row.business_date), row.gateway_txn_id, rule)


def _period(root: Path, calendar: BusinessCalendar) -> list[date]:
    """The days of the gateway files: no gap, from the period's first day."""
    days: list[date] = []
    for name in sorted(names_in(root, _DIRECTORY)):
        match = _FILE_NAME.fullmatch(name)
        try:
            days.append(date.fromisoformat(match.group(1) if match else ""))
        except ValueError as exc:
            rule = "is not named gateway_txns_YYYY-MM-DD.csv"
            raise ContractViolationError(f"{_DIRECTORY}/{name}", "file", rule) from exc
    due = calendar.window_start
    if not days:
        raise ContractViolationError(_file_of(due), "file", "is missing: the period has no day")
    for day in days:
        if day != due:
            rule = "is missing or not the calendar's 15th day: the period has no gap"
            raise ContractViolationError(_file_of(min(day, due)), "file", rule)
        if day > calendar.window_end:
            raise ContractViolationError(_file_of(day), "file", "is past the statement window")
        due = day + timedelta(days=1)
    return days


def _row(record: Fields, reference: Reference) -> GatewayRow:
    merchant = reference.merchants.get(record.id("merchant_id", MERCHANT_ID))
    if merchant is None:
        raise record.violation("merchant_id is not in merchants.csv")
    record.require(
        record.text("merchant_name") == merchant.name, "merchant_name differs from merchants.csv"
    )
    time, ist_date = _time(record)
    day = record.day("business_date")
    record.require(day == ist_date, "business_date is not the IST date of txn_time_utc")
    currency = record.one_of("currency", CURRENCIES)
    row = GatewayRow(
        gateway_txn_id=record.id("gateway_txn_id", TXN_ID),
        merchant_id=merchant.merchant_id,
        order_id=record.id("order_id", ORDER_ID),
        txn_type=TxnType(record.one_of("txn_type", tuple(TxnType))),
        original_txn_id=(
            None if record.is_empty("original_txn_id") else record.id("original_txn_id", TXN_ID)
        ),
        payment_method=record.one_of("payment_method", PAYMENT_METHODS),
        txn_time_utc=time,
        business_date=day,
        currency=currency,
        gross=record.amount("gross_amount", currency),
        mdr_rate_bps=record.integer("mdr_rate_bps"),
        mdr=record.amount("mdr_fee", currency),
        gst=record.amount("gst_on_mdr", currency),
        net=record.amount("net_amount", currency),
        settlement=_settlement(record, merchant, day, reference.calendar),
    )
    _check_type(record, row)
    _check_lookups(record, row, reference)
    return row


def _time(record: Fields) -> tuple[datetime, date]:
    """``txn_time_utc`` and its IST calendar date."""
    text = record.text("txn_time_utc")
    try:
        if _TIMESTAMP.fullmatch(text) is None:
            raise ValueError
        time = datetime.fromisoformat(text).replace(tzinfo=UTC)
        return time, time.astimezone(_IST).date()
    except (ValueError, OverflowError):
        rule = f"txn_time_utc {text!r} is not a YYYY-MM-DDTHH:MM:SSZ time"
        raise record.violation(rule) from None


def _settlement(
    record: Fields, merchant: Merchant, business_date: date, calendar: BusinessCalendar
) -> Settlement | None:
    without_batch = record.is_empty("settlement_batch_id")
    record.require(
        without_batch == record.is_empty("expected_settlement_date"),
        "has only one of settlement_batch_id and expected_settlement_date",
    )
    if without_batch:
        return None
    expected = record.day("expected_settlement_date")
    cycle = merchant.settlement_cycle_bd
    try:
        promised = calendar.add(business_date, cycle)
    except LookupError as exc:
        raise record.violation(str(exc)) from exc
    record.require(
        expected == promised,
        f"expected_settlement_date is not business_date + {cycle} business days ({promised})",
    )
    return Settlement(record.id("settlement_batch_id", BATCH_ID), expected)


def _check_type(record: Fields, row: GatewayRow) -> None:
    if row.txn_type is TxnType.SALE:
        record.require(row.gross > 0, "a SALE's gross_amount is not positive")
        record.require(row.original_txn_id is None, "a SALE has an original_txn_id")
        record.require(row.settlement is not None, "a SALE has no settlement_batch_id")
    else:
        record.require(row.gross < 0, "a REFUND's gross_amount is not negative")
        record.require(row.original_txn_id is not None, "a REFUND has no original_txn_id")


def _check_lookups(record: Fields, row: GatewayRow, reference: Reference) -> None:
    try:
        reference.rate_cards.mdr_bps(row.merchant_id, row.payment_method, row.business_date)
        reference.fx.valid_at(row.currency, row.business_date)
    except LookupError as exc:
        raise record.violation(str(exc)) from exc


def _check_refunds(rows: dict[str, GatewayRow]) -> None:
    """Each refund returns at most one earlier sale. ``rows`` are in time order."""
    sales: dict[str, GatewayRow] = {}
    refunded: set[str] = set()
    for row in rows.values():
        if row.original_txn_id is None:
            sales[row.gateway_txn_id] = row
            continue
        sale = sales.get(row.original_txn_id)
        if sale is None:
            raise _violation(row, f"original_txn_id {row.original_txn_id} is no earlier SALE")
        if (sale.merchant_id, sale.currency) != (row.merchant_id, row.currency):
            raise _violation(row, "refunds a sale of another merchant or currency")
        if sale.order_id != row.order_id:
            raise _violation(row, f"order_id is not that of its sale ({sale.order_id})")
        if sale.gateway_txn_id in refunded:
            raise _violation(row, f"refunds {sale.gateway_txn_id} a second time")
        if sale.gross + row.gross < 0:
            raise _violation(row, f"refunds more than the gross of {sale.gateway_txn_id}")
        refunded.add(sale.gateway_txn_id)


def _check_batches(rows: Iterable[GatewayRow]) -> None:
    first_rows: dict[str, GatewayRow] = {}
    for row in rows:
        if row.settlement is not None:
            batch_id = row.settlement.batch_id
            first = first_rows.setdefault(batch_id, row)
            if _shared_facts(row) != _shared_facts(first):
                rule = (
                    f"disagrees with {first.gateway_txn_id} of batch {batch_id} on merchant, "
                    "currency, payment method, business date or expected settlement date"
                )
                raise _violation(row, rule)


def _shared_facts(row: GatewayRow) -> tuple[object, ...]:
    return (
        row.merchant_id,
        row.currency,
        row.payment_method,
        row.business_date,
        row.settlement,
    )
