"""Writes a casebook dataset directory in the ledger-files.v1 formats.

The writer fills only what the contract makes mechanical: file and window coverage, record
order, names looked up from the reference data, MT940 statement frames and running balances.
It refuses a record that no file would hold, so a mistyped date cannot vanish.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Final

from ledgerproof.testing.casebook.records import BankLine, GatewayRow, Journal

__all__ = ["ACCOUNT_A", "ACCOUNT_B", "RATE_CARDS", "Dataset"]

#: merchant -> (name, bank, settlement cycle in business days).
MERCHANTS: Final[Mapping[str, tuple[str, str, int]]] = {
    "MID0001": ("Asha Textiles", "A_MT940", 1),
    "MID0002": ("Bose Books, Kolkata", "B_CSV", 2),  # the comma forces CSV quoting
    "MID0003": ("Chirag Exports", "A_MT940", 2),
    "MID0004": ("Devi Travels", "B_CSV", 1),
}
#: (merchant, method, effective_from, contracted bps).
RATE_CARDS: Final[tuple[tuple[str, str, str, int], ...]] = (
    ("MID0001", "CARD", "2025-04-01", 200),
    ("MID0001", "NETBANKING", "2025-04-01", 90),
    ("MID0002", "NETBANKING", "2025-04-01", 100),
    ("MID0002", "WALLET", "2025-04-01", 160),
    ("MID0003", "CARD", "2025-04-01", 250),
    ("MID0004", "CARD", "2025-04-01", 220),
)
ACCOUNT_A: Final = ("501000111222", "1101", "1000000.00")  # account id, GL code, opening
ACCOUNT_B: Final = ("602000333444", "1102", "250000.00")
CHART: Final[Mapping[str, tuple[str, str]]] = {
    "1101": ("Bank A settlement account", "ASSET"),
    "1102": ("Bank B settlement account", "ASSET"),
    "1200": ("Gateway clearing", "ASSET"),
    "1300": ("GST input credit", "ASSET"),
    "1999": ("Suspense", "ASSET"),
    "4000": ("Sales revenue", "INCOME"),
    "5100": ("MDR expense", "EXPENSE"),
    "7100": ("Realised FX gain/loss", "EXPENSE"),
}
#: Bank holidays: Christmas, and Republic Day (a Monday in 2026).
HOLIDAYS: Final = frozenset({date(2025, 12, 25), date(2026, 1, 26)})
#: Mids of the days a case does not state. No case relies on them (a test checks it).
DEFAULT_MIDS: Final[Mapping[str, str]] = {
    "AED": "20.000000",
    "EUR": "80.000000",
    "USD": "70.000000",
}
#: The defaults of config/recon/tolerances.v1.yaml.
TOLERANCES: Final[Mapping[str, int]] = {
    "fx_tolerance_bps": 25,
    "amount_tolerance_minor_units": 0,
    "settlement_date_tolerance_bd": 0,
    "gst_rounding_band_minor_units": 1,
    "fee_tolerance_minor_units": 0,
}

_DAY: Final = timedelta(days=1)
_SATURDAY: Final = 5


@dataclass(frozen=True, slots=True)
class Dataset:
    """One dataset: the period, the end of the statement window, and the ledgers' records."""

    first_day: str
    last_day: str
    window_end: str
    rows: tuple[GatewayRow, ...]
    bank: tuple[BankLine, ...]
    journals: tuple[Journal, ...]
    #: currency -> {date: mid}: every mid the case relies on.
    mids: Mapping[str, Mapping[str, str]] = field(default_factory=dict)
    rate_cards: tuple[tuple[str, str, str, int], ...] = RATE_CARDS
    #: Overrides of the default tolerances.
    tolerances: Mapping[str, int] = field(default_factory=dict)

    def write(self, root: Path) -> None:
        _Writer(self, root).write()


def _days(first: date, last: date) -> list[date]:
    return [first + _DAY * i for i in range((last - first).days + 1)]


def _day_type(day: date) -> str:
    if day.weekday() >= _SATURDAY:
        return "WEEKEND"
    return "HOLIDAY" if day in HOLIDAYS else "BUSINESS"


