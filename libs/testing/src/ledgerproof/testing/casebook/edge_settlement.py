"""Edge cases of checks D1 to D5: the settlement journal, one D4 condition at a time."""

from __future__ import annotations

from typing import Final

from ledgerproof.testing.casebook.edge_common import (
    eur_break,
    inr_a_break,
    inr_a_credit,
    inr_a_settled,
    usd_break,
    usd_settled,
)
from ledgerproof.testing.casebook.ledgers import (
    EUR_CREDIT,
    INR_A_CREDIT,
    INR_A_SETTLED,
    INR_B_CREDIT,
    MON,
    USD_CREDIT,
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
from ledgerproof.testing.casebook.model import (
    DUP_GL,
    FX_SNAPSHOT,
    NETTED_REFUND,
    NO_GL,
    UNEXPLAINED,
    Case,
    ExpectedFinding,
    brb,
    brk,
    found,
    gtx,
    je,
)
from ledgerproof.testing.casebook.records import (
    Journal,
    fx_settlement,
    inr_settlement,
    inr_txn,
    unbatched,
)

__all__ = ["CASES"]

D4: Final = found("D4", UNEXPLAINED)


def _inr(name: str, pins: str, settled: Journal) -> Case:
    """The clean INR batch with another settlement journal, which is D4 and nothing else."""
    gl = je(3, len(settled.lines))
    return Case(
        name,
        pins,
        (inr_a_break(D4, gl=gl),),
        dataset(inr_a_rows(), (INR_A_CREDIT,), (*inr_a_booked(), settled)),
    )


def _usd(name: str, pins: str, settled: Journal, *findings: ExpectedFinding) -> Case:
    """The clean USD batch with another settlement journal; D4 alone unless stated.

    The clean journal: 28363.71 + 641.02 + 115.72 - 29050.00 -> 70.45, so -70.45 on 7100.
    """
    return Case(
        name,
        pins,
        (usd_break(*(findings or (D4,))),),
        dataset(
            usd_rows(),
            (USD_CREDIT,),
            (*usd_booked(), settled),
            mids={
                "USD": {MON: "83.000000", "2026-01-06": "83.250000", "2026-01-07": "83.400000"},
                "EUR": {"2026-01-06": "90.200000"},
            },
        ),
    )


def _eur(
    name: str,
    pins: str,
    findings: tuple[ExpectedFinding, ...],
    *,
    mdr: tuple[str, str, str],
    gst: tuple[str, str, str],
    residual: str,
) -> Case:
    """The clean EUR batch whose `5100` and `1300` lines use the (functional, rate, snapshot)
    given: 5.00 EUR and 0.90 EUR, posted on 7 January at a right mid of 90.50."""
    return Case(
        name,
        pins,
        (eur_break(*findings),),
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
                    fx=("EUR", *mdr[1:]),
                    gst_fx=gst[1:],
                    mdr=("5.00", mdr[0]),
                    gst=("0.90", gst[0]),
                    clearing=("-200.00", "-18000.00"),
                    residual=("7100", residual),
                ),
            ),
            mids={"EUR": {MON: "90.000000", "2026-01-07": "90.500000"}},
        ),
    )


