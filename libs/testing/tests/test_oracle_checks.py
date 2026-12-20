"""Checks A1-E1 and the classification of ADR-0002 sections 3 and 4, on in-memory records.

Every expected delta is worked out by hand. The basic batch is one SALE of INR 10000.00 at
180 bps: MDR 180.00, GST 32.40, net 9787.60, due 2026-01-07.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import date
from decimal import Context, Decimal, localcontext

import pytest

from ledgerproof.core.taxonomy import SUBTYPE_CATEGORY, KeyKind
from ledgerproof.testing.oracle.checks import run_checks
from ledgerproof.testing.oracle.oracle import classify
from ledgerproof.testing.oracle.records import (
    INR_QUOTE,
    Bank,
    BankLine,
    FeeLine,
    OracleBreak,
    OracleFinding,
    Original,
    Quote,
    SettlementJournal,
    TxnJournal,
)
from libs.testing.tests.oracle_dataset import World, clean_world, residual_of

SALE = "GTX0000000001"
TXN = f"TXN:{SALE}"
BATCH_ID = "SB00000001"
BATCH = f"BATCH:{BATCH_ID}"

Finding = tuple[str, str, str | None, str | None, int | None, str | None]
"""check id, sub-type, delta amount, delta currency, delta days, snapshot id."""


def unexplained(check_id: str, amount: str | None = None, currency: str | None = None) -> Finding:
    return (check_id, "unexplained_amount_delta", amount, currency, None, None)


def money(check_id: str, subtype: str, amount: str, currency: str = "INR") -> Finding:
    return (check_id, subtype, amount, currency, None, None)


def flat(finding: OracleFinding) -> Finding:
    assert finding.category is SUBTYPE_CATEGORY[finding.subtype]
    amount = finding.delta_amount
    if amount is not None:
        assert amount.as_tuple().exponent == -2, f"{amount} is not at 2 minor units"
    return (
        finding.check_id,
        finding.subtype.value,
        None if amount is None else str(amount),
        finding.delta_currency,
        finding.delta_days,
        finding.fx_snapshot_id,
    )


def found(world: World) -> dict[str, list[Finding]]:
    """Every finding by key, in table order."""
    result: dict[str, list[Finding]] = {}
    for item in run_checks(world.dataset()).findings:
        result.setdefault(f"{item.key_kind}:{item.reference}", []).append(flat(item.finding))
    return {key: sorted(findings) for key, findings in result.items()}


def of_check(world: World, check_id: str) -> list[Finding]:
    return [f for findings in found(world).values() for f in findings if f[0] == check_id]


def one_batch(
    *, currency: str = "INR", gross: str = "10000.00", day: date = date(2026, 1, 5)
) -> World:
    world = World()
    world.sale(BATCH_ID, gross, currency=currency, day=day)
    world.settle(BATCH_ID)
    return world


def tolerate(world: World, **values: int) -> World:
    world.tolerances = replace(world.tolerances, **values)  # type: ignore[arg-type]
    return world


def edit_row(world: World, txn_id: str = SALE, **edits: object) -> None:
    world.rows[txn_id] = replace(world.rows[txn_id], **edits)  # type: ignore[arg-type]


def edit_txn_journal(world: World, index: int = 0, **edits: object) -> None:
    world.txn_journals[index] = replace(world.txn_journals[index], **edits)  # type: ignore[arg-type]


def edit_settlement(world: World, index: int = 0, **edits: object) -> None:
    world.settlements[index] = replace(world.settlements[index], **edits)  # type: ignore[arg-type]


def edit_line(world: World, index: int = 0, **edits: object) -> None:
    world.bank_lines[index] = replace(world.bank_lines[index], **edits)  # type: ignore[arg-type]


def test_clean_ledgers_have_no_findings() -> None:
    assert found(clean_world()) == {}


def test_empty_ledgers_have_no_findings() -> None:
    assert found(World()) == {}


# ------------------------------------------------------------ A: gateway row and journal


@pytest.mark.parametrize("txn_id", [SALE, "GTX0000000003"])
def test_a1_missing_txn_journal(txn_id: str) -> None:
    world = clean_world()
    world.txn_journals = [j for j in world.txn_journals if j.reference != txn_id]
    # -gross: the third row is a refund of -1000.00. D4 sums gateway rows, so it stays quiet.
    delta = {SALE: "-10000.00", "GTX0000000003": "1000.00"}[txn_id]
    assert found(world) == {f"TXN:{txn_id}": [money("A1", "missing_gl_leg", delta)]}


@pytest.mark.parametrize(("journals", "delta"), [(2, "200.00"), (4, "600.00")])
def test_a2_duplicate_txn_journals(journals: int, delta: str) -> None:
    world = World()
    world.sale(BATCH_ID, "200.00", currency="USD", journals=journals)
    world.settle(BATCH_ID)
    assert found(world) == {TXN: [money("A2", "duplicate_gl_posting", delta, "USD")]}


@pytest.mark.parametrize(
    ("over", "tolerance", "fires"),
    [
        ("0.01", 0, True),
        ("-0.01", 0, True),
        ("0.01", 1, False),
        ("-0.01", 1, False),
        ("0.02", 1, True),
        ("-0.02", 1, True),
    ],
)
def test_a3_amount_beyond_tolerance(over: str, tolerance: int, fires: bool) -> None:
    """Within tolerance nothing else fires either: A4 uses the line's own amount."""
    world = tolerate(World(), amount_tolerance_minor_units=tolerance)
    world.sale(BATCH_ID, "200.00", currency="USD", over_gl=over)
    world.settle(BATCH_ID)
    assert found(world) == ({TXN: [unexplained("A3", over, "USD")]} if fires else {})


def test_a3_hides_a4() -> None:
    world = World()
    world.sale(BATCH_ID, "10000.00", over_gl="5.00")
    world.settle(BATCH_ID)
    edit_txn_journal(world, posting_date=date(2026, 1, 6))
    assert found(world) == {TXN: [unexplained("A3", "5.00", "INR")]}


