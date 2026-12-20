"""Edge cases of checks C1 to C7: bank lines, dates, FX limits, orphans, the wrong bank."""

from __future__ import annotations

from typing import Final

from ledgerproof.testing.casebook.edge_common import inr_a_break, inr_a_credit, inr_a_settled
from ledgerproof.testing.casebook.ledgers import (
    INR_A_CREDIT,
    INR_A_SETTLED,
    MON,
    dataset,
    inr_a_booked,
    inr_a_rows,
    inr_b_booked,
    inr_b_rows,
)
from ledgerproof.testing.casebook.model import (
    DUP_BANK,
    FX_SPREAD,
    LAG_CROSS_MONTH,
    LAG_SAME_MONTH,
    NO_BANK,
    UNEXPLAINED,
    Case,
    ExpectedBreak,
    ExpectedFinding,
    bra,
    brb,
    brk,
    found,
    gtx,
    je,
)
from ledgerproof.testing.casebook.records import (
    Terms,
    batch,
    credit_a,
    credit_b,
    fx_settlement,
    fx_txn,
    inr_settlement,
    sale,
)

__all__ = ["CASES"]


def _orphan(
    valid_date: str,
    *findings: ExpectedFinding,
    bank: tuple[str, ...],
    gl: tuple[str, ...] = (),
) -> tuple[ExpectedBreak, ...]:
    """The break on SB00000099, which is in no gateway file."""
    return (brk("BATCH:SB00000099", None, valid_date, *findings, bank=bank, gl=gl),)


def _usd_at_bank_a(
    name: str,
    pins: str,
    expected: tuple[ExpectedBreak, ...],
    credit: tuple[str, str],
    residual: str,
) -> Case:
    """One USD sale of 1000.00 (MID0003, 250 bps), settled at a mid of 80; ``credit`` is
    (INR amount, rate applied).

    MDR 25.00, GST 4.50, net 970.50. At the mid: 970.50 x 80 -> 77640.00, and 25 bps of that
    is 194.10. F: 1000.00 x 79 -> 79000.00. 5100: 25.00 x 80 -> 2000.00; 1300: 4.50 x 80 ->
    360.00.
    """
    amount, rate = credit
    return Case(
        name,
        pins,
        expected,
        dataset(
            batch(
                Terms(7, "MID0003", "CARD", "USD", MON, "2026-01-07"),
                sale(51, "1000.00", 250, ("25.00", "4.50", "970.50")),
            ),
            (credit_a(7, 7, "MID0003", "2026-01-07", amount, orig=("USD", "970.50", rate)),),
            (
                fx_txn(
                    51,
                    51,
                    MON,
                    ("1000.00", "79000.00"),
                    fx=("USD", "79.000000", "FXS-20260105-USD"),
                ),
                fx_settlement(
                    52,
                    7,
                    "2026-01-07",
                    bank=("1101", amount),
                    fx=("USD", "80.000000", "FXS-20260107-USD"),
                    mdr=("25.00", "2000.00"),
                    gst=("4.50", "360.00"),
                    clearing=("-1000.00", "-79000.00"),
                    residual=("7100", residual),
                ),
            ),
            mids={"USD": {MON: "79.000000", "2026-01-07": "80.000000"}},
        ),
    )


