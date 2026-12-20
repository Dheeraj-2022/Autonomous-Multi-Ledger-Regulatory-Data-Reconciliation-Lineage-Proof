"""The 12 sub-types of ADR-0002 section 5, each alone and in its injected form."""

from __future__ import annotations

from typing import Final

from ledgerproof.testing.casebook.ledgers import (
    AED_CREDIT,
    AED_SETTLED,
    EUR_CREDIT,
    INR_A_CREDIT,
    INR_A_SETTLED,
    INR_B_CREDIT,
    INR_B_SETTLED,
    MON,
    MONTH_END,
    USD_CREDIT,
    USD_SETTLED,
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
    DUP_GL,
    FX_SNAPSHOT,
    FX_SPREAD,
    GST_ROUNDING,
    LAG_CROSS_MONTH,
    LAG_SAME_MONTH,
    MDR_CHANGE,
    NETTED_REFUND,
    NO_BANK,
    NO_GL,
    UNEXPLAINED,
    Case,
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
    inr_settlement,
    inr_txn,
    sale,
    unbatched,
)

__all__ = ["CASES"]

CASES: Final[tuple[Case, ...]] = (
    Case(
        "subtype/settlement_lag_T+2",
        "C3 in the same month: due Tue 6 January, credited Thu 8 (the 7th and 8th: +2)",
        (
            brk(
                "BATCH:SB00000001",
                "SB00000001",
                "2026-01-06",
                found("C3", LAG_SAME_MONTH, days=2),
                txns=gtx(1, 2),
                bank=bra(1),
                gl=je(3, 4),
            ),
        ),
        dataset(
            inr_a_rows(),
            (credit_a(1, 1, "MID0001", "2026-01-08", "1464.60"),),
            (
                *inr_a_booked(),
                inr_settlement(
                    3,
                    1,
                    "2026-01-08",
                    bank=("1101", "1464.60"),
                    fees=("30.00", "5.40"),
                    clearing="-1500.00",
                ),
            ),
        ),
    ),
    Case(
        "subtype/settlement_lag_cross_month",
        "C3 in another month: due Fri 30 January, credited Mon 2 February (+1)",
        (
            brk(
                "BATCH:SB00000002",
                "SB00000002",
                "2026-01-30",
                found("C3", LAG_CROSS_MONTH, days=1),
                txns=gtx(11, 12),
                bank=brb(2),
                gl=je(13, 4),
            ),
        ),
        dataset(
            inr_b_rows("2026-01-28", "2026-01-30"),
            (credit_b(2, 2, "MID0002", "2026-02-02", "2717.55"),),
            (
                *inr_b_booked("2026-01-28"),
                inr_settlement(
                    13,
                    2,
                    "2026-02-02",
                    bank=("1102", "2717.55"),
                    fees=("27.50", "4.95"),
                    clearing="-2750.00",
                ),
            ),
            days=MONTH_END,
        ),
    ),
    Case(
        "subtype/mdr_rate_change_unannounced",
        "B1: every sale charged 230 bps against a contract of 200; bank and GL follow the rows",
        (
            brk(
                "BATCH:SB00000001",
                "SB00000001",
                "2026-01-06",
                found("B1", MDR_CHANGE, "5.31 INR"),  # 40.71 charged - 35.40 contracted
                txns=gtx(1, 2),
                bank=bra(1),
                gl=je(3, 4),
            ),
        ),
        dataset(
            inr_a_rows_overcharged(),
            (credit_a(1, 1, "MID0001", "2026-01-06", "1459.29"),),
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
        "subtype/gst_rounding",
        "B2: GST 3.61 where 18 % of 20.00 is 3.60, inside the band of 0.01",
        (
            brk(
                "TXN:GTX0000000011",
                "SB00000002",
                MON,
                found("B2", GST_ROUNDING, "0.01 INR"),
                txns=gtx(11),
                gl=je(11, 2),
            ),
        ),
        # Net 2000.00 - 20.00 - 3.61 -> 1976.39. Sums: gst 4.96, net 2717.54.
        dataset(
            batch(
                Terms(2, "MID0002", "NETBANKING", "INR", MON, "2026-01-07"),
                sale(11, "2000.00", 100, ("20.00", "3.61", "1976.39")),
                sale(12, "750.00", 100, ("7.50", "1.35", "741.15")),
            ),
            (credit_b(2, 2, "MID0002", "2026-01-07", "2717.54"),),
            (
                *inr_b_booked(),
                inr_settlement(
                    13,
                    2,
                    "2026-01-07",
                    bank=("1102", "2717.54"),
                    fees=("27.50", "4.96"),
                    clearing="-2750.00",
                ),
            ),
        ),
    ),
    Case(
        "subtype/fx_spread_beyond_tolerance",
        "C4: the bank applied the mid of 83.25 less 100 bps",
        (
            brk(
                "BATCH:SB00000003",
                "SB00000003",
                "2026-01-06",
                # At the mid 340.91 x 83.25 -> 28380.7575 -> 28380.76; 28096.95 was credited.
                found("C4", FX_SPREAD, "-283.81 INR"),
                txns=gtx(21, 22),
                bank=brb(3),
                gl=je(23, 5),
            ),
        ),
        # Credit 340.91 x 82.4175 -> 28096.949925 -> 28096.95.
        # Residual: 28096.95 + 641.02 + 115.72 - 29050.00 -> -196.31.
        dataset(
            usd_rows(),
            (
                credit_b(
                    3,
                    3,
                    "MID0004",
                    "2026-01-06",
                    "28096.95",
                    orig=("USD", "340.91", "82.4175000000"),
                ),
            ),
            (
                *usd_booked(),
                fx_settlement(
                    23,
                    3,
                    "2026-01-06",
                    bank=("1102", "28096.95"),
                    fx=("USD", "83.250000", "FXS-20260106-USD"),
                    mdr=("7.70", "641.02"),
                    gst=("1.39", "115.72"),
                    clearing=("-350.00", "-29050.00"),
                    residual=("7100", "196.31"),
                ),
            ),
            mids={"USD": {MON: "83.000000", "2026-01-06": "83.250000"}},
        ),
    ),
    Case(
        "subtype/fx_snapshot_mismatch",
        "D3: posted on 7 January with the snapshot of the 5th; the residual absorbs the rest",
        (
            brk(
                "BATCH:SB00000004",
                "SB00000004",
                "2026-01-07",
                # Used 450.00 + 81.00 -> 531.00; right 452.50 + 81.45 -> 533.95.
                found("D3", FX_SNAPSHOT, "-2.95 INR", snapshot="FXS-20260105-EUR"),
                txns=gtx(31, 32),
                bank=bra(4),
                gl=je(33, 5),
            ),
        ),
        # Residual: 17546.64 + 531.00 - 18000.00 -> 77.64.
        dataset(
            eur_rows(),
            (EUR_CREDIT,),
            (
                *eur_booked(),
                fx_settlement(
                    33,
                    4,
                    "2026-01-07",
                    bank=("1101", "17546.64"),
                    fx=("EUR", "90.000000", "FXS-20260105-EUR"),
                    mdr=("5.00", "450.00"),
                    gst=("0.90", "81.00"),
                    clearing=("-200.00", "-18000.00"),
                    residual=("7100", "-77.64"),
                ),
            ),
            mids={"EUR": {MON: "90.000000", "2026-01-07": "90.500000"}},
        ),
    ),
    Case(
        "subtype/duplicate_gl_posting",
        "A2: a second identical GATEWAY_TXN journal, (2 - 1) x gross",
        (
            brk(
                "TXN:GTX0000000001",
                "SB00000001",
                MON,
                found("A2", DUP_GL, "1000.00 INR"),
                txns=gtx(1),
                gl=(*je(1, 2), *je(4, 2)),
            ),
        ),
        dataset(
            inr_a_rows(),
            (INR_A_CREDIT,),
            (*inr_a_booked(), INR_A_SETTLED, inr_txn(4, 1, MON, "1000.00")),
        ),
    ),
    Case(
        "subtype/duplicate_bank_line",
        "C2: a second identical bank line, in INR although the batch is in AED",
        (
            brk(
                "BATCH:SB00000005",
                "SB00000005",
                "2026-01-07",
                found("C2", DUP_BANK, "31111.36 INR"),
                txns=gtx(41, 42),
                bank=brb(5, 6),
                gl=je(43, 5),
            ),
        ),
        dataset(
            aed_rows(),
            (
                AED_CREDIT,
                credit_b(
                    6,
                    5,
                    "MID0002",
                    "2026-01-07",
                    "31111.36",
                    orig=("AED", "1373.57", "22.6500000000"),
                ),
            ),
            (*aed_booked(), AED_SETTLED),
            mids={"AED": {MON: "22.600000", "2026-01-07": "22.700000"}},
        ),
    ),
    Case(
        "subtype/missing_gl_leg",
        "A1 in the row's currency; the settlement still sums both rows, so there is no D4",
        (
            brk(
                "TXN:GTX0000000022",
                "SB00000003",
                MON,
                found("A1", NO_GL, "-250.00 USD"),
                txns=gtx(22),
            ),
        ),
        dataset(
            usd_rows(),
            (USD_CREDIT,),
            (usd_booked()[0], USD_SETTLED),
            mids={"USD": {MON: "83.000000", "2026-01-06": "83.250000"}},
        ),
    ),
    Case(
        "subtype/missing_bank_leg",
        "C1 and D1: neither the credit nor the settlement journal exists",
        (
            brk(
                "BATCH:SB00000004",
                "SB00000004",
                "2026-01-07",
                found("C1", NO_BANK, "-194.10 EUR"),
                found("D1", NO_GL, "-194.10 EUR"),
                txns=gtx(31, 32),
            ),
        ),
        dataset(eur_rows(), (), eur_booked(), mids={"EUR": {MON: "90.000000"}}),
    ),
    Case(
        "subtype/partial_refund_netted",
        "C5 attributed by check E: an unbatched refund of 300.00 is netted from the credit",
        (
            brk(
                "BATCH:SB00000001",
                "SB00000001",
                "2026-01-06",
                found("C5", NETTED_REFUND, "-300.00 INR"),  # 1164.60 - 1464.60
                txns=gtx(1, 2, 5),
                bank=bra(1),
                gl=je(3, 5),
            ),
        ),
        # Residual: 1164.60 + 30.00 + 5.40 - 1500.00 -> -300.00, so +300.00 on 1999.
        dataset(
            (*inr_a_rows(), unbatched(5, 1, "-300.00", ("MID0001", "CARD", "INR", MON))),
            (credit_a(1, 1, "MID0001", "2026-01-06", "1164.60"),),
            (
                *inr_a_booked(),
                inr_txn(5, 5, MON, "-300.00"),
                inr_settlement(
                    3,
                    1,
                    "2026-01-06",
                    bank=("1101", "1164.60"),
                    fees=("30.00", "5.40"),
                    clearing="-1500.00",
                    residual=("1999", "300.00"),
                ),
            ),
        ),
    ),
    Case(
        "subtype/unexplained_amount_delta",
        "A3: the journal of a 750.00 sale books 1000.00 on both lines",
        (
            brk(
                "TXN:GTX0000000012",
                "SB00000002",
                MON,
                found("A3", UNEXPLAINED, "250.00 INR"),
                txns=gtx(12),
                gl=je(12, 2),
            ),
        ),
        dataset(
            inr_b_rows(),
            (INR_B_CREDIT,),
            (inr_b_booked()[0], inr_txn(12, 12, MON, "1000.00"), INR_B_SETTLED),
        ),
    ),
)
