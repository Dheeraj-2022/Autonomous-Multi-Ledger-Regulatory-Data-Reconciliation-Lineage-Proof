"""Edge cases of ``run/tolerances.config.yaml``: each tolerance at its limit and just beyond."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from ledgerproof.testing.casebook.edge_common import (
    inr_a_break,
    inr_a_credit,
    inr_a_settled,
    usd_break,
    usd_settled,
)
from ledgerproof.testing.casebook.ledgers import (
    INR_A_CREDIT,
    INR_A_SETTLED,
    MON,
    USD_CREDIT,
    USD_SETTLED,
    dataset,
    inr_a_booked,
    inr_a_rows,
    inr_b_booked,
    inr_b_rows,
    usd_booked,
    usd_rows,
)
from ledgerproof.testing.casebook.model import (
    FX_SPREAD,
    GST_ROUNDING,
    LAG_SAME_MONTH,
    MDR_CHANGE,
    UNEXPLAINED,
    Case,
    ExpectedBreak,
    ExpectedFinding,
    brb,
    brk,
    found,
    gtx,
    je,
)
from ledgerproof.testing.casebook.records import (
    Journal,
    Terms,
    batch,
    credit_b,
    fx_txn,
    inr_settlement,
    inr_txn,
    sale,
)

__all__ = ["CASES"]

AMOUNT_1: Final[Mapping[str, int]] = {"amount_tolerance_minor_units": 1}
D4: Final = found("D4", UNEXPLAINED)


def _sale_1(finding: ExpectedFinding) -> tuple[ExpectedBreak, ...]:
    """A break on sale 1 of batch SB00000001."""
    key = "TXN:GTX0000000001"
    return (brk(key, "SB00000001", MON, finding, txns=gtx(1), gl=je(1, 2)),)


def _booked(name: str, pins: str, expected: tuple[ExpectedBreak, ...], amount: str) -> Case:
    """Sale 1 (1000.00 INR) booked as ``amount``, in amount and functional amount."""
    return Case(
        name,
        pins,
        expected,
        dataset(
            inr_a_rows(),
            (INR_A_CREDIT,),
            (inr_txn(1, 1, MON, amount), inr_a_booked()[1], INR_A_SETTLED),
            tolerances=AMOUNT_1,
        ),
    )


def _settled(
    name: str,
    pins: str,
    findings: tuple[ExpectedFinding, ...],
    settled: Journal,
    credit: str = "1464.60",
) -> Case:
    """The INR batch (net 1464.60) with another settlement journal or credit."""
    gl = je(3, len(settled.lines))
    return Case(
        name,
        pins,
        (inr_a_break(*findings, gl=gl),) if findings else (),
        dataset(
            inr_a_rows(),
            (inr_a_credit(credit),),
            (*inr_a_booked(), settled),
            tolerances=AMOUNT_1,
        ),
    )


def _usd(
    name: str,
    pins: str,
    findings: tuple[ExpectedFinding, ...],
    settled: Journal,
    *,
    tolerances: Mapping[str, int],
    credit: tuple[str, str] = ("28363.71", "83.2000000000"),
) -> Case:
    """The USD batch (net 340.91, mid 83.25) with another journal or (credit, rate)."""
    amount, rate = credit
    return Case(
        name,
        pins,
        (usd_break(*findings),) if findings else (),
        dataset(
            usd_rows(),
            (credit_b(3, 3, "MID0004", "2026-01-06", amount, orig=("USD", "340.91", rate)),),
            (*usd_booked(), settled),
            mids={"USD": {MON: "83.000000", "2026-01-06": "83.250000"}},
            tolerances=tolerances,
        ),
    )


def _fees(
    name: str,
    pins: str,
    expected: tuple[ExpectedBreak, ...],
    *,
    tolerances: Mapping[str, int],
    sale_1: tuple[str, str, str],
    sums: tuple[str, str, str],
) -> Case:
    """Sale 1 (1000.00 INR at 200 bps) with (MDR, GST, net); ``sums`` of the batch likewise."""
    mdr, gst, net = sums
    return Case(
        name,
        pins,
        expected,
        dataset(
            batch(
                Terms(1, "MID0001", "CARD", "INR", MON, "2026-01-06"),
                sale(1, "1000.00", 200, sale_1),
                sale(2, "500.00", 200, ("10.00", "1.80", "488.20")),
            ),
            (inr_a_credit(net),),
            (*inr_a_booked(), inr_a_settled(net, (mdr, gst))),
            tolerances=tolerances,
        ),
    )


def _dates(name: str, pins: str, expected: tuple[ExpectedBreak, ...], a: str, b: str) -> Case:
    """Two INR batches with a date tolerance of 1: due 6 January, credited on ``a`` (bank A);
    due 7 January, credited on ``b`` (bank B)."""
    return Case(
        name,
        pins,
        expected,
        dataset(
            (*inr_a_rows(), *inr_b_rows()),
            (inr_a_credit("1464.60", a), credit_b(2, 2, "MID0002", b, "2717.55")),
            (
                *inr_a_booked(),
                inr_a_settled("1464.60", day=a),
                *inr_b_booked(),
                inr_settlement(
                    13,
                    2,
                    b,
                    bank=("1102", "2717.55"),
                    fees=("27.50", "4.95"),
                    clearing="-2750.00",
                ),
            ),
            tolerances={"settlement_date_tolerance_bd": 1},
        ),
    )


CASES: Final[tuple[Case, ...]] = (
    # ------------------------------------------------ amount tolerance: transaction journals
    _booked(
        "edge/amount_tolerance_a3_at_the_limit",
        "tolerance 1: booked 0.01 too much in amount and functional; neither A3 nor A4",
        (),
        "1000.01",
    ),
    _booked(
        "edge/amount_tolerance_a3_beyond",
        "tolerance 1: booked 0.02 too much is A3",
        _sale_1(found("A3", UNEXPLAINED, "0.02 INR")),
        "1000.02",
    ),
    Case(
        "edge/amount_tolerance_a3_in_usd",
        "tolerance 1 is 0.01 USD, worth 0.83 INR: A4 uses the line's own amount, so it is clean",
        (),
        # 100.01 x 83 -> 8300.83.
        dataset(
            usd_rows(),
            (USD_CREDIT,),
            (
                fx_txn(
                    21,
                    21,
                    MON,
                    ("100.01", "8300.83"),
                    fx=("USD", "83.000000", "FXS-20260105-USD"),
                ),
                usd_booked()[1],
                USD_SETTLED,
            ),
            mids={"USD": {MON: "83.000000", "2026-01-06": "83.250000"}},
            tolerances=AMOUNT_1,
        ),
    ),
    # ------------------------------------------------ amount tolerance: settlement and bank
    _settled(
        "edge/amount_tolerance_d4_clearing_at_the_limit",
        "tolerance 1: 1200 is 0.01 off in amount and functional",
        (),
        inr_a_settled("1464.60", clearing="-1500.01", residual=("1999", "0.01")),
    ),
    _settled(
        "edge/amount_tolerance_d4_clearing_beyond",
        "tolerance 1: 1200 is 0.02 off",
        (D4,),
        inr_a_settled("1464.60", clearing="-1500.02", residual=("1999", "0.02")),
    ),
    _settled(
        "edge/amount_tolerance_d4_fees_at_the_limit",
        "tolerance 1: 5100 and 1300 are 0.01 off each",
        (),
        # 1464.60 + 30.01 + 5.41 - 1500.00 -> 0.02.
        inr_a_settled("1464.60", ("30.01", "5.41"), residual=("1999", "-0.02")),
    ),
    _settled(
        "edge/amount_tolerance_d4_fees_beyond",
        "tolerance 1: 1300 is 0.02 off",
        (D4,),
        inr_a_settled("1464.60", ("30.00", "5.42"), residual=("1999", "-0.02")),
    ),
    _settled(
        "edge/amount_tolerance_c5_at_the_limit",
        "tolerance 1: the credit is 0.01 above the net and above the GL's bank line",
        (),
        INR_A_SETTLED,
        credit="1464.61",
    ),
    _settled(
        "edge/amount_tolerance_c5_beyond",
        "tolerance 1: the credit is 0.02 above the net (C5) and above the GL's bank line (D4)",
        (found("C5", UNEXPLAINED, "0.02 INR"), D4),
        INR_A_SETTLED,
        credit="1464.62",
    ),
    _usd(
        "edge/amount_tolerance_d4_functional_at_the_limit",
        "tolerance 1: 1200 functional is 0.01 INR off; the amount in USD is right",
        (),
        usd_settled(("7100", "-70.44"), clearing=("-350.00", "-29050.01")),
        tolerances=AMOUNT_1,
    ),
    _usd(
        "edge/amount_tolerance_d4_functional_beyond",
        "tolerance 1: 1200 functional is 0.02 INR off",
        (D4,),
        usd_settled(("7100", "-70.43"), clearing=("-350.00", "-29050.02")),
        tolerances=AMOUNT_1,
    ),
    # ------------------------------------------------ GST band (statutory GST 3.60)
    _fees(
        "edge/gst_band_5_at_the_limit",
        "band 5: GST 3.65 is 0.05 off, still B2",
        _sale_1(found("B2", GST_ROUNDING, "0.05 INR")),
        tolerances={"gst_rounding_band_minor_units": 5},
        sale_1=("20.00", "3.65", "976.35"),
        sums=("30.00", "5.45", "1464.55"),
    ),
    _fees(
        "edge/gst_band_5_beyond",
        "band 5: GST 3.66 is 0.06 off, so B3",
        _sale_1(found("B3", UNEXPLAINED, "-0.06 INR")),  # 976.34 - 976.40
        tolerances={"gst_rounding_band_minor_units": 5},
        sale_1=("20.00", "3.66", "976.34"),
        sums=("30.00", "5.46", "1464.54"),
    ),
    _fees(
        "edge/gst_band_0",
        "band 0: no difference is rounding, so 0.01 is B3",
        _sale_1(found("B3", UNEXPLAINED, "-0.01 INR")),  # 976.39 - 976.40
        tolerances={"gst_rounding_band_minor_units": 0},
        sale_1=("20.00", "3.61", "976.39"),
        sums=("30.00", "5.41", "1464.59"),
    ),
    # ------------------------------------------------ fee tolerance (contract MDR 20.00)
    _fees(
        "edge/fee_tolerance_3_at_the_limit",
        "tolerance 3: MDR 20.03 is right, and its GST is the statutory GST of 20.03",
        (),
        tolerances={"fee_tolerance_minor_units": 3},
        sale_1=("20.03", "3.61", "976.36"),  # 20.03 x 18 % -> 3.6054 -> 3.61
        sums=("30.03", "5.41", "1464.56"),
    ),
    _fees(
        "edge/fee_tolerance_3_beyond",
        "tolerance 3: MDR 20.04 is B1",
        (inr_a_break(found("B1", MDR_CHANGE, "0.05 INR")),),  # 35.45 - 35.40
        tolerances={"fee_tolerance_minor_units": 3},
        sale_1=("20.04", "3.61", "976.35"),  # 20.04 x 18 % -> 3.6072 -> 3.61
        sums=("30.04", "5.41", "1464.55"),
    ),
    # ------------------------------------------------ date tolerance
    _dates(
        "edge/date_tolerance_1_at_the_limit",
        "tolerance 1: one business day late and one early are both clean",
        (),
        "2026-01-07",
        "2026-01-06",
    ),
    _dates(
        "edge/date_tolerance_1_beyond",
        "tolerance 1: two business days late (+2) and two early (-2) are C3",
        (
            inr_a_break(found("C3", LAG_SAME_MONTH, days=2)),
            brk(
                "BATCH:SB00000002",
                "SB00000002",
                "2026-01-07",
                found("C3", LAG_SAME_MONTH, days=-2),
                txns=gtx(11, 12),
                bank=brb(2),
                gl=je(13, 4),
            ),
        ),
        "2026-01-08",
        "2026-01-05",
    ),
    # ------------------------------------------------ FX tolerance
    # At the mid: 340.91 x 83.25 -> 28380.7575; 100 bps of that is 283.807575.
    _usd(
        "edge/fx_tolerance_100_at_the_limit",
        "tolerance 100: the exact gap of 283.8075 is inside; the rounded delta 283.81 is not",
        (),
        usd_settled(("7100", "196.31"), bank="28096.95"),
        tolerances={"fx_tolerance_bps": 100},
        credit=("28096.95", "82.4175000000"),
    ),
    _usd(
        "edge/fx_tolerance_100_beyond",
        "tolerance 100: the exact gap is 283.8175",
        (found("C4", FX_SPREAD, "-283.82 INR"),),  # 28096.94 - 28380.76
        usd_settled(("7100", "196.32"), bank="28096.94"),
        tolerances={"fx_tolerance_bps": 100},
        credit=("28096.94", "82.4174700000"),  # 340.91 x 82.41747 -> 28096.9396977
    ),
)
