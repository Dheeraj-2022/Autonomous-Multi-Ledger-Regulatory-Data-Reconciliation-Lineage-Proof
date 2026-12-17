"""ADR 4.5 rows 11 to 15: an overcharged batch (MDR) plus one pattern."""

from __future__ import annotations

from typing import Final

from ledgerproof.testing.casebook.ledgers import (
    MON,
    dataset,
    eur_booked,
    eur_rows_overcharged,
    inr_a_booked,
    inr_a_rows_overcharged,
    inr_b_booked,
    inr_b_rows_overcharged,
    usd_booked,
    usd_rows_overcharged,
)
from ledgerproof.testing.casebook.model import (
    DUP_BANK,
    FX_SNAPSHOT,
    FX_SPREAD,
    MDR_CHANGE,
    NETTED_REFUND,
    NO_BANK,
    NO_GL,
    Case,
    bra,
    brb,
    brk,
    found,
    gtx,
    je,
)
from ledgerproof.testing.casebook.records import (
    credit_a,
    credit_b,
    fx_settlement,
    inr_settlement,
    inr_txn,
    unbatched,
)

__all__ = ["CASES"]

CASES: Final[tuple[Case, ...]] = (
    Case(
        "collision/11",
        "4.5 row 11, MDR + FXS on a foreign batch: C4 in INR, B1 in the batch currency",
        (
            brk(
                "BATCH:SB00000003",
                "SB00000003",
                "2026-01-06",
                # 339.68 x 83.25 -> 28278.36; 27853.76 - 28278.36
                found("C4", FX_SPREAD, "-424.60 INR"),
                found("B1", MDR_CHANGE, "1.23 USD"),
                txns=gtx(21, 22),
                bank=brb(3),
                gl=je(23, 5),
            ),
        ),
        # Credit 339.68 x 82 -> 27853.76 (150 bps below the mid of 83.25).
        # 5100: 8.75 x 83.25 -> 728.4375 -> 728.44; 1300: 1.57 x 83.25 -> 130.7025 -> 130.70.
        # Residual: 27853.76 + 728.44 + 130.70 - 29050.00 -> -337.10.
        dataset(
            usd_rows_overcharged(),
            (
                credit_b(
                    3,
                    3,
                    "MID0004",
                    "2026-01-06",
                    "27853.76",
                    orig=("USD", "339.68", "82.0000000000"),
                ),
            ),
            (
                *usd_booked(),
                fx_settlement(
                    23,
                    3,
                    "2026-01-06",
                    bank=("1102", "27853.76"),
                    fx=("USD", "83.250000", "FXS-20260106-USD"),
                    mdr=("8.75", "728.44"),
                    gst=("1.57", "130.70"),
                    clearing=("-350.00", "-29050.00"),
                    residual=("7100", "337.10"),
                ),
            ),
            mids={"USD": {MON: "83.000000", "2026-01-06": "83.250000"}},
        ),
    ),
    Case(
        "collision/12",
        "4.5 row 12, MDR + FXN: D3 is measured on the charged MDR and GST",
        (
            brk(
                "BATCH:SB00000004",
                "SB00000004",
                "2026-01-07",
                # Used 541.20 + 97.42 -> 638.62; right 543.00 + 97.74 -> 640.74.
                found("D3", FX_SNAPSHOT, "-2.12 INR", snapshot="FXS-20260106-EUR"),
                found("B1", MDR_CHANGE, "1.18 EUR"),
                txns=gtx(31, 32),
                bank=bra(4),
                gl=je(33, 5),
            ),
        ),
        # Credit 192.92 x 90.40 -> 17439.968 -> 17439.97.
        # 5100: 6.00 x 90.2 -> 541.20; 1300: 1.08 x 90.2 -> 97.416 -> 97.42.
        # Residual: 17439.97 + 541.20 + 97.42 - 18000.00 -> 78.59.
        dataset(
            eur_rows_overcharged(),
            (
                credit_a(
                    4,
                    4,
                    "MID0003",
                    "2026-01-07",
                    "17439.97",
                    orig=("EUR", "192.92", "90.4000000000"),
                ),
            ),
            (
                *eur_booked(),
                fx_settlement(
                    33,
                    4,
                    "2026-01-07",
                    bank=("1101", "17439.97"),
                    fx=("EUR", "90.200000", "FXS-20260106-EUR"),
                    mdr=("6.00", "541.20"),
                    gst=("1.08", "97.42"),
                    clearing=("-200.00", "-18000.00"),
                    residual=("7100", "-78.59"),
                ),
            ),
            mids={"EUR": {MON: "90.000000", "2026-01-06": "90.200000", "2026-01-07": "90.500000"}},
        ),
    ),
    Case(
        "collision/13",
        "4.5 row 13, MDR + DUPB",
        (
            brk(
                "BATCH:SB00000001",
                "SB00000001",
                "2026-01-06",
                found("C2", DUP_BANK, "1459.29 INR"),
                found("B1", MDR_CHANGE, "5.31 INR"),
                txns=gtx(1, 2),
                bank=bra(1, 11),
                gl=je(3, 4),
            ),
        ),
        dataset(
            inr_a_rows_overcharged(),
            (
                credit_a(1, 1, "MID0001", "2026-01-06", "1459.29"),
                credit_a(11, 1, "MID0001", "2026-01-06", "1459.29"),
            ),
            (
                *inr_a_booked(),
                inr_settlement(
                    3,
                    1,
                    "2026-01-06",
                    bank=("1101", "1459.29"),
                    fees=("34.50", "6.21"),
                    clearing="-1500.00",
                ),
            ),
        ),
    ),
    Case(
        "collision/14",
        "4.5 row 14, MDR + MBL: three findings; the missing net is the charged net",
        (
            brk(
                "BATCH:SB00000002",
                "SB00000002",
                "2026-01-07",
                found("C1", NO_BANK, "-2704.57 INR"),
                found("D1", NO_GL, "-2704.57 INR"),
                found("B1", MDR_CHANGE, "12.98 INR"),
                txns=gtx(11, 12),
            ),
        ),
        dataset(inr_b_rows_overcharged(), (), inr_b_booked()),
    ),
    Case(
        "collision/15",
        "4.5 row 15, MDR + PRN: the refund is netted from the charged net",
        (
            brk(
                "BATCH:SB00000002",
                "SB00000002",
                "2026-01-07",
                found("B1", MDR_CHANGE, "12.98 INR"),
                found("C5", NETTED_REFUND, "-75.00 INR"),  # 2629.57 - 2704.57
                txns=gtx(11, 12, 15),
                bank=brb(2),
                gl=je(13, 5),
            ),
        ),
        # Residual: 2629.57 + 38.50 + 6.93 - 2750.00 -> -75.00.
        dataset(
            (
                *inr_b_rows_overcharged(),
                unbatched(15, 12, "-75.00", ("MID0002", "NETBANKING", "INR", MON)),
            ),
            (credit_b(2, 2, "MID0002", "2026-01-07", "2629.57"),),
            (
                *inr_b_booked(),
                inr_txn(15, 15, MON, "-75.00"),
                inr_settlement(
                    13,
                    2,
                    "2026-01-07",
                    bank=("1102", "2629.57"),
                    fees=("38.50", "6.93"),
                    clearing="-2750.00",
                    residual=("1999", "75.00"),
                ),
            ),
        ),
    ),
)