USD_JAN_5 = Quote(Decimal("83.120000"), "FXS-20260105-USD")
USD_JAN_2 = Quote(Decimal("83.110000"), "FXS-20260102-USD")


@pytest.mark.parametrize(
    ("currency", "edits"),
    [
        ("INR", {"posting_date": date(2026, 1, 6)}),
        ("INR", {"currency": "USD"}),
        ("INR", {"quote": Quote(Decimal("1.000001"), None)}),
        ("INR", {"quote": Quote(Decimal("1.000000"), "FXS-20260105-USD")}),
        ("INR", {"functional_amount": Decimal("10000.01")}),
        ("USD", {"quote": USD_JAN_2, "functional_amount": Decimal("831100.00")}),
        ("USD", {"quote": replace(USD_JAN_5, snapshot_id="FXS-20260102-USD")}),
        ("USD", {"quote": replace(USD_JAN_5, rate=Decimal("83.120001"))}),
        ("USD", {"functional_amount": Decimal("831199.99")}),
    ],
)
def test_a4_wrong_fact_on_the_right_amount(currency: str, edits: dict[str, object]) -> None:
    world = one_batch(currency=currency)
    edit_txn_journal(world, 0, **edits)
    assert found(world) == {TXN: [unexplained("A4")]}


def test_a4_functional_is_exact_at_any_tolerance() -> None:
    world = tolerate(one_batch(), amount_tolerance_minor_units=100)
    edit_txn_journal(world, functional_amount=Decimal("10000.01"))
    assert found(world) == {TXN: [unexplained("A4")]}


def test_a4_functional_rounds_half_even() -> None:
    """0.50 USD x 83.13 = 41.565 -> 41.56, and x 83.15 = 41.575 -> 41.58."""
    for day, functional in ((date(2026, 1, 6), "41.56"), (date(2026, 1, 8), "41.58")):
        world = one_batch(currency="USD", gross="0.50", day=day)
        edit_txn_journal(world, functional_amount=Decimal(functional))
        assert found(world) == {}


def test_a_checks_compare_the_lowest_journal_only() -> None:
    world = World()
    world.sale(BATCH_ID, "10000.00", journals=2)
    world.settle(BATCH_ID)
    wrong = date(2026, 1, 6)
    edit_txn_journal(world, 1, posting_date=wrong)
    duplicate = money("A2", "duplicate_gl_posting", "10000.00")
    assert found(world) == {TXN: [duplicate]}
    edit_txn_journal(world, 0, posting_date=wrong)
    assert found(world) == {TXN: [duplicate, unexplained("A4")]}


def _orphan_journals(world: World, *amounts: tuple[str, str]) -> None:
    for number, (amount, currency) in enumerate(amounts):
        quote = world.quote(currency, date(2026, 1, 5))
        world.txn_journals.append(
            TxnJournal(
                f"JE900000000{number}",
                date(2026, 1, 5),
                "GTX9999999999",
                currency,
                Decimal(amount),
                Decimal(amount),
                quote,
            )
        )


@pytest.mark.parametrize(
    ("amounts", "expected"),
    [
        ([("100.00", "USD")], ("100.00", "USD")),
        ([("100.00", "INR"), ("-30.00", "INR"), ("5.00", "INR")], ("75.00", "INR")),
        ([("100.00", "INR"), ("10.00", "USD")], (None, None)),
    ],
)
def test_a5_orphan_txn_journals(
    amounts: list[tuple[str, str]], expected: tuple[str | None, str | None]
) -> None:
    """Never A2, however many there are."""
    world = one_batch()
    _orphan_journals(world, *amounts)
    assert found(world) == {"TXN:GTX9999999999": [unexplained("A5", *expected)]}


# ------------------------------------------------------------- B: fees, GST, arithmetic


def test_b1_sums_the_whole_batch() -> None:
    """Two SALEs at 200 instead of 180 bps, and a refund that has no fees.

    (200.00 + 36.00) - (180.00 + 32.40) = 23.60; (50.01 + 9.00) - (45.01 + 8.10) = 5.90.
    """
    world = World()
    first = world.sale(BATCH_ID, "10000.00", over_bps=20)
    world.sale(BATCH_ID, "2500.50", over_bps=20)
    world.refund(first, "100.00", batched=True)
    world.settle(BATCH_ID)
    assert found(world) == {BATCH: [money("B1", "mdr_rate_change_unannounced", "29.50")]}


def test_b1_one_wrong_row_counts_every_sale_of_its_batch() -> None:
    """The second row's GST is 0.01 too high: B2 on its own key, and part of B1's sum."""
    world = World()
    world.sale(BATCH_ID, "10000.00", over_bps=20)
    second = world.sale(BATCH_ID, "10000.00", over_gst="0.01")
    world.settle(BATCH_ID)
    assert found(world) == {
        BATCH: [money("B1", "mdr_rate_change_unannounced", "23.61")],
        f"TXN:{second}": [money("B2", "gst_rounding", "0.01")],
    }


def test_b1_wrong_bps_with_the_same_fee() -> None:
    """INR 0.10 at 180 or 200 bps is an MDR of 0.00: the rate alone is the finding."""
    world = World()
    world.sale(BATCH_ID, "0.10", over_bps=20)
    world.settle(BATCH_ID)
    assert found(world) == {BATCH: [money("B1", "mdr_rate_change_unannounced", "0.00")]}


@pytest.mark.parametrize(
    ("over", "tolerance", "fires"),
    [
        ("0.01", 0, True),
        ("0.01", 1, False),
        ("-0.01", 1, False),
        ("0.02", 1, True),
        ("-0.02", 1, True),
    ],
)
def test_b1_fee_tolerance(over: str, tolerance: int, fires: bool) -> None:
    world = tolerate(World(), fee_tolerance_minor_units=tolerance)
    world.sale(BATCH_ID, "10000.00")
    edit_row(world, mdr=Decimal("180.00") + Decimal(over), net=Decimal("9787.60") - Decimal(over))
    world.settle(BATCH_ID)
    expected = {BATCH: [money("B1", "mdr_rate_change_unannounced", over)]} if fires else {}
    assert found(world) == expected