def _inside(days: Iterable[str], allowed: Iterable[date], what: str) -> None:
    stray = set(days) - {d.isoformat() for d in allowed}
    if stray:
        msg = f"{what} dated outside the days its files cover: {sorted(stray)}"
        raise ValueError(msg)


class _Writer:
    def __init__(self, data: Dataset, root: Path) -> None:
        self.data = data
        self.root = root
        first, last, end = (
            date.fromisoformat(d) for d in (data.first_day, data.last_day, data.window_end)
        )
        self.period = _days(first, last)
        self.window = _days(first, end)
        self.calendar = _days(first - _DAY * 14, end + _DAY)
        self.months = sorted({d.isoformat()[:7] for d in self.window})

    def write(self) -> None:
        open_days = [d for d in self.calendar if _day_type(d) == "BUSINESS"]
        _inside((r.day for r in self.data.rows), self.period, "gateway row")
        open_window = [d for d in self.window if d in open_days]
        _inside((b.day for b in self.data.bank), open_window, "bank line")
        _inside((j.day for j in self.data.journals), self.window, "journal")
        _inside((d for m in self.data.mids.values() for d in m), open_days, "mid")
        self._reference(open_days)
        self._gateway()
        self._bank_a(open_window)
        self._bank_b()
        self._general_ledger()
        tolerances = {**TOLERANCES, **self.data.tolerances}
        config = ["config_id: casebook.tolerances", "version: 1"]
        config += [f"{key}: {value}" for key, value in tolerances.items()]
        self._save("run/tolerances.config.yaml", "\n".join(config) + "\n")

    def _save(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def _csv(self, name: str, header: str, rows: Iterable[Sequence[str | int]]) -> None:
        out = io.StringIO(newline="")
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(header.split(","))
        writer.writerows(rows)
        self._save(name, out.getvalue())

    # ------------------------------------------------------------ reference

    def _reference(self, open_days: Sequence[date]) -> None:
        self._csv(
            "reference/merchants.csv",
            "merchant_id,merchant_name,bank,settlement_cycle_bd",
            [(mid, *rest) for mid, rest in MERCHANTS.items()],
        )
        self._csv(
            "reference/rate_cards.csv",
            "merchant_id,payment_method,effective_from,mdr_bps",
            self.data.rate_cards,
        )
        snapshots = [
            (
                f"FXS-{day:%Y%m%d}-{currency}",
                currency,
                day.isoformat(),
                self.data.mids.get(currency, {}).get(day.isoformat(), default),
            )
            for currency, default in DEFAULT_MIDS.items()
            for day in open_days
        ]
        self._csv(
            "reference/fx_snapshots.csv", "snapshot_id,currency,valid_date,mid_rate", snapshots
        )
        self._csv(
            "reference/business_calendar.csv",
            "date,is_business_day,day_type",
            [
                (d.isoformat(), "true" if _day_type(d) == "BUSINESS" else "false", _day_type(d))
                for d in self.calendar
            ],
        )
        self._csv(
            "reference/bank_accounts.csv",
            "account_id,bank,bank_name,currency,gl_account_code,opening_balance",
            [
                (ACCOUNT_A[0], "A_MT940", "Bank A", "INR", *ACCOUNT_A[1:]),
                (ACCOUNT_B[0], "B_CSV", "Bank B", "INR", *ACCOUNT_B[1:]),
            ],
        )
        self._csv(
            "reference/chart_of_accounts.csv",
            "account_code,account_name,account_type",
            [(code, *rest) for code, rest in CHART.items()],
        )

    # ------------------------------------------------------------ gateway

    def _gateway(self) -> None:
        for day in self.period:
            rows = [self._gateway_fields(r) for r in self.data.rows if r.day == day.isoformat()]
            self._csv(
                f"ledgers/gateway/gateway_txns_{day}.csv",
                "gateway_txn_id,merchant_id,merchant_name,order_id,txn_type,original_txn_id,"
                "payment_method,txn_time_utc,business_date,currency,gross_amount,mdr_rate_bps,"
                "mdr_fee,gst_on_mdr,net_amount,settlement_batch_id,expected_settlement_date",
                sorted(rows, key=lambda fields: (fields[7], fields[0])),
            )

    @staticmethod
    def _gateway_fields(r: GatewayRow) -> tuple[str, ...]:
        order = r.number if r.refund_of is None else r.refund_of
        return (
            f"GTX{r.number:010d}",
            r.merchant_id,
            MERCHANTS[r.merchant_id][0],
            f"ORD{order:010d}",
            "SALE" if r.refund_of is None else "REFUND",
            "" if r.refund_of is None else f"GTX{r.refund_of:010d}",
            r.method,
            r.at or f"{r.day}T05:{r.number:02d}:00Z",
            r.day,
            r.currency,
            r.gross,
            str(r.bps),
            r.mdr,
            r.gst,
            r.net,
            "" if r.batch is None else f"SB{r.batch:08d}",
            r.due,
        )

    # ------------------------------------------------------------ banks

    def _bank_a(self, open_window: Sequence[date]) -> None:
        account, _, opening = ACCOUNT_A
        balance = Decimal(opening)
        files = dict.fromkeys(self.months, "")
        for number, day in enumerate(open_window, start=1):
            short = f"{day:%y%m%d}"
            text = [
                f":20:STM{day:%Y%m%d}",
                f":25:{account}",
                f":28C:{number}/1",
                f":60F:C{short}INR{_comma(balance)}",
            ]
            for line in self._credits("A", day.isoformat()):
                batch = f"SB{line.batch:08d}"
                amount = Decimal(line.amount)
                balance += amount
                text.append(
                    f":61:{short}{day:%m%d}C{_comma(amount)}NTRF{batch}//BRA{line.number:011d}"
                )
                fx = f"/ORIG/{line.currency} {line.orig}/RATE/{line.rate}" if line.orig else ""
                text.append(f":86:/SETL/{batch}/MID/{line.merchant_id}{fx}")
            text += [f":62F:C{short}INR{_comma(balance)}", "-"]
            files[f"{day:%Y-%m}"] += "".join(f"{item}\r\n" for item in text)
        for month, content in files.items():
            self._save(f"ledgers/bank/bank_a_{account}_{month}.mt940", content)

    def _bank_b(self) -> None:
        account, _, opening = ACCOUNT_B
        balance = Decimal(opening)
        for month in self.months:
            rows: list[tuple[str, ...]] = []
            for line in self._credits("B", month):
                balance += Decimal(line.amount)
                batch = f"SB{line.batch:08d}"
                rows.append(
                    (
                        f"BRB{line.number:011d}",
                        account,
                        line.day,
                        line.day,
                        "CR",
                        "INR",
                        line.amount,
                        batch,
                        line.merchant_id,
                        line.currency,
                        line.orig,
                        line.rate,
                        f"SETTLEMENT {batch} {line.merchant_id}",
                        str(balance),
                    )
                )
            self._csv(
                f"ledgers/bank/bank_b_{account}_{month}.csv",
                "bank_ref,account_id,booking_date,value_date,direction,currency,amount,"
                "settlement_ref,merchant_id,orig_currency,orig_amount,fx_rate_applied,"
                "narrative,running_balance",
                rows,
            )

    def _credits(self, bank: str, dates: str) -> list[BankLine]:
        """The bank's lines whose value date starts with ``dates``, in file order."""
        lines = [b for b in self.data.bank if b.bank == bank and b.day.startswith(dates)]
        return sorted(lines, key=lambda b: (b.day, b.number))

    # ------------------------------------------------------------ general ledger

    def _general_ledger(self) -> None:
        for month in self.months:
            journals = [j for j in self.data.journals if j.day.startswith(month)]
            self._csv(
                f"ledgers/erp/gl_journal_lines_{month}.csv",
                "journal_id,line_no,journal_type,posting_date,account_code,account_name,currency,"
                "amount,functional_currency,functional_amount,fx_rate,fx_snapshot_id,reference,"
                "description",
                [
                    (
                        f"JE{j.number:010d}",
                        line_no,
                        j.kind,
                        j.day,
                        line.account,
                        CHART[line.account][0],
                        line.currency,
                        line.amount,
                        "INR",
                        line.functional,
                        line.rate,
                        line.snapshot,
                        j.reference,
                        f"{j.kind} {j.reference}",
                    )
                    for j in sorted(journals, key=lambda j: (j.day, j.number))
                    for line_no, line in enumerate(j.lines, start=1)
                ],
            )


def _comma(amount: Decimal) -> str:
    return str(amount).replace(".", ",")
