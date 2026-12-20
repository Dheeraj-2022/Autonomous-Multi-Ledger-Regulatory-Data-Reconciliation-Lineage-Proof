"""The oracle's readers: exact parsing, and one test per contract violation of ADR-0002
section 2. Each case breaks one rule of an otherwise clean dataset.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from ledgerproof.testing.oracle.fields import read_csv
from ledgerproof.testing.oracle.readers import read_dataset
from ledgerproof.testing.oracle.records import (
    INR_QUOTE,
    Bank,
    BankLine,
    ContractViolationError,
    FeeLine,
    FxSnapshot,
    Original,
    Quote,
    Settlement,
    SettlementJournal,
    TxnJournal,
    TxnType,
)
from ledgerproof.testing.oracle.reference import TOLERANCES_SCHEMA
from libs.testing.tests.oracle_dataset import (
    MONDAY,
    TOLERANCES_FILE,
    Files,
    World,
    bank_a_file,
    bank_b_file,
    clean_world,
    erp_file,
    gateway_file,
    write_files,
)

ROOT = Path(__file__).resolve().parents[3]

CALENDAR = "reference/business_calendar.csv"
MERCHANTS = "reference/merchants.csv"
RATE_CARDS = "reference/rate_cards.csv"
FX = "reference/fx_snapshots.csv"
ACCOUNTS = "reference/bank_accounts.csv"
CHART = "reference/chart_of_accounts.csv"
GATEWAY = gateway_file(MONDAY)
TUESDAY = gateway_file(date(2026, 1, 6))
BANK_A = bank_a_file("2026-01")
BANK_A_FEB = bank_a_file("2026-02")
BANK_B = bank_b_file("2026-01")
BANK_B_FEB = bank_b_file("2026-02")
GL = erp_file("2026-01")
GL_FEB = erp_file("2026-02")

Build = Callable[[], Files]


# -------------------------------------------------------------- how a case breaks a rule


def edited(file: str, old: str, new: str) -> Build:
    """Replace the first ``old`` in one file of the clean dataset."""

    def build() -> Files:
        files = clean_world().files()
        assert old in files[file], f"{old!r} is not in {file}"
        return files | {file: files[file].replace(old, new, 1)}

    return build


def rewritten(file: str, change: Callable[[str], str]) -> Build:
    def build() -> Files:
        files = clean_world().files()
        return files | {file: change(files[file])}

    return build


def removed(*names: str) -> Build:
    def build() -> Files:
        files = clean_world().files()
        for name in names:
            del files[name]
        return files

    return build


def added(name: str, text: str = "") -> Build:
    return lambda: clean_world().files() | {name: text}


def repeated(file: str, start: str) -> Build:
    """Repeat the record that starts with ``start`` right after itself."""

    def change(text: str) -> str:
        line = next(line for line in text.splitlines(keepends=True) if line.startswith(start))
        return text.replace(line, line + line, 1)

    return rewritten(file, change)


def swapped(file: str, first: int) -> Build:
    """Swap the data records number ``first`` and ``first + 1``."""

    def change(text: str) -> str:
        lines = text.splitlines(keepends=True)
        lines[first], lines[first + 1] = lines[first + 1], lines[first]
        return "".join(lines)

    return rewritten(file, change)


def moved(start: str, source: str, target: str) -> Build:
    """Move the records that start with ``start`` to the top of another file."""

    def build() -> Files:
        files = clean_world().files()
        lines = files[source].splitlines(keepends=True)
        chosen = [line for line in lines if line.startswith(start)]
        header, *rest = files[target].splitlines(keepends=True)
        files[source] = "".join(line for line in lines if line not in chosen)
        files[target] = "".join([header, *chosen, *rest])
        return files

    return build


def changed(change: Callable[[World], object]) -> Build:
    """Change the records; everything derived (balances, files, line 5) follows."""

    def build() -> Files:
        world = clean_world()
        change(world)
        return world.files()

    return build


def row_edit(txn_id: str, **edits: object) -> Build:
    def change(world: World) -> None:
        world.rows[txn_id] = replace(world.rows[txn_id], **edits)  # type: ignore[arg-type]

    return changed(change)


def credit_edit(index: int, **edits: object) -> Build:
    def change(world: World) -> None:
        world.bank_lines[index] = replace(world.bank_lines[index], **edits)  # type: ignore[arg-type]

    return changed(change)


def settlement_edit(index: int, **edits: object) -> Build:
    def change(world: World) -> None:
        world.settlements[index] = replace(world.settlements[index], **edits)  # type: ignore[arg-type]

    return changed(change)


def expect_violation(tmp_path: Path, build: Build, file: str, rule: str) -> None:
    root = write_files(tmp_path, build())
    with pytest.raises(ContractViolationError) as caught:
        read_dataset(root)
    assert caught.value.file == file, str(caught.value)
    assert rule in caught.value.rule, str(caught.value)
    assert caught.value.record
    assert str(caught.value) == f"{file}: {caught.value.record}: {caught.value.rule}"


# ------------------------------------------------------------------------ valid datasets


def test_clean_dataset_reads_back_exactly(tmp_path: Path) -> None:
    world = clean_world()
    assert read_dataset(world.write(tmp_path)) == world.dataset()


def test_parses_literal_gateway_bank_and_journal_records(tmp_path: Path) -> None:
    files = clean_world().files()
    # The literal text the records below are read from.
    assert (
        "GTX0000000004,MID0001,Asha Traders,ORD0000000004,SALE,,CARD,2026-01-05T01:00:04Z,"
        "2026-01-05,USD,200.00,180,3.60,0.65,195.75,SB00000002,2026-01-07\n"
    ) in files[GATEWAY]
    assert (
        ":61:2601070107C24411,57NTRFSB00000002//BRA00000000002\r\n"
        ":86:/SETL/SB00000002/MID/MID0001/ORIG/USD 293.62/RATE/83.1400000000\r\n"
    ) in files[BANK_A]
    assert (
        "BRB00000000003,ACCB0001,2026-01-21,2026-01-21,CR,INR,4911.50,SB00000003,MID0002,,,,"
        "SETTLEMENT SB00000003 MID0002,54911.50\n"
    ) in files[BANK_B]
    assert (
        "JE0000000007,5,SETTLEMENT,2026-01-07,7100,Realised FX gain/loss,INR,-6.01,INR,-6.01,"
        '1.000000,,SB00000002,"free, text"\n'
    ) in files[GL]

    dataset = read_dataset(write_files(tmp_path, files))

    row = dataset.rows[3]
    assert (row.gateway_txn_id, row.txn_type, row.original_txn_id) == (
        "GTX0000000004",
        TxnType.SALE,
        None,
    )
    assert row.txn_time_utc == datetime(2026, 1, 5, 1, 0, 4, tzinfo=UTC)
    assert (row.gross, row.mdr_rate_bps, row.mdr) == (Decimal("200.00"), 180, Decimal("3.60"))
    assert (row.gst, row.net) == (Decimal("0.65"), Decimal("195.75"))
    assert row.settlement == Settlement("SB00000002", date(2026, 1, 7))

    assert dataset.bank_lines[1:3] == (
        BankLine(
            "BRA00000000002",
            Bank.A_MT940,
            date(2026, 1, 7),
            Decimal("24411.57"),
            "SB00000002",
            "MID0001",
            Original("USD", Decimal("293.62"), Decimal("83.1400000000")),
        ),
        BankLine(
            "BRB00000000003",
            Bank.B_CSV,
            date(2026, 1, 21),
            Decimal("4911.50"),
            "SB00000003",
            "MID0002",
            None,
        ),
    )
    usd = Quote(Decimal("83.140000"), "FXS-20260107-USD")
    assert dataset.settlement_journals[1] == SettlementJournal(
        "JE0000000007",
        date(2026, 1, 7),
        "SB00000002",
        "1101",
        Decimal("24411.57"),
        "USD",
        FeeLine(Decimal("5.40"), Decimal("448.96"), usd),
        FeeLine(Decimal("0.97"), Decimal("80.65"), usd),
        Decimal("-299.99"),
        Decimal("-24935.17"),
        "7100",
    )
    assert dataset.txn_journals[0] == TxnJournal(
        "JE0000000001",
        MONDAY,
        "GTX0000000001",
        "INR",
        Decimal("10000.00"),
        Decimal("10000.00"),
        INR_QUOTE,
    )


ACCEPTED: dict[str, Build] = {
    "needless quoting": edited(GATEWAY, "Asha Traders", '"Asha Traders"'),
    "no final line break (RFC 4180)": rewritten(GATEWAY, lambda text: text.removesuffix("\n")),
    "another description": edited(GL, '"free, text"', "anything\twhatever"),
    "a known but wrong snapshot id": rewritten(
        GL, lambda text: text.replace("83.140000,FXS-20260107-USD", "83.140000,FXS-20260106-USD")
    ),
    "an unbatched refund": changed(lambda w: w.refund("GTX0000000002", "10.00")),
    "a batch of one row": changed(lambda w: w.sale("SB00000009", "1.00")),
    "an orphan credit of an unknown merchant": changed(
        lambda w: w.bank_lines.append(
            replace(
                w.bank_lines[2],
                bank_ref="BRB00000000009",
                batch_id="SB99999999",
                merchant_id="MID9999",
            )
        )
    ),
}


@pytest.mark.parametrize("build", ACCEPTED.values(), ids=ACCEPTED.keys())
def test_accepts_what_the_contract_does_not_forbid(tmp_path: Path, build: Build) -> None:
    read_dataset(write_files(tmp_path, build()))


def test_a_month_without_business_days_has_an_empty_mt940_file(tmp_path: Path) -> None:
    world = World(last=date(2026, 2, 2))  # the statement window ends on Sunday 2026-02-01
    files = world.files()
    assert files[BANK_A_FEB] == ""
    assert read_dataset(write_files(tmp_path, files)).bank_lines == ()


@pytest.mark.parametrize("directory", ["reference", "ledgers"])
def test_a_missing_directory(tmp_path: Path, directory: str) -> None:
    files = clean_world().files()
    kept = {name: text for name, text in files.items() if not name.startswith(directory)}
    with pytest.raises(ContractViolationError, match=f"^{directory}: directory: is missing"):
        read_dataset(write_files(tmp_path, kept))


def test_an_empty_gateway_directory(tmp_path: Path) -> None:
    files = clean_world().files()
    kept = {name: text for name, text in files.items() if "gateway" not in name}
    (tmp_path / "ledgers" / "gateway").mkdir(parents=True)
    with pytest.raises(ContractViolationError, match=r"2026-01-01\.csv: file: is missing"):
        read_dataset(write_files(tmp_path, kept))


def test_a_quoted_field_may_hold_line_breaks(tmp_path: Path) -> None:
    (tmp_path / "x.csv").write_bytes(b'a,b\n"1\r\n2","say ""hi"""\n')
    record = next(read_csv(tmp_path, "x.csv", ("a", "b")))
    assert (record.text("a"), record.text("b")) == ("1\r\n2", 'say "hi"')


