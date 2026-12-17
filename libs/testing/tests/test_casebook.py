"""The casebook itself: every dataset satisfies ledger-files.v1, every expected break is
well-formed, and the list of cases is complete.

Nothing here decides whether a dataset has a break: that is the oracle's job, and the
casebook exists to test it. The reader below is written from the contract, not shared with
the casebook's own writer.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

import jsonschema
import pytest
import yaml

from ledgerproof.core.taxonomy import (
    CATEGORY_PRECEDENCE,
    BreakCategory,
    BreakSubtype,
    KeyKind,
)
from ledgerproof.testing.casebook import CASES, Case, ExpectedBreak, ExpectedFinding
from ledgerproof.testing.casebook.files import Dataset
from ledgerproof.testing.casebook.model import index_cases

Rec = dict[str, str]
CENT = Decimal("0.01")
DAY = timedelta(days=1)
FOREIGN = ("AED", "EUR", "USD")
SCHEMA = Path(__file__).resolve().parents[3] / "config/schemas/tolerances.v1.schema.json"

GATEWAY = (
    "gateway_txn_id,merchant_id,merchant_name,order_id,txn_type,original_txn_id,payment_method,"
    "txn_time_utc,business_date,currency,gross_amount,mdr_rate_bps,mdr_fee,gst_on_mdr,net_amount,"
    "settlement_batch_id,expected_settlement_date"
)
BANK_B = (
    "bank_ref,account_id,booking_date,value_date,direction,currency,amount,settlement_ref,"
    "merchant_id,orig_currency,orig_amount,fx_rate_applied,narrative,running_balance"
)
GL = (
    "journal_id,line_no,journal_type,posting_date,account_code,account_name,currency,amount,"
    "functional_currency,functional_amount,fx_rate,fx_snapshot_id,reference,description"
)
REFERENCE = {
    "merchants": "merchant_id,merchant_name,bank,settlement_cycle_bd",
    "rate_cards": "merchant_id,payment_method,effective_from,mdr_bps",
    "fx_snapshots": "snapshot_id,currency,valid_date,mid_rate",
    "business_calendar": "date,is_business_day,day_type",
    "bank_accounts": "account_id,bank,bank_name,currency,gl_account_code,opening_balance",
    "chart_of_accounts": "account_code,account_name,account_type",
}
AMOUNT = re.compile(r"-?(0|[1-9]\d*)\.\d{2}")
MID = re.compile(r"(0|[1-9]\d*)\.\d{6}")
STATEMENT = re.compile(
    r":20:STM(?P<day>\d{8})\r\n:25:(?P<account>\w+)\r\n:28C:(?P<n>\d+)/1\r\n"
    r":60F:C(?P<from_day>\d{6})INR(?P<opening>\d+,\d{2})\r\n"
    r"(?P<entries>(?::61:[^\r\n]*\r\n:86:[^\r\n]*\r\n)*)"
    r":62F:C(?P<to_day>\d{6})INR(?P<closing>\d+,\d{2})\r\n-\r\n"
)
ENTRY = re.compile(
    r":61:(?P<value>\d{6})(?P<entry>\d{4})C(?P<amount>\d+,\d{2})NTRF(?P<batch>SB\d{8})"
    r"//(?P<ref>BRA\d{11})\r\n:86:/SETL/(?P<batch2>SB\d{8})/MID/(?P<merchant>MID\d{4})"
    r"(?:/ORIG/(?P<ccy>[A-Z]{3}) (?P<orig>\d+\.\d{2})/RATE/(?P<rate>\d+\.\d{10}))?\r\n"
)


@dataclass(frozen=True)
class Line:
    """One bank credit, from either bank."""

    ref: str
    batch: str
    merchant: str
    day: date
    amount: Decimal
    currency: str
    orig: str
    rate: str


@dataclass(frozen=True)
class Read:
    """One dataset, parsed. Building it checks file names, headers, windows and balances."""

    merchants: Mapping[str, Rec]
    cards: Sequence[Rec]
    mids: Mapping[str, Mapping[date, Rec]]
    business: Mapping[date, bool]
    accounts: Mapping[str, Rec]
    chart: Mapping[str, str]
    gateway: Sequence[Rec]
    bank: Sequence[Line]
    gl: Sequence[Rec]

    def add_business_days(self, start: date, n: int) -> date:
        later = [d for d, is_open in sorted(self.business.items()) if d > start and is_open]
        return later[n - 1]

    def snapshot(self, currency: str, on: date) -> Rec:
        return self.mids[currency][max(d for d in self.mids[currency] if d <= on)]

    def journals(self) -> dict[str, list[Rec]]:
        grouped: dict[str, list[Rec]] = defaultdict(list)
        for line in self.gl:
            grouped[line["journal_id"]].append(line)
        return grouped


def read_csv(path: Path, header: str) -> list[Rec]:
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), path.name
    assert b"\r" not in raw, path.name
    assert raw.endswith(b"\n"), path.name
    text = raw.decode("utf-8")
    table = list(csv.reader(io.StringIO(text, newline=""), strict=True))
    again = io.StringIO(newline="")
    csv.writer(again, lineterminator="\n").writerows(table)
    assert again.getvalue() == text, f"{path.name}: needless or missing quoting"
    assert table[0] == header.split(","), path.name
    return [dict(zip(table[0], row, strict=True)) for row in table[1:]]


def names(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


def span(first: date, last: date) -> list[date]:
    return [first + DAY * i for i in range((last - first).days + 1)]


def read_bank_a(
    folder: Path, account: Rec, months: Sequence[str], open_days: list[date]
) -> list[Line]:
    """Contract section 4: one statement per business day, continuous numbers and balances."""
    lines: list[Line] = []
    balance = Decimal(account["opening_balance"])
    number = 0
    statement_days: list[date] = []
    for month in months:
        text = (folder / f"bank_a_{account['account_id']}_{month}.mt940").read_bytes().decode()
        found = list(STATEMENT.finditer(text))
        assert "".join(m.group(0) for m in found) == text, month
        for statement in found:
            number += 1
            day = datetime.strptime(statement["day"], "%Y%m%d").date()  # noqa: DTZ007
            statement_days.append(day)
            short = day.strftime("%y%m%d")
            assert (statement["from_day"], statement["to_day"]) == (short, short)
            assert statement["account"] == account["account_id"]
            assert int(statement["n"]) == number
            assert day.isoformat()[:7] == month
            assert Decimal(statement["opening"].replace(",", ".")) == balance
            entries = list(ENTRY.finditer(statement["entries"]))
            assert "".join(m.group(0) for m in entries) == statement["entries"]
            for e in entries:
                assert (e["value"], e["entry"], e["batch2"]) == (short, short[2:], e["batch"])
                amount = Decimal(e["amount"].replace(",", "."))
                balance += amount
                orig = (e["ccy"] or "", e["orig"] or "", e["rate"] or "")
                lines.append(Line(e["ref"], e["batch"], e["merchant"], day, amount, *orig))
            assert Decimal(statement["closing"].replace(",", ".")) == balance
    assert statement_days == open_days
    return lines


def read_bank_b(folder: Path, account: Rec, months: Sequence[str]) -> list[Line]:
    """Contract section 5: order, constant columns and the running balance."""
    lines: list[Line] = []
    balance = Decimal(account["opening_balance"])
    for month in months:
        recs = read_csv(folder / f"bank_b_{account['account_id']}_{month}.csv", BANK_B)
        assert recs == sorted(recs, key=lambda r: (r["booking_date"], r["bank_ref"]))
        for r in recs:
            assert r["booking_date"] == r["value_date"]
            assert r["booking_date"][:7] == month
            assert (r["account_id"], r["direction"], r["currency"]) == (
                account["account_id"],
                "CR",
                "INR",
            )
            assert r["narrative"] == f"SETTLEMENT {r['settlement_ref']} {r['merchant_id']}"
            assert re.fullmatch(r"BRB\d{11}", r["bank_ref"])
            assert AMOUNT.fullmatch(r["amount"])
            balance += Decimal(r["amount"])
            assert r["running_balance"] == str(balance)
            orig = (r["orig_currency"], r["orig_amount"], r["fx_rate_applied"])
            day = date.fromisoformat(r["value_date"])
            lines.append(
                Line(
                    r["bank_ref"],
                    r["settlement_ref"],
                    r["merchant_id"],
                    day,
                    Decimal(r["amount"]),
                    *orig,
                )
            )
    return lines


def read_calendar(ref: Path) -> tuple[dict[date, bool], date, date]:
    """The calendar, and the statement window that follows from it (ADR section 2)."""
    business: dict[date, bool] = {}
    for r in read_csv(ref / "business_calendar.csv", REFERENCE["business_calendar"]):
        day = date.fromisoformat(r["date"])
        weekend = day.weekday() >= 5
        assert r["day_type"] in (["WEEKEND"] if weekend else ["BUSINESS", "HOLIDAY"])
        assert r["is_business_day"] == ("true" if r["day_type"] == "BUSINESS" else "false")
        business[day] = r["day_type"] == "BUSINESS"
    days = list(business)
    assert days == span(days[0], days[-1])
    return business, days[0] + DAY * 14, days[-1] - DAY


def read_mids(ref: Path, open_days: list[date]) -> dict[str, dict[date, Rec]]:
    mids: dict[str, dict[date, Rec]] = {c: {} for c in FOREIGN}
    recs = read_csv(ref / "fx_snapshots.csv", REFERENCE["fx_snapshots"])
    assert recs == sorted(recs, key=lambda r: (r["currency"], r["valid_date"]))
    for r in recs:
        assert MID.fullmatch(r["mid_rate"])
        assert r["snapshot_id"] == f"FXS-{r['valid_date'].replace('-', '')}-{r['currency']}"
        mids[r["currency"]][date.fromisoformat(r["valid_date"])] = r
    assert all(list(mids[c]) == open_days for c in FOREIGN)
    return mids


def read_dataset(root: Path) -> Read:
    assert names(root) == ["ledgers", "reference", "run"]
    assert names(root / "ledgers") == ["bank", "erp", "gateway"]
    assert names(root / "run") == ["tolerances.config.yaml"]
    ref = root / "reference"
    assert names(ref) == sorted(f"{n}.csv" for n in REFERENCE)

    business, first, window_end = read_calendar(ref)
    months = sorted({d.isoformat()[:7] for d in span(first, window_end)})
    mids = read_mids(ref, [d for d, is_open in business.items() if is_open])

    gateway: list[Rec] = []
    files = names(root / "ledgers/gateway")
    last = first + DAY * (len(files) - 1)
    assert files == [f"gateway_txns_{d}.csv" for d in span(first, last)]
    assert last <= window_end
    for name in files:
        recs = read_csv(root / "ledgers/gateway" / name, GATEWAY)
        assert recs == sorted(recs, key=lambda r: (r["txn_time_utc"], r["gateway_txn_id"]))
        assert all(f"gateway_txns_{r['business_date']}.csv" == name for r in recs)
        gateway += recs

    accounts = {
        r["bank"]: r for r in read_csv(ref / "bank_accounts.csv", REFERENCE["bank_accounts"])
    }
    assert set(accounts) == {"A_MT940", "B_CSV"}
    bank = root / "ledgers/bank"
    a, b = accounts["A_MT940"], accounts["B_CSV"]
    assert names(bank) == sorted(
        [f"bank_a_{a['account_id']}_{m}.mt940" for m in months]
        + [f"bank_b_{b['account_id']}_{m}.csv" for m in months]
    )
    open_days = [d for d in span(first, window_end) if business[d]]
    lines = read_bank_a(bank, a, months, open_days) + read_bank_b(bank, b, months)
    assert all(first <= line.day <= window_end for line in lines)

    gl: list[Rec] = []
    erp = root / "ledgers/erp"
    assert names(erp) == [f"gl_journal_lines_{m}.csv" for m in months]
    for m in months:
        recs = read_csv(erp / f"gl_journal_lines_{m}.csv", GL)
        order = [(r["posting_date"], r["journal_id"], int(r["line_no"])) for r in recs]
        assert order == sorted(order)
        assert all(r["posting_date"][:7] == m for r in recs)
        gl += recs
    assert all(first.isoformat() <= r["posting_date"] <= window_end.isoformat() for r in gl)

    merchants = read_csv(ref / "merchants.csv", REFERENCE["merchants"])
    cards = read_csv(ref / "rate_cards.csv", REFERENCE["rate_cards"])
    chart = read_csv(ref / "chart_of_accounts.csv", REFERENCE["chart_of_accounts"])
    return Read(
        merchants={r["merchant_id"]: r for r in merchants},
        cards=cards,
        mids=mids,
        business=business,
        accounts=accounts,
        chart={r["account_code"]: r["account_name"] for r in chart},
        gateway=gateway,
        bank=lines,
        gl=gl,
    )


@pytest.fixture(scope="module")
def read(tmp_path_factory: pytest.TempPathFactory) -> Callable[[Case], Read]:
    cache: dict[str, Read] = {}

    def _read(case: Case) -> Read:
        if case.name not in cache:
            root = tmp_path_factory.mktemp("casebook") / "dataset"
            case.write(root)
            cache[case.name] = read_dataset(root)
        return cache[case.name]

    return _read


every_case = pytest.mark.parametrize("case", [pytest.param(c, id=n) for n, c in CASES.items()])


def rhe(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_EVEN)


def total(values: Iterable[str]) -> Decimal:
    return sum((Decimal(v) for v in values), Decimal("0.00"))


# ------------------------------------------------------------------ contract


@every_case
def test_reference_data(case: Case, read: Callable[[Case], Read], tmp_path: Path) -> None:
    data = read(case)
    assert list(data.merchants) == sorted(data.merchants)
    keys = [(c["merchant_id"], c["payment_method"], c["effective_from"]) for c in data.cards]
    assert keys == sorted(set(keys))
    assert all(c["merchant_id"] in data.merchants for c in data.cards)
    assert list(data.chart) == sorted(data.chart)
    assert {a["currency"] for a in data.accounts.values()} == {"INR"}
    assert {a["gl_account_code"] for a in data.accounts.values()} <= set(data.chart)
    case.write(tmp_path)
    config = yaml.safe_load((tmp_path / "run/tolerances.config.yaml").read_text("utf-8"))
    jsonschema.validate(config, json.loads(SCHEMA.read_text("utf-8")))


@every_case
def test_gateway_rows(case: Case, read: Callable[[Case], Read]) -> None:
    data = read(case)
    assert len({r["gateway_txn_id"] for r in data.gateway}) == len(data.gateway)
    batches: dict[str, set[tuple[str, ...]]] = defaultdict(set)
    sales: dict[str, Rec] = {}
    refunded: set[str] = set()
    for r in data.gateway:
        assert re.fullmatch(r"GTX\d{10}", r["gateway_txn_id"])
        assert re.fullmatch(r"ORD\d{10}", r["order_id"])
        assert r["merchant_name"] == data.merchants[r["merchant_id"]]["merchant_name"]
        assert r["payment_method"] in {"CARD", "NETBANKING", "WALLET"}
        assert r["currency"] in {"INR", *FOREIGN}
        assert re.fullmatch(r"\d+", r["mdr_rate_bps"])
        for column in ("gross_amount", "mdr_fee", "gst_on_mdr", "net_amount"):
            assert AMOUNT.fullmatch(r[column])
        when = datetime.strptime(r["txn_time_utc"], "%Y-%m-%dT%H:%M:%SZ")  # noqa: DTZ007
        day = date.fromisoformat(r["business_date"])
        assert (when + timedelta(hours=5, minutes=30)).date() == day
        assert any(
            (c["merchant_id"], c["payment_method"]) == (r["merchant_id"], r["payment_method"])
            and c["effective_from"] <= r["business_date"]
            for c in data.cards
        )
        gross = Decimal(r["gross_amount"])
        if r["txn_type"] == "SALE":
            assert gross > 0
            assert r["original_txn_id"] == ""
            sales[r["gateway_txn_id"]] = r
        else:
            assert r["txn_type"] == "REFUND"
            sale = sales[r["original_txn_id"]]
            same = ("merchant_id", "currency", "order_id")
            assert [r[c] for c in same] == [sale[c] for c in same]
            assert 0 < -gross <= Decimal(sale["gross_amount"])
            assert sale["gateway_txn_id"] not in refunded
            refunded.add(sale["gateway_txn_id"])
        if r["settlement_batch_id"]:
            assert re.fullmatch(r"SB\d{8}", r["settlement_batch_id"])
            cycle = int(data.merchants[r["merchant_id"]]["settlement_cycle_bd"])
            due = data.add_business_days(day, cycle)
            assert r["expected_settlement_date"] == due.isoformat()
            batches[r["settlement_batch_id"]].add(
                (r["merchant_id"], r["currency"], r["payment_method"], r["business_date"])
            )
        else:
            assert (r["txn_type"], r["expected_settlement_date"]) == ("REFUND", "")
    assert all(len(shared) == 1 for shared in batches.values())


@every_case
def test_bank_lines(case: Case, read: Callable[[Case], Read]) -> None:
    data = read(case)
    assert len({line.ref for line in data.bank}) == len(data.bank)
    batch = {r["settlement_batch_id"]: r for r in data.gateway}
    for line in data.bank:
        assert line.amount > 0
        assert data.business[line.day]
        assert line.merchant in data.merchants
        original = (line.currency, line.orig, line.rate)
        assert all(original) or not any(original)
        if line.currency:
            assert line.currency in FOREIGN
            assert re.fullmatch(r"\d+\.\d{10}", line.rate)
            assert line.amount == rhe(Decimal(line.orig) * Decimal(line.rate))
        if line.batch in batch:
            row = batch[line.batch]
            assert line.merchant == row["merchant_id"]
            assert line.currency == ("" if row["currency"] == "INR" else row["currency"])


@every_case
def test_journals(case: Case, read: Callable[[Case], Read]) -> None:
    data = read(case)
    snapshots = {r["snapshot_id"] for by_day in data.mids.values() for r in by_day.values()}
    bank_codes = {a["gl_account_code"] for a in data.accounts.values()}
    for journal_id, lines in data.journals().items():
        assert re.fullmatch(r"JE\d{10}", journal_id)
        assert [r["line_no"] for r in lines] == [str(i + 1) for i in range(len(lines))]
        assert len({(r["journal_type"], r["posting_date"], r["reference"]) for r in lines}) == 1
        assert total(r["functional_amount"] for r in lines) == 0, journal_id
        for r in lines:
            assert data.chart[r["account_code"]] == r["account_name"]
            assert r["functional_currency"] == "INR"
            assert AMOUNT.fullmatch(r["amount"])
            assert AMOUNT.fullmatch(r["functional_amount"])
            assert r["fx_rate"] == "" or MID.fullmatch(r["fx_rate"])
            assert r["fx_snapshot_id"] in snapshots | {""}
        codes = [r["account_code"] for r in lines]
        if lines[0]["journal_type"] == "GATEWAY_TXN":
            assert codes == ["1200", "4000"]
            assert Decimal(lines[0]["amount"]) == -Decimal(lines[1]["amount"])
            same = ("currency", "fx_rate", "fx_snapshot_id")
            assert [lines[0][c] for c in same] == [lines[1][c] for c in same]
            rated = lines
            assert re.fullmatch(r"GTX\d{10}", lines[0]["reference"])
        else:
            assert lines[0]["journal_type"] == "SETTLEMENT"
            assert codes[0] in bank_codes
            assert codes[1:4] == ["5100", "1300", "1200"]
            assert codes[4:] in ([], ["1999"], ["7100"])
            assert len({r["currency"] for r in lines[1:4]}) == 1
            assert (lines[3]["fx_rate"], lines[3]["fx_snapshot_id"]) == ("", "")
            for r in (lines[0], *lines[4:]):
                assert (r["currency"], r["fx_rate"], r["fx_snapshot_id"]) == ("INR", "1.000000", "")
                assert r["amount"] == r["functional_amount"] != "0.00"
            rated = lines[1:3]
            assert re.fullmatch(r"SB\d{8}", lines[0]["reference"])
        for r in rated:
            assert r["fx_rate"]
            assert r["fx_snapshot_id"] or r["currency"] == "INR"


# ------------------------------------------------------------------ expected breaks

#: ADR section 3, typed from the table: check -> (category, sub-types it can carry).
C, S = BreakCategory, BreakSubtype
CHECKS: dict[str, tuple[BreakCategory, set[BreakSubtype]]] = {
    "A1": (C.MISSING_LEG, {S.MISSING_GL_LEG}),
    "A2": (C.DUPLICATE_POSTING, {S.DUPLICATE_GL_POSTING}),
    "A3": (C.UNEXPLAINED_BREAK, {S.UNEXPLAINED_AMOUNT_DELTA}),
    "A4": (C.UNEXPLAINED_BREAK, {S.UNEXPLAINED_AMOUNT_DELTA}),
    "A5": (C.UNEXPLAINED_BREAK, {S.UNEXPLAINED_AMOUNT_DELTA}),
    "B1": (C.FEE_OR_TAX_VARIANCE, {S.MDR_RATE_CHANGE_UNANNOUNCED}),
    "B2": (C.FEE_OR_TAX_VARIANCE, {S.GST_ROUNDING}),
    "B3": (C.UNEXPLAINED_BREAK, {S.UNEXPLAINED_AMOUNT_DELTA}),
    "C1": (C.MISSING_LEG, {S.MISSING_BANK_LEG}),
    "C2": (C.DUPLICATE_POSTING, {S.DUPLICATE_BANK_LINE}),
    "C3": (C.TIMING_DIFFERENCE, {S.SETTLEMENT_LAG_T_PLUS_2, S.SETTLEMENT_LAG_CROSS_MONTH}),
    "C4": (C.FX_VARIANCE, {S.FX_SPREAD_BEYOND_TOLERANCE}),
    "C5": (C.UNEXPLAINED_BREAK, {S.UNEXPLAINED_AMOUNT_DELTA}),  # or attributed, see below
    "C6": (C.UNEXPLAINED_BREAK, {S.UNEXPLAINED_AMOUNT_DELTA}),
    "C7": (C.UNEXPLAINED_BREAK, {S.UNEXPLAINED_AMOUNT_DELTA}),
    "D1": (C.MISSING_LEG, {S.MISSING_GL_LEG}),
    "D2": (C.DUPLICATE_POSTING, {S.DUPLICATE_GL_POSTING}),
    "D3": (C.FX_VARIANCE, {S.FX_SNAPSHOT_MISMATCH}),
    "D4": (C.UNEXPLAINED_BREAK, {S.UNEXPLAINED_AMOUNT_DELTA}),
    "D5": (C.UNEXPLAINED_BREAK, {S.UNEXPLAINED_AMOUNT_DELTA}),
    "E1": (C.UNEXPLAINED_BREAK, {S.UNEXPLAINED_AMOUNT_DELTA}),
}
NULL_DELTA = {"A4", "C3", "C7", "D4"}


def check_finding(f: ExpectedFinding) -> None:
    category, subtypes = CHECKS[f.check_id]
    if f.check_id == "C5" and f.category is C.AMOUNT_MISMATCH:
        category, subtypes = C.AMOUNT_MISMATCH, {S.PARTIAL_REFUND_NETTED}
    assert f.category is category
    assert f.subtype in subtypes
    assert (f.delta_amount is None) == (f.delta_currency is None)
    if f.check_id != "A5":  # null only when the orphan's journals differ in currency
        assert (f.delta_amount is None) == (f.check_id in NULL_DELTA)
    if f.delta_amount is not None:
        assert f.delta_amount.as_tuple().exponent == -2
    assert (f.delta_days is None) == (f.check_id != "C3")
    assert (f.fx_snapshot_id is None) == (f.check_id != "D3")


@every_case
def test_expected_breaks_are_well_formed(case: Case) -> None:
    keys = [b.break_key for b in case.expected]
    assert keys == sorted(set(keys))
    for b in case.expected:
        findings = b.contributing_findings
        rank = [(CATEGORY_PRECEDENCE.index(f.category), f.check_id) for f in findings]
        assert rank == sorted(set(rank)), b.break_key
        for f in findings:
            check_finding(f)
        winner = findings[0]
        assert (b.category, b.subtype) == (winner.category, winner.subtype)
        assert (b.delta_amount, b.delta_currency) == (winner.delta_amount, winner.delta_currency)
        assert (b.delta_days, b.fx_snapshot_id) == (winner.delta_days, winner.fx_snapshot_id)


def check_footprint(b: ExpectedBreak, data: Read) -> None:
    """ADR 4.2 and 4.3: the refs are the key's whole footprint; dates come from the key."""
    kind, _, ref = b.break_key.partition(":")
    assert b.key_kind is KeyKind(kind)
    journal_type = "GATEWAY_TXN" if kind == "TXN" else "SETTLEMENT"
    posted = [r for r in data.gl if (r["journal_type"], r["reference"]) == (journal_type, ref)]
    assert b.gl_line_refs == tuple(sorted(f"{r['journal_id']}:{r['line_no']}" for r in posted))
    lines = [line for line in data.bank if kind == "BATCH" and line.batch == ref]
    assert b.bank_line_refs == tuple(sorted(line.ref for line in lines))
    column = "gateway_txn_id" if kind == "TXN" else "settlement_batch_id"
    rows = [r for r in data.gateway if r[column] == ref]
    extra = set(b.gateway_txn_ids) - {r["gateway_txn_id"] for r in rows}
    assert b.gateway_txn_ids == tuple(sorted({r["gateway_txn_id"] for r in rows} | extra))
    attributed = any(f.category is C.AMOUNT_MISMATCH for f in b.contributing_findings)
    assert len(extra) == (1 if attributed else 0)
    unbatched = {r["gateway_txn_id"] for r in data.gateway if not r["settlement_batch_id"]}
    assert extra <= unbatched
    if rows:
        assert b.batch_id == (rows[0]["settlement_batch_id"] or None)
        when = "business_date" if kind == "TXN" else "expected_settlement_date"
        assert b.valid_date.isoformat() == rows[0][when]
    else:
        assert b.batch_id is None
        dates = [date.fromisoformat(r["posting_date"]) for r in posted]
        assert b.valid_date == min(dates + [line.day for line in lines])


