"""Guards of the ledger writers and formatters: bad input fails loudly, never silently."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from ledgerproof.core.money import Money
from ledgerproof.testing.chaos_generator import fmt
from ledgerproof.testing.chaos_generator.config import GeneratorConfig, load_generator_config
from ledgerproof.testing.chaos_generator.ledgers.bank_csv import BankCsvWriter
from ledgerproof.testing.chaos_generator.ledgers.bank_mt940 import Mt940Writer
from ledgerproof.testing.chaos_generator.ledgers.erp_gl import GlWriter
from ledgerproof.testing.chaos_generator.ledgers.gateway_csv import write_gateway_day
from ledgerproof.testing.chaos_generator.ledgers.monthly import MonthlyCsv
from ledgerproof.testing.chaos_generator.model import (
    BankLine,
    GatewayTxn,
    GenerationError,
    GlLine,
)
from ledgerproof.testing.chaos_generator.reference import BANK_ACCOUNTS, build_reference
from ledgerproof.testing.chaos_generator.run import generate

ROOT = Path(__file__).resolve().parents[3]
CFG = load_generator_config(ROOT / "config" / "generator" / "default.v1.yaml").model_copy(
    update={"injection_rate": Decimal(0)}  # clean data: these tests are about the writers
)
REF = build_reference(CFG, seed=42)
ACCOUNT_A, ACCOUNT_B = BANK_ACCOUNTS
MONDAY = date(2026, 1, 5)
SATURDAY = date(2026, 1, 3)


def inr(text: str) -> Money:
    return Money.of(text, "INR")


def variant(**changes: object) -> GeneratorConfig:
    return GeneratorConfig.model_validate({**CFG.model_dump(), **changes})


# ---------------------------------------------------------------- formatters


def test_amount_formats_exactly_and_never_negative_zero() -> None:
    assert fmt.amount(inr("1234.5")) == "1234.50"
    assert fmt.amount(-inr("0.00")) == "0.00"
    assert fmt.amount(Money.of(7, "JPY")) == "7"
    with pytest.raises(ValueError, match="more decimals"):
        fmt.amount(inr("1.005"))


def test_mt940_amount_uses_a_comma_and_refuses_signs() -> None:
    assert fmt.mt940_amount(inr("1234.50")) == "1234,50"
    with pytest.raises(ValueError, match="unsigned"):
        fmt.mt940_amount(inr("-1.00"))


def test_fixed_refuses_to_round() -> None:
    assert fmt.fixed(Decimal("83.25"), 6) == "83.250000"
    assert fmt.optional_fixed(None, 6) == ""
    with pytest.raises(ValueError, match="does not fit 6 decimals"):
        fmt.fixed(Decimal("83.2500001"), 6)


def test_utc_timestamp_needs_whole_second_utc() -> None:
    assert fmt.utc_timestamp(datetime(2026, 1, 1, 18, 30, tzinfo=UTC)) == "2026-01-01T18:30:00Z"
    ist = timezone(timedelta(hours=5, minutes=30))
    with pytest.raises(ValueError, match="whole-second UTC"):
        fmt.utc_timestamp(datetime(2026, 1, 1, tzinfo=ist))
    with pytest.raises(ValueError, match="whole-second UTC"):
        fmt.utc_timestamp(datetime(2026, 1, 1, 0, 0, 0, 1, tzinfo=UTC))


# ---------------------------------------------------------------- writers


def bank_line(account_id: str, value_date: date) -> BankLine:
    return BankLine(
        bank_ref="BRA00000000001",
        account_id=account_id,
        bank="A_MT940",
        value_date=value_date,
        amount=inr("10.00"),
        batch_id="SB00000001",
        merchant_id="MID0001",
        orig=None,
        rate_applied=None,
    )


def test_mt940_writer_rejects_foreign_or_misdated_lines(tmp_path: Path) -> None:
    with Mt940Writer(tmp_path, ACCOUNT_A, REF.calendar) as writer:
        with pytest.raises(ValueError, match="does not belong"):
            writer.day(MONDAY, [bank_line(ACCOUNT_A.account_id, MONDAY + timedelta(days=1))])
        with pytest.raises(ValueError, match="does not belong"):
            writer.day(MONDAY, [bank_line(ACCOUNT_B.account_id, MONDAY)])
        with pytest.raises(ValueError, match="not a business day"):
            writer.day(SATURDAY, [bank_line(ACCOUNT_A.account_id, SATURDAY)])


def test_bank_csv_writer_rejects_foreign_or_misdated_lines(tmp_path: Path) -> None:
    with (
        BankCsvWriter(tmp_path, ACCOUNT_B) as writer,
        pytest.raises(ValueError, match="does not belong"),
    ):
        writer.day(MONDAY, [bank_line(ACCOUNT_A.account_id, MONDAY)])


def gl_line(posting_date: date, functional: str) -> GlLine:
    return GlLine(
        journal_id="JE0000000001",
        line_no=1,
        journal_type="GATEWAY_TXN",
        posting_date=posting_date,
        account_code="1200",
        account_name="Gateway clearing",
        amount=inr(functional),
        functional=inr(functional),
        fx_rate=Decimal(1),
        fx_snapshot_id=None,
        reference="GTX0000000001",
        description="test",
    )


def test_gl_writer_rejects_unbalanced_or_misdated_journals(tmp_path: Path) -> None:
    with GlWriter(tmp_path) as writer:
        with pytest.raises(ValueError, match="out of balance"):
            writer.day(MONDAY, [[gl_line(MONDAY, "1.00")]])
        balanced = [gl_line(SATURDAY, "1.00"), replace(gl_line(SATURDAY, "-1.00"), line_no=2)]
        with pytest.raises(ValueError, match="posts on"):
            writer.day(MONDAY + timedelta(days=1), [balanced])


def test_monthly_files_need_increasing_days(tmp_path: Path) -> None:
    with MonthlyCsv(tmp_path, lambda d: f"x_{d:%Y-%m}.csv", ["a"]) as files:
        files.writer(MONDAY)
        with pytest.raises(ValueError, match="days must increase"):
            files.writer(MONDAY)


def test_gateway_writer_rejects_a_row_from_another_day(tmp_path: Path) -> None:
    txn = GatewayTxn(
        gateway_txn_id="GTX0000000001",
        merchant_id="MID0001",
        merchant_name="x",
        order_id="ORD0000000001",
        txn_type="SALE",
        original_txn_id=None,
        payment_method="CARD",
        txn_time_utc=datetime(2026, 1, 5, 6, 0, tzinfo=UTC),
        business_date=MONDAY,
        gross=inr("10.00"),
        mdr_rate_bps=0,
        mdr_fee=inr("0.00"),
        gst_on_mdr=inr("0.00"),
        net=inr("10.00"),
        settlement_batch_id="SB00000001",
        expected_settlement_date=MONDAY + timedelta(days=1),
    )
    with pytest.raises(ValueError, match="has business date"):
        write_gateway_day(tmp_path, MONDAY + timedelta(days=1), [txn])


# ---------------------------------------------------------------- generation guards


def test_a_config_that_makes_a_batch_net_negative_fails_loudly(tmp_path: Path) -> None:
    absurd = variant(mdr_bps_range=(9000, 9000))
    with pytest.raises(GenerationError, match="too extreme"):
        generate(42, 50, tmp_path / "out", absurd)


def test_a_settlement_after_the_statement_window_fails_loudly(tmp_path: Path) -> None:
    # One business day (Thu 2026-01-01), T+6: the value date is Fri 01-09, the calendar's
    # last day, which is one day after the statement window (01-01 .. 01-08).
    tight = variant(days=1, statement_buffer_days=7, settlement_cycle_bd=(6,))
    with pytest.raises(GenerationError, match="after the statement window"):
        generate(42, 50, tmp_path / "out", tight)
