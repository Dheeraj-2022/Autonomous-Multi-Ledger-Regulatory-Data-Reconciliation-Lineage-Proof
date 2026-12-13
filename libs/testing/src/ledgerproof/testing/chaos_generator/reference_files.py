"""``reference/*.csv`` (contract section 3): the structured data a reconciler may use."""

from __future__ import annotations

import csv
from collections.abc import Iterable, Sequence
from datetime import timedelta
from pathlib import Path

from ledgerproof.testing.chaos_generator import fmt
from ledgerproof.testing.chaos_generator.reference import FX_PLACES, ReferenceData

_SATURDAY = 5


def _write(path: Path, columns: Sequence[str], rows: Iterable[Sequence[str]]) -> None:
    with path.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(columns)
        writer.writerows(rows)


def write_reference(ref: ReferenceData, directory: Path) -> None:
    cal = ref.calendar
    _write(
        directory / "merchants.csv",
        ("merchant_id", "merchant_name", "bank", "settlement_cycle_bd"),
        (
            (m.merchant_id, m.merchant_name, m.bank, str(m.settlement_cycle_bd))
            for m in sorted(ref.merchants, key=lambda m: m.merchant_id)
        ),
    )
    _write(
        directory / "rate_cards.csv",
        ("merchant_id", "payment_method", "effective_from", "mdr_bps"),
        (
            (e.merchant_id, e.payment_method, e.effective_from.isoformat(), str(e.mdr_bps))
            for e in sorted(
                ref.rate_card.entries,
                key=lambda e: (e.merchant_id, e.payment_method, e.effective_from),
            )
        ),
    )
    _write(
        directory / "fx_snapshots.csv",
        ("snapshot_id", "currency", "valid_date", "mid_rate"),
        (
            (s.snapshot_id, s.currency, s.valid_date.isoformat(), fmt.fixed(s.mid_rate, FX_PLACES))
            for s in sorted(ref.fx.snapshots, key=lambda s: (s.currency, s.valid_date))
        ),
    )
    days = [cal.first + timedelta(days=i) for i in range((cal.last - cal.first).days + 1)]

    def day_type(index: int) -> str:
        day = days[index]
        if day.weekday() >= _SATURDAY:
            return "WEEKEND"
        return "HOLIDAY" if day in cal.holidays else "BUSINESS"

    _write(
        directory / "business_calendar.csv",
        ("date", "is_business_day", "day_type"),
        (
            (day.isoformat(), "true" if cal.is_business_day(day) else "false", day_type(i))
            for i, day in enumerate(days)
        ),
    )
    _write(
        directory / "bank_accounts.csv",
        ("account_id", "bank", "bank_name", "currency", "gl_account_code", "opening_balance"),
        (
            (
                a.account_id,
                a.bank,
                a.bank_name,
                a.currency.code,
                a.gl_account_code,
                fmt.amount(a.opening_balance),
            )
            for a in sorted(ref.bank_accounts, key=lambda a: a.account_id)
        ),
    )
    _write(
        directory / "chart_of_accounts.csv",
        ("account_code", "account_name", "account_type"),
        (
            (a.account_code, a.account_name, a.account_type)
            for a in sorted(ref.chart_of_accounts, key=lambda a: a.account_code)
        ),
    )
