"""Edge cases of checks A3 to A5: the GATEWAY_TXN journals."""

from __future__ import annotations

from typing import Final

from ledgerproof.testing.casebook.ledgers import (
    EUR_CREDIT,
    EUR_SETTLED,
    INR_A_CREDIT,
    INR_A_SETTLED,
    MON,
    USD_CREDIT,
    USD_SETTLED,
    dataset,
    eur_booked,
    eur_rows,
    inr_a_booked,
    inr_a_rows,
    usd_booked,
    usd_rows,
)
from ledgerproof.testing.casebook.model import UNEXPLAINED, Case, ExpectedBreak, brk, found, gtx, je
from ledgerproof.testing.casebook.records import Journal, fx_txn, inr_txn

__all__ = ["CASES"]


def _a4_on_sale_21(name: str, pins: str, journal: Journal) -> Case:
    """The clean USD batch, except that ``journal`` is booked for sale 21 (100.00 USD)."""
    a4 = found("A4", UNEXPLAINED)
    return Case(
        name,
        pins,
        (brk("TXN:GTX0000000021", "SB00000003", MON, a4, txns=gtx(21), gl=je(21, 2)),),
        dataset(
            usd_rows(),
            (USD_CREDIT,),
            (journal, usd_booked()[1], USD_SETTLED),
            mids={"USD": {"2026-01-02": "82.900000", MON: "83.000000", "2026-01-06": "83.250000"}},
        ),
    )


def _orphan(valid_date: str, delta: str | None, gl: tuple[str, ...]) -> tuple[ExpectedBreak, ...]:
    """The A5 break on GTX0000000099, which is in no gateway file."""
    return (brk("TXN:GTX0000000099", None, valid_date, found("A5", UNEXPLAINED, delta), gl=gl),)


CASES: Final[tuple[Case, ...]] = (
    Case(
        "edge/a3_wrong_amount_on_a_wrong_date",
        "A4 needs the amount to be right: only A3 fires",
        (
            brk(
                "TXN:GTX0000000001",
                "SB00000001",
                MON,
                found("A3", UNEXPLAINED, "-100.00 INR"),
                txns=gtx(1),
                gl=je(1, 2),
            ),
        ),
        dataset(
            inr_a_rows(),
            (INR_A_CREDIT,),
            (inr_txn(1, 1, "2026-01-06", "900.00"), inr_a_booked()[1], INR_A_SETTLED),
        ),
    ),
    _a4_on_sale_21(
        "edge/a4_posting_date",
        "A4: posted one day late, still at the business date's mid",
        fx_txn(
            21,
            21,
            "2026-01-06",
            ("100.00", "8300.00"),
            fx=("USD", "83.000000", "FXS-20260105-USD"),
        ),
    ),
    _a4_on_sale_21(
        "edge/a4_stale_snapshot",
        "A4: the snapshot of Fri 2 January, used consistently (100.00 x 82.90)",
        fx_txn(21, 21, MON, ("100.00", "8290.00"), fx=("USD", "82.900000", "FXS-20260102-USD")),
    ),
    _a4_on_sale_21(
        "edge/a4_rate_is_not_the_snapshot_mid",
        "A4: the right snapshot id with a rate of 83.10 instead of 83.00",
        fx_txn(21, 21, MON, ("100.00", "8310.00"), fx=("USD", "83.100000", "FXS-20260105-USD")),
    ),
    _a4_on_sale_21(
        "edge/a4_functional_amount",
        "A4: functional 8300.01 where 100.00 x 83 is 8300.00; compared exactly",
        fx_txn(21, 21, MON, ("100.00", "8300.01"), fx=("USD", "83.000000", "FXS-20260105-USD")),
    ),
    Case(
        "edge/a4_currency",
        "A4: a sale of 80.00 EUR booked as 80.00 USD",
        (
            brk(
                "TXN:GTX0000000031",
                "SB00000004",
                MON,
                found("A4", UNEXPLAINED),
                txns=gtx(31),
                gl=je(31, 2),
            ),
        ),
        # 80.00 x 83 -> 6640.00.
        dataset(
            eur_rows(),
            (EUR_CREDIT,),
            (
                fx_txn(
                    31,
                    31,
                    MON,
                    ("80.00", "6640.00"),
                    fx=("USD", "83.000000", "FXS-20260105-USD"),
                ),
                eur_booked()[1],
                EUR_SETTLED,
            ),
            mids={
                "EUR": {MON: "90.000000", "2026-01-07": "90.500000"},
                "USD": {MON: "83.000000"},
            },
        ),
    ),
    Case(
        "edge/a4_inr_journal_with_a_snapshot",
        "A4: an INR journal has no snapshot id; a known id is a break, not an error",
        (
            brk(
                "TXN:GTX0000000001",
                "SB00000001",
                MON,
                found("A4", UNEXPLAINED),
                txns=gtx(1),
                gl=je(1, 2),
            ),
        ),
        dataset(
            inr_a_rows(),
            (INR_A_CREDIT,),
            (
                fx_txn(
                    1,
                    1,
                    MON,
                    ("1000.00", "1000.00"),
                    fx=("INR", "1.000000", "FXS-20260105-USD"),
                ),
                inr_a_booked()[1],
                INR_A_SETTLED,
            ),
        ),
    ),
    Case(
        "edge/a5_orphan_journal",
        "A5: the reference is in no gateway file; batch_id is null, the posting date is valid",
        _orphan("2026-01-06", "640.00 INR", je(90, 2)),
        dataset(
            inr_a_rows(),
            (INR_A_CREDIT,),
            (*inr_a_booked(), INR_A_SETTLED, inr_txn(90, 99, "2026-01-06", "640.00")),
        ),
    ),
    Case(
        "edge/a5_two_journals_one_currency",
        "A5 sums both journals and A2 does not fire for an orphan; the earliest date counts",
        _orphan("2026-01-06", "100.00 USD", (*je(91, 2), *je(92, 2))),
        # 40.00 x 83.40 -> 3336.00; 60.00 x 83.25 -> 4995.00.
        dataset(
            inr_a_rows(),
            (INR_A_CREDIT,),
            (
                *inr_a_booked(),
                INR_A_SETTLED,
                fx_txn(
                    91,
                    99,
                    "2026-01-07",
                    ("40.00", "3336.00"),
                    fx=("USD", "83.400000", "FXS-20260107-USD"),
                ),
                fx_txn(
                    92,
                    99,
                    "2026-01-06",
                    ("60.00", "4995.00"),
                    fx=("USD", "83.250000", "FXS-20260106-USD"),
                ),
            ),
            mids={"USD": {"2026-01-06": "83.250000", "2026-01-07": "83.400000"}},
        ),
    ),
    Case(
        "edge/a5_two_journals_two_currencies",
        "A5: INR and EUR amounts have no sum, so the delta is null",
        _orphan(MON, None, (*je(91, 2), *je(92, 2))),
        # 20.00 x 90 -> 1800.00.
        dataset(
            inr_a_rows(),
            (INR_A_CREDIT,),
            (
                *inr_a_booked(),
                INR_A_SETTLED,
                inr_txn(91, 99, MON, "500.00"),
                fx_txn(
                    92,
                    99,
                    MON,
                    ("20.00", "1800.00"),
                    fx=("EUR", "90.000000", "FXS-20260105-EUR"),
                ),
            ),
            mids={"EUR": {MON: "90.000000"}},
        ),
    ),
)