def test_b1_uses_the_rate_in_force_on_the_business_date() -> None:
    """The card changes from 180 to 200 bps on 2026-01-15; 180 bps is wrong from then on."""
    world = World()
    for number, day in enumerate((date(2026, 1, 14), date(2026, 1, 15)), start=1):
        txn_id = world.sale(f"SB0000000{number}", "10000.00", day=day)
        edit_row(
            world,
            txn_id,
            mdr_rate_bps=180,
            mdr=Decimal("180.00"),
            gst=Decimal("32.40"),
            net=Decimal("9787.60"),
        )
        world.settle(f"SB0000000{number}")
    expected = money("B1", "mdr_rate_change_unannounced", "-23.60")
    assert found(world) == {"BATCH:SB00000002": [expected]}


@pytest.mark.parametrize(
    ("over", "band", "check_id"),
    [
        ("0.01", 1, "B2"),
        ("-0.01", 1, "B2"),
        ("0.02", 1, "B3"),
        ("-0.02", 1, "B3"),
        ("0.01", 0, "B3"),
        ("0.02", 2, "B2"),
        ("0.03", 2, "B3"),
    ],
)
def test_b2_b3_gst_band(over: str, band: int, check_id: str) -> None:
    """Inside the band it is rounding; outside, B3's delta is what the net is short of."""
    world = tolerate(World(), gst_rounding_band_minor_units=band)
    world.sale(BATCH_ID, "200.00", currency="USD", over_gst=over)
    world.settle(BATCH_ID)
    if check_id == "B2":
        expected = money("B2", "gst_rounding", over, "USD")
    else:
        expected = unexplained("B3", str(-Decimal(over)), "USD")
    assert found(world) == {TXN: [expected]}


def test_b2_measures_gst_against_the_charged_mdr() -> None:
    """Fee tolerance 3: an MDR of 180.03 is right, and its GST is 32.41 (32.4054)."""
    world = tolerate(World(), fee_tolerance_minor_units=3)
    world.sale(BATCH_ID, "10000.00")
    edit_row(world, mdr=Decimal("180.03"), gst=Decimal("32.41"), net=Decimal("9787.56"))
    world.settle(BATCH_ID)
    assert found(world) == {}


def test_b3_wrong_net_on_a_sale() -> None:
    world = World()
    world.sale(BATCH_ID, "10000.00")
    edit_row(world, net=Decimal("9787.61"))
    world.settle(BATCH_ID)
    assert found(world) == {TXN: [unexplained("B3", "0.01", "INR")]}


def test_b3_wrong_net_with_a_wrong_mdr_and_gst() -> None:
    """GST is only judged when the MDR is right; the net is compared with the contract's."""
    world = World()
    world.sale(BATCH_ID, "10000.00", over_bps=20, over_gst="9.00")
    edit_row(world, net=Decimal("9750.00"))
    world.settle(BATCH_ID)
    assert found(world) == {
        BATCH: [money("B1", "mdr_rate_change_unannounced", "32.60")],
        TXN: [unexplained("B3", "-37.60", "INR")],
    }


def test_b2_and_b3_on_one_row() -> None:
    world = World()
    world.sale(BATCH_ID, "10000.00", over_gst="0.01")
    edit_row(world, net=Decimal("9787.60"))
    world.settle(BATCH_ID)
    assert found(world) == {
        TXN: [money("B2", "gst_rounding", "0.01"), unexplained("B3", "0.00", "INR")]
    }


@pytest.mark.parametrize(
    ("edits", "delta"),
    [
        ({"mdr_rate_bps": 180}, "0.00"),
        ({"mdr": Decimal("1.00"), "net": Decimal("-1001.00")}, "-1.00"),
        ({"gst": Decimal("-1.00"), "net": Decimal("-999.00")}, "1.00"),
        ({"net": Decimal("-999.00")}, "1.00"),
    ],
)
def test_b3_fees_or_net_of_a_refund(edits: dict[str, object], delta: str) -> None:
    world = World()
    sale = world.sale(BATCH_ID, "10000.00")
    refund = world.refund(sale, "1000.00", batched=True)
    edit_row(world, refund, **edits)
    world.settle(BATCH_ID)
    assert found(world) == {f"TXN:{refund}": [unexplained("B3", delta, "INR")]}


# ------------------------------------------------------------------- C: batch and bank


def test_c1_missing_bank_line_with_its_journal_posted() -> None:
    """The journal can be checked against everything but the line."""
    world = World()
    world.sale(BATCH_ID, "200.00", currency="USD")
    world.settle(BATCH_ID, lines=0)
    assert found(world) == {BATCH: [money("C1", "missing_bank_leg", "-195.75", "USD")]}


def test_c1_and_d1_missing_bank_leg() -> None:
    world = World()
    world.sale(BATCH_ID, "10000.00")
    assert found(world) == {
        BATCH: [
            money("C1", "missing_bank_leg", "-9787.60"),
            money("D1", "missing_gl_leg", "-9787.60"),
        ]
    }


def test_c2_duplicate_bank_lines_in_inr() -> None:
    """Two more credits of 195.75 USD x 83.14 = 16274.655, a tie that rounds to 16274.66."""
    world = World()
    world.sale(BATCH_ID, "200.00", currency="USD")
    world.settle(BATCH_ID, lines=3)
    assert found(world) == {BATCH: [money("C2", "duplicate_bank_line", "32549.32")]}


def test_c2_the_primary_line_has_the_lowest_ref() -> None:
    world = World()
    world.sale(BATCH_ID, "10000.00")
    world.settle(BATCH_ID, lines=2)
    edit_line(world, 1, amount=Decimal("50.00"), value_date=date(2026, 1, 30))
    assert found(world) == {BATCH: [money("C2", "duplicate_bank_line", "50.00")]}