@every_case
def test_expected_refs_exist_in_the_files(case: Case, read: Callable[[Case], Read]) -> None:
    data = read(case)
    for b in case.expected:
        check_footprint(b, data)


@every_case
def test_every_mid_a_case_relies_on_is_stated_in_the_case(
    case: Case, read: Callable[[Case], Read]
) -> None:
    data = read(case)
    stated = {
        f"FXS-{day.replace('-', '')}-{currency}"
        for currency, by_day in case.dataset.mids.items()
        for day in by_day
    }
    used = {
        data.snapshot(r["currency"], date.fromisoformat(r["business_date"]))["snapshot_id"]
        for r in data.gateway
        if r["currency"] != "INR"
    }
    used |= {data.snapshot(b.currency, b.day)["snapshot_id"] for b in data.bank if b.currency}
    for r in data.gl:
        used.add(r["fx_snapshot_id"])
        if r["currency"] != "INR":
            posted = date.fromisoformat(r["posting_date"])
            used.add(data.snapshot(r["currency"], posted)["snapshot_id"])
    known_id_on_inr = {r["fx_snapshot_id"] for r in data.gl if r["currency"] == "INR"}
    assert used - {""} - known_id_on_inr <= stated


# ------------------------------------------------------------------ the list of cases

#: ADR 4.5, typed from the two tables: row -> (findings, winner's sub-type).
MATRIX: dict[str, tuple[str, BreakSubtype]] = {
    "01": ("C3 B1", S.SETTLEMENT_LAG_T_PLUS_2),
    "02": ("C3 C4", S.SETTLEMENT_LAG_T_PLUS_2),
    "03": ("C3 D3", S.SETTLEMENT_LAG_T_PLUS_2),
    "04": ("C2 C3", S.DUPLICATE_BANK_LINE),
    "05": ("C3 C5", S.SETTLEMENT_LAG_T_PLUS_2),
    "06": ("C3 B1", S.SETTLEMENT_LAG_CROSS_MONTH),
    "07": ("C3 C4", S.SETTLEMENT_LAG_CROSS_MONTH),
    "08": ("C3 D3", S.SETTLEMENT_LAG_CROSS_MONTH),
    "09": ("C2 C3", S.DUPLICATE_BANK_LINE),
    "10": ("C3 C5", S.SETTLEMENT_LAG_CROSS_MONTH),
    "11": ("C4 B1", S.FX_SPREAD_BEYOND_TOLERANCE),
    "12": ("D3 B1", S.FX_SNAPSHOT_MISMATCH),
    "13": ("C2 B1", S.DUPLICATE_BANK_LINE),
    "14": ("C1 D1 B1", S.MISSING_BANK_LEG),
    "15": ("B1 C5", S.MDR_RATE_CHANGE_UNANNOUNCED),
    "16": ("C4 D3", S.FX_SPREAD_BEYOND_TOLERANCE),
    "17": ("C2 C4", S.DUPLICATE_BANK_LINE),
    "18": ("C4 C5", S.FX_SPREAD_BEYOND_TOLERANCE),
    "19": ("C2 D3", S.DUPLICATE_BANK_LINE),
    "20": ("D3 C5", S.FX_SNAPSHOT_MISMATCH),
    "21": ("C2 C5", S.DUPLICATE_BANK_LINE),
    "22": ("A1 B2", S.MISSING_GL_LEG),
    "23": ("A2 B2", S.DUPLICATE_GL_POSTING),
    "24": ("B2 A3", S.GST_ROUNDING),
    "25": ("A2 A3", S.DUPLICATE_GL_POSTING),
}