def test_tolerances_schema_is_the_published_one() -> None:
    path = ROOT / "config" / "schemas" / "tolerances.v1.schema.json"
    published = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)

    def untitled(node: object) -> object:
        if isinstance(node, dict):
            return {k: untitled(v) for k, v in node.items() if k not in ("title", "description")}
        return node

    assert untitled(published) == untitled(TOLERANCES_SCHEMA)


# --------------------------------------------------------------------- files and windows


def _bank_b_refs_swapped() -> Files:
    world = clean_world()
    world.settle("SB00000003")
    files = world.files()
    text = files[BANK_B]
    text = text.replace("BRB00000000003", "BRB#").replace("BRB00000000005", "BRB00000000003")
    return files | {BANK_B: text.replace("BRB#", "BRB00000000005")}


FILES_AND_WINDOWS = {
    "reference file missing": (removed(RATE_CARDS), RATE_CARDS, "is missing"),
    "reference file unknown": (added("reference/x.csv"), "reference/x.csv", "is not a file"),
    "ledger directory missing": (removed(GL, GL_FEB), "ledgers/erp", "is missing"),
    "tolerances missing": (removed(TOLERANCES_FILE), TOLERANCES_FILE, "is missing"),
    "tolerances not YAML": (added(TOLERANCES_FILE, "a: ["), TOLERANCES_FILE, "not valid YAML"),
    "tolerances not a mapping": (added(TOLERANCES_FILE, "[]"), TOLERANCES_FILE, "not of type"),
    "tolerances negative": (
        edited(TOLERANCES_FILE, "fx_tolerance_bps: 25", "fx_tolerance_bps: -1"),
        TOLERANCES_FILE,
        "minimum",
    ),
    "tolerances fractional": (
        edited(TOLERANCES_FILE, "fx_tolerance_bps: 25", "fx_tolerance_bps: 2.5"),
        TOLERANCES_FILE,
        "not of type 'integer'",
    ),
    "tolerances unknown key": (
        edited(TOLERANCES_FILE, "version: 1", "version: 1\nextra: 1"),
        TOLERANCES_FILE,
        "Additional properties",
    ),
    "tolerances key missing": (
        edited(TOLERANCES_FILE, "fx_tolerance_bps: 25\n", ""),
        TOLERANCES_FILE,
        "required",
    ),
    "calendar day missing": (
        edited(CALENDAR, "2026-01-10,false,WEEKEND\n", ""),
        CALENDAR,
        "does not follow 2026-01-09",
    ),
    "calendar day repeated": (repeated(CALENDAR, "2026-01-10"), CALENDAR, "does not follow"),
    "calendar too short for a period": (
        rewritten(CALENDAR, lambda text: "".join(text.splitlines(keepends=True)[:16])),
        CALENDAR,
        "covers 15 days",
    ),
    "gateway day missing": (removed(TUESDAY), TUESDAY, "is missing"),
    "gateway first day missing": (
        removed(gateway_file(date(2026, 1, 1))),
        gateway_file(date(2026, 1, 1)),
        "is missing",
    ),
    "gateway has no file": (
        removed(*(gateway_file(date(2026, 1, n)) for n in range(1, 31))),
        "ledgers/gateway",
        "is missing",
    ),
    "gateway before the period": (
        added(gateway_file(date(2025, 12, 31))),
        gateway_file(date(2025, 12, 31)),
        "not the calendar's 15th day",
    ),
    "gateway past the statement window": (
        lambda: World(period_end=date(2026, 2, 14)).files(),
        gateway_file(date(2026, 2, 14)),
        "past the statement window",
    ),
    "gateway file misnamed": (
        added("ledgers/gateway/gateway_txns_2026-1-5.csv"),
        "ledgers/gateway/gateway_txns_2026-1-5.csv",
        "is not named",
    ),
    "gateway file of no real day": (
        added("ledgers/gateway/gateway_txns_2026-02-30.csv"),
        "ledgers/gateway/gateway_txns_2026-02-30.csv",
        "is not named",
    ),
    "GL month missing": (removed(GL_FEB), GL_FEB, "is missing"),
    "GL month too many": (added(erp_file("2026-03")), erp_file("2026-03"), "is not a file"),
    "bank A month missing": (removed(BANK_A), BANK_A, "is missing"),
    "bank A month too many": (
        added(bank_a_file("2025-12")),
        bank_a_file("2025-12"),
        "is not a file",
    ),
    "bank B month missing": (removed(BANK_B_FEB), BANK_B_FEB, "is missing"),
    "bank B month too many": (
        added(bank_b_file("2026-03")),
        bank_b_file("2026-03"),
        "is not a file",
    ),
    "statement missing": (
        rewritten(
            BANK_A, lambda t: t[: t.index(":20:STM20260108")] + t[t.index(":20:STM20260109") :]
        ),
        BANK_A,
        "is not business day 2026-01-08's",
    ),
    "last statement missing": (
        rewritten(BANK_A, lambda t: t[: t.index(":20:STM20260130")]),
        BANK_A,
        "business day 2026-01-30",
    ),
    "statement repeated": (
        rewritten(
            BANK_A,
            lambda t: t[: t.index(":20:STM20260109")] + t[t.index(":20:STM20260108") :],
        ),
        BANK_A,
        "is not business day 2026-01-09's",
    ),
    "statement on a day that is no business day": (
        rewritten(BANK_A, lambda t: t + t[t.index(":20:STM20260130") :].replace("0130", "0131")),
        BANK_A,
        "continues after",
    ),
    "FX snapshot missing": (
        edited(FX, "FXS-20260108-USD,USD,2026-01-08,83.150000\n", ""),
        FX,
        "has no snapshot",
    ),
    "FX snapshot of a Saturday": (
        changed(
            lambda w: w.snapshots.append(
                FxSnapshot("FXS-20260214-USD", "USD", date(2026, 2, 14), Decimal("83.000000"))
            )
        ),
        FX,
        "is not a business day",
    ),
    "merchants out of order": (swapped(MERCHANTS, 1), MERCHANTS, "order"),
    "rate cards out of order": (swapped(RATE_CARDS, 1), RATE_CARDS, "order"),
    "FX snapshots out of order": (swapped(FX, 1), FX, "order"),
    "calendar out of order": (swapped(CALENDAR, 1), CALENDAR, "does not follow"),
    "bank accounts out of order": (swapped(ACCOUNTS, 1), ACCOUNTS, "order"),
    "chart of accounts out of order": (swapped(CHART, 1), CHART, "order"),
    "gateway rows out of order": (swapped(GATEWAY, 1), GATEWAY, "order"),
    "GL lines out of order": (swapped(GL, 2), GL, "order"),
    "bank B rows out of order": (
        # Two equal credits: only their references are in the wrong order.
        _bank_b_refs_swapped,
        BANK_B,
        "order",
    ),
    "gateway row in another day's file": (
        moved("GTX0000000004", GATEWAY, TUESDAY),
        TUESDAY,
        "business_date is not the file's date",
    ),
    "GL line in another month's file": (
        moved("JE0000000010", GL, GL_FEB),
        GL_FEB,
        "not in the file's month",
    ),
    "bank B row in another month's file": (
        moved("BRB00000000003", BANK_B, BANK_B_FEB),
        BANK_B_FEB,
        "not in the file's month",
    ),
    "bank B row outside the statement window": (
        credit_edit(3, value_date=date(2026, 2, 14)),
        BANK_B_FEB,
        "outside the statement window",
    ),
    "journal outside the statement window": (
        settlement_edit(3, posting_date=date(2026, 2, 14)),
        GL_FEB,
        "outside the statement window",
    ),
}