def timing(subtype: str, days: int) -> Finding:
    return ("C3", subtype, None, None, days, None)


@pytest.mark.parametrize(
    ("day", "lag", "expected"),
    [
        (date(2026, 1, 5), 1, timing("settlement_lag_T+2", 1)),
        (date(2026, 1, 5), 2, timing("settlement_lag_T+2", 2)),
        (date(2026, 1, 5), -1, timing("settlement_lag_T+2", -1)),
        # Due Friday 23rd; Monday 26th is a holiday, so +1 is Tuesday 27th.
        (date(2026, 1, 21), 1, timing("settlement_lag_T+2", 1)),
        # Due Friday 30 January: one day later is February.
        (date(2026, 1, 28), 1, timing("settlement_lag_cross_month", 1)),
        # Due Monday 2 February: one day early is January.
        (date(2026, 1, 29), -1, timing("settlement_lag_cross_month", -1)),
    ],
)
def test_c3_value_date_off_the_expected_date(day: date, lag: int, expected: Finding) -> None:
    world = World()
    world.sale(BATCH_ID, "10000.00", day=day)
    world.settle(BATCH_ID, lag=lag)
    assert found(world) == {BATCH: [expected]}


@pytest.mark.parametrize(("lag", "fires"), [(1, False), (-1, False), (2, True), (-2, True)])
def test_c3_tolerance(lag: int, fires: bool) -> None:
    world = tolerate(World(), settlement_date_tolerance_bd=1)
    world.sale(BATCH_ID, "10000.00")
    world.settle(BATCH_ID, lag=lag)
    assert found(world) == ({BATCH: [timing("settlement_lag_T+2", lag)]} if fires else {})


@pytest.mark.parametrize(
    ("amount", "delta"),
    [
        # 200.00 USD x 83.14 = 16628.00, and 25 bps of it is 41.57 exactly.
        ("16586.43", None),
        ("16669.57", None),
        ("16586.42", "-41.58"),
        ("16669.58", "41.58"),
    ],
)
def test_c4_exactly_25_bps_is_clean(amount: str, delta: str | None) -> None:
    world = one_batch(currency="USD")
    original = Original("USD", Decimal("200.00"), Decimal("1.0000000000"))
    edit_line(world, amount=Decimal(amount), original=original)
    expected = [] if delta is None else [money("C4", "fx_spread_beyond_tolerance", delta)]
    assert of_check(world, "C4") == expected


def test_c4_compares_without_rounding_but_rounds_its_delta() -> None:
    """0.50 USD x 83.13 = 41.565. At 0 bps a credit of 41.56 is off by 0.005, yet the
    delta is taken from the rounded 41.56.
    """
    world = tolerate(World(), fx_tolerance_bps=0)
    world.sale(BATCH_ID, "0.50", currency="USD", day=date(2026, 1, 2))
    world.settle(BATCH_ID)
    original = Original("USD", Decimal("0.50"), Decimal("83.1200000000"))
    assert world.bank_lines[0].value_date == date(2026, 1, 6)
    edit_line(world, amount=Decimal("41.56"), original=original)
    assert of_check(world, "C4") == [money("C4", "fx_spread_beyond_tolerance", "0.00")]


def test_c4_spread() -> None:
    """300 bps: 195.75 USD x 80.6458 = 15786.41535 -> 15786.42, against 16274.66 at mid."""
    world = World()
    world.sale(BATCH_ID, "200.00", currency="USD")
    world.settle(BATCH_ID, spread_bps=300)
    assert found(world) == {BATCH: [money("C4", "fx_spread_beyond_tolerance", "-488.24")]}


@pytest.mark.parametrize("currency", ["INR", "USD"])
@pytest.mark.parametrize(
    ("short", "tolerance", "fires"),
    [
        ("0.01", 0, True),
        ("-0.01", 0, True),
        ("0.01", 1, False),
        ("-0.01", 1, False),
        ("0.02", 1, True),
        ("-0.02", 1, True),
    ],
)
def test_c5_received_is_not_the_net(currency: str, short: str, tolerance: int, fires: bool) -> None:
    """Received is the original amount of a foreign line, the amount of an INR one."""
    world = tolerate(World(), amount_tolerance_minor_units=tolerance)
    world.sale(BATCH_ID, "10000.00", currency=currency)
    world.settle(BATCH_ID, short=short)
    delta = str(-Decimal(short))
    assert found(world) == ({BATCH: [unexplained("C5", delta, currency)]} if fires else {})


def _orphan_line(ref: str, amount: str, value_date: date) -> BankLine:
    return BankLine(ref, Bank.B_CSV, value_date, Decimal(amount), "SB99999999", "MID0001", None)


def test_c6_orphan_bank_lines() -> None:
    """Never C2, however many there are, and never C7."""
    world = one_batch()
    world.bank_lines.append(_orphan_line("BRB00000000008", "100.00", date(2026, 1, 9)))
    world.bank_lines.append(_orphan_line("BRB00000000009", "20.50", date(2026, 1, 8)))
    assert found(world) == {"BATCH:SB99999999": [unexplained("C6", "120.50", "INR")]}


def test_c7_credit_at_the_wrong_bank() -> None:
    """The journal books the merchant's own bank, so only the bank line is wrong."""
    world = World()
    world.sale(BATCH_ID, "10000.00")
    world.settle(BATCH_ID, bank=Bank.B_CSV)
    assert found(world) == {BATCH: [unexplained("C7")]}
    edit_settlement(world, bank_account_code="1102")
    assert found(world) == {BATCH: [unexplained("C7"), unexplained("D4")]}


def test_c7_looks_at_the_primary_line_only() -> None:
    world = World()
    world.sale(BATCH_ID, "10000.00")
    world.settle(BATCH_ID, lines=2)
    edit_line(world, 1, bank=Bank.B_CSV, bank_ref="BRB00000000002")
    assert found(world) == {BATCH: [money("C2", "duplicate_bank_line", "9787.60")]}