CASES: Final[tuple[Case, ...]] = (
    Case(
        "edge/d1_no_settlement_journal",
        "D1 alone: the bank credited the batch, the GL booked nothing",
        (
            brk(
                "BATCH:SB00000002",
                "SB00000002",
                "2026-01-07",
                found("D1", NO_GL, "-2717.55 INR"),
                txns=gtx(11, 12),
                bank=brb(2),
            ),
        ),
        dataset(inr_b_rows(), (INR_B_CREDIT,), inr_b_booked()),
    ),
    Case(
        "edge/d2_two_settlement_journals",
        "D2: the second journal's bank line; only the primary journal is compared",
        (inr_a_break(found("D2", DUP_GL, "1000.00 INR"), gl=(*je(3, 4), *je(4, 4))),),
        # Journal 4 balances: 1000.00 + 30.00 + 5.40 - 1035.40 -> 0.00.
        dataset(
            inr_a_rows(),
            (INR_A_CREDIT,),
            (
                *inr_a_booked(),
                INR_A_SETTLED,
                inr_settlement(
                    4,
                    1,
                    "2026-01-07",
                    bank=("1101", "1000.00"),
                    fees=("30.00", "5.40"),
                    clearing="-1035.40",
                ),
            ),
        ),
    ),
    _usd(
        "edge/d3_snapshot_of_another_currency",
        "D3 alone: a USD batch at the EUR snapshot and mid; 1300 agrees, so there is no D4",
        # 7.70 x 90.20 -> 694.54; 1.39 x 90.20 -> 125.378 -> 125.38.
        # Residual: 28363.71 + 694.54 + 125.38 - 29050.00 -> 133.63.
        usd_settled(
            ("7100", "-133.63"),
            fx=("USD", "90.200000", "FXS-20260106-EUR"),
            mdr=("7.70", "694.54"),
            gst=("1.39", "125.38"),
        ),
        # Used 819.92; right 641.02 + 115.72 -> 756.74.
        found("D3", FX_SNAPSHOT, "63.18 INR", snapshot="FXS-20260106-EUR"),
    ),
    _usd(
        "edge/d3_and_d4_posted_late_with_the_old_snapshot",
        "D4 for the date, D3 because the snapshot is judged at the actual posting date",
        usd_settled(("7100", "-70.45"), day="2026-01-07"),
        # At 83.40: 7.70 -> 642.18; 1.39 -> 115.926 -> 115.93; 756.74 - 758.11.
        found("D3", FX_SNAPSHOT, "-1.37 INR", snapshot="FXS-20260106-USD"),
        D4,
    ),
    _eur(
        "edge/d3_and_d4_when_only_5100_is_stale",
        "D3 reads 5100 only; a 1300 on another snapshot is always D4 too",
        (
            # Used 450.00 + 81.45 -> 531.45; right 452.50 + 81.45 -> 533.95.
            found("D3", FX_SNAPSHOT, "-2.50 INR", snapshot="FXS-20260105-EUR"),
            D4,
        ),
        mdr=("450.00", "90.000000", "FXS-20260105-EUR"),
        gst=("81.45", "90.500000", "FXS-20260107-EUR"),
        residual="-78.09",  # 17546.64 + 450.00 + 81.45 - 18000.00 -> 78.09
    ),
    _eur(
        "edge/d4_when_only_1300_is_stale",
        "D4 alone: 5100 is right, 1300 uses the snapshot of 5 January",
        (D4,),
        mdr=("452.50", "90.500000", "FXS-20260107-EUR"),
        gst=("81.00", "90.000000", "FXS-20260105-EUR"),
        residual="-80.14",  # 17546.64 + 452.50 + 81.00 - 18000.00 -> 80.14
    ),
    _inr(
        "edge/d4_posting_date",
        "D4: credited on 6 January, posted on the 7th",
        inr_a_settled("1464.60", day="2026-01-07"),
    ),
    _inr(
        "edge/d4_bank_amount",
        "D4: the GL booked 1460.00 for a credit of 1464.60",
        inr_a_settled("1460.00", residual=("1999", "4.60")),  # 1460.00 + 35.40 - 1500.00
    ),
    _inr(
        "edge/d4_bank_account",
        "D4: bank B's account 1102 for a merchant and a credit at bank A",
        inr_a_settled("1464.60", account="1102"),
    ),
    _usd(
        "edge/d4_currency",
        "D4, and no D3: lines 2 to 4 of a USD batch are in EUR, at the right EUR snapshot",
        usd_settled(
            ("7100", "-133.63"),
            fx=("EUR", "90.200000", "FXS-20260106-EUR"),
            mdr=("7.70", "694.54"),
            gst=("1.39", "125.38"),
        ),
    ),
    _inr(
        "edge/d4_mdr_amount",
        "D4: 5100 is 31.00, the rows sum to 30.00",
        inr_a_settled("1464.60", ("31.00", "5.40"), residual=("1999", "-1.00")),
    ),
    _inr(
        "edge/d4_gst_amount",
        "D4: 1300 is 5.00, the rows sum to 5.40",
        inr_a_settled("1464.60", ("30.00", "5.00"), residual=("1999", "0.40")),
    ),
    _usd(
        "edge/d4_clearing_amount",
        "D4: 1200 is -360.00 USD, the rows sum to 350.00; its functional amount is right",
        usd_settled(("7100", "-70.45"), clearing=("-360.00", "-29050.00")),
    ),
    _usd(
        "edge/d4_clearing_functional_amount",
        "D4: 1200 functional is -29000.00, the rows' F sums to 29050.00",
        usd_settled(("7100", "-120.45"), clearing=("-350.00", "-29000.00")),
    ),
    _usd(
        "edge/d4_mdr_functional_rounded_half_up",
        "D4: 7.70 x 83.25 is 641.025; half-up gives 641.03, half-even 641.02",
        usd_settled(("7100", "-70.46"), mdr=("7.70", "641.03")),
    ),
    _usd(
        "edge/d4_gst_functional_truncated",
        "D4: 1.39 x 83.25 is 115.7175; truncated to 115.71, rounded 115.72",
        usd_settled(("7100", "-70.44"), gst=("1.39", "115.71")),
    ),
    _usd(
        "edge/d4_rate_is_not_the_snapshot_mid",
        "D4: the right snapshot id with a rate of 83.26 instead of 83.25",
        # 7.70 x 83.26 -> 641.102 -> 641.10; 1.39 x 83.26 -> 115.7314 -> 115.73.
        # Residual: 28363.71 + 641.10 + 115.73 - 29050.00 -> 70.54.
        usd_settled(
            ("7100", "-70.54"),
            fx=("USD", "83.260000", "FXS-20260106-USD"),
            mdr=("7.70", "641.10"),
            gst=("1.39", "115.73"),
        ),
    ),
    _inr(
        "edge/d4_inr_batch_with_a_snapshot",
        "D4: 5100 and 1300 of an INR batch name a (known) snapshot",
        fx_settlement(
            3,
            1,
            "2026-01-06",
            bank=("1101", "1464.60"),
            fx=("INR", "1.000000", "FXS-20260106-USD"),
            mdr=("30.00", "30.00"),
            gst=("5.40", "5.40"),
            clearing=("-1500.00", "-1500.00"),
        ),
    ),
    _inr(
        "edge/d4_inr_batch_with_a_rate",
        "D4: 5100 and 1300 of an INR batch use a rate of 1.10",
        # 30.00 x 1.1 -> 33.00; 5.40 x 1.1 -> 5.94. Residual: 1464.60 + 38.94 - 1500.00 -> 3.54.
        fx_settlement(
            3,
            1,
            "2026-01-06",
            bank=("1101", "1464.60"),
            fx=("INR", "1.100000", ""),
            mdr=("30.00", "33.00"),
            gst=("5.40", "5.94"),
            clearing=("-1500.00", "-1500.00"),
            residual=("1999", "-3.54"),
        ),
    ),
    _usd(
        "edge/d4_residual_of_a_foreign_batch_on_1999",
        "D4: the FX residual belongs on 7100",
        usd_settled(("1999", "-70.45")),
    ),
    Case(
        "edge/d4_residual_of_an_inr_batch_on_7100",
        "C5 and D4: the netted refund's residual belongs on 1999",
        (
            inr_a_break(
                found("C5", NETTED_REFUND, "-300.00 INR"), D4, txns=gtx(1, 2, 5), gl=je(3, 5)
            ),
        ),
        dataset(
            (*inr_a_rows(), unbatched(5, 1, "-300.00", ("MID0001", "CARD", "INR", MON))),
            (inr_a_credit("1164.60"),),
            (
                *inr_a_booked(),
                inr_txn(5, 5, MON, "-300.00"),
                inr_a_settled("1164.60", residual=("7100", "300.00")),
            ),
        ),
    ),
    Case(
        "edge/d5_two_orphan_journals",
        "D5 sums both journals' bank lines and D2 does not fire for an orphan",
        (
            brk(
                "BATCH:SB00000099",
                None,
                "2026-01-07",
                found("D5", UNEXPLAINED, "800.00 INR"),
                gl=(*je(98, 4), *je(99, 4)),
            ),
        ),
        # 500.00 + 10.00 + 1.80 - 511.80 -> 0.00; 300.00 + 6.00 + 1.08 - 307.08 -> 0.00.
        dataset(
            inr_a_rows(),
            (INR_A_CREDIT,),
            (
                *inr_a_booked(),
                INR_A_SETTLED,
                inr_settlement(
                    98,
                    99,
                    "2026-01-08",
                    bank=("1101", "500.00"),
                    fees=("10.00", "1.80"),
                    clearing="-511.80",
                ),
                inr_settlement(
                    99,
                    99,
                    "2026-01-07",
                    bank=("1101", "300.00"),
                    fees=("6.00", "1.08"),
                    clearing="-307.08",
                ),
            ),
        ),
    ),
)