@pytest.mark.parametrize(
    ("build", "file", "rule"), FILES_AND_WINDOWS.values(), ids=FILES_AND_WINDOWS.keys()
)
def test_files_and_windows(tmp_path: Path, build: Build, file: str, rule: str) -> None:
    expect_violation(tmp_path, build, file, rule)


# -------------------------------------------------------------------------------- format

FORMAT = {
    "CSV byte-order mark": (rewritten(MERCHANTS, lambda t: "﻿" + t), MERCHANTS, "byte-order"),
    "MT940 byte-order mark": (rewritten(BANK_A, lambda t: "﻿" + t), BANK_A, "byte-order"),
    "CSV with CRLF": (rewritten(GL, lambda t: t.replace("\n", "\r\n")), GL, "other than LF"),
    "CSV with a lone CR": (edited(GATEWAY, "CARD", "CA\rRD"), GATEWAY, "other than LF"),
    "MT940 with LF": (rewritten(BANK_A, lambda t: t.replace("\r\n", "\n")), BANK_A, "CRLF"),
    "MT940 with one LF": (edited(BANK_A, "-\r\n", "-\n"), BANK_A, "CRLF"),
    "MT940 with one CR": (edited(BANK_A, "-\r\n", "-\r"), BANK_A, "CRLF"),
    "MT940 without its final CRLF": (
        rewritten(BANK_A, lambda t: t.removesuffix("\r\n")),
        BANK_A,
        "CRLF",
    ),
    "header renamed": (edited(GL, "fx_rate", "rate"), GL, "is not journal_id,"),
    "header missing": (added(GL_FEB), GL_FEB, "is not journal_id,"),
    "too few fields": (edited(GATEWAY, "SALE,,", "SALE,"), GATEWAY, "has 16 fields, not 17"),
    "blank line": (edited(CHART, "\n", "\n\n"), CHART, "has 0 fields"),
    "quote inside a field": (edited(CHART, "Suspense", 'Sus"pense'), CHART, "quote"),
    "unclosed quote": (edited(CHART, "Suspense", '"Suspense'), CHART, "quote"),
    "oversized field": (edited(CHART, "Suspense", "S" * 200_000), CHART, "field larger"),
    "amount with one decimal": (edited(GATEWAY, "10000.00", "10000.0"), GATEWAY, "INR amount"),
    "amount with three decimals": (edited(GATEWAY, "10000.00", "10000.000"), GATEWAY, "amount"),
    "amount with a plus": (edited(GATEWAY, "10000.00", "+10000.00"), GATEWAY, "INR amount"),
    "amount with an exponent": (edited(GATEWAY, "10000.00", "1e4"), GATEWAY, "INR amount"),
    "amount with separators": (edited(GATEWAY, "10000.00", '"10,000.00"'), GATEWAY, "INR amount"),
    "amount in other digits": (
        edited(GATEWAY, "10000.00", "1".translate({ord("1"): 0x0967}) + "0000.00"),
        GATEWAY,
        "INR amount",
    ),
    "amount beyond NUMERIC(38,10)": (
        edited(GATEWAY, "10000.00", "1" * 29 + ".00"),
        GATEWAY,
        "amount",
    ),
    "amount empty": (edited(GATEWAY, "10000.00", ""), GATEWAY, "INR amount"),
    "mid with five decimals": (edited(FX, "83.150000", "83.15000"), FX, "a rate"),
    "applied rate with six decimals": (
        edited(BANK_B_FEB, "90.3100000000", "90.310000"),
        BANK_B_FEB,
        "a rate",
    ),
    "basis points with decimals": (edited(GATEWAY, ",180,", ",180.0,"), GATEWAY, "an integer"),
    "date without zeros": (edited(GATEWAY, ",2026-01-05,", ",2026-1-5,"), GATEWAY, "date"),
    "date that does not exist": (edited(GATEWAY, ",2026-01-07", ",2026-02-30"), GATEWAY, "date"),
    "time with an offset": (edited(GATEWAY, "01:00:01Z", "01:00:01+00:00"), GATEWAY, "a YYYY"),
    "time that does not exist": (edited(GATEWAY, "01:00:01Z", "25:00:01Z"), GATEWAY, "a YYYY"),
    "time past the last date": (
        edited(GATEWAY, "2026-01-05T01:00:01Z", "9999-12-31T23:59:59Z"),
        GATEWAY,
        "a YYYY",
    ),
    "boolean in capitals": (edited(CALENDAR, "true", "TRUE"), CALENDAR, "one of false, true"),
    "unknown day type": (edited(CALENDAR, "BUSINESS", "OPEN"), CALENDAR, "one of BUSINESS"),
    "unknown bank": (edited(MERCHANTS, "A_MT940", "C_XML"), MERCHANTS, "one of A_MT940"),
    "unknown account type": (edited(CHART, "ASSET", "EQUITY"), CHART, "one of ASSET"),
    "unknown transaction type": (edited(GATEWAY, "SALE", "VOID"), GATEWAY, "one of REFUND"),
    "unknown payment method": (edited(GATEWAY, "CARD", "UPI"), GATEWAY, "one of CARD"),
    "unknown journal type": (edited(GL, "GATEWAY_TXN", "MANUAL"), GL, "one of GATEWAY_TXN"),
    "debit at bank B": (edited(BANK_B, ",CR,", ",DR,"), BANK_B, "one of CR"),
    "currency without a ledger": (edited(GATEWAY, ",INR,", ",JPY,"), GATEWAY, "one of AED"),
    "currency of a snapshot": (edited(FX, ",USD,", ",INR,"), FX, "one of AED"),
    "gateway id format": (edited(GATEWAY, "GTX0000000001", "GTX1"), GATEWAY, "an id"),
    "order id format": (edited(GATEWAY, "ORD0000000001", "1"), GATEWAY, "an id"),
    "batch id format": (edited(GATEWAY, "SB00000001", "SB1"), GATEWAY, "an id"),
    "journal id format": (edited(GL, "JE0000000001", "JE1"), GL, "an id"),
    "reference of the other kind": (edited(GL, "GTX0000000001", "SB00000001"), GL, "an id"),
    "merchant name empty": (edited(MERCHANTS, "Asha Traders", ""), MERCHANTS, "a value"),
    "gateway id repeats at once": (repeated(GATEWAY, "GTX0000000004"), GATEWAY, "repeats"),
    "gateway id repeats later": (
        edited(GATEWAY, "GTX0000000005,", "GTX0000000004,"),
        GATEWAY,
        "gateway_txn_id repeats",
    ),
    "bank B reference repeats": (
        edited(BANK_B_FEB, "BRB00000000004", "BRB00000000003"),
        BANK_B_FEB,
        "bank_ref repeats",
    ),
    "bank A reference repeats": (
        edited(BANK_A, "BRA00000000002", "BRA00000000001"),
        BANK_A,
        "bank_ref repeats",
    ),
    "journal line repeats": (repeated(GL, "JE0000000001,2"), GL, "repeats the key"),
    ":20: malformed": (edited(BANK_A, ":20:STM", ":20:X"), BANK_A, "is not the :20:"),
    ":25: malformed": (edited(BANK_A, ":25:ACCA0001", ":26:ACCA0001"), BANK_A, "a :25:"),
    ":28C: malformed": (edited(BANK_A, ":28C:1/1", ":28C:1/2"), BANK_A, "a :28C:"),
    ":60F: debit balance": (edited(BANK_A, ":60F:C", ":60F:D"), BANK_A, "a :60F:"),
    ":61: debit": (edited(BANK_A, "0107C11234", "0107D11234"), BANK_A, "a :61:"),
    ":86: missing": (edited(BANK_A, ":86:/SETL", ":87:/SETL"), BANK_A, "a whole :86:"),
    ":86: without its RATE": (
        edited(BANK_A, "/RATE/83.1400000000", ""),
        BANK_A,
        "a whole :86:",
    ),
    ":62F: with a decimal point": (
        edited(BANK_A, ":62F:C260101INR100000,00", ":62F:C260101INR100000.00"),
        BANK_A,
        ":62F:",
    ),
    "statement not closed": (edited(BANK_A, "\r\n-\r\n", "\r\n"), BANK_A, "the closing '-'"),
}