# ------------------------------------------------------- D: batch and settlement journal


def test_d1_missing_settlement_journal() -> None:
    world = World()
    world.sale(BATCH_ID, "200.00", currency="USD")
    world.settle(BATCH_ID, journals=0)
    assert found(world) == {BATCH: [money("D1", "missing_gl_leg", "-195.75", "USD")]}


def test_d2_duplicate_settlement_journals() -> None:
    """Σ of the bank lines - the primary's; the later journals are not compared."""
    world = World()
    world.sale(BATCH_ID, "200.00", currency="USD")
    world.settle(BATCH_ID, journals=3)
    edit_settlement(world, 2, bank_amount=Decimal("1.00"), posting_date=date(2026, 1, 30))
    assert found(world) == {BATCH: [money("D2", "duplicate_gl_posting", "16275.66")]}


def _two_usd_sales() -> World:
    """MDR 3.60 + 1.80 = 5.40 and GST 0.65 + 0.32 = 0.97, due on 2026-01-07 (mid 83.14)."""
    world = World()
    world.sale(BATCH_ID, "200.00", currency="USD")
    world.sale(BATCH_ID, "99.99", currency="USD")
    return world


def test_d3_snapshot_of_another_day() -> None:
    """At 83.13: 448.90 + 80.64; at 83.14: 448.96 + 80.65. Each line is rounded first."""
    world = _two_usd_sales()
    world.settle(BATCH_ID, stale=1)
    expected = ("D3", "fx_snapshot_mismatch", "-0.07", "INR", None, "FXS-20260106-USD")
    assert found(world) == {BATCH: [expected]}


def test_d3_follows_the_posting_date() -> None:
    """Posted a day late on that day's own snapshot: the snapshot is right, the date not."""
    world = _two_usd_sales()
    world.settle(BATCH_ID)
    late = date(2026, 1, 8)
    quote = world.quote("USD", late)
    edit_settlement(
        world,
        posting_date=late,
        mdr=replace(world.settlements[0].mdr, quote=quote, functional_amount=Decimal("449.01")),
        gst=replace(world.settlements[0].gst, quote=quote, functional_amount=Decimal("80.66")),
    )
    assert found(world) == {BATCH: [unexplained("D4")]}


def test_d3_needs_the_batch_currency() -> None:
    """USD batch, fees posted in EUR on a stale EUR snapshot: only D4 says so."""
    world = _two_usd_sales()
    world.settle(BATCH_ID, stale=1)
    edit_settlement(world, currency="EUR")
    assert found(world) == {BATCH: [unexplained("D4")]}


def test_d3_with_a_right_1300_is_also_d4() -> None:
    world = _two_usd_sales()
    world.settle(BATCH_ID, stale=1)
    right = Quote(Decimal("83.140000"), "FXS-20260107-USD")
    gst = replace(world.settlements[0].gst, quote=right, functional_amount=Decimal("80.65"))
    edit_settlement(world, gst=gst)
    expected = ("D3", "fx_snapshot_mismatch", "-0.06", "INR", None, "FXS-20260106-USD")
    assert found(world) == {BATCH: [expected, unexplained("D4")]}


def test_d4_stale_1300_alone() -> None:
    world = _two_usd_sales()
    world.settle(BATCH_ID)
    stale = Quote(Decimal("83.130000"), "FXS-20260106-USD")
    gst = replace(world.settlements[0].gst, quote=stale, functional_amount=Decimal("80.64"))
    edit_settlement(world, gst=gst)
    assert found(world) == {BATCH: [unexplained("D4")]}


JournalEdit = Callable[[SettlementJournal], SettlementJournal]


def _posted_in_inr(j: SettlementJournal) -> SettlementJournal:
    """Fees of a foreign batch booked as if they were INR, consistently."""
    mdr = FeeLine(j.mdr.amount, j.mdr.amount, INR_QUOTE)
    gst = FeeLine(j.gst.amount, j.gst.amount, INR_QUOTE)
    return replace(j, currency="INR", mdr=mdr, gst=gst)


def _both_quotes(rate: str, snapshot_id: str | None) -> JournalEdit:
    quote = Quote(Decimal(rate), snapshot_id)
    return lambda j: replace(j, mdr=replace(j.mdr, quote=quote), gst=replace(j.gst, quote=quote))


D4_INR: dict[str, JournalEdit] = {
    "posting date": lambda j: replace(j, posting_date=date(2026, 1, 8)),
    "bank amount": lambda j: replace(j, bank_amount=j.bank_amount + Decimal("0.01")),
    "bank account": lambda j: replace(j, bank_account_code="1102"),
    "currency": lambda j: replace(j, currency="USD"),
    "5100 amount": lambda j: replace(
        j,
        mdr=replace(j.mdr, amount=Decimal("180.01"), functional_amount=Decimal("180.01")),
    ),
    "1300 amount": lambda j: replace(
        j, gst=replace(j.gst, amount=Decimal("32.39"), functional_amount=Decimal("32.39"))
    ),
    "1200 amount": lambda j: replace(j, clearing_amount=Decimal("-10000.01")),
    "1200 functional": lambda j: replace(j, clearing_functional_amount=Decimal("-9999.99")),
    "5100 functional": lambda j: replace(
        j, mdr=replace(j.mdr, functional_amount=Decimal("180.01"))
    ),
    "1300 functional": lambda j: replace(j, gst=replace(j.gst, functional_amount=Decimal("32.41"))),
    "rate": _both_quotes("1.000001", None),
    "snapshot on an INR line": _both_quotes("1.000000", "FXS-20260107-USD"),
    "residual account": lambda j: replace(j, residual_account_code="7100"),
}


@pytest.mark.parametrize("edit", D4_INR.values(), ids=D4_INR.keys())
def test_d4_one_difference_on_an_inr_batch(edit: JournalEdit) -> None:
    world = one_batch()
    world.settlements[0] = edit(world.settlements[0])
    assert found(world) == {BATCH: [unexplained("D4")]}