def in_group(group: str) -> dict[str, Case]:
    return {
        name.split("/", 1)[1]: case for name, case in CASES.items() if name.startswith(f"{group}/")
    }


def test_names_match_their_keys_and_every_case_says_what_it_pins() -> None:
    assert all(name == case.name and case.pins for name, case in CASES.items())
    assert {name.split("/")[0] for name in CASES} == {"clean", "subtype", "collision", "edge"}


def test_clean_cases_expect_nothing() -> None:
    clean = in_group("clean")
    assert clean
    assert all(case.expected == () for case in clean.values())


def test_there_is_one_case_per_subtype() -> None:
    cases = in_group("subtype")
    assert set(cases) == {s.value for s in S}
    for name, case in cases.items():
        (only,) = case.expected
        assert only.subtype.value == name
        found = [f.check_id for f in only.contributing_findings]
        assert found == (["C1", "D1"] if name == "missing_bank_leg" else found[:1])


def test_the_collision_cases_are_exactly_the_matrix() -> None:
    cases = in_group("collision")
    assert sorted(cases) == sorted(MATRIX)
    for row, (checks, subtype) in MATRIX.items():
        (only,) = cases[row].expected
        assert [f.check_id for f in only.contributing_findings] == checks.split(), row
        assert only.subtype is subtype, row