@pytest.mark.parametrize(("build", "file", "rule"), FORMAT.values(), ids=FORMAT.keys())
def test_format(tmp_path: Path, build: Build, file: str, rule: str) -> None:
    expect_violation(tmp_path, build, file, rule)


def test_text_that_is_not_utf8(tmp_path: Path) -> None:
    root = clean_world().write(tmp_path)
    (root / MERCHANTS).write_bytes(b"merchant_id\xff\n")
    with pytest.raises(ContractViolationError, match="is not UTF-8"):
        read_dataset(root)


# ------------------------------------------------------------------------ reference data

REFERENCE = {
    "merchant repeats": (repeated(MERCHANTS, "MID0001"), MERCHANTS, "repeats the key"),
    "settlement cycle of 0": (edited(MERCHANTS, "A_MT940,2", "A_MT940,0"), MERCHANTS, "at least 1"),
    "rate-card key repeats": (
        repeated(RATE_CARDS, "MID0001,CARD,2026-01-15"),
        RATE_CARDS,
        "repeats the key",
    ),
    "mdr_bps negative": (edited(RATE_CARDS, ",180", ",-180"), RATE_CARDS, "negative"),
    "snapshot repeats": (repeated(FX, "FXS-20260108-USD"), FX, "repeats the key"),
    "snapshot id of another date": (
        edited(FX, "FXS-20260108-USD", "FXS-20260109-USD"),
        FX,
        "snapshot_id is not FXS-20260108-USD",
    ),
    "snapshot id of another currency": (
        edited(FX, "FXS-20260108-USD", "FXS-20260108-EUR"),
        FX,
        "snapshot_id is not FXS-20260108-USD",
    ),
    "mid_rate zero": (edited(FX, "83.150000", "0.000000"), FX, "not positive"),
    "mid_rate negative": (edited(FX, "83.150000", "-83.150000"), FX, "not positive"),
    "account repeats": (repeated(ACCOUNTS, "ACCB0001"), ACCOUNTS, "repeats the key"),
    "bank with two accounts": (
        edited(ACCOUNTS, "ACCB0001,B_CSV", "ACCB0001,A_MT940"),
        ACCOUNTS,
        "second account of bank A_MT940",
    ),
    "bank without an account": (
        rewritten(ACCOUNTS, lambda t: "".join(t.splitlines(keepends=True)[:2])),
        ACCOUNTS,
        "has no account",
    ),
    "account in USD": (edited(ACCOUNTS, ",INR,", ",USD,"), ACCOUNTS, "not in INR"),
    "account code repeats": (repeated(CHART, "1200"), CHART, "repeats the key"),
    "Saturday not a WEEKEND": (
        edited(CALENDAR, "2026-01-10,false,WEEKEND", "2026-01-10,false,HOLIDAY"),
        CALENDAR,
        "contradicts the weekday",
    ),
    "Monday a WEEKEND": (
        edited(CALENDAR, "2026-01-05,true,BUSINESS", "2026-01-05,false,WEEKEND"),
        CALENDAR,
        "contradicts the weekday",
    ),
    "holiday a business day": (
        edited(CALENDAR, "2026-01-26,false", "2026-01-26,true"),
        CALENDAR,
        "is_business_day contradicts day_type",
    ),
    "business day not one": (
        edited(CALENDAR, "2026-01-05,true", "2026-01-05,false"),
        CALENDAR,
        "is_business_day contradicts day_type",
    ),
}


