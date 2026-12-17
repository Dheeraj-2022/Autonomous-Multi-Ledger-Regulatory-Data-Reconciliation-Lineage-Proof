"""ADR 4.5 rows 16 to 21: FX patterns, duplicate bank lines and netted refunds in pairs."""

from __future__ import annotations

from typing import Final

from ledgerproof.testing.casebook.ledgers import (
    EUR_CREDIT,
    MON,
    aed_booked,
    aed_rows,
    dataset,
    eur_booked,
    eur_rows,
    inr_a_booked,
    inr_a_rows,
    usd_booked,
    usd_rows,
)
from ledgerproof.testing.casebook.model import (
    DUP_BANK,
    FX_SNAPSHOT,
    FX_SPREAD,
    NETTED_REFUND,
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
    fx_txn,
    inr_settlement,
    inr_txn,
    unbatched,
)

__all__ = ["CASES"]

CASES: Final[tuple[Case, ...]] = (
    Case(
        "collision/16",
        "4.5 row 16, FXS + FXN: both are FX_VARIANCE, so the earlier check C4 wins",
        (
            brk(
                "BATCH:SB00000005",
                "SB00000005",
                "2026-01-07",
                # 1373.57 x 22.70 -> 31180.039 -> 31180.04; 30556.44 - 31180.04
                found("C4", FX_SPREAD, "-623.60 INR"),
                # Used 506.24 + 91.08 -> 597.32; right 508.48 + 91.48 -> 599.96.
                found("D3", FX_SNAPSHOT, "-2.64 INR", snapshot="FXS-20260105-AED"),
                txns=gtx(41, 42),
                bank=brb(5),
                gl=je(43, 5),
            ),
        ),
        # Rate 22.70 less 200 bps -> 22.246; 1373.57 x 22.246 -> 30556.43822 -> 30556.44.
        # 5100: 22.40 x 22.6 -> 506.24; 1300: 4.03 x 22.6 -> 91.078 -> 91.08.
        # Residual: 30556.44 + 506.24 + 91.08 - 31640.00 -> -486.24.
        dataset(
            aed_rows(),
            (
                credit_b(
                    5,
                    5,
                    "MID0002",
                    "2026-01-07",
                    "30556.44",
                    orig=("AED", "1373.57", "22.2460000000"),
                ),
            ),
            (
                *aed_booked(),
                fx_settlement(
                    43,
                    5,
                    "2026-01-07",
                    bank=("1102", "30556.44"),
                    fx=("AED", "22.600000", "FXS-20260105-AED"),
                    mdr=("22.40", "506.24"),
                    gst=("4.03", "91.08"),
                    clearing=("-1400.00", "-31640.00"),
                    residual=("7100", "486.24"),
                ),
            ),
            mids={"AED": {MON: "22.600000", "2026-01-07": "22.700000"}},
        ),
    ),
    Case(
        "collision/17",
        "4.5 row 17, FXS + DUPB: a spread in the merchant's favour, 75 bps above the mid",
        (
            brk(
                "BATCH:SB00000003",
                "SB00000003",
                "2026-01-06",
                found("C2", DUP_BANK, "28593.61 INR"),
                found("C4", FX_SPREAD, "212.85 INR"),  # 28593.61 - 28380.76
                txns=gtx(21, 22),
                bank=brb(3, 13),
                gl=je(23, 5),
            ),
        ),
        # Rate 83.25 x 1.0075 -> 83.874375; 340.91 x 83.874375 -> 28593.61318125 -> 28593.61.
        # Residual: 28593.61 + 641.02 + 115.72 - 29050.00 -> 300.35.
        dataset(
            usd_rows(),
            (
                credit_b(
                    3,
                    3,
                    "MID0004",
                    "2026-01-06",
                    "28593.61",
                    orig=("USD", "340.91", "83.8743750000"),
                ),
                credit_b(
                    13,
                    3,
                    "MID0004",
                    "2026-01-06",
                    "28593.61",
                    orig=("USD", "340.91", "83.8743750000"),
                ),
            ),
            (
                *usd_booked(),
                fx_settlement(
                    23,
                    3,
                    "2026-01-06",
                    bank=("1102", "28593.61"),
                    fx=("USD", "83.250000", "FXS-20260106-USD"),
                    mdr=("7.70", "641.02"),
                    gst=("1.39", "115.72"),
                    clearing=("-350.00", "-29050.00"),
                    residual=("7100", "-300.35"),
                ),
            ),
            mids={"USD": {MON: "83.000000", "2026-01-06": "83.250000"}},
        ),
    ),
    Case(
        "collision/18",
        "4.5 row 18, FXS + PRN on a foreign batch: C4 is measured on the reduced original amount",
        (
            brk(
                "BATCH:SB00000003",
                "SB00000003",
                "2026-01-06",
                # 290.91 x 83.25 -> 24218.2575 -> 24218.26; 23976.07 - 24218.26
                found("C4", FX_SPREAD, "-242.19 INR"),
                found("C5", NETTED_REFUND, "-50.00 USD"),  # 290.91 - 340.91
                txns=gtx(21, 22, 25),
                bank=brb(3),
                gl=je(23, 5),
            ),
        ),
        # Credit 290.91 x 82.4175 -> 23976.074925 -> 23976.07 (100 bps below the mid).
        # Residual: 23976.07 + 641.02 + 115.72 - 29050.00 -> -4317.19, on 7100 (foreign batch).
        # The refund's journal: -50.00 x 83 -> -4150.00.
        dataset(
            (*usd_rows(), unbatched(25, 22, "-50.00", ("MID0004", "CARD", "USD", MON))),
            (
                credit_b(
                    3,
                    3,
                    "MID0004",
                    "2026-01-06",
                    "23976.07",
                    orig=("USD", "290.91", "82.4175000000"),
                ),
            ),
            (
                *usd_booked(),
                fx_txn(
                    25,
                    25,
                    MON,
                    ("-50.00", "-4150.00"),
                    fx=("USD", "83.000000", "FXS-20260105-USD"),
                ),
                fx_settlement(
                    23,
                    3,
                    "2026-01-06",
                    bank=("1102", "23976.07"),
                    fx=("USD", "83.250000", "FXS-20260106-USD"),
                    mdr=("7.70", "641.02"),
                    gst=("1.39", "115.72"),
                    clearing=("-350.00", "-29050.00"),
                    residual=("7100", "4317.19"),
                ),
            ),
            mids={"USD": {MON: "83.000000", "2026-01-06": "83.250000"}},
        ),
    ),
    Case(
        "collision/19",
        "4.5 row 19, FXN + DUPB: D3 loses, so the break's own fx_snapshot_id is null",
        (
            brk(
                "BATCH:SB00000004",
                "SB00000004",
                "2026-01-07",
                found("C2", DUP_BANK, "17546.64 INR"),
                # Used 451.00 + 81.18 -> 532.18; right 452.50 + 81.45 -> 533.95.
                found("D3", FX_SNAPSHOT, "-1.77 INR", snapshot="FXS-20260106-EUR"),
                txns=gtx(31, 32),
                bank=bra(4, 14),
                gl=je(33, 5),
            ),
        ),
        # 5100: 5.00 x 90.2 -> 451.00; 1300: 0.90 x 90.2 -> 81.18.
        # Residual: 17546.64 + 532.18 - 18000.00 -> 78.82.
        dataset(
            eur_rows(),
            (
                EUR_CREDIT,
                credit_a(
                    14,
                    4,
                    "MID0003",
                    "2026-01-07",
                    "17546.64",
                    orig=("EUR", "194.10", "90.4000000000"),
                ),
            ),
            (
                *eur_booked(),
                fx_settlement(
                    33,
                    4,
                    "2026-01-07",
                    bank=("1101", "17546.64"),
                    fx=("EUR", "90.200000", "FXS-20260106-EUR"),
                    mdr=("5.00", "451.00"),
                    gst=("0.90", "81.18"),
                    clearing=("-200.00", "-18000.00"),
                    residual=("7100", "-78.82"),
                ),
            ),
            mids={"EUR": {MON: "90.000000", "2026-01-06": "90.200000", "2026-01-07": "90.500000"}},
        ),
    ),
    Case(
        "collision/20",
        "4.5 row 20, FXN + PRN on a foreign batch",
        (
            brk(
                "BATCH:SB00000005",
                "SB00000005",
                "2026-01-07",
                # Used 507.36 + 91.28 -> 598.64; right 508.48 + 91.48 -> 599.96.
                found("D3", FX_SNAPSHOT, "-1.32 INR", snapshot="FXS-20260106-AED"),
                found("C5", NETTED_REFUND, "-250.00 AED"),  # 1123.57 - 1373.57
                txns=gtx(41, 42, 45),
                bank=brb(5),
                gl=je(43, 5),
            ),
        ),
        # Credit 1123.57 x 22.65 -> 25448.8605 -> 25448.86 (22 bps below the mid of 22.70).
        # 5100: 22.40 x 22.65 -> 507.36; 1300: 4.03 x 22.65 -> 91.2795 -> 91.28.
        # Residual: 25448.86 + 507.36 + 91.28 - 31640.00 -> -5592.50, on 7100.
        # The refund's journal: -250.00 x 22.6 -> -5650.00.
        dataset(
            (*aed_rows(), unbatched(45, 42, "-250.00", ("MID0002", "WALLET", "AED", MON))),
            (
                credit_b(
                    5,
                    5,
                    "MID0002",
                    "2026-01-07",
                    "25448.86",
                    orig=("AED", "1123.57", "22.6500000000"),
                ),
            ),
            (
                *aed_booked(),
                fx_txn(
                    45,
                    45,
                    MON,
                    ("-250.00", "-5650.00"),
                    fx=("AED", "22.600000", "FXS-20260105-AED"),
                ),
                fx_settlement(
                    43,
                    5,
                    "2026-01-07",
                    bank=("1102", "25448.86"),
                    fx=("AED", "22.650000", "FXS-20260106-AED"),
                    mdr=("22.40", "507.36"),
                    gst=("4.03", "91.28"),
                    clearing=("-1400.00", "-31640.00"),
                    residual=("7100", "5592.50"),
                ),
            ),
            mids={"AED": {MON: "22.600000", "2026-01-06": "22.650000", "2026-01-07": "22.700000"}},
        ),
    ),
    Case(
        "collision/21",
        "4.5 row 21, DUPB + PRN: the duplicate copies the netted credit; the refund is no E1",
        (
            brk(
                "BATCH:SB00000001",
                "SB00000001",
                "2026-01-06",
                found("C2", DUP_BANK, "1264.60 INR"),
                found("C5", NETTED_REFUND, "-200.00 INR"),  # 1264.60 - 1464.60
                txns=gtx(1, 2, 5),
                bank=bra(1, 11),
                gl=je(3, 5),
            ),
        ),
        # Residual: 1264.60 + 35.40 - 1500.00 -> -200.00.
        dataset(
            (*inr_a_rows(), unbatched(5, 2, "-200.00", ("MID0001", "CARD", "INR", MON))),
            (
                credit_a(1, 1, "MID0001", "2026-01-06", "1264.60"),
                credit_a(11, 1, "MID0001", "2026-01-06", "1264.60"),
            ),
            (
                *inr_a_booked(),
                inr_txn(5, 5, MON, "-200.00"),
                inr_settlement(
                    3,
                    1,
                    "2026-01-06",
                    bank=("1101", "1264.60"),
                    fees=("30.00", "5.40"),
                    clearing="-1500.00",
                    residual=("1999", "200.00"),
                ),
            ),
        ),
    ),
)