CASES: Final[tuple[Case, ...]] = (
    Case(
        "edge/c1_with_a_settlement_journal",
        "C1 alone: the GL booked a credit that the bank never reported",
        (inr_a_break(found("C1", NO_BANK, "-1464.60 INR"), bank=()),),
        dataset(inr_a_rows(), (), (*inr_a_booked(), INR_A_SETTLED)),
    ),
    Case(
        "edge/c2_later_duplicate_is_not_compared",
        "only the primary line is compared: the second line's other date and amount raise no C3/C5",
        # The delta is the sum less the primary line: the second line's 1400.00.
        (inr_a_break(found("C2", DUP_BANK, "1400.00 INR"), bank=bra(1, 2)),),
        dataset(
            inr_a_rows(),
            (INR_A_CREDIT, inr_a_credit("1400.00", "2026-01-08", number=2)),
            (*inr_a_booked(), INR_A_SETTLED),
        ),
    ),
    Case(
        "edge/c2_primary_is_the_lowest_ref",
        "the primary line is the lowest bank_ref, not the earliest date",
        (
            inr_a_break(
                found("C2", DUP_BANK, "1464.60 INR"),
                found("C3", LAG_SAME_MONTH, days=2),
                bank=bra(1, 2),
            ),
        ),
        dataset(
            inr_a_rows(),
            (inr_a_credit("1464.60", "2026-01-08"), inr_a_credit("1464.60", number=2)),
            (*inr_a_booked(), inr_a_settled("1464.60", day="2026-01-08")),
        ),
    ),
    Case(
        "edge/c3_credit_earlier_than_expected",
        "C3 counts backwards: due Wed 7 January, credited Tue 6 (-1)",
        (
            brk(
                "BATCH:SB00000002",
                "SB00000002",
                "2026-01-07",
                found("C3", LAG_SAME_MONTH, days=-1),
                txns=gtx(11, 12),
                bank=brb(2),
                gl=je(13, 4),
            ),
        ),
        dataset(
            inr_b_rows(),
            (credit_b(2, 2, "MID0002", "2026-01-06", "2717.55"),),
            (
                *inr_b_booked(),
                inr_settlement(
                    13,
                    2,
                    "2026-01-06",
                    bank=("1102", "2717.55"),
                    fees=("27.50", "4.95"),
                    clearing="-2750.00",
                ),
            ),
        ),
    ),
    Case(
        "edge/c3_credit_earlier_in_the_previous_month",
        "C3: due Mon 2 February, credited Fri 30 January (-1); the weekend does not count",
        (
            brk(
                "BATCH:SB00000001",
                "SB00000001",
                "2026-02-02",
                found("C3", LAG_CROSS_MONTH, days=-1),
                txns=gtx(1, 2),
                bank=bra(1),
                gl=je(3, 4),
            ),
        ),
        dataset(
            inr_a_rows("2026-01-30", "2026-02-02"),
            (inr_a_credit("1464.60", "2026-01-30"),),
            (*inr_a_booked("2026-01-30"), inr_a_settled("1464.60", day="2026-01-30")),
            days=("2026-01-30", "2026-01-30", "2026-02-06"),
        ),
    ),
    Case(
        "edge/c3_gap_over_a_weekend_and_a_holiday",
        "C3: due Fri 23 January, credited Wed 28; only the 27th and 28th count (26th: holiday)",
        (
            brk(
                "BATCH:SB00000001",
                "SB00000001",
                "2026-01-23",
                found("C3", LAG_SAME_MONTH, days=2),
                txns=gtx(1, 2),
                bank=bra(1),
                gl=je(3, 4),
            ),
        ),
        dataset(
            inr_a_rows("2026-01-22", "2026-01-23"),
            (inr_a_credit("1464.60", "2026-01-28"),),
            (*inr_a_booked("2026-01-22"), inr_a_settled("1464.60", day="2026-01-28")),
            days=("2026-01-22", "2026-01-22", "2026-01-30"),
        ),
    ),
    _usd_at_bank_a(
        "edge/c4_at_exactly_25_bps",
        "C4: 77445.90 is 194.10 below the mid, exactly 25 bps, which is clean",
        (),
        ("77445.90", "79.8000000000"),  # 970.50 x 79.80
        "-805.90",  # 77445.90 + 2360.00 - 79000.00 -> 805.90
    ),
    _usd_at_bank_a(
        "edge/c4_just_above_25_bps",
        "C4: one paisa more than 25 bps below the mid",
        (
            brk(
                "BATCH:SB00000007",
                "SB00000007",
                "2026-01-07",
                found("C4", FX_SPREAD, "-194.11 INR"),  # 77445.89 - 77640.00
                txns=gtx(51),
                bank=bra(7),
                gl=je(52, 5),
            ),
        ),
        ("77445.89", "79.7999900000"),  # 970.50 x 79.79999 -> 77445.890295
        "-805.89",
    ),
    Case(
        "edge/c5_amount_without_a_refund",
        "C5 that no refund explains; the GL follows the bank, so there is no D4",
        (inr_a_break(found("C5", UNEXPLAINED, "-64.60 INR"), gl=je(3, 5)),),  # 1400.00 - 1464.60
        # Residual: 1400.00 + 35.40 - 1500.00 -> -64.60.
        dataset(
            inr_a_rows(),
            (inr_a_credit("1400.00"),),
            (*inr_a_booked(), inr_a_settled("1400.00", residual=("1999", "64.60"))),
        ),
    ),
    Case(
        "edge/c5_and_d4_when_the_gl_books_the_net",
        "C5 and D4: the GL booked the gateway's net, the bank credited 64.60 less",
        (inr_a_break(found("C5", UNEXPLAINED, "-64.60 INR"), found("D4", UNEXPLAINED)),),
        dataset(inr_a_rows(), (inr_a_credit("1400.00"),), (*inr_a_booked(), INR_A_SETTLED)),
    ),
    Case(
        "edge/c6_orphan_line",
        "C6: the line's batch is in no gateway file; batch_id is null",
        _orphan("2026-01-07", found("C6", UNEXPLAINED, "500.00 INR"), bank=bra(9)),
        dataset(
            inr_a_rows(),
            (INR_A_CREDIT, credit_a(9, 99, "MID0001", "2026-01-07", "500.00")),
            (*inr_a_booked(), INR_A_SETTLED),
        ),
    ),
    Case(
        "edge/c6_two_orphan_lines",
        "C6 sums both lines and C2 does not fire for an orphan; the earliest date counts",
        _orphan("2026-01-07", found("C6", UNEXPLAINED, "750.00 INR"), bank=bra(8, 9)),
        dataset(
            inr_a_rows(),
            (
                INR_A_CREDIT,
                credit_a(8, 99, "MID0001", "2026-01-08", "500.00"),
                credit_a(9, 99, "MID0001", "2026-01-07", "250.00"),
            ),
            (*inr_a_booked(), INR_A_SETTLED),
        ),
    ),
    Case(
        "edge/c6_and_d5_on_one_orphan",
        "C6 then D5, both UNEXPLAINED_BREAK; the journal's date is earlier than the line's",
        _orphan(
            "2026-01-07",
            found("C6", UNEXPLAINED, "500.00 INR"),
            found("D5", UNEXPLAINED, "480.00 INR"),
            bank=brb(9),
            gl=je(98, 4),
        ),
        # The journal balances: 480.00 + 10.00 + 1.80 - 491.80 -> 0.00.
        dataset(
            inr_a_rows(),
            (INR_A_CREDIT, credit_b(9, 99, "MID0002", "2026-01-08", "500.00")),
            (
                *inr_a_booked(),
                INR_A_SETTLED,
                inr_settlement(
                    98,
                    99,
                    "2026-01-07",
                    bank=("1102", "480.00"),
                    fees=("10.00", "1.80"),
                    clearing="-491.80",
                ),
            ),
        ),
    ),
    Case(
        "edge/c7_gl_on_the_merchants_own_bank",
        "C7 alone: bank B credited a bank A merchant, the GL booked bank A's account",
        (inr_a_break(found("C7", UNEXPLAINED), bank=brb(1)),),
        dataset(
            inr_a_rows(),
            (credit_b(1, 1, "MID0001", "2026-01-06", "1464.60"),),
            (*inr_a_booked(), INR_A_SETTLED),
        ),
    ),
    Case(
        "edge/c7_and_d4_when_the_gl_follows_the_cash",
        "C7 and D4: the GL booked bank B's account, where the cash is",
        (inr_a_break(found("C7", UNEXPLAINED), found("D4", UNEXPLAINED), bank=brb(1)),),
        dataset(
            inr_a_rows(),
            (credit_b(1, 1, "MID0001", "2026-01-06", "1464.60"),),
            (*inr_a_booked(), inr_a_settled("1464.60", account="1102")),
        ),
    ),
    Case(
        "edge/c5_before_c7",
        "C5 then C7, in table order: the wrong bank, and 64.60 too little",
        (
            inr_a_break(
                found("C5", UNEXPLAINED, "-64.60 INR"),
                found("C7", UNEXPLAINED),
                bank=brb(1),
                gl=je(3, 5),
            ),
        ),
        dataset(
            inr_a_rows(),
            (credit_b(1, 1, "MID0001", "2026-01-06", "1400.00"),),
            (*inr_a_booked(), inr_a_settled("1400.00", residual=("1999", "64.60"))),
        ),
    ),
)