@pytest.mark.parametrize(("build", "file", "rule"), REFERENCE.values(), ids=REFERENCE.keys())
def test_reference_data(tmp_path: Path, build: Build, file: str, rule: str) -> None:
    expect_violation(tmp_path, build, file, rule)


# -------------------------------------------------------------------------- gateway rows

REFUND = "GTX0000000003"


def _refund_again(world: World) -> None:
    world.refund("GTX0000000001", "10.00")


def _refund_before_its_sale(world: World) -> None:
    early = world.rows["GTX0000000001"].txn_time_utc - timedelta(minutes=1)
    world.rows[REFUND] = replace(world.rows[REFUND], txn_time_utc=early)


GATEWAY_ROWS = {
    "unknown merchant": (edited(GATEWAY, "MID0001", "MID0009"), GATEWAY, "not in merchants.csv"),
    "merchant name differs": (edited(GATEWAY, "Asha Traders", "Asha"), GATEWAY, "merchant_name"),
    "business_date not the IST date": (
        edited(GATEWAY, "2026-01-05T01:00:01Z", "2026-01-04T18:29:59Z"),
        GATEWAY,
        "not the IST date",
    ),
    "SALE of zero": (
        row_edit("GTX0000000001", gross=Decimal("0.00")),
        GATEWAY,
        "SALE's gross_amount is not positive",
    ),
    "SALE with an original": (
        edited(GATEWAY, "SALE,,", "SALE,GTX0000000009,"),
        GATEWAY,
        "a SALE has an original_txn_id",
    ),
    "REFUND of zero": (
        row_edit(REFUND, gross=Decimal("0.00")),
        GATEWAY,
        "REFUND's gross_amount is not negative",
    ),
    "REFUND without an original": (
        row_edit(REFUND, original_txn_id=None),
        GATEWAY,
        "a REFUND has no original_txn_id",
    ),
    "REFUND of nothing known": (
        row_edit(REFUND, original_txn_id="GTX0000000099"),
        GATEWAY,
        "is no earlier SALE",
    ),
    "REFUND of a REFUND": (
        row_edit(REFUND, original_txn_id=REFUND),
        GATEWAY,
        "is no earlier SALE",
    ),
    "REFUND before its sale": (changed(_refund_before_its_sale), GATEWAY, "is no earlier SALE"),
    "REFUND in another currency": (
        row_edit(
            REFUND,
            original_txn_id="GTX0000000004",
            order_id="ORD0000000004",
            txn_time_utc=datetime(2026, 1, 5, 2, tzinfo=UTC),
        ),
        GATEWAY,
        "another merchant or currency",
    ),
    "REFUND of another merchant's sale": (
        changed(
            lambda w: w.rows.update(
                {REFUND: replace(w.rows[REFUND], merchant_id="MID0002", settlement=None)}
            )
        ),
        GATEWAY,
        "another merchant or currency",
    ),
    "REFUND with another order": (
        row_edit(REFUND, order_id="ORD0000000002"),
        GATEWAY,
        "order_id is not that of its sale",
    ),
    "sale refunded twice": (changed(_refund_again), GATEWAY, "a second time"),
    "REFUND of more than the sale": (
        row_edit(REFUND, gross=Decimal("-10000.01")),
        GATEWAY,
        "more than the gross",
    ),
    "SALE without a batch": (
        row_edit("GTX0000000002", settlement=None),
        GATEWAY,
        "a SALE has no settlement_batch_id",
    ),
    "batch without an expected date": (
        edited(GATEWAY, "SB00000001,2026-01-07", "SB00000001,"),
        GATEWAY,
        "has only one of",
    ),
    "expected date without a batch": (
        edited(GATEWAY, "SB00000001,2026-01-07", ",2026-01-07"),
        GATEWAY,
        "has only one of",
    ),
    "batch of two currencies": (
        edited(GATEWAY, "195.75,SB00000002", "195.75,SB00000001"),
        GATEWAY,
        "disagrees with GTX0000000001 of batch SB00000001",
    ),
    "batch of two payment methods": (
        row_edit("GTX0000000002", payment_method="WALLET"),
        GATEWAY,
        "disagrees with GTX0000000001 of batch SB00000001",
    ),
    "batch of two merchants and days": (
        edited(gateway_file(date(2026, 1, 20)), "SB00000003", "SB00000001"),
        gateway_file(date(2026, 1, 20)),
        "disagrees with GTX0000000001 of batch SB00000001",
    ),
    "expected date not T+n": (
        edited(GATEWAY, "SB00000001,2026-01-07", "SB00000001,2026-01-08"),
        GATEWAY,
        "not business_date + 2 business days (2026-01-07)",
    ),
}


