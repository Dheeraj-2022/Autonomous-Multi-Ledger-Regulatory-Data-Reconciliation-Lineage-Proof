"""ADR 4.5 rows 1 to 10: a late credit (T2 same month, XM other month) plus one pattern.

The bank line, the bank's rate and the settlement journal all use the actual value date.
"""

from __future__ import annotations

from typing import Final

from ledgerproof.testing.casebook.ledgers import (
    MON,
    MONTH_END,
    aed_booked,
    aed_rows,
    dataset,
    eur_booked,
    eur_rows,
    inr_a_booked,
    inr_a_rows,
    inr_a_rows_overcharged,
    inr_b_booked,
    inr_b_rows,
    usd_booked,
    usd_rows,
)
from ledgerproof.testing.casebook.model import (
    DUP_BANK,
    FX_SNAPSHOT,
    FX_SPREAD,
    LAG_CROSS_MONTH,
    LAG_SAME_MONTH,
    MDR_CHANGE,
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
    inr_settlement,
    inr_txn,
    unbatched,
)

__all__ = ["CASES"]

CASES: Final[tuple[Case, ...]] = (
    Case(
        "collision/01",
        "4.5 row 1, T2 + MDR: timing outranks the fee variance",
        (
            brk(
                "BATCH:SB00000001",
                "SB00000001",
                "2026-01-06",
                found("C3", LAG_SAME_MONTH, days=2),
                found("B1", MDR_CHANGE, "5.31 INR"),
                txns=gtx(1, 2),
                bank=bra(1),
                gl=je(3, 4),
            ),
        ),
        dataset(
            inr_a_rows_overcharged(),
            (credit_a(1, 1, "MID0001", "2026-01-08", "1459.29"),),
            (
                *inr_a_booked(),
                inr_settlement(
                    3,
                    1,
                    "2026-01-08",
                    bank=("1101", "1459.29"),
                    fees=("34.50", "6.21"),
                    clearing="-1500.00",
                ),
            ),
        ),
    ),
    Case(
        "collision/02",
        "4.5 row 2, T2 + FXS: C4 uses the mid of the actual value date; its delta has a tie",
        (
            brk(
                "BATCH:SB00000003",
                "SB00000003",
                "2026-01-06",
                found("C3", LAG_SAME_MONTH, days=2),
                # 340.91 x 83.50 -> 28465.985 -> 28465.98 (half-even); 27896.67 - 28465.98
                found("C4", FX_SPREAD, "-569.31 INR"),
                txns=gtx(21, 22),
                bank=brb(3),
                gl=je(23, 5),
            ),
        ),
        # Rate 83.50 less 200 bps -> 81.83; 340.91 x 81.83 -> 27896.6653 -> 27896.67.
        # 5100: 7.70 x 83.5 -> 642.95; 1300: 1.39 x 83.5 -> 116.065 -> 116.06 (tie).
        # Residual: 27896.67 + 642.95 + 116.06 - 29050.00 -> -394.32.
        dataset(
            usd_rows(),
            (
                credit_b(
                    3,
                    3,
                    "MID0004",
                    "2026-01-08",
                    "27896.67",
                    orig=("USD", "340.91", "81.8300000000"),
                ),
            ),
            (
                *usd_booked(),
                fx_settlement(
                    23,
                    3,
                    "2026-01-08",
                    bank=("1102", "27896.67"),
                    fx=("USD", "83.500000", "FXS-20260108-USD"),
                    mdr=("7.70", "642.95"),
                    gst=("1.39", "116.06"),
                    clearing=("-350.00", "-29050.00"),
                    residual=("7100", "394.32"),
                ),
            ),
            mids={"USD": {MON: "83.000000", "2026-01-06": "83.250000", "2026-01-08": "83.500000"}},
        ),
    ),
    Case(
        "collision/03",
        "4.5 row 3, T2 + FXN: D3 loses, so the break's own fx_snapshot_id is null",
        (
            brk(
                "BATCH:SB00000004",
                "SB00000004",
                "2026-01-07",
                found("C3", LAG_SAME_MONTH, days=2),
                # Used 453.50 + 81.63 -> 535.13; right 455.00 + 81.90 -> 536.90.
                found("D3", FX_SNAPSHOT, "-1.77 INR", snapshot="FXS-20260108-EUR"),
                txns=gtx(31, 32),
                bank=bra(4),
                gl=je(33, 5),
            ),
        ),
        # Credit 194.10 x 90.90 -> 17643.69 (11 bps below the mid of 91).
        # 5100: 5.00 x 90.7 -> 453.50; 1300: 0.90 x 90.7 -> 81.63.
        # Residual: 17643.69 + 453.50 + 81.63 - 18000.00 -> 178.82.
        dataset(
            eur_rows(),
            (
                credit_a(
                    4,
                    4,
                    "MID0003",
                    "2026-01-09",
                    "17643.69",
                    orig=("EUR", "194.10", "90.9000000000"),
                ),
            ),
            (
                *eur_booked(),
                fx_settlement(
                    33,
                    4,
                    "2026-01-09",
                    bank=("1101", "17643.69"),
                    fx=("EUR", "90.700000", "FXS-20260108-EUR"),
                    mdr=("5.00", "453.50"),
                    gst=("0.90", "81.63"),
                    clearing=("-200.00", "-18000.00"),
                    residual=("7100", "-178.82"),
                ),
            ),
            mids={"EUR": {MON: "90.000000", "2026-01-08": "90.700000", "2026-01-09": "91.000000"}},
        ),
    ),
    Case(
        "collision/04",
        "4.5 row 4, T2 + DUPB: the primary line's lag stays visible; break delta_days is null",
        (
            brk(
                "BATCH:SB00000002",
                "SB00000002",
                "2026-01-07",
                found("C2", DUP_BANK, "2717.55 INR"),
                found("C3", LAG_SAME_MONTH, days=2),
                txns=gtx(11, 12),
                bank=brb(2, 12),
                gl=je(13, 4),
            ),
        ),
        dataset(
            inr_b_rows(),
            (
                credit_b(2, 2, "MID0002", "2026-01-09", "2717.55"),
                credit_b(12, 2, "MID0002", "2026-01-09", "2717.55"),
            ),
            (
                *inr_b_booked(),
                inr_settlement(
                    13,
                    2,
                    "2026-01-09",
                    bank=("1102", "2717.55"),
                    fees=("27.50", "4.95"),
                    clearing="-2750.00",
                ),
            ),
        ),
    ),
    Case(
        "collision/05",
        "4.5 row 5, T2 + PRN: the losing C5 is still attributed and takes its refund along",
        (
            brk(
                "BATCH:SB00000001",
                "SB00000001",
                "2026-01-06",
                found("C3", LAG_SAME_MONTH, days=2),
                found("C5", NETTED_REFUND, "-125.50 INR"),  # 1339.10 - 1464.60
                txns=gtx(1, 2, 5),
                bank=bra(1),
                gl=je(3, 5),
            ),
        ),
        # Residual: 1339.10 + 35.40 - 1500.00 -> -125.50.
        dataset(
            (*inr_a_rows(), unbatched(5, 2, "-125.50", ("MID0001", "CARD", "INR", MON))),
            (credit_a(1, 1, "MID0001", "2026-01-08", "1339.10"),),
            (
                *inr_a_booked(),
                inr_txn(5, 5, MON, "-125.50"),
                inr_settlement(
                    3,
                    1,
                    "2026-01-08",
                    bank=("1101", "1339.10"),
                    fees=("30.00", "5.40"),
                    clearing="-1500.00",
                    residual=("1999", "125.50"),
                ),
            ),
        ),
    ),
    Case(
        "collision/06",
        "4.5 row 6, XM + MDR: due Fri 30 January, credited Wed 4 February (+3)",
        (
            brk(
                "BATCH:SB00000001",
                "SB00000001",
                "2026-01-30",
                found("C3", LAG_CROSS_MONTH, days=3),
                found("B1", MDR_CHANGE, "5.31 INR"),
                txns=gtx(1, 2),
                bank=bra(1),
                gl=je(3, 4),
            ),
        ),
        dataset(
            inr_a_rows_overcharged("2026-01-29", "2026-01-30"),
            (credit_a(1, 1, "MID0001", "2026-02-04", "1459.29"),),
            (
                *inr_a_booked("2026-01-29"),
                inr_settlement(
                    3,
                    1,
                    "2026-02-04",
                    bank=("1101", "1459.29"),
                    fees=("34.50", "6.21"),
                    clearing="-1500.00",
                ),
            ),
            days=MONTH_END,
        ),
    ),
    Case(
        "collision/07",
        "4.5 row 7, XM + FXS: due Fri 30 January, credited Mon 2 February at 300 bps below",
        (
            brk(
                "BATCH:SB00000003",
                "SB00000003",
                "2026-01-30",
                found("C3", LAG_CROSS_MONTH, days=1),
                # 340.91 x 84 -> 28636.44; 27777.35 - 28636.44
                found("C4", FX_SPREAD, "-859.09 INR"),
                txns=gtx(21, 22),
                bank=brb(3),
                gl=je(23, 5),
            ),
        ),
        # Rate 84 less 3 % -> 81.48; 340.91 x 81.48 -> 27777.3468 -> 27777.35.
        # 5100: 7.70 x 84 -> 646.80; 1300: 1.39 x 84 -> 116.76.
        # Residual: 27777.35 + 646.80 + 116.76 - 29050.00 -> -509.09.
        dataset(
            usd_rows("2026-01-29", "2026-01-30"),
            (
                credit_b(
                    3,
                    3,
                    "MID0004",
                    "2026-02-02",
                    "27777.35",
                    orig=("USD", "340.91", "81.4800000000"),
                ),
            ),
            (
                *usd_booked("2026-01-29", "FXS-20260129-USD"),
                fx_settlement(
                    23,
                    3,
                    "2026-02-02",
                    bank=("1102", "27777.35"),
                    fx=("USD", "84.000000", "FXS-20260202-USD"),
                    mdr=("7.70", "646.80"),
                    gst=("1.39", "116.76"),
                    clearing=("-350.00", "-29050.00"),
                    residual=("7100", "509.09"),
                ),
            ),
            days=MONTH_END,
            mids={"USD": {"2026-01-29": "83.000000", "2026-02-02": "84.000000"}},
        ),
    ),
    Case(
        "collision/08",
        "4.5 row 8, XM + FXN: credited Tue 3 February (+2), posted with January's last snapshot",
        (
            brk(
                "BATCH:SB00000004",
                "SB00000004",
                "2026-01-30",
                found("C3", LAG_CROSS_MONTH, days=2),
                # Used 457.50 + 82.35 -> 539.85; right 460.00 + 82.80 -> 542.80.
                found("D3", FX_SNAPSHOT, "-2.95 INR", snapshot="FXS-20260130-EUR"),
                txns=gtx(31, 32),
                bank=bra(4),
                gl=je(33, 5),
            ),
        ),
        # Credit 194.10 x 92.10 -> 17876.61 (11 bps above the mid of 92).
        # 5100: 5.00 x 91.5 -> 457.50; 1300: 0.90 x 91.5 -> 82.35.
        # Residual: 17876.61 + 457.50 + 82.35 - 18000.00 -> 416.46.
        dataset(
            eur_rows("2026-01-28", "2026-01-30"),
            (
                credit_a(
                    4,
                    4,
                    "MID0003",
                    "2026-02-03",
                    "17876.61",
                    orig=("EUR", "194.10", "92.1000000000"),
                ),
            ),
            (
                *eur_booked("2026-01-28", "FXS-20260128-EUR"),
                fx_settlement(
                    33,
                    4,
                    "2026-02-03",
                    bank=("1101", "17876.61"),
                    fx=("EUR", "91.500000", "FXS-20260130-EUR"),
                    mdr=("5.00", "457.50"),
                    gst=("0.90", "82.35"),
                    clearing=("-200.00", "-18000.00"),
                    residual=("7100", "-416.46"),
                ),
            ),
            days=MONTH_END,
            mids={
                "EUR": {
                    "2026-01-28": "90.000000",
                    "2026-01-30": "91.500000",
                    "2026-02-03": "92.000000",
                }
            },
        ),
    ),
    Case(
        "collision/09",
        "4.5 row 9, XM + DUPB on a foreign batch: due Fri 30 January, credited twice on 2 February",
        (
            brk(
                "BATCH:SB00000005",
                "SB00000005",
                "2026-01-30",
                found("C2", DUP_BANK, "31111.36 INR"),
                found("C3", LAG_CROSS_MONTH, days=1),
                txns=gtx(41, 42),
                bank=brb(5, 15),
                gl=je(43, 5),
            ),
        ),
        # The same amounts as AED_CREDIT and AED_SETTLED: the mid on 2 February is 22.70 too.
        dataset(
            aed_rows("2026-01-28", "2026-01-30"),
            (
                credit_b(
                    5,
                    5,
                    "MID0002",
                    "2026-02-02",
                    "31111.36",
                    orig=("AED", "1373.57", "22.6500000000"),
                ),
                credit_b(
                    15,
                    5,
                    "MID0002",
                    "2026-02-02",
                    "31111.36",
                    orig=("AED", "1373.57", "22.6500000000"),
                ),
            ),
            (
                *aed_booked("2026-01-28", "FXS-20260128-AED"),
                fx_settlement(
                    43,
                    5,
                    "2026-02-02",
                    bank=("1102", "31111.36"),
                    fx=("AED", "22.700000", "FXS-20260202-AED"),
                    mdr=("22.40", "508.48"),
                    gst=("4.03", "91.48"),
                    clearing=("-1400.00", "-31640.00"),
                    residual=("7100", "-71.32"),
                ),
            ),
            days=MONTH_END,
            mids={"AED": {"2026-01-28": "22.600000", "2026-02-02": "22.700000"}},
        ),
    ),
    Case(
        "collision/10",
        "4.5 row 10, XM + PRN: due Fri 30 January, credited Tue 3 February less a refund",
        (
            brk(
                "BATCH:SB00000002",
                "SB00000002",
                "2026-01-30",
                found("C3", LAG_CROSS_MONTH, days=2),
                found("C5", NETTED_REFUND, "-800.00 INR"),  # 1917.55 - 2717.55
                txns=gtx(11, 12, 15),
                bank=brb(2),
                gl=je(13, 5),
            ),
        ),
        # The refund is from Thu 29 January. Residual: 1917.55 + 32.45 - 2750.00 -> -800.00.
        dataset(
            (
                *inr_b_rows("2026-01-28", "2026-01-30"),
                unbatched(15, 11, "-800.00", ("MID0002", "NETBANKING", "INR", "2026-01-29")),
            ),
            (credit_b(2, 2, "MID0002", "2026-02-03", "1917.55"),),
            (
                *inr_b_booked("2026-01-28"),
                inr_txn(15, 15, "2026-01-29", "-800.00"),
                inr_settlement(
                    13,
                    2,
                    "2026-02-03",
                    bank=("1102", "1917.55"),
                    fees=("27.50", "4.95"),
                    clearing="-2750.00",
                    residual=("1999", "800.00"),
                ),
            ),
            days=MONTH_END,
        ),
    ),
)