D4_USD: dict[str, JournalEdit] = {
    "rate not its snapshot's": lambda j: replace(
        j,
        mdr=replace(
            j.mdr,
            quote=Quote(Decimal("83.150000"), "FXS-20260107-USD"),
            functional_amount=Decimal("449.01"),
        ),
        gst=replace(
            j.gst,
            quote=Quote(Decimal("83.150000"), "FXS-20260107-USD"),
            functional_amount=Decimal("80.66"),
        ),
    ),
    "lines in INR": _posted_in_inr,
    "residual account": lambda j: replace(j, residual_account_code="1999"),
}


@pytest.mark.parametrize("edit", D4_USD.values(), ids=D4_USD.keys())
def test_d4_one_difference_on_a_usd_batch(edit: JournalEdit) -> None:
    world = _two_usd_sales()
    world.settle(BATCH_ID)
    world.settlements[0] = edit(world.settlements[0])
    assert found(world) == {BATCH: [unexplained("D4")]}


@pytest.mark.parametrize(("over", "fires"), [("0.01", False), ("-0.01", False), ("0.02", True)])
@pytest.mark.parametrize("field", ["bank", "5100", "1300", "1200", "1200 functional"])
def test_d4_amount_tolerance(field: str, over: str, fires: bool) -> None:
    """Amounts and the 1200 functional total get the tolerance; a fee line's functional
    amount follows its own amount, so it stays right.
    """
    world = tolerate(one_batch(), amount_tolerance_minor_units=1)
    j = world.settlements[0]
    off = Decimal(over)
    mdr = replace(j.mdr, amount=j.mdr.amount + off, functional_amount=j.mdr.functional_amount + off)
    gst = replace(j.gst, amount=j.gst.amount + off, functional_amount=j.gst.functional_amount + off)
    edits = {
        "bank": replace(j, bank_amount=j.bank_amount + off),
        "5100": replace(j, mdr=mdr),
        "1300": replace(j, gst=gst),
        "1200": replace(j, clearing_amount=j.clearing_amount + off),
        "1200 functional": replace(
            j, clearing_functional_amount=j.clearing_functional_amount + off
        ),
    }
    world.settlements[0] = edits[field]
    assert found(world) == ({BATCH: [unexplained("D4")]} if fires else {})


def test_d4_fee_functional_is_exact_at_any_tolerance() -> None:
    world = tolerate(one_batch(), amount_tolerance_minor_units=100)
    mdr = replace(world.settlements[0].mdr, functional_amount=Decimal("180.01"))
    edit_settlement(world, mdr=mdr)
    assert found(world) == {BATCH: [unexplained("D4")]}


def test_d4_sums_gateway_rows_whatever_was_posted_for_them() -> None:
    world = World()
    world.sale(BATCH_ID, "10000.00", journals=0)
    world.sale(BATCH_ID, "10000.00", journals=2)
    world.sale(BATCH_ID, "10000.00", over_gl="7.00")
    world.settle(BATCH_ID)
    assert set(found(world)) == {f"TXN:GTX000000000{n}" for n in (1, 2, 3)}


def _orphan_settlement(world: World, journal_id: str, amount: str, day: date) -> None:
    world.settlements.append(
        replace(
            world.settlements[0],
            journal_id=journal_id,
            posting_date=day,
            reference="SB99999999",
            bank_amount=Decimal(amount),
        )
    )


def test_d5_orphan_settlement_journals() -> None:
    """Never D2, and the key is shared with orphan bank lines of the same batch id."""
    world = one_batch()
    _orphan_settlement(world, "JE9000000001", "100.00", date(2026, 1, 9))
    _orphan_settlement(world, "JE9000000002", "-30.00", date(2026, 1, 7))
    d5 = unexplained("D5", "70.00", "INR")
    assert found(world) == {"BATCH:SB99999999": [d5]}
    world.bank_lines.append(_orphan_line("BRB00000000009", "20.50", date(2026, 1, 8)))
    assert found(world) == {"BATCH:SB99999999": [unexplained("C6", "20.50", "INR"), d5]}


# ---------------------------------------------------------------- E: unbatched refunds


def _netted(world: World, batch_id: str, refunded: str, **settle: str) -> str:
    """A batch whose credit is short of ``refunded``, and the refund that explains it."""
    sale = world.sale(batch_id, "10000.00")
    refund = world.refund(sale, refunded)
    world.settle(batch_id, short=settle.get("short", refunded))
    return refund


def netted(amount: str, currency: str = "INR") -> Finding:
    return money("C5", "partial_refund_netted", amount, currency)


def test_e_attributes_the_one_matching_refund() -> None:
    world = World()
    refund = _netted(world, BATCH_ID, "1000.00")
    assert found(world) == {BATCH: [netted("-1000.00")]}
    assert run_checks(world.dataset()).attributed == {BATCH_ID: refund}


def test_e1_refund_that_matches_no_shortfall() -> None:
    world = World()
    refund = _netted(world, BATCH_ID, "1000.00", short="999.99")
    assert found(world) == {
        BATCH: [unexplained("C5", "-999.99", "INR")],
        f"TXN:{refund}": [unexplained("E1", "-1000.00", "INR")],
    }
    assert run_checks(world.dataset()).attributed == {}


def test_e1_two_refunds_match_one_shortfall() -> None:
    world = World()
    first = _netted(world, BATCH_ID, "1000.00")
    second = world.refund(world.sale("SB00000002", "5000.00"), "1000.00")
    world.settle("SB00000002")
    e1 = unexplained("E1", "-1000.00", "INR")
    assert found(world) == {
        BATCH: [unexplained("C5", "-1000.00", "INR")],
        f"TXN:{first}": [e1],
        f"TXN:{second}": [e1],
    }