@pytest.mark.parametrize(("build", "file", "rule"), GATEWAY_ROWS.values(), ids=GATEWAY_ROWS.keys())
def test_gateway_rows(tmp_path: Path, build: Build, file: str, rule: str) -> None:
    expect_violation(tmp_path, build, file, rule)


def test_a_late_evening_sale_belongs_to_the_next_ist_day(tmp_path: Path) -> None:
    """18:30Z is 00:00 IST: the first instant of the next business date."""
    world = clean_world()
    sale = world.rows["GTX0000000001"]
    midnight = datetime(2026, 1, 4, 18, 30, tzinfo=UTC)
    world.rows["GTX0000000001"] = replace(sale, txn_time_utc=midnight)
    assert read_dataset(world.write(tmp_path)).rows[0].business_date == MONDAY


# ------------------------------------------------------------------------------ journals

TXN_LINE = "1200,Gateway clearing,INR,10000.00,INR,10000.00,1.000000,,GTX0000000001"
USD_LINE = "1200,Gateway clearing,USD,200.00,INR,16624.00,83.120000,FXS-20260105-USD"
USD_FEES = "5100,MDR expense,USD,5.40,INR,448.96,83.140000,FXS-20260107-USD"


def gl_edit(old: str, new: str) -> Build:
    return edited(GL, old, new)


