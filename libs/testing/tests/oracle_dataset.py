"""A small, valid ledger-files.v1 dataset for the oracle's tests, built record by record.

``World`` holds the oracle's own record types, so a test can run the checks on
``dataset()`` in memory, or write ``files()`` to disk and read them back. It follows the
contract's text (sections 2-6) and does its own arithmetic. It is not the chaos generator
and shares nothing with it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

from ledgerproof.testing.oracle.records import (
    INR_QUOTE,
    Bank,
    BankAccount,
    BankLine,
    BusinessCalendar,
    FeeLine,
    FxSnapshot,
    FxTable,
    GatewayRow,
    Merchant,
    OracleDataset,
    Original,
    Quote,
    RateCardEntry,
    RateCards,
    Reference,
    Settlement,
    SettlementJournal,
    Tolerances,
    TxnJournal,
    TxnType,
)

Files = dict[str, str]

MONDAY = date(2026, 1, 5)
HOLIDAY = date(2026, 1, 26)
TOLERANCES_FILE = "run/tolerances.config.yaml"
CHART = {
    "1101": "Bank A settlement",
    "1102": "Bank B settlement",
    "1200": "Gateway clearing",
    "1300": "GST input credit",
    "1999": "Suspense",
    "4000": "Sales revenue",
    "5100": "MDR expense",
    "7100": "Realised FX gain/loss",
}
_CHART_TYPES = {"4000": "INCOME", "5100": "EXPENSE", "7100": "EXPENSE"}


def cents(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)


def _csv(*values: object) -> str:
    fields = ["" if value is None else str(value) for value in values]
    quoted = [f'"{f.replace(chr(34), 2 * chr(34))}"' if set(f) & {'"', ","} else f for f in fields]
    return ",".join(quoted) + "\n"


class World:
    """Calendar 2025-12-18..2026-02-14: period 2026-01-01..01-30, statements to 02-13."""

    def __init__(
        self,
        *,
        first: date = date(2025, 12, 18),
        period_end: date = date(2026, 1, 30),
        last: date = date(2026, 2, 14),
        holidays: frozenset[date] = frozenset({HOLIDAY}),
    ) -> None:
        days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
        self.days = days
        self.holidays = holidays
        self.period_end = period_end
        self.calendar = BusinessCalendar(
            first, last, tuple(d for d in days if d.weekday() < 5 and d not in holidays)
        )
        self.tolerances = Tolerances("recon.tolerances", 1, 25, 0, 0, 1, 0)
        self.merchants = {
            "MID0001": Merchant("MID0001", "Asha Traders", Bank.A_MT940, 2),
            "MID0002": Merchant("MID0002", 'Bharat "Best", Co', Bank.B_CSV, 1),
        }
        self.accounts = {
            Bank.A_MT940: BankAccount("ACCA0001", Bank.A_MT940, "1101", Decimal("100000.00")),
            Bank.B_CSV: BankAccount("ACCB0001", Bank.B_CSV, "1102", Decimal("50000.00")),
        }
        self.rate_cards = [
            RateCardEntry("MID0001", "CARD", date(2025, 1, 1), 180),
            RateCardEntry("MID0001", "CARD", date(2026, 1, 15), 200),
            RateCardEntry("MID0001", "WALLET", date(2025, 1, 1), 100),
            RateCardEntry("MID0002", "CARD", date(2025, 1, 1), 150),
        ]
        base = {"AED": Decimal("22.600000"), "EUR": Decimal("90.000000")}
        base["USD"] = Decimal("83.000000")
        step = Decimal("0.010000")
        self.snapshots = [
            FxSnapshot(f"FXS-{day:%Y%m%d}-{currency}", currency, day, mid + n * step)
            for currency, mid in base.items()
            for n, day in enumerate(self.calendar.business_days)
        ]
        self.rows: dict[str, GatewayRow] = {}
        self.bank_lines: list[BankLine] = []
        self.txn_journals: list[TxnJournal] = []
        self.settlements: list[SettlementJournal] = []
        self._journals = 0
        self._batched: dict[str, list[str]] = {}

    # ------------------------------------------------------------------ what tests add

    def sale(
        self,
        batch_id: str,
        gross: str,
        *,
        merchant: str = "MID0001",
        currency: str = "INR",
        day: date = MONDAY,
        over_bps: int = 0,
        over_gst: str = "0.00",
        over_gl: str = "0.00",
        journals: int = 1,
    ) -> str:
        """A SALE and its GL journal, clean unless one of the ``over_*`` edits is given."""
        amount = Decimal(gross)
        entry = [
            e
            for e in self.rate_cards
            if (e.merchant_id, e.payment_method) == (merchant, "CARD") and e.effective_from <= day
        ][-1]
        bps = entry.mdr_bps + over_bps
        mdr = cents(amount * bps / 10000)
        gst = cents(mdr * 18 / 100) + Decimal(over_gst)
        expected = self.calendar.add(day, self.merchants[merchant].settlement_cycle_bd)
        number = len(self.rows) + 1
        return self._add(
            GatewayRow(
                gateway_txn_id=f"GTX{number:010d}",
                merchant_id=merchant,
                order_id=f"ORD{number:010d}",
                txn_type=TxnType.SALE,
                original_txn_id=None,
                payment_method="CARD",
                txn_time_utc=self._time(day, number),
                business_date=day,
                currency=currency,
                gross=amount,
                mdr_rate_bps=bps,
                mdr=mdr,
                gst=gst,
                net=amount - mdr - gst,
                settlement=Settlement(batch_id, expected),
            ),
            Decimal(over_gl),
            journals,
        )

    def refund(self, sale_id: str, amount: str, *, batched: bool = False) -> str:
        """Refund ``amount`` of a sale on the sale's own day, unbatched unless ``batched``."""
        sale = self.rows[sale_id]
        number = len(self.rows) + 1
        returned = -Decimal(amount)
        row = replace(
            sale,
            gateway_txn_id=f"GTX{number:010d}",
            txn_type=TxnType.REFUND,
            original_txn_id=sale_id,
            txn_time_utc=self._time(sale.business_date, number),
            gross=returned,
            mdr_rate_bps=0,
            mdr=Decimal("0.00"),
            gst=Decimal("0.00"),
            net=returned,
            settlement=sale.settlement if batched else None,
        )
        return self._add(row, Decimal("0.00"), 1)

    def settle(
        self,
        batch_id: str,
        *,
        lag: int = 0,
        spread_bps: int = 0,
        short: str = "0.00",
        stale: int = 0,
        lines: int = 1,
        journals: int = 1,
        bank: Bank | None = None,
    ) -> None:
        """Credit the batch and post its settlement; every edit is off by default.

        ``lag``: business days late. ``spread_bps``: the bank's rate below mid. ``short``:
        credited less than the net. ``stale``: business days the GL's snapshot is too old.
        ``lines`` and ``journals``: how many copies exist.
        """
        rows = [self.rows[txn_id] for txn_id in self._batched[batch_id]]
        merchant = self.merchants[rows[0].merchant_id]
        currency = rows[0].currency
        value_date = self.business_day_after(rows[0].settlement.expected_date, lag)  # type: ignore[union-attr]
        received = sum((r.net for r in rows), Decimal("0.00")) - Decimal(short)
        original = None
        amount = received
        if currency != "INR":
            mid = self.quote(currency, value_date).rate
            rate = (mid * (10000 - spread_bps) / 10000).quantize(Decimal("0.0000000001"))
            original = Original(currency, received, rate)
            amount = cents(received * rate)
        bank = bank or merchant.bank
        for _ in range(lines):
            number = len(self.bank_lines) + 1
            ref = f"BR{bank.value[0]}{number:011d}"
            self.bank_lines.append(
                BankLine(ref, bank, value_date, amount, batch_id, merchant.merchant_id, original)
            )
        quote = self.quote(currency, self.business_day_after(value_date, -stale))
        mdr = sum((r.mdr for r in rows), Decimal("0.00"))
        gst = sum((r.gst for r in rows), Decimal("0.00"))
        clearing = -sum((self.functional(r) for r in rows), Decimal("0.00"))
        for _ in range(journals):
            self._journals += 1
            journal = SettlementJournal(
                journal_id=f"JE{self._journals:010d}",
                posting_date=value_date,
                reference=batch_id,
                bank_account_code=self.accounts[merchant.bank].gl_account_code,
                bank_amount=amount,
                currency=currency,
                mdr=FeeLine(mdr, cents(mdr * quote.rate), quote),
                gst=FeeLine(gst, cents(gst * quote.rate), quote),
                clearing_amount=-sum((r.gross for r in rows), Decimal("0.00")),
                clearing_functional_amount=clearing,
                residual_account_code=None,
            )
            if residual_of(journal) != 0:
                code = "1999" if currency == "INR" else "7100"
                journal = replace(journal, residual_account_code=code)
            self.settlements.append(journal)

    def journal_for(self, row: GatewayRow, over: Decimal = Decimal("0.00")) -> TxnJournal:
        self._journals += 1
        quote = self.quote(row.currency, row.business_date)
        amount = row.gross + over
        return TxnJournal(
            f"JE{self._journals:010d}",
            row.business_date,
            row.gateway_txn_id,
            row.currency,
            amount,
            cents(amount * quote.rate),
            quote,
        )

    # ------------------------------------------------------------------ reference facts

    def quote(self, currency: str, day: date) -> Quote:
        if currency == "INR":
            return INR_QUOTE
        latest = [s for s in self.snapshots if s.currency == currency and s.valid_date <= day][-1]
        return Quote(latest.mid_rate, latest.snapshot_id)

    def functional(self, row: GatewayRow) -> Decimal:
        return cents(row.gross * self.quote(row.currency, row.business_date).rate)

    def business_day_after(self, day: date, count: int) -> date:
        return self.calendar.business_days[self.calendar.business_days.index(day) + count]

    def _time(self, day: date, number: int) -> datetime:
        return datetime(day.year, day.month, day.day, 1, tzinfo=UTC) + timedelta(
            seconds=number % 60000
        )

    def _add(self, row: GatewayRow, over_gl: Decimal, journals: int) -> str:
        self.rows[row.gateway_txn_id] = row
        if row.settlement:
            self._batched.setdefault(row.settlement.batch_id, []).append(row.gateway_txn_id)
        for _ in range(journals):
            self.txn_journals.append(self.journal_for(row, over_gl))
        return row.gateway_txn_id

    # ------------------------------------------------------------------ outputs

    def dataset(self) -> OracleDataset:
        """The records in the order the readers return them."""
        return OracleDataset(
            tolerances=self.tolerances,
            reference=Reference(
                merchants=self.merchants,
                rate_cards=RateCards(tuple(self.rate_cards)),
                fx=FxTable(tuple(self.snapshots)),
                calendar=self.calendar,
                accounts=self.accounts,
                chart=CHART,
            ),
            rows=tuple(
                sorted(self.rows.values(), key=lambda r: (r.txn_time_utc, r.gateway_txn_id))
            ),
            bank_lines=tuple(
                sorted(self.bank_lines, key=lambda b: (b.bank, b.value_date, b.bank_ref))
            ),
            txn_journals=tuple(
                sorted(self.txn_journals, key=lambda j: (j.posting_date, j.journal_id))
            ),
            settlement_journals=tuple(
                sorted(self.settlements, key=lambda j: (j.posting_date, j.journal_id))
            ),
        )

    def files(self) -> Files:
        files = {TOLERANCES_FILE: self._tolerances_text(), **self._reference_files()}
        files |= self._gateway_files()
        files |= self._bank_a_files()
        files |= self._bank_b_files()
        files |= self._erp_files()
        return files

    def write(self, root: Path) -> Path:
        return write_files(root, self.files())

    def _tolerances_text(self) -> str:
        t = self.tolerances
        return (
            f"config_id: {t.config_id}\n"
            f"version: {t.version}\n"
            f"fx_tolerance_bps: {t.fx_tolerance_bps}\n"
            f"amount_tolerance_minor_units: {t.amount_tolerance_minor_units}\n"
            f"settlement_date_tolerance_bd: {t.settlement_date_tolerance_bd}\n"
            f"gst_rounding_band_minor_units: {t.gst_rounding_band_minor_units}\n"
            f"fee_tolerance_minor_units: {t.fee_tolerance_minor_units}\n"
        )

    def _reference_files(self) -> Files:
        calendar = "date,is_business_day,day_type\n"
        for day in self.days:
            kind = "HOLIDAY" if day in self.holidays else "BUSINESS"
            kind = "WEEKEND" if day.weekday() >= 5 else kind
            calendar += _csv(day, str(kind == "BUSINESS").lower(), kind)
        return {
            "reference/business_calendar.csv": calendar,
            "reference/merchants.csv": "merchant_id,merchant_name,bank,settlement_cycle_bd\n"
            + "".join(
                _csv(m.merchant_id, m.name, m.bank, m.settlement_cycle_bd)
                for m in self.merchants.values()
            ),
            "reference/rate_cards.csv": "merchant_id,payment_method,effective_from,mdr_bps\n"
            + "".join(
                _csv(e.merchant_id, e.payment_method, e.effective_from, e.mdr_bps)
                for e in self.rate_cards
            ),
            "reference/fx_snapshots.csv": "snapshot_id,currency,valid_date,mid_rate\n"
            + "".join(
                _csv(s.snapshot_id, s.currency, s.valid_date, s.mid_rate) for s in self.snapshots
            ),
            "reference/bank_accounts.csv": (
                "account_id,bank,bank_name,currency,gl_account_code,opening_balance\n"
            )
            + "".join(
                _csv(a.account_id, a.bank, "A Bank", "INR", a.gl_account_code, a.opening_balance)
                for a in self.accounts.values()
            ),
            "reference/chart_of_accounts.csv": "account_code,account_name,account_type\n"
            + "".join(_csv(c, name, _CHART_TYPES.get(c, "ASSET")) for c, name in CHART.items()),
        }

    def _gateway_files(self) -> Files:
        header = (
            "gateway_txn_id,merchant_id,merchant_name,order_id,txn_type,original_txn_id,"
            "payment_method,txn_time_utc,business_date,currency,gross_amount,mdr_rate_bps,"
            "mdr_fee,gst_on_mdr,net_amount,settlement_batch_id,expected_settlement_date\n"
        )
        days = [d for d in self.days if self.calendar.window_start <= d <= self.period_end]
        texts = {day: [header] for day in days}
        for r in self.dataset().rows:
            settlement = r.settlement
            texts[r.business_date].append(
                _csv(
                    r.gateway_txn_id,
                    r.merchant_id,
                    self.merchants[r.merchant_id].name,
                    r.order_id,
                    r.txn_type,
                    r.original_txn_id,
                    r.payment_method,
                    f"{r.txn_time_utc:%Y-%m-%dT%H:%M:%SZ}",
                    r.business_date,
                    r.currency,
                    r.gross,
                    r.mdr_rate_bps,
                    r.mdr,
                    r.gst,
                    r.net,
                    settlement and settlement.batch_id,
                    settlement and settlement.expected_date,
                )
            )
        return {gateway_file(day): "".join(text) for day, text in texts.items()}

    def _bank_a_files(self) -> Files:
        account = self.accounts[Bank.A_MT940]
        files = dict.fromkeys((bank_a_file(m) for m in self.calendar.window_months), "")
        credits: dict[date, list[BankLine]] = {}
        for line in self.dataset().bank_lines:
            if line.bank is Bank.A_MT940:
                credits.setdefault(line.value_date, []).append(line)
        balance = account.opening_balance
        number = 0
        for day in self.calendar.business_days:
            if not self.calendar.window_start <= day <= self.calendar.window_end:
                continue
            number += 1
            text = [f":20:STM{day:%Y%m%d}", f":25:{account.account_id}", f":28C:{number}/1"]
            text.append(f":60F:C{day:%y%m%d}INR{_comma(balance)}")
            for line in credits.get(day, []):
                text.append(
                    f":61:{day:%y%m%d%m%d}C{_comma(line.amount)}NTRF{line.batch_id}//{line.bank_ref}"
                )
                o = line.original
                extra = f"/ORIG/{o.currency} {o.amount}/RATE/{o.rate}" if o else ""
                text.append(f":86:/SETL/{line.batch_id}/MID/{line.merchant_id}{extra}")
                balance += line.amount
            text += [f":62F:C{day:%y%m%d}INR{_comma(balance)}", "-", ""]
            files[bank_a_file(f"{day:%Y-%m}")] += "\r\n".join(text)
        return files

    def _bank_b_files(self) -> Files:
        header = (
            "bank_ref,account_id,booking_date,value_date,direction,currency,amount,"
            "settlement_ref,merchant_id,orig_currency,orig_amount,fx_rate_applied,narrative,"
            "running_balance\n"
        )
        account = self.accounts[Bank.B_CSV]
        files = dict.fromkeys((bank_b_file(m) for m in self.calendar.window_months), header)
        balance = account.opening_balance
        for line in self.dataset().bank_lines:
            if line.bank is Bank.A_MT940:
                continue
            balance += line.amount
            o = line.original
            files[bank_b_file(f"{line.value_date:%Y-%m}")] += _csv(
                line.bank_ref,
                account.account_id,
                line.value_date,
                line.value_date,
                "CR",
                "INR",
                line.amount,
                line.batch_id,
                line.merchant_id,
                o and o.currency,
                o and o.amount,
                o and o.rate,
                f"SETTLEMENT {line.batch_id} {line.merchant_id}",
                balance,
            )
        return files

    def _erp_files(self) -> Files:
        header = (
            "journal_id,line_no,journal_type,posting_date,account_code,account_name,currency,"
            "amount,functional_currency,functional_amount,fx_rate,fx_snapshot_id,reference,"
            "description\n"
        )
        texts = {erp_file(m): [header] for m in self.calendar.window_months}
        journals: list[TxnJournal | SettlementJournal] = [*self.txn_journals, *self.settlements]
        for j in sorted(journals, key=lambda j: (j.posting_date, j.journal_id)):
            kind = "GATEWAY_TXN" if isinstance(j, TxnJournal) else "SETTLEMENT"
            for number, (code, currency, amount, functional, quote) in enumerate(_lines(j), 1):
                record = _csv(
                    j.journal_id,
                    number,
                    kind,
                    j.posting_date,
                    code,
                    CHART[code],
                    currency,
                    amount,
                    "INR",
                    functional,
                    quote and quote.rate,
                    quote and quote.snapshot_id,
                    j.reference,
                    "free, text",
                )
                texts[erp_file(f"{j.posting_date:%Y-%m}")].append(record)
        return {name: "".join(text) for name, text in texts.items()}


