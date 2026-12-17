"""Edge cases of checks B1 to B3: MDR, GST and the row's arithmetic."""

from __future__ import annotations

from typing import Final

from ledgerproof.testing.casebook.edge_common import inr_a_break, inr_a_credit, inr_a_settled
from ledgerproof.testing.casebook.ledgers import MON, dataset, inr_a_booked
from ledgerproof.testing.casebook.model import (
    GST_ROUNDING,
    MDR_CHANGE,
    UNEXPLAINED,
    Case,
    ExpectedBreak,
    ExpectedFinding,
    brk,
    found,
    gtx,
    je,
)
from ledgerproof.testing.casebook.records import Terms, batch, inr_txn, refund, sale

__all__ = ["CASES"]

#: Contract 200 bps. SALE_2 is the clean second sale of most cases here.
CARD_A: Final = Terms(1, "MID0001", "CARD", "INR", MON, "2026-01-06")
SALE_1: Final = sale(1, "1000.00", 200, ("20.00", "3.60", "976.40"))
SALE_2: Final = sale(2, "500.00", 200, ("10.00", "1.80", "488.20"))


def _row_break(txn: int, *findings: ExpectedFinding) -> ExpectedBreak:
    """A break on one row of the batch, whose journal has the same number."""
    key = f"TXN:GTX{txn:010d}"
    return brk(key, "SB00000001", MON, *findings, txns=gtx(txn), gl=je(txn, 2))