JOURNALS = {
    "account code unknown": (gl_edit("4000,Sales revenue", "4001,Sales revenue"), "account_code"),
    "account name differs": (gl_edit("4000,Sales revenue", "4000,Sales"), "account_name differs"),
    "functional currency not INR": (
        gl_edit("10000.00,INR,10000.00", "10000.00,USD,10000.00"),
        "one of INR",
    ),
    "line number skipped": (gl_edit("JE0000000001,2,", "JE0000000001,3,"), "leaves a gap"),
    "line number not from 1": (gl_edit("JE0000000001,1,", "JE0000000001,0,"), "leaves a gap"),
    "lines differ in type": (
        rewritten(
            GL,
            lambda t: t.replace("JE0000000004,5", "").replace(
                "JE0000000004,2,SETTLEMENT,2026-01-07,5100,MDR expense,INR,225.01,INR,225.01,"
                "1.000000,,SB00000001",
                "JE0000000004,2,GATEWAY_TXN,2026-01-07,5100,MDR expense,INR,225.01,INR,225.01,"
                "1.000000,,GTX0000000001",
            ),
        ),
        "disagrees with its journal",
    ),
    "lines differ in posting date": (
        gl_edit("JE0000000007,5,SETTLEMENT,2026-01-07", "JE0000000007,5,SETTLEMENT,2026-01-08"),
        "disagrees with its journal",
    ),
    "lines differ in reference": (
        gl_edit("-10000.00,1.000000,,GTX0000000001", "-10000.00,1.000000,,GTX0000000002"),
        "disagrees with its journal",
    ),
    "does not balance": (
        gl_edit("INR,-10000.00,1.000000", "INR,-10000.01,1.000000"),
        "does not balance: functional amounts sum to -0.01",
    ),
    "txn journal of one line": (
        rewritten(
            GL,
            lambda t: "".join(
                line.replace("INR,10000.00,INR,10000.00", "INR,10000.00,INR,0.00")
                for line in t.splitlines(keepends=True)
                if not line.startswith("JE0000000001,2")
            ),
        ),
        "is not two lines, 1200 then 4000",
    ),
    "txn journal with accounts swapped": (
        rewritten(
            GL,
            lambda t: (
                t.replace("1200,Gateway clearing", "#", 1)
                .replace("4000,Sales revenue", "1200,Gateway clearing", 1)
                .replace("#", "4000,Sales revenue", 1)
            ),
        ),
        "is not two lines, 1200 then 4000",
    ),
    "txn journal amounts not opposite": (
        gl_edit("Sales revenue,INR,-10000.00", "Sales revenue,INR,-9999.00"),
        "amounts are not opposite",
    ),
    "txn journal currencies differ": (
        gl_edit("Sales revenue,USD,-200.00", "Sales revenue,EUR,-200.00"),
        "differ in currency",
    ),
    "txn journal rates differ": (
        gl_edit("INR,-16624.00,83.120000", "INR,-16624.00,83.130000"),
        "differ in currency",
    ),
    "txn journal snapshots differ": (
        gl_edit(
            "INR,-16624.00,83.120000,FXS-20260105-USD", "INR,-16624.00,83.120000,FXS-20260102-USD"
        ),
        "differ in currency",
    ),
    "settlement not at a bank account": (
        gl_edit("1101,Bank A settlement", "1999,Suspense"),
        "its lines are not a bank account",
    ),
    "settlement fee accounts swapped": (
        rewritten(
            GL,
            lambda t: (
                t.replace("5100,MDR expense", "#", 1)
                .replace("1300,GST input credit", "5100,MDR expense", 1)
                .replace("#", "1300,GST input credit", 1)
            ),
        ),
        "its lines are not a bank account",
    ),
    "settlement without its clearing line": (
        rewritten(
            GL,
            lambda t: "".join(
                line.replace("INR,40.50,INR,40.50", "INR,40.50,INR,-11460.00")
                for line in t.splitlines(keepends=True)
                if not line.startswith("JE0000000004,4")
            ),
        ),
        "its lines are not a bank account",
    ),
    "settlement with a sixth line": (
        gl_edit(
            "JE0000000007,5,SETTLEMENT,2026-01-07,7100,Realised FX gain/loss,INR,-6.01,INR,-6.01,"
            '1.000000,,SB00000002,"free, text"\n',
            "JE0000000007,5,SETTLEMENT,2026-01-07,7100,Realised FX gain/loss,INR,-6.00,INR,-6.00,"
            "1.000000,,SB00000002,\n"
            "JE0000000007,6,SETTLEMENT,2026-01-07,7100,Realised FX gain/loss,INR,-0.01,INR,-0.01,"
            "1.000000,,SB00000002,\n",
        ),
        "its lines are not a bank account",
    ),
    "settlement residual on another account": (
        gl_edit("7100,Realised FX gain/loss", "4000,Sales revenue"),
        "its lines are not a bank account",
    ),
    "settlement bank line not INR": (
        gl_edit(
            "Bank A settlement,INR,11234.99,INR,11234.99,1.000000,",
            "Bank A settlement,USD,11234.99,INR,11234.99,1.000000,FXS-20260107-USD",
        ),
        "its 1101 line is not INR",
    ),
    "settlement bank line at another rate": (
        gl_edit("11234.99,1.000000", "11234.99,1.000001"),
        "its 1101 line is not INR",
    ),
    "settlement bank line with a snapshot": (
        gl_edit("11234.99,1.000000,", "11234.99,1.000000,FXS-20260107-USD"),
        "its 1101 line is not INR",
    ),
    "settlement bank line without a rate": (
        gl_edit("11234.99,1.000000", "11234.99,"),
        "its 1101 line is not INR",
    ),
    "settlement bank line functional differs": (
        gl_edit("INR,11234.99,INR,11234.99", "INR,11234.98,INR,11234.99"),
        "its 1101 line is not INR",
    ),
    "settlement residual functional differs": (
        gl_edit("INR,-6.01,INR,-6.01", "INR,-6.02,INR,-6.01"),
        "its 7100 line is not INR",
    ),
    "settlement residual of zero": (settlement_edit(0, residual_account_code="1999"), "is 0.00"),
    "settlement fee lines in two currencies": (
        gl_edit("GST input credit,USD", "GST input credit,EUR"),
        "not in one currency",
    ),
    "settlement clearing line with a rate": (
        gl_edit("-24935.17,,", "-24935.17,83.120000,FXS-20260105-USD"),
        "its 1200 line has an fx_rate",
    ),
    "txn line without a rate": (
        rewritten(
            GL,
            lambda t: t.replace("10000.00,1.000000,,GTX0000000001", "10000.00,,,GTX0000000001"),
        ),
        "its 1200 line has no fx_rate",
    ),
    "5100 line without a rate": (
        gl_edit("INR,225.01,1.000000", "INR,225.01,"),
        "its 5100 line has no fx_rate",
    ),
    "1300 line without a rate": (
        gl_edit("INR,40.50,1.000000", "INR,40.50,"),
        "its 1300 line has no fx_rate",
    ),
    "foreign txn line without a snapshot": (
        gl_edit(USD_LINE, USD_LINE.replace("FXS-20260105-USD", "")),
        "a USD rate has no fx_snapshot_id",
    ),
    "foreign fee line without a snapshot": (
        gl_edit(USD_FEES, USD_FEES.replace("FXS-20260107-USD", "")),
        "a USD rate has no fx_snapshot_id",
    ),
    "snapshot without a rate": (
        gl_edit(USD_FEES, USD_FEES.replace("83.140000", "")),
        "has an fx_snapshot_id but no fx_rate",
    ),
    "unknown snapshot": (
        gl_edit("FXS-20260107-USD", "FXS-20991231-USD"),
        "fx_snapshot_id is not in fx_snapshots.csv",
    ),
    "unknown snapshot on an INR line": (
        gl_edit(TXN_LINE, TXN_LINE.replace(",,GTX", ",FXS-20991231-USD,GTX")),
        "fx_snapshot_id is not in fx_snapshots.csv",
    ),
}


@pytest.mark.parametrize(("build", "rule"), JOURNALS.values(), ids=JOURNALS.keys())
def test_journals(tmp_path: Path, build: Build, rule: str) -> None:
    expect_violation(tmp_path, build, GL, rule)


# ---------------------------------------------------------------------------- bank lines


def _orphan_credit(original: Original) -> Build:
    """A bank B credit of 100.00 for a batch no gateway file knows."""
    return changed(
        lambda w: w.bank_lines.append(
            BankLine(
                "BRB00000000009",
                Bank.B_CSV,
                date(2026, 1, 22),
                Decimal("100.00"),
                "SB99999999",
                "MID0002",
                original,
            )
        )
    )


USD_100 = Original("USD", Decimal("1.20"), Decimal("83.3333333333"))