def test_e1_one_refund_matches_two_shortfalls() -> None:
    world = World()
    refund = _netted(world, BATCH_ID, "1000.00")
    world.sale("SB00000002", "5000.00")
    world.settle("SB00000002", short="1000.00")
    c5 = unexplained("C5", "-1000.00", "INR")
    assert found(world) == {
        BATCH: [c5],
        "BATCH:SB00000002": [c5],
        f"TXN:{refund}": [unexplained("E1", "-1000.00", "INR")],
    }


@pytest.mark.parametrize(
    ("merchant", "currency"), [("MID0002", "INR"), ("MID0001", "USD")], ids=["merchant", "currency"]
)
def test_e1_shortfall_of_another_merchant_or_currency(merchant: str, currency: str) -> None:
    world = World()
    world.sale(BATCH_ID, "10000.00")
    refund = world.refund(SALE, "1000.00")
    world.settle(BATCH_ID)
    world.sale("SB00000002", "5000.00", merchant=merchant, currency=currency)
    world.settle("SB00000002", short="1000.00")
    assert found(world) == {
        "BATCH:SB00000002": [unexplained("C5", "-1000.00", currency)],
        f"TXN:{refund}": [unexplained("E1", "-1000.00", "INR")],
    }


def test_a_netted_refund_keeps_its_own_findings() -> None:
    """Its journal is missing: that is a break of its own, whatever batch it belongs to."""
    world = World()
    refund = _netted(world, BATCH_ID, "1000.00")
    world.txn_journals = [j for j in world.txn_journals if j.reference != refund]
    assert found(world) == {
        BATCH: [netted("-1000.00")],
        f"TXN:{refund}": [money("A1", "missing_gl_leg", "1000.00")],
    }


def test_checks_are_exact_beyond_28_digits() -> None:
    """A 27-digit USD sale: at Python's default 28 digits its INR total would be rounded."""
    with localcontext(Context(prec=100)):
        world = one_batch(currency="USD", gross="1234567890123456789012345.67")
    assert found(world) == {}
    with localcontext(Context(prec=100)):
        total = world.settlements[0].clearing_functional_amount + Decimal("0.01")
    edit_settlement(world, clearing_functional_amount=total)
    assert found(world) == {BATCH: [unexplained("D4")]}


# -------------------------------------------------------------- section 4: classification


def breaks(world: World) -> dict[str, OracleBreak]:
    result = classify(world.dataset())
    assert [b.break_key for b in result] == sorted(b.break_key for b in result)
    for item in result:
        winner = item.contributing_findings[0]
        assert (item.category, item.subtype) == (winner.category, winner.subtype)
        assert (item.delta_amount, item.delta_currency) == (
            winner.delta_amount,
            winner.delta_currency,
        )
        assert (item.delta_days, item.fx_snapshot_id) == (winner.delta_days, winner.fx_snapshot_id)
    return {item.break_key: item for item in result}


def check_ids(item: OracleBreak) -> list[str]:
    return [finding.check_id for finding in item.contributing_findings]


Pattern = dict[str, object]
JAN_28 = date(2026, 1, 28)  # due on 2026-01-30, so a lag of one day crosses the month

# Section 4.5: pair, currency, expected checks (winner first), winning sub-type.
BATCH_PAIRS = [
    (1, "T2 MDR", "INR", "C3 B1", "settlement_lag_T+2"),
    (2, "T2 FXS", "USD", "C3 C4", "settlement_lag_T+2"),
    (3, "T2 FXN", "USD", "C3 D3", "settlement_lag_T+2"),
    (4, "T2 DUPB", "INR", "C2 C3", "duplicate_bank_line"),
    (5, "T2 PRN", "INR", "C3 C5", "settlement_lag_T+2"),
    (6, "XM MDR", "INR", "C3 B1", "settlement_lag_cross_month"),
    (7, "XM FXS", "USD", "C3 C4", "settlement_lag_cross_month"),
    (8, "XM FXN", "USD", "C3 D3", "settlement_lag_cross_month"),
    (9, "XM DUPB", "USD", "C2 C3", "duplicate_bank_line"),
    (10, "XM PRN", "INR", "C3 C5", "settlement_lag_cross_month"),
    (11, "MDR FXS", "USD", "C4 B1", "fx_spread_beyond_tolerance"),
    (12, "MDR FXN", "USD", "D3 B1", "fx_snapshot_mismatch"),
    (13, "MDR DUPB", "INR", "C2 B1", "duplicate_bank_line"),
    (14, "MDR MBL", "INR", "C1 D1 B1", "missing_bank_leg"),
    (15, "MDR PRN", "INR", "B1 C5", "mdr_rate_change_unannounced"),
    (16, "FXS FXN", "USD", "C4 D3", "fx_spread_beyond_tolerance"),
    (17, "FXS DUPB", "USD", "C2 C4", "duplicate_bank_line"),
    (18, "FXS PRN", "USD", "C4 C5", "fx_spread_beyond_tolerance"),
    (19, "FXN DUPB", "USD", "C2 D3", "duplicate_bank_line"),
    (20, "FXN PRN", "USD", "D3 C5", "fx_snapshot_mismatch"),
    (21, "DUPB PRN", "INR", "C2 C5", "duplicate_bank_line"),
]


def _patterned_batch(patterns: set[str], currency: str) -> tuple[World, str | None]:
    """One batch carrying the named section 5 patterns, and its netted refund if any."""
    world = World()
    over_bps = 20 if "MDR" in patterns else 0
    sale = world.sale(BATCH_ID, "10000.00", currency=currency, day=JAN_28, over_bps=over_bps)
    if "T2" in patterns:  # an early date, so that two days later is the same month
        world = World()
        sale = world.sale(BATCH_ID, "10000.00", currency=currency, over_bps=over_bps)
    refund = world.refund(sale, "1000.00") if "PRN" in patterns else None
    if "MBL" not in patterns:
        world.settle(
            BATCH_ID,
            lag=2 if "T2" in patterns else int("XM" in patterns),
            spread_bps=100 if "FXS" in patterns else 0,
            stale=3 if "FXN" in patterns else 0,
            short="1000.00" if refund else "0.00",
            lines=2 if "DUPB" in patterns else 1,
        )
    return world, refund


