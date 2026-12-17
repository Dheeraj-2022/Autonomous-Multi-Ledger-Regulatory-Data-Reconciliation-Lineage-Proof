"""Edge cases of check E: which unbatched refund explains which C5 finding."""

from __future__ import annotations

from typing import Final

from ledgerproof.testing.casebook.edge_common import inr_a_break, inr_a_credit, inr_a_settled
from ledgerproof.testing.casebook.ledgers import (
    AED_CREDIT,
    AED_SETTLED,
    INR_A_CREDIT,
    INR_A_SETTLED,
    INR_B_CREDIT,
    INR_B_SETTLED,
    MON,
    aed_booked,
    aed_rows,
    dataset,
    inr_a_booked,
    inr_a_rows,
    inr_b_booked,
    inr_b_rows,
)
from ledgerproof.testing.casebook.model import (
    NETTED_REFUND,
    NO_BANK,
    NO_GL,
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
    GatewayRow,
    Journal,
    Terms,
    batch,
    credit_a,
    credit_b,
    fx_txn,
    inr_settlement,
    inr_txn,
    sale,
    unbatched,
)

__all__ = ["CASES"]


def _refund(number: int, of: int, gross: str) -> GatewayRow:
    """An unbatched refund by MID0001."""
    return unbatched(number, of, gross, ("MID0001", "CARD", "INR", MON))


def _refund_break(number: int, *findings: ExpectedFinding) -> ExpectedBreak:
    """The break of an unbatched refund whose journal, if any, has the same number."""
    key = f"TXN:GTX{number:010d}"
    gl = () if findings[0].check_id == "A1" else je(number, 2)
    return brk(key, None, MON, *findings, txns=gtx(number), gl=gl)


#: Journal 3 for a credit that is 300.00 short: 1164.60 + 35.40 - 1500.00 -> -300.00.
SHORT_BY_300: Final[Journal] = inr_a_settled("1164.60", residual=("1999", "300.00"))
#: The same shortfall as a C5 finding: 1164.60 - 1464.60.
C5_UNEXPLAINED: Final = found("C5", UNEXPLAINED, "-300.00 INR")
E1_300: Final = found("E1", UNEXPLAINED, "-300.00 INR")