_LineText = tuple[str, str, Decimal, Decimal, Quote | None]


def _lines(journal: TxnJournal | SettlementJournal) -> list[_LineText]:
    j = journal
    if isinstance(j, TxnJournal):
        return [
            ("1200", j.currency, j.amount, j.functional_amount, j.quote),
            ("4000", j.currency, -j.amount, -j.functional_amount, j.quote),
        ]
    lines: list[_LineText] = [
        (j.bank_account_code, "INR", j.bank_amount, j.bank_amount, INR_QUOTE),
        ("5100", j.currency, j.mdr.amount, j.mdr.functional_amount, j.mdr.quote),
        ("1300", j.currency, j.gst.amount, j.gst.functional_amount, j.gst.quote),
        ("1200", j.currency, j.clearing_amount, j.clearing_functional_amount, None),
    ]
    if j.residual_account_code is not None:
        residual = residual_of(j)
        lines.append((j.residual_account_code, "INR", residual, residual, INR_QUOTE))
    return lines


def residual_of(journal: SettlementJournal) -> Decimal:
    """What line 5 must post for the journal to balance."""
    return -(
        journal.bank_amount
        + journal.mdr.functional_amount
        + journal.gst.functional_amount
        + journal.clearing_functional_amount
    )


def _comma(amount: Decimal) -> str:
    return str(amount).replace(".", ",")


def gateway_file(day: date) -> str:
    return f"ledgers/gateway/gateway_txns_{day}.csv"


def bank_a_file(month: str) -> str:
    return f"ledgers/bank/bank_a_ACCA0001_{month}.mt940"


def bank_b_file(month: str) -> str:
    return f"ledgers/bank/bank_b_ACCB0001_{month}.csv"


def erp_file(month: str) -> str:
    return f"ledgers/erp/gl_journal_lines_{month}.csv"


def write_files(root: Path, files: Mapping[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    return root


def clean_world() -> World:
    """Four clean batches: INR and USD at bank A, INR and EUR at bank B."""
    world = World()
    first = world.sale("SB00000001", "10000.00")
    world.sale("SB00000001", "2500.50")
    world.refund(first, "1000.00", batched=True)
    world.settle("SB00000001")
    world.sale("SB00000002", "200.00", currency="USD")
    world.sale("SB00000002", "99.99", currency="USD")
    world.settle("SB00000002")
    world.sale("SB00000003", "5000.00", merchant="MID0002", day=date(2026, 1, 20))
    world.settle("SB00000003")
    world.sale("SB00000004", "300.00", merchant="MID0002", currency="EUR", day=date(2026, 1, 30))
    world.settle("SB00000004")
    return world
