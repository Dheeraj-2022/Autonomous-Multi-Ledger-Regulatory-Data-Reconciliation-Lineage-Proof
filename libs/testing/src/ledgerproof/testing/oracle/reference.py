"""Reads ``reference/*.csv`` and ``run/tolerances.config.yaml`` (ADR-0002 section 2)."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from pathlib import Path
from typing import Final

import yaml
from jsonschema import Draft202012Validator

from ledgerproof.testing.oracle.fields import (
    CURRENCIES,
    MERCHANT_ID,
    PAYMENT_METHODS,
    Ascending,
    expect_names,
    read_csv,
    read_text,
)
from ledgerproof.testing.oracle.records import (
    FOREIGN_CURRENCIES,
    HOME_CURRENCY,
    Bank,
    BankAccount,
    BusinessCalendar,
    ContractViolationError,
    FxSnapshot,
    FxTable,
    Merchant,
    RateCardEntry,
    RateCards,
    Reference,
    Tolerances,
)

__all__ = ["MID_RATE", "TOLERANCES_SCHEMA", "read_reference", "read_tolerances"]

MID_RATE: Final = re.compile(r"-?[0-9]{1,28}\.[0-9]{6}")

_MERCHANTS: Final = "reference/merchants.csv"
_RATE_CARDS: Final = "reference/rate_cards.csv"
_FX: Final = "reference/fx_snapshots.csv"
_CALENDAR: Final = "reference/business_calendar.csv"
_ACCOUNTS: Final = "reference/bank_accounts.csv"
_CHART: Final = "reference/chart_of_accounts.csv"
_TOLERANCES: Final = "run/tolerances.config.yaml"

_SATURDAY: Final = 5
# 14 days before the period, at least one day of period, one day after the window.
_SHORTEST_CALENDAR: Final = 16

_COUNT: Final[Mapping[str, object]] = {"type": "integer", "minimum": 0}
_COUNTS: Final = (
    "fx_tolerance_bps",
    "amount_tolerance_minor_units",
    "settlement_date_tolerance_bd",
    "gst_rounding_band_minor_units",
    "fee_tolerance_minor_units",
)
TOLERANCES_SCHEMA: Final[Mapping[str, object]] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["config_id", "version", *_COUNTS],
    "properties": {
        "config_id": {"type": "string", "pattern": "^[a-z][a-z0-9_.-]*$"},
        "version": {"type": "integer", "minimum": 1},
        **dict.fromkeys(_COUNTS, _COUNT),
    },
}
"""``config/schemas/tolerances.v1.schema.json`` without its titles; a test pins the two."""


def read_tolerances(root: Path) -> Tolerances:
    text = read_text(root, _TOLERANCES)
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ContractViolationError(_TOLERANCES, "file", "is not valid YAML") from exc
    for error in Draft202012Validator(TOLERANCES_SCHEMA).iter_errors(data):
        raise ContractViolationError(_TOLERANCES, error.json_path, error.message)
    # JSON Schema counts 25.0 as an integer, so int() is exact here.
    return Tolerances(
        config_id=data["config_id"],
        version=int(data["version"]),
        **{name: int(data[name]) for name in _COUNTS},
    )


def read_reference(root: Path) -> Reference:
    files = (_MERCHANTS, _RATE_CARDS, _FX, _CALENDAR, _ACCOUNTS, _CHART)
    expect_names(root, "reference", [file.removeprefix("reference/") for file in files])
    calendar = _read_calendar(root)
    return Reference(
        merchants=_read_merchants(root),
        rate_cards=_read_rate_cards(root),
        fx=_read_fx(root, calendar),
        calendar=calendar,
        accounts=_read_accounts(root),
        chart=_read_chart(root),
    )


def _read_calendar(root: Path) -> BusinessCalendar:
    days: list[date] = []
    business_days: list[date] = []
    for record in read_csv(root, _CALENDAR, ("date", "is_business_day", "day_type")):
        day = record.day("date")
        if days:
            gap = (day - days[-1]).days
            record.require(gap == 1, f"does not follow {days[-1]} by one day")
        day_type = record.one_of("day_type", ("BUSINESS", "HOLIDAY", "WEEKEND"))
        is_business = record.one_of("is_business_day", ("true", "false")) == "true"
        record.require(
            (day_type == "WEEKEND") == (day.weekday() >= _SATURDAY),
            f"day_type {day_type} contradicts the weekday",
        )
        record.require(
            is_business == (day_type == "BUSINESS"), "is_business_day contradicts day_type"
        )
        days.append(day)
        if is_business:
            business_days.append(day)
    if len(days) < _SHORTEST_CALENDAR:
        rule = f"covers {len(days)} days, too few for a period and a statement window"
        raise ContractViolationError(_CALENDAR, "file", rule)
    return BusinessCalendar(days[0], days[-1], tuple(business_days))


def _read_merchants(root: Path) -> dict[str, Merchant]:
    merchants: dict[str, Merchant] = {}
    order = Ascending()
    columns = ("merchant_id", "merchant_name", "bank", "settlement_cycle_bd")
    for record in read_csv(root, _MERCHANTS, columns):
        merchant_id = record.id("merchant_id", MERCHANT_ID)
        order.follow(record, (merchant_id,))
        cycle = record.integer("settlement_cycle_bd")
        record.require(cycle >= 1, "settlement_cycle_bd is not at least 1")
        merchants[merchant_id] = Merchant(
            merchant_id,
            record.text("merchant_name"),
            Bank(record.one_of("bank", tuple(Bank))),
            cycle,
        )
    return merchants


def _read_rate_cards(root: Path) -> RateCards:
    entries: list[RateCardEntry] = []
    order = Ascending()
    columns = ("merchant_id", "payment_method", "effective_from", "mdr_bps")
    for record in read_csv(root, _RATE_CARDS, columns):
        entry = RateCardEntry(
            record.id("merchant_id", MERCHANT_ID),
            record.one_of("payment_method", PAYMENT_METHODS),
            record.day("effective_from"),
            record.integer("mdr_bps"),
        )
        order.follow(
            record, (entry.merchant_id, entry.payment_method, entry.effective_from.isoformat())
        )
        record.require(entry.mdr_bps >= 0, "mdr_bps is negative")
        entries.append(entry)
    return RateCards(tuple(entries))


def _read_fx(root: Path, calendar: BusinessCalendar) -> FxTable:
    snapshots: list[FxSnapshot] = []
    days: dict[str, list[date]] = {currency: [] for currency in FOREIGN_CURRENCIES}
    order = Ascending()
    for record in read_csv(root, _FX, ("snapshot_id", "currency", "valid_date", "mid_rate")):
        currency = record.one_of("currency", FOREIGN_CURRENCIES)
        day = record.day("valid_date")
        order.follow(record, (currency, day.isoformat()))
        snapshot_id = record.text("snapshot_id")
        expected = f"FXS-{day.isoformat().replace('-', '')}-{currency}"
        record.require(snapshot_id == expected, f"snapshot_id is not {expected}")
        mid = record.rate("mid_rate", MID_RATE)
        record.require(mid > 0, "mid_rate is not positive")
        snapshots.append(FxSnapshot(snapshot_id, currency, day, mid))
        days[currency].append(day)
    for currency, covered in days.items():
        for day in sorted(set(covered) ^ set(calendar.business_days)):
            problem = "is not a business day" if day in covered else "has no snapshot"
            raise ContractViolationError(_FX, f"{currency} {day}", problem)
    return FxTable(tuple(snapshots))


def _read_accounts(root: Path) -> dict[Bank, BankAccount]:
    accounts: dict[Bank, BankAccount] = {}
    order = Ascending()
    columns = (
        "account_id",
        "bank",
        "bank_name",
        "currency",
        "gl_account_code",
        "opening_balance",
    )
    for record in read_csv(root, _ACCOUNTS, columns):
        account_id = record.text("account_id")
        order.follow(record, (account_id,))
        record.text("bank_name")
        currency = record.one_of("currency", CURRENCIES)
        record.require(currency == HOME_CURRENCY, "a settlement account is not in INR")
        bank = Bank(record.one_of("bank", tuple(Bank)))
        record.require(bank not in accounts, f"is a second account of bank {bank}")
        accounts[bank] = BankAccount(
            account_id,
            bank,
            record.text("gl_account_code"),
            record.amount("opening_balance", HOME_CURRENCY),
        )
    for bank in Bank:
        if bank not in accounts:
            raise ContractViolationError(_ACCOUNTS, str(bank), "has no account")
    return accounts


def _read_chart(root: Path) -> dict[str, str]:
    chart: dict[str, str] = {}
    order = Ascending()
    for record in read_csv(root, _CHART, ("account_code", "account_name", "account_type")):
        code = record.text("account_code")
        order.follow(record, (code,))
        record.one_of("account_type", ("ASSET", "EXPENSE", "INCOME"))
        chart[code] = record.text("account_name")
    return chart