@pytest.mark.parametrize(
    ("pair", "currency", "checks", "subtype"),
    [row[1:] for row in BATCH_PAIRS],
    ids=[f"{row[0]}: {row[1]}" for row in BATCH_PAIRS],
)
def test_collision_of_two_batch_patterns(
    pair: str, currency: str, checks: str, subtype: str
) -> None:
    world, refund = _patterned_batch(set(pair.split()), currency)
    result = breaks(world)
    assert list(result) == [BATCH]
    assert check_ids(result[BATCH]) == checks.split()
    assert result[BATCH].subtype == subtype
    assert result[BATCH].gateway_txn_ids == (SALE, refund) if refund else (SALE,)
    for finding in result[BATCH].contributing_findings:
        if finding.check_id == "C5":
            assert finding.subtype == "partial_refund_netted"


def test_a_missing_bank_leg_leaves_its_refund_unattributed() -> None:
    """MBL + PRN of section 4.5: the refund is an E1 break of its own."""
    world, refund = _patterned_batch({"MBL", "PRN"}, "INR")
    result = breaks(world)
    assert {key: check_ids(item) for key, item in result.items()} == {
        BATCH: ["C1", "D1"],
        f"TXN:{refund}": ["E1"],
    }


@pytest.mark.parametrize(
    ("sale", "checks", "subtype"),
    [
        ({"over_gst": "0.01", "journals": 0}, "A1 B2", "missing_gl_leg"),
        ({"over_gst": "0.01", "journals": 2}, "A2 B2", "duplicate_gl_posting"),
        ({"over_gst": "0.01", "over_gl": "5.00"}, "B2 A3", "gst_rounding"),
        ({"over_gl": "5.00", "journals": 2}, "A2 A3", "duplicate_gl_posting"),
    ],
    ids=["22: GSTR MGL", "23: GSTR DUPG", "24: GSTR UNX", "25: DUPG UNX"],
)
def test_collision_of_two_txn_patterns(sale: Pattern, checks: str, subtype: str) -> None:
    world = World()
    world.sale(BATCH_ID, "10000.00", **sale)  # type: ignore[arg-type]
    world.settle(BATCH_ID)
    result = breaks(world)
    assert list(result) == [TXN]
    assert check_ids(result[TXN]) == checks.split()
    assert result[TXN].subtype == subtype


def test_fields_of_a_batch_break() -> None:
    """T2 + FXN + a duplicate journal: the winner's fields, and the whole footprint."""
    world = _two_usd_sales()
    world.settle(BATCH_ID, lag=2, stale=3, journals=2)
    item = breaks(world)[BATCH]
    assert item.key_kind is KeyKind.BATCH
    assert check_ids(item) == ["D2", "C3", "D3"]
    assert item.batch_id == BATCH_ID
    assert item.valid_date == date(2026, 1, 7), "the expected date, not the value date"
    assert item.gateway_txn_ids == ("GTX0000000001", "GTX0000000002")
    assert item.bank_line_refs == ("BRA00000000001",)
    assert residual_of(world.settlements[0]) != 0
    assert item.gl_line_refs == tuple(
        f"{journal}:{n}" for journal in ("JE0000000003", "JE0000000004") for n in range(1, 6)
    )
    assert (item.delta_days, item.fx_snapshot_id) == (None, None), "D2 won"
    by_check = {f.check_id: f for f in item.contributing_findings}
    assert by_check["C3"].delta_days == 2
    assert by_check["D3"].fx_snapshot_id == "FXS-20260106-USD"


def test_fields_of_a_txn_break() -> None:
    world = World()
    world.sale(BATCH_ID, "10000.00", journals=2)
    world.settle(BATCH_ID)
    item = breaks(world)[TXN]
    assert item.key_kind is KeyKind.TXN
    assert item.batch_id == BATCH_ID
    assert item.valid_date == date(2026, 1, 5)
    assert item.gateway_txn_ids == (SALE,)
    assert item.bank_line_refs == ()
    assert item.gl_line_refs == (
        "JE0000000001:1",
        "JE0000000001:2",
        "JE0000000002:1",
        "JE0000000002:2",
    )


def test_fields_of_an_unbatched_refund() -> None:
    world = one_batch()
    refund = world.refund(SALE, "1000.00")
    item = breaks(world)[f"TXN:{refund}"]
    assert (item.batch_id, item.valid_date) == (None, date(2026, 1, 5))
    assert item.gateway_txn_ids == (refund,)


def test_fields_of_orphan_keys() -> None:
    """No batch, and the earliest date of any record of the key."""
    world = one_batch()
    world.bank_lines.append(_orphan_line("BRB00000000008", "1.00", date(2026, 1, 9)))
    world.bank_lines.append(_orphan_line("BRB00000000009", "1.00", date(2026, 1, 8)))
    _orphan_settlement(world, "JE9000000001", "100.00", date(2026, 1, 7))
    _orphan_settlement(world, "JE9000000002", "100.00", date(2026, 1, 12))
    _orphan_journals(world, ("5.00", "INR"), ("5.00", "INR"))
    edit_txn_journal(world, 1, posting_date=date(2026, 1, 6))
    result = breaks(world)
    batch = result["BATCH:SB99999999"]
    assert (batch.batch_id, batch.valid_date) == (None, date(2026, 1, 7))
    assert check_ids(batch) == ["C6", "D5"]
    assert batch.gateway_txn_ids == ()
    assert batch.bank_line_refs == ("BRB00000000008", "BRB00000000009")
    assert batch.gl_line_refs == tuple(
        f"JE900000000{n}:{line}" for n in (1, 2) for line in range(1, 5)
    )
    txn = result["TXN:GTX9999999999"]
    assert (txn.batch_id, txn.valid_date) == (None, date(2026, 1, 5))
    assert (txn.gateway_txn_ids, txn.bank_line_refs) == ((), ())
    assert len(txn.gl_line_refs) == 4