CASES: Final[tuple[Case, ...]] = (
    Case(
        "edge/e1_refund_without_a_shortfall",
        "E1: the refund is booked, but no batch was paid less",
        (_refund_break(5, E1_300),),
        dataset(
            (*inr_a_rows(), _refund(5, 1, "-300.00")),
            (INR_A_CREDIT,),
            (*inr_a_booked(), INR_A_SETTLED, inr_txn(5, 5, MON, "-300.00")),
        ),
    ),
    Case(
        "edge/e1_refund_without_a_journal",
        "A1 then E1 on one refund; A1's delta is minus a negative gross",
        (_refund_break(5, found("A1", NO_GL, "300.00 INR"), E1_300),),
        dataset(
            (*inr_a_rows(), _refund(5, 1, "-300.00")),
            (INR_A_CREDIT,),
            (*inr_a_booked(), INR_A_SETTLED),
        ),
    ),
    Case(
        "edge/attributed_refund_without_a_journal",
        "the attributed refund is in the batch's break, and its missing journal is its own A1",
        (
            inr_a_break(found("C5", NETTED_REFUND, "-300.00 INR"), txns=gtx(1, 2, 5), gl=je(3, 5)),
            _refund_break(5, found("A1", NO_GL, "300.00 INR")),
        ),
        dataset(
            (*inr_a_rows(), _refund(5, 1, "-300.00")),
            (inr_a_credit("1164.60"),),
            (*inr_a_booked(), SHORT_BY_300),
        ),
    ),
    Case(
        "edge/one_refund_matches_two_shortfalls",
        "check E: two batches are 300.00 short and one refund of 300.00 exists; none is attributed",
        (
            inr_a_break(C5_UNEXPLAINED, gl=je(3, 5)),
            brk(
                "BATCH:SB00000007",
                "SB00000007",
                "2026-01-06",
                C5_UNEXPLAINED,  # 1678.76 - 1978.76
                txns=gtx(6),
                bank=bra(7),
                gl=je(7, 5),
            ),
            _refund_break(8, E1_300),
        ),
        # Sale 6: 2000.00 x 0.9 % -> 18.00; x 18 % -> 3.24; net 1978.76.
        # Residual: 1678.76 + 21.24 - 2000.00 -> -300.00.
        dataset(
            (
                *inr_a_rows(),
                *batch(
                    Terms(7, "MID0001", "NETBANKING", "INR", MON, "2026-01-06"),
                    sale(6, "2000.00", 90, ("18.00", "3.24", "1978.76")),
                ),
                _refund(8, 1, "-300.00"),
            ),
            (inr_a_credit("1164.60"), credit_a(7, 7, "MID0001", "2026-01-06", "1678.76")),
            (
                *inr_a_booked(),
                SHORT_BY_300,
                inr_txn(6, 6, MON, "2000.00"),
                inr_settlement(
                    7,
                    7,
                    "2026-01-06",
                    bank=("1101", "1678.76"),
                    fees=("18.00", "3.24"),
                    clearing="-2000.00",
                    residual=("1999", "300.00"),
                ),
                inr_txn(8, 8, MON, "-300.00"),
            ),
        ),
    ),
    Case(
        "edge/two_refunds_match_one_shortfall",
        "check E: either refund could be the netted one, so neither is attributed",
        (
            inr_a_break(C5_UNEXPLAINED, gl=je(3, 5)),
            _refund_break(5, E1_300),
            _refund_break(6, E1_300),
        ),
        dataset(
            (*inr_a_rows(), _refund(5, 1, "-300.00"), _refund(6, 2, "-300.00")),
            (inr_a_credit("1164.60"),),
            (
                *inr_a_booked(),
                SHORT_BY_300,
                inr_txn(5, 5, MON, "-300.00"),
                inr_txn(6, 6, MON, "-300.00"),
            ),
        ),
    ),
    Case(
        "edge/refund_of_another_merchant",
        "check E: MID0002's refund of 300.00 does not explain MID0001's shortfall",
        (inr_a_break(C5_UNEXPLAINED, gl=je(3, 5)), _refund_break(15, E1_300)),
        dataset(
            (
                *inr_a_rows(),
                *inr_b_rows(),
                unbatched(15, 11, "-300.00", ("MID0002", "NETBANKING", "INR", MON)),
            ),
            (inr_a_credit("1164.60"), INR_B_CREDIT),
            (
                *inr_a_booked(),
                SHORT_BY_300,
                *inr_b_booked(),
                INR_B_SETTLED,
                inr_txn(15, 15, MON, "-300.00"),
            ),
        ),
    ),
    Case(
        "edge/refund_in_another_currency",
        "check E: MID0002's refund of 250.00 AED does not explain its INR shortfall of 250.00",
        (
            brk(
                "BATCH:SB00000002",
                "SB00000002",
                "2026-01-07",
                found("C5", UNEXPLAINED, "-250.00 INR"),  # 2467.55 - 2717.55
                txns=gtx(11, 12),
                bank=brb(2),
                gl=je(13, 5),
            ),
            _refund_break(45, found("E1", UNEXPLAINED, "-250.00 AED")),
        ),
        # Residual: 2467.55 + 32.45 - 2750.00 -> -250.00. Refund: -250.00 x 22.6 -> -5650.00.
        dataset(
            (
                *inr_b_rows(),
                *aed_rows(),
                unbatched(45, 42, "-250.00", ("MID0002", "WALLET", "AED", MON)),
            ),
            (credit_b(2, 2, "MID0002", "2026-01-07", "2467.55"), AED_CREDIT),
            (
                *inr_b_booked(),
                inr_settlement(
                    13,
                    2,
                    "2026-01-07",
                    bank=("1102", "2467.55"),
                    fees=("27.50", "4.95"),
                    clearing="-2750.00",
                    residual=("1999", "250.00"),
                ),
                *aed_booked(),
                AED_SETTLED,
                fx_txn(
                    45,
                    45,
                    MON,
                    ("-250.00", "-5650.00"),
                    fx=("AED", "22.600000", "FXS-20260105-AED"),
                ),
            ),
            mids={"AED": {MON: "22.600000", "2026-01-07": "22.700000"}},
        ),
    ),
    Case(
        "edge/refund_one_cent_off_the_shortfall",
        "check E matches exactly: a shortfall of 299.99 is not the refund of 300.00",
        (
            inr_a_break(found("C5", UNEXPLAINED, "-299.99 INR"), gl=je(3, 5)),
            _refund_break(5, E1_300),
        ),
        dataset(
            (*inr_a_rows(), _refund(5, 1, "-300.00")),
            (inr_a_credit("1164.61"),),
            (
                *inr_a_booked(),
                inr_a_settled("1164.61", residual=("1999", "299.99")),
                inr_txn(5, 5, MON, "-300.00"),
            ),
        ),
    ),
    Case(
        "edge/missing_bank_leg_and_a_refund",
        "4.5, MBL + PRN: without a credit there is nothing to net, so the refund is its own E1",
        (
            inr_a_break(
                found("C1", NO_BANK, "-1464.60 INR"),
                found("D1", NO_GL, "-1464.60 INR"),
                bank=(),
                gl=(),
            ),
            _refund_break(5, E1_300),
        ),
        dataset(
            (*inr_a_rows(), _refund(5, 1, "-300.00")),
            (),
            (*inr_a_booked(), inr_txn(5, 5, MON, "-300.00")),
        ),
    ),
)