CASES: Final[tuple[Case, ...]] = (
    Case(
        "edge/b1_fee_amount_at_the_contract_rate",
        "B1: 200 bps is right, but the fee is 20.50 instead of 20.00",
        # GST on 20.50 -> 3.69; net 975.81. Charged 24.19 + 11.80 -> 35.99; contract 35.40.
        (inr_a_break(found("B1", MDR_CHANGE, "0.59 INR")),),
        dataset(
            batch(CARD_A, sale(1, "1000.00", 200, ("20.50", "3.69", "975.81")), SALE_2),
            (inr_a_credit("1464.01"),),
            (*inr_a_booked(), inr_a_settled("1464.01", ("30.50", "5.49"))),
        ),
    ),
    Case(
        "edge/b1_rate_without_an_amount_effect",
        "B1: 201 bps instead of 200 gives the same fee of 0.20; the finding has delta 0.00",
        (
            inr_a_break(
                found("B1", MDR_CHANGE, "0.00 INR"),
                txns=gtx(1),
            ),
        ),
        # A batch of one row: 10.00 x 2.01 % -> 0.201 -> 0.20; x 18 % -> 0.036 -> 0.04.
        dataset(
            batch(CARD_A, sale(1, "10.00", 201, ("0.20", "0.04", "9.76"))),
            (inr_a_credit("9.76"),),
            (
                inr_txn(1, 1, MON, "10.00"),
                inr_a_settled("9.76", ("0.20", "0.04"), clearing="-10.00"),
            ),
        ),
    ),
    Case(
        "edge/b1_sums_every_sale_of_the_batch",
        "B1's delta covers all sales, also sale 2, whose 0.01 of GST is its own B2 break",
        (
            # Charged 23.00 + 4.14 + 10.00 + 1.81 -> 38.95; contract 35.40.
            inr_a_break(found("B1", MDR_CHANGE, "3.55 INR")),
            _row_break(2, found("B2", GST_ROUNDING, "0.01 INR")),
        ),
        dataset(
            batch(
                CARD_A,
                sale(1, "1000.00", 230, ("23.00", "4.14", "972.86")),
                sale(2, "500.00", 200, ("10.00", "1.81", "488.19")),
            ),
            (inr_a_credit("1461.05"),),
            (*inr_a_booked(), inr_a_settled("1461.05", ("33.00", "5.95"))),
        ),
    ),
    Case(
        "edge/b3_net_is_not_gross_less_fees",
        "B3: net 976.00 where 1000.00 - 20.00 - 3.60 is 976.40; bank and GL follow the row",
        (_row_break(1, found("B3", UNEXPLAINED, "-0.40 INR")),),
        # Net 976.00 + 488.20 -> 1464.20. Residual: 1464.20 + 35.40 - 1500.00 -> -0.40.
        dataset(
            batch(CARD_A, sale(1, "1000.00", 200, ("20.00", "3.60", "976.00")), SALE_2),
            (inr_a_credit("1464.20"),),
            (*inr_a_booked(), inr_a_settled("1464.20", residual=("1999", "0.40"))),
        ),
    ),
    Case(
        "edge/b3_gst_beyond_the_band",
        "B3, not B2: GST 3.65 is 0.05 off, the band is 0.01",
        (_row_break(1, found("B3", UNEXPLAINED, "-0.05 INR")),),  # 976.35 - 976.40
        dataset(
            batch(CARD_A, sale(1, "1000.00", 200, ("20.00", "3.65", "976.35")), SALE_2),
            (inr_a_credit("1464.55"),),
            (*inr_a_booked(), inr_a_settled("1464.55", ("30.00", "5.45"))),
        ),
    ),
    Case(
        "edge/b2_and_b3_on_one_row",
        "B2 for the GST of 3.61, B3 for a net that is not even gross - 20.00 - 3.61",
        (
            _row_break(
                1,
                found("B2", GST_ROUNDING, "0.01 INR"),
                found("B3", UNEXPLAINED, "-0.40 INR"),  # 976.00 - 976.40
            ),
        ),
        # Residual: 1464.20 + 30.00 + 5.41 - 1500.00 -> -0.39.
        dataset(
            batch(CARD_A, sale(1, "1000.00", 200, ("20.00", "3.61", "976.00")), SALE_2),
            (inr_a_credit("1464.20"),),
            (
                *inr_a_booked(),
                inr_a_settled("1464.20", ("30.00", "5.41"), residual=("1999", "0.39")),
            ),
        ),
    ),
    Case(
        "edge/b3_refund_with_a_fee",
        "B3: a refund carries an MDR of 1.00; a break although the contract says 0.00",
        (_row_break(4, found("B3", UNEXPLAINED, "-1.00 INR")),),  # -201.00 - -200.00
        # Sums: gross 1300.00, mdr 31.00, gst 5.40, net 1263.60.
        dataset(
            batch(
                CARD_A, SALE_1, SALE_2, refund(4, 1, "-200.00", rest=("1.00", "0.00", "-201.00"))
            ),
            (inr_a_credit("1263.60"),),
            (
                *inr_a_booked(),
                inr_txn(4, 4, MON, "-200.00"),
                inr_a_settled("1263.60", ("31.00", "5.40"), clearing="-1300.00"),
            ),
        ),
    ),
    Case(
        "edge/b3_refund_with_only_a_rate",
        "B3: a refund at 200 bps without a fee; the net is right, so the delta is 0.00",
        (_row_break(4, found("B3", UNEXPLAINED, "0.00 INR")),),
        # Sums: gross 1300.00, mdr 30.00, gst 5.40, net 1264.60.
        dataset(
            batch(CARD_A, SALE_1, SALE_2, refund(4, 1, "-200.00", bps=200)),
            (inr_a_credit("1264.60"),),
            (
                *inr_a_booked(),
                inr_txn(4, 4, MON, "-200.00"),
                inr_a_settled("1264.60", clearing="-1300.00"),
            ),
        ),
    ),
    Case(
        "edge/half_even_ties",
        "3.1: ties go to the even cent, so these rows are clean",
        (),
        #   100.25 x 2 % -> 2.005 -> 2.00; x 18 % -> 0.36;          net  97.89
        #   100.75 x 2 % -> 2.015 -> 2.02; x 18 % -> 0.3636 -> 0.36; net 98.37
        #    12.50 x 2 % -> 0.25;  x 18 % -> 0.045 -> 0.04;         net  12.21
        #    37.50 x 2 % -> 0.75;  x 18 % -> 0.135 -> 0.14;         net  36.61
        # Sums: gross 251.00, mdr 5.02, gst 0.90, net 245.08.
        dataset(
            batch(
                CARD_A,
                sale(1, "100.25", 200, ("2.00", "0.36", "97.89")),
                sale(2, "100.75", 200, ("2.02", "0.36", "98.37")),
                sale(4, "12.50", 200, ("0.25", "0.04", "12.21")),
                sale(5, "37.50", 200, ("0.75", "0.14", "36.61")),
            ),
            (inr_a_credit("245.08"),),
            (
                inr_txn(1, 1, MON, "100.25"),
                inr_txn(2, 2, MON, "100.75"),
                inr_txn(4, 4, MON, "12.50"),
                inr_txn(5, 5, MON, "37.50"),
                inr_a_settled("245.08", ("5.02", "0.90"), clearing="-251.00"),
            ),
        ),
    ),
    Case(
        "edge/half_up_fees",
        "3.1: the same ties rounded half-up are B1 (fee 2.01) and B2 (GST 0.05)",
        (
            # Charged 2.01 + 0.36 + 0.25 + 0.05 -> 2.67; contract 2.00 + 0.36 + 0.25 + 0.04.
            inr_a_break(found("B1", MDR_CHANGE, "0.02 INR"), txns=gtx(1, 4)),
            _row_break(4, found("B2", GST_ROUNDING, "0.01 INR")),
        ),
        # Sums: gross 112.75, mdr 2.26, gst 0.41, net 110.08.
        dataset(
            batch(
                CARD_A,
                sale(1, "100.25", 200, ("2.01", "0.36", "97.88")),
                sale(4, "12.50", 200, ("0.25", "0.05", "12.20")),
            ),
            (inr_a_credit("110.08"),),
            (
                inr_txn(1, 1, MON, "100.25"),
                inr_txn(4, 4, MON, "12.50"),
                inr_a_settled("110.08", ("2.26", "0.41"), clearing="-112.75"),
            ),
        ),
    ),
)