BANK_LINES = {
    ":25: of another account": (edited(BANK_A, ":25:ACCA0001", ":25:ACCB0001"), BANK_A, ":25:"),
    ":60F: date differs": (edited(BANK_A, ":60F:C260101", ":60F:C260102"), BANK_A, ":60F: date"),
    ":62F: date differs": (edited(BANK_A, ":62F:C260101", ":62F:C260102"), BANK_A, ":62F: date"),
    ":28C: not from 1": (edited(BANK_A, ":28C:1/1", ":28C:2/1"), BANK_A, "not number 1"),
    ":28C: restarts in the next file": (
        rewritten(BANK_A_FEB, lambda t: t.replace(":28C:22/1", ":28C:1/1")),
        BANK_A_FEB,
        "not number 22",
    ),
    "closing not opening plus lines": (
        edited(BANK_A, ":62F:C260107INR135646,56", ":62F:C260107INR135646,57"),
        BANK_A,
        "closing balance is not",
    ),
    "opening not the previous closing": (
        edited(BANK_A, ":60F:C260108INR135646,56", ":60F:C260108INR135646,57"),
        BANK_A,
        "opening balance is not",
    ),
    "first opening not the account's": (
        edited(ACCOUNTS, "100000.00", "100000.01"),
        BANK_A,
        "opening balance is not",
    ),
    "opening not the closing of the last file": (
        rewritten(BANK_A_FEB, lambda t: t.replace("135646,56", "135646,57")),
        BANK_A_FEB,
        "opening balance is not",
    ),
    "running balance": (
        edited(BANK_B, "54911.50", "54911.51"),
        BANK_B,
        "running_balance does not add up to 54911.50",
    ),
    "first running balance": (
        edited(ACCOUNTS, "50000.00", "50000.01"),
        BANK_B,
        "running_balance does not add up",
    ),
    "running balance across files": (
        edited(BANK_B_FEB, "81524.95", "76613.45"),
        BANK_B_FEB,
        "running_balance does not add up to 81524.95",
    ),
    ":61: value date": (edited(BANK_A, ":61:2601070107", ":61:2601080107"), BANK_A, "value date"),
    ":61: entry date": (edited(BANK_A, ":61:2601070107", ":61:2601070108"), BANK_A, "entry date"),
    ":86: batch": (edited(BANK_A, "/SETL/SB00000001", "/SETL/SB00000002"), BANK_A, ":86: batch"),
    "booking date": (
        edited(BANK_B, "ACCB0001,2026-01-21", "ACCB0001,2026-01-20"),
        BANK_B,
        "booking_date is not value_date",
    ),
    "account of another bank": (edited(BANK_B, "ACCB0001", "ACCA0001"), BANK_B, "not bank B's"),
    "narrative": (edited(BANK_B, "SETTLEMENT SB", "SETTLED SB"), BANK_B, "narrative"),
    "amount of zero at bank A": (credit_edit(0, amount=Decimal("0.00")), BANK_A, "not positive"),
    "amount negative at bank B": (credit_edit(2, amount=Decimal("-1.00")), BANK_B, "not positive"),
    "original amount of zero": (
        _orphan_credit(replace(USD_100, amount=Decimal("0.00"))),
        BANK_B,
        "original amount or applied rate is not positive",
    ),
    "applied rate negative": (
        _orphan_credit(replace(USD_100, rate=Decimal("-83.3333333333"))),
        BANK_B,
        "original amount or applied rate is not positive",
    ),
    "original without an amount": (
        edited(BANK_B_FEB, "EUR,294.69,", "EUR,,"),
        BANK_B_FEB,
        "some but not all",
    ),
    "original without a currency": (
        edited(BANK_B_FEB, "EUR,294.69,", ",294.69,"),
        BANK_B_FEB,
        "some but not all",
    ),
    "original without a rate": (
        edited(BANK_B_FEB, "90.3100000000", ""),
        BANK_B_FEB,
        "some but not all",
    ),
    "original in INR at bank B": (edited(BANK_B_FEB, "EUR", "INR"), BANK_B_FEB, "one of AED"),
    "original in INR at bank A": (edited(BANK_A, "/ORIG/USD", "/ORIG/INR"), BANK_A, "'INR'"),
    "original in an unknown currency": (edited(BANK_A, "/ORIG/USD", "/ORIG/JPY"), BANK_A, "'JPY'"),
    "amount not orig x rate": (
        credit_edit(1, amount=Decimal("24411.58")),
        BANK_A,
        "rounded half-even",
    ),
    "another merchant at bank A": (
        credit_edit(0, merchant_id="MID0002"),
        BANK_A,
        "names MID0002, but SB00000001 is MID0001's",
    ),
    "another merchant at bank B": (
        credit_edit(2, merchant_id="MID0001"),
        BANK_B,
        "names MID0001, but SB00000003 is MID0002's",
    ),
    "INR batch credited with an original": (
        credit_edit(
            2,
            amount=Decimal("4911.50"),
            original=Original("USD", Decimal("59.00"), Decimal("83.2457627119")),
        ),
        BANK_B,
        "is a USD credit, but SB00000003 is in INR",
    ),
    "foreign batch credited without an original": (
        credit_edit(3, original=None),
        BANK_B_FEB,
        "is a INR credit, but SB00000004 is in EUR",
    ),
    "foreign batch credited in another currency": (
        edited(BANK_B_FEB, "EUR", "USD"),
        BANK_B_FEB,
        "is a USD credit, but SB00000004 is in EUR",
    ),
    "value date on a Saturday": (
        credit_edit(2, value_date=date(2026, 1, 24)),
        BANK_B,
        "not a business day",
    ),
    "value date on a holiday": (
        credit_edit(2, value_date=date(2026, 1, 26)),
        BANK_B,
        "not a business day",
    ),
}


@pytest.mark.parametrize(("build", "file", "rule"), BANK_LINES.values(), ids=BANK_LINES.keys())
def test_bank_lines(tmp_path: Path, build: Build, file: str, rule: str) -> None:
    expect_violation(tmp_path, build, file, rule)


# ------------------------------------------------------------------------------- lookups


def _world_without_early_snapshots() -> World:
    """Every weekday up to 2026-01-05 is a holiday, so the first snapshot is 2026-01-06's."""
    early = (date(2025, 12, 18) + timedelta(days=n) for n in range(19))
    return World(holidays=frozenset(day for day in early if day.weekday() < 5))


def _usd_sale_without_snapshot() -> Files:
    world = _world_without_early_snapshots()
    world.sale("SB00000001", "10.00", currency="USD", journals=0)
    return world.files()


def _usd_journal_without_snapshot() -> Files:
    world = _world_without_early_snapshots()
    world.sale("SB00000001", "10.00", currency="USD", day=date(2026, 1, 6))
    world.settle("SB00000001")
    world.settlements[0] = replace(world.settlements[0], posting_date=date(2026, 1, 2))
    return world.files()


def _expected_date_past_the_calendar() -> Files:
    world = World(period_end=date(2026, 2, 13))
    friday = date(2026, 2, 13)
    sale = world.sale("SB00000001", "10.00", journals=0)
    world.rows[sale] = replace(
        world.rows[sale],
        business_date=friday,
        txn_time_utc=datetime(2026, 2, 13, 1, tzinfo=UTC),
        settlement=Settlement("SB00000001", date(2026, 2, 17)),
    )
    return world.files()


LOOKUPS = {
    "no rate-card row": (
        edited(RATE_CARDS, "MID0001,CARD,2025-01-01,180\n", ""),
        GATEWAY,
        "no rate-card row for MID0001 CARD on or before 2026-01-05",
    ),
    "no snapshot for a gateway row": (
        _usd_sale_without_snapshot,
        GATEWAY,
        "no USD FX snapshot on or before 2026-01-05",
    ),
    "no snapshot for a settlement journal": (
        _usd_journal_without_snapshot,
        GL,
        "no USD FX snapshot on or before 2026-01-02",
    ),
    "expected settlement date past the calendar": (
        _expected_date_past_the_calendar,
        gateway_file(date(2026, 2, 13)),
        "outside business_calendar.csv",
    ),
}


@pytest.mark.parametrize(("build", "file", "rule"), LOOKUPS.values(), ids=LOOKUPS.keys())
def test_lookups(tmp_path: Path, build: Build, file: str, rule: str) -> None:
    expect_violation(tmp_path, build, file, rule)
