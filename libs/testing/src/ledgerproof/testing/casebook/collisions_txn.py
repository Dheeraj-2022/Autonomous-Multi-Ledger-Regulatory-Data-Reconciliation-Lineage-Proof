"""ADR 4.5 rows 22 to 25: two transaction-level patterns on one SALE row.

The settlement journal sums the gateway rows, whatever was posted for them, so no row adds a
finding on the batch.
"""

from __future__ import annotations

from typing import Final

from ledgerproof.testing.casebook.ledgers import (
    MON,
    USD_CREDIT,
    USD_SETTLED,
    dataset,
    eur_booked,
    inr_a_booked,
    inr_b_booked,
    usd_booked,
    usd_rows,
)
from ledgerproof.testing.casebook.model import (
    DUP_GL,
    GST_ROUNDING,
    NO_GL,
    UNEXPLAINED,
    Case,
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
    inr_txn,
    sale,
)

__all__ = ["CASES"]

CASES: Final[tuple[Case, ...]] = (
    Case(
        "collision/22",
        "4.5 row 22, GSTR + MGL",
        (
            brk(
                "TXN:GTX0000000001",
                "SB00000001",
                MON,
                found("A1", NO_GL, "-1000.00 INR"),
                found("B2", GST_ROUNDING, "-0.01 INR"),
                txns=gtx(1),
            ),
        ),
        # Net 1000.00 - 20.00 - 3.59 -> 976.41. Sums: gst 5.39, net 1464.61.
        dataset(
            batch(
                Terms(1, "MID0001", "CARD", "INR", MON, "2026-01-06"),
                sale(1, "1000.00", 200, ("20.00", "3.59", "976.41")),
                sale(2, "500.00", 200, ("10.00", "1.80", "488.20")),
            ),
            (credit_a(1, 1, "MID0001", "2026-01-06", "1464.61"),),
            (
                inr_a_booked()[1],
                inr_settlement(
                    3,
                    1,
                    "2026-01-06",
                    bank=("1101", "1464.61"),
                    fees=("30.00", "5.39"),
                    clearing="-1500.00",
                ),
            ),
        ),
    ),
    Case(
        "collision/23",
        "4.5 row 23, GSTR + DUPG, in EUR",
        (
            brk(
                "TXN:GTX0000000032",
                "SB00000004",
                MON,
                found("A2", DUP_GL, "120.00 EUR"),
                found("B2", GST_ROUNDING, "0.01 EUR"),
                txns=gtx(32),
                gl=(*je(32, 2), *je(34, 2)),
            ),
        ),
        # Net 120.00 - 3.00 - 0.55 -> 116.45. Sums: gst 0.91, net 194.09.
        # Credit 194.09 x 90.40 -> 17545.736 -> 17545.74.
        # 5100: 452.50; 1300: 0.91 x 90.5 -> 82.355 -> 82.36 (half-even tie).
        # Residual: 17545.74 + 452.50 + 82.36 - 18000.00 -> 80.60.
        dataset(
            batch(
                Terms(4, "MID0003", "CARD", "EUR", MON, "2026-01-07"),
                sale(31, "80.00", 250, ("2.00", "0.36", "77.64")),
                sale(32, "120.00", 250, ("3.00", "0.55", "116.45")),
            ),
            (
                credit_a(
                    4,
                    4,
                    "MID0003",
                    "2026-01-07",
                    "17545.74",
                    orig=("EUR", "194.09", "90.4000000000"),
                ),
            ),
            (
                *eur_booked(),
                fx_txn(
                    34,
                    32,
                    MON,
                    ("120.00", "10800.00"),
                    fx=("EUR", "90.000000", "FXS-20260105-EUR"),
                ),
                fx_settlement(
                    33,
                    4,
                    "2026-01-07",
                    bank=("1101", "17545.74"),
                    fx=("EUR", "90.500000", "FXS-20260107-EUR"),
                    mdr=("5.00", "452.50"),
                    gst=("0.91", "82.36"),
                    clearing=("-200.00", "-18000.00"),
                    residual=("7100", "-80.60"),
                ),
            ),
            mids={"EUR": {MON: "90.000000", "2026-01-07": "90.500000"}},
        ),
    ),
    Case(
        "collision/24",
        "4.5 row 24, GSTR + UNX: the fee finding outranks the unexplained one",
        (
            brk(
                "TXN:GTX0000000011",
                "SB00000002",
                MON,
                found("B2", GST_ROUNDING, "0.01 INR"),
                found("A3", UNEXPLAINED, "-100.00 INR"),  # booked 1900.00, gross 2000.00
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
                inr_txn(11, 11, MON, "1900.00"),
                inr_b_booked()[1],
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
        "collision/25",
        "4.5 row 25, DUPG + UNX: A2 counts the gross (100.00), not the booked 150.00",
        (
            brk(
                "TXN:GTX0000000021",
                "SB00000003",
                MON,
                found("A2", DUP_GL, "100.00 USD"),
                found("A3", UNEXPLAINED, "50.00 USD"),
                txns=gtx(21),
                gl=(*je(21, 2), *je(24, 2)),
            ),
        ),
        # 150.00 x 83 -> 12450.00 on both journals.
        dataset(
            usd_rows(),
            (USD_CREDIT,),
            (
                fx_txn(
                    21,
                    21,
                    MON,
                    ("150.00", "12450.00"),
                    fx=("USD", "83.000000", "FXS-20260105-USD"),
                ),
                usd_booked()[1],
                USD_SETTLED,
                fx_txn(
                    24,
                    21,
                    MON,
                    ("150.00", "12450.00"),
                    fx=("USD", "83.000000", "FXS-20260105-USD"),
                ),
            ),
            mids={"USD": {MON: "83.000000", "2026-01-06": "83.250000"}},
        ),
    ),
)