def test_every_check_and_every_subtype_occurs() -> None:
    findings = [f for c in CASES.values() for b in c.expected for f in b.contributing_findings]
    assert {f.check_id for f in findings} == set(CHECKS)
    assert {f.subtype for f in findings} == set(S)


def test_both_banks_and_all_four_currencies_are_used(read: Callable[[Case], Read]) -> None:
    clean = [read(case) for case in in_group("clean").values()]
    currencies = Counter(r["currency"] for data in clean for r in data.gateway)
    assert set(currencies) == {"INR", *FOREIGN}
    assert {line.ref[:3] for data in clean for line in data.bank} == {"BRA", "BRB"}


# ------------------------------------------------------------------ the builder refuses slips


def test_duplicate_case_names_are_refused() -> None:
    case = next(iter(CASES.values()))
    with pytest.raises(ValueError, match="duplicate case name"):
        index_cases([case, case])


def test_a_record_no_file_would_hold_is_refused(tmp_path: Path) -> None:
    """Without this, a mistyped date would silently drop the record from the dataset."""
    good: Dataset = CASES["clean/all_banks_and_currencies"].dataset
    row, line, journal = good.rows[0], good.bank[0], good.journals[0]
    for bad in (
        replace(good, rows=(replace(row, day="2025-12-31"),)),
        replace(good, bank=(replace(line, day="2026-01-10"),)),  # a Saturday
        replace(good, bank=(replace(line, day="2026-01-15"),)),  # after the window
        replace(good, journals=(replace(journal, day="2026-01-15"),)),
        replace(good, mids={"USD": {"2026-01-10": "83.000000"}}),
    ):
        with pytest.raises(ValueError, match="outside"):
            bad.write(tmp_path / "bad")
