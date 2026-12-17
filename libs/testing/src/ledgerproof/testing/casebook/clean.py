"""Clean datasets: every ledger agrees, so there is no break."""

from __future__ import annotations

from typing import Final

from ledgerproof.testing.casebook.files import RATE_CARDS
from ledgerproof.testing.casebook.ledgers import (
    AED_CREDIT,
    AED_SETTLED,
    EUR_CREDIT,
    EUR_SETTLED,
    INR_A_CREDIT,
    INR_A_SETTLED,
    INR_B_CREDIT,
    INR_B_SETTLED,
    MON,
    USD_CREDIT,
    USD_SETTLED,
    aed_booked,
    aed_rows,
    dataset,
    eur_booked,
    eur_rows,
    inr_a_booked,
    inr_a_rows,
    inr_b_booked,
    inr_b_rows,
    usd_booked,
    usd_rows,
)
from ledgerproof.testing.casebook.model import Case
from ledgerproof.testing.casebook.records import (
    Terms,
    batch,
    credit_a,
    credit_b,
    fx_settlement,
    fx_txn,
    inr_settlement,
    inr_txn,
    refund,
    sale,
)

__all__ = ["CASES"]

CASES: Final[tuple[Case, ...]] = (
    Case(
        "clean/inr_bank_a",
        "an INR batch at bank A (MT940): no residual line",
        (),
        dataset(inr_a_rows(), (INR_A_CREDIT,), (*inr_a_booked(), INR_A_SETTLED)),
    ),
    Case(
        "clean/inr_bank_b",
        "an INR batch at bank B (CSV)",
        (),
        dataset(inr_b_rows(), (INR_B_CREDIT,), (*inr_b_booked(), INR_B_SETTLED)),
    ),
    Case(
        "clean/inr_with_refund_in_the_batch",
        "a batched refund is netted in the sums and is neither C5 nor E1",
        (),
        # Net 976.40 + 488.20 - 300.00 -> 1164.60; gross 1500.00 - 300.00 -> 1200.00.
        dataset(
            batch(
                Terms(1, "MID0001", "CARD", "INR", MON, "2026-01-06"),
                sale(1, "1000.00", 200, ("20.00", "3.60", "976.40")),
                sale(2, "500.00", 200, ("10.00", "1.80", "488.20")),
                refund(3, 1, "-300.00"),
            ),
            (credit_a(1, 1, "MID0001", "2026-01-06", "1164.60"),),
            (
                *inr_a_booked(),
                inr_txn(3, 3, MON, "-300.00"),
                inr_settlement(
                    4,
                    1,
                    "2026-01-06",
                    bank=("1101", "1164.60"),
                    fees=("30.00", "5.40"),
                    clearing="-1200.00",
                ),
            ),
        ),
    ),
    Case(
        "clean/usd",
        "a USD batch at bank B: rate 6 bps off the mid, residual on 7100, a half-even tie",
        (),
        dataset(
            usd_rows(),
            (USD_CREDIT,),
            (*usd_booked(), USD_SETTLED),
            mids={"USD": {MON: "83.000000", "2026-01-06": "83.250000"}},
        ),
    ),
    Case(
        "clean/eur",
        "a EUR batch at bank A, settled two business days later",
        (),
        dataset(
            eur_rows(),
            (EUR_CREDIT,),
            (*eur_booked(), EUR_SETTLED),
            mids={"EUR": {MON: "90.000000", "2026-01-07": "90.500000"}},
        ),
    ),
    Case(
        "clean/aed",
        "an AED batch at bank B, 22 bps off the mid",
        (),
        dataset(
            aed_rows(),
            (AED_CREDIT,),
            (*aed_booked(), AED_SETTLED),
            mids={"AED": {MON: "22.600000", "2026-01-07": "22.700000"}},
        ),
    ),
    Case(
        "clean/all_banks_and_currencies",
        "five batches in one dataset: balances run over several credits",
        (),
        dataset(
            (*inr_a_rows(), *inr_b_rows(), *usd_rows(), *eur_rows(), *aed_rows()),
            (INR_A_CREDIT, INR_B_CREDIT, USD_CREDIT, EUR_CREDIT, AED_CREDIT),
            (
                *(*inr_a_booked(), INR_A_SETTLED),
                *(*inr_b_booked(), INR_B_SETTLED),
                *(*usd_booked(), USD_SETTLED),
                *(*eur_booked(), EUR_SETTLED),
                *(*aed_booked(), AED_SETTLED),
            ),
            mids={
                "USD": {MON: "83.000000", "2026-01-06": "83.250000"},
                "EUR": {MON: "90.000000", "2026-01-07": "90.500000"},
                "AED": {MON: "22.600000", "2026-01-07": "22.700000"},
            },
        ),
    ),
    Case(
        "clean/announced_rate_change",
        "the rate card's rate on the business date: 200 bps on Monday, 230 from Tuesday",
        (),
        # 1000.00 x 2.3 % -> 23.00; x 18 % -> 4.14; net 972.86.
        dataset(
            (
                *inr_a_rows(),
                *batch(
                    Terms(6, "MID0001", "CARD", "INR", "2026-01-06", "2026-01-07"),
                    sale(3, "1000.00", 230, ("23.00", "4.14", "972.86")),
                ),
            ),
            (INR_A_CREDIT, credit_a(2, 6, "MID0001", "2026-01-07", "972.86")),
            (
                *inr_a_booked(),
                INR_A_SETTLED,
                inr_txn(4, 3, "2026-01-06", "1000.00"),
                inr_settlement(
                    5,
                    6,
                    "2026-01-07",
                    bank=("1101", "972.86"),
                    fees=("23.00", "4.14"),
                    clearing="-1000.00",
                ),
            ),
            days=(MON, "2026-01-06", "2026-01-14"),
            rate_cards=(RATE_CARDS[0], ("MID0001", "CARD", "2026-01-06", 230), *RATE_CARDS[1:]),
        ),
    ),
    Case(
        "clean/weekend_sale",
        "a Saturday sale uses Friday's snapshot and settles on Monday (T+1); empty days",
        (),
        # F: 100.00 x 83.60 -> 8360.00. Credit 97.40 x 83.65 -> 8147.51.
        # 5100: 2.20 x 83.70 -> 184.14; 1300: 0.40 x 83.70 -> 33.48.
        # Residual: 8147.51 + 184.14 + 33.48 - 8360.00 -> 5.13.
        dataset(
            batch(
                Terms(3, "MID0004", "CARD", "USD", "2026-01-10", "2026-01-12"),
                sale(21, "100.00", 220, ("2.20", "0.40", "97.40")),
            ),
            (
                credit_b(
                    3, 3, "MID0004", "2026-01-12", "8147.51", orig=("USD", "97.40", "83.6500000000")
                ),
            ),
            (
                fx_txn(
                    21,
                    21,
                    "2026-01-10",
                    ("100.00", "8360.00"),
                    fx=("USD", "83.600000", "FXS-20260109-USD"),
                ),
                fx_settlement(
                    22,
                    3,
                    "2026-01-12",
                    bank=("1102", "8147.51"),
                    fx=("USD", "83.700000", "FXS-20260112-USD"),
                    mdr=("2.20", "184.14"),
                    gst=("0.40", "33.48"),
                    clearing=("-100.00", "-8360.00"),
                    residual=("7100", "-5.13"),
                ),
            ),
            days=("2026-01-09", "2026-01-11", "2026-01-16"),
            mids={"USD": {"2026-01-09": "83.600000", "2026-01-12": "83.700000"}},
        ),
    ),
    Case(
        "clean/holiday_in_the_cycle",
        "T+1 from Fri 23 January is Tue 27: the weekend and Republic Day (26th) are closed",
        (),
        dataset(
            inr_a_rows("2026-01-23", "2026-01-27"),
            (credit_a(1, 1, "MID0001", "2026-01-27", "1464.60"),),
            (
                *inr_a_booked("2026-01-23"),
                inr_settlement(
                    3,
                    1,
                    "2026-01-27",
                    bank=("1101", "1464.60"),
                    fees=("30.00", "5.40"),
                    clearing="-1500.00",
                ),
            ),
            days=("2026-01-23", "2026-01-23", "2026-01-30"),
        ),
    ),
    Case(
        "clean/business_date_is_ist",
        "18:30 UTC on Sunday is midnight IST on Monday; 18:29:59 UTC on Monday is still Monday",
        (),
        dataset(
            batch(
                Terms(1, "MID0001", "CARD", "INR", MON, "2026-01-06"),
                sale(1, "1000.00", 200, ("20.00", "3.60", "976.40"), at="2026-01-04T18:30:00Z"),
                sale(2, "500.00", 200, ("10.00", "1.80", "488.20"), at="2026-01-05T18:29:59Z"),
            ),
            (INR_A_CREDIT,),
            (*inr_a_booked(), INR_A_SETTLED),
        ),
    ),
)
