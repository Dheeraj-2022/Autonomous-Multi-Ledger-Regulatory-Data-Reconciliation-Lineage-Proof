"""Literal batches that several cases share, with their arithmetic.

Five clean batches with their credits and settlement journals, and the overcharged variants
of four of them. A case states the bank line and the journal itself whenever it changes them.

Merchants: MID0001 and MID0003 settle at bank A (T+1, T+2), MID0002 and MID0004 at bank B
(T+2, T+1). Mon 2026-01-05 is the default business date.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from ledgerproof.testing.casebook.files import RATE_CARDS, Dataset
from ledgerproof.testing.casebook.records import (
    BankLine,
    GatewayRow,
    Journal,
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

__all__ = [
    "AED_CREDIT",
    "AED_SETTLED",
    "EUR_CREDIT",
    "EUR_SETTLED",
    "INR_A_CREDIT",
    "INR_A_SETTLED",
    "INR_B_CREDIT",
    "INR_B_SETTLED",
    "MON",
    "MONTH_END",
    "USD_CREDIT",
    "USD_SETTLED",
    "aed_booked",
    "aed_rows",
    "dataset",
    "eur_booked",
    "eur_rows",
    "eur_rows_overcharged",
    "inr_a_booked",
    "inr_a_rows",
    "inr_a_rows_overcharged",
    "inr_b_booked",
    "inr_b_rows",
    "inr_b_rows_overcharged",
    "usd_booked",
    "usd_rows",
    "usd_rows_overcharged",
]

MON: Final = "2026-01-05"
#: (first day, last day, end of the statement window).
WEEK: Final = (MON, MON, "2026-01-14")
#: Wed 28 to Thu 29 January; Fri 30 January and Mon 2 February are adjacent business days.
MONTH_END: Final = ("2026-01-28", "2026-01-29", "2026-02-06")


def dataset(
    rows: tuple[GatewayRow, ...],
    bank: tuple[BankLine, ...],
    journals: tuple[Journal, ...],
    *,
    days: tuple[str, str, str] = WEEK,
    mids: Mapping[str, Mapping[str, str]] | None = None,
    rate_cards: tuple[tuple[str, str, str, int], ...] = RATE_CARDS,
    tolerances: Mapping[str, int] | None = None,
) -> Dataset:
    return Dataset(*days, rows, bank, journals, mids or {}, rate_cards, tolerances or {})


# ---------------------------------------------------------------- INR, bank A
# MID0001 CARD, contract 200 bps, batch SB00000001, sales 1 and 2, journals 1 and 2.
#   1: 1000.00 x 2 % -> 20.00; x 18 % -> 3.60; net 976.40
#   2:  500.00 x 2 % -> 10.00; x 18 % -> 1.80; net 488.20
# Sums: gross 1500.00, mdr 30.00, gst 5.40, net 1464.60.


def inr_a_rows(day: str = MON, due: str = "2026-01-06") -> tuple[GatewayRow, ...]:
    return batch(
        Terms(1, "MID0001", "CARD", "INR", day, due),
        sale(1, "1000.00", 200, ("20.00", "3.60", "976.40")),
        sale(2, "500.00", 200, ("10.00", "1.80", "488.20")),
    )


def inr_a_booked(day: str = MON) -> tuple[Journal, ...]:
    return inr_txn(1, 1, day, "1000.00"), inr_txn(2, 2, day, "500.00")


INR_A_CREDIT: Final = credit_a(1, 1, "MID0001", "2026-01-06", "1464.60")
INR_A_SETTLED: Final = inr_settlement(
    3, 1, "2026-01-06", bank=("1101", "1464.60"), fees=("30.00", "5.40"), clearing="-1500.00"
)


# Overcharged: 230 bps instead of 200.
#   1: 1000.00 x 2.3 % -> 23.00; x 18 % -> 4.14; net 972.86
#   2:  500.00 x 2.3 % -> 11.50; x 18 % -> 2.07; net 486.43
# Sums: mdr 34.50, gst 6.21, net 1459.29.
# B1 delta: (34.50 + 6.21) - (30.00 + 5.40) -> 40.71 - 35.40 -> 5.31 INR.


def inr_a_rows_overcharged(day: str = MON, due: str = "2026-01-06") -> tuple[GatewayRow, ...]:
    return batch(
        Terms(1, "MID0001", "CARD", "INR", day, due),
        sale(1, "1000.00", 230, ("23.00", "4.14", "972.86")),
        sale(2, "500.00", 230, ("11.50", "2.07", "486.43")),
    )


# ---------------------------------------------------------------- INR, bank B
# MID0002 NETBANKING, contract 100 bps, batch SB00000002, sales 11 and 12, journals 11 and 12.
#   11: 2000.00 x 1 % -> 20.00; x 18 % -> 3.60; net 1976.40
#   12:  750.00 x 1 % ->  7.50; x 18 % -> 1.35; net 741.15
# Sums: gross 2750.00, mdr 27.50, gst 4.95, net 2717.55.


def inr_b_rows(day: str = MON, due: str = "2026-01-07") -> tuple[GatewayRow, ...]:
    return batch(
        Terms(2, "MID0002", "NETBANKING", "INR", day, due),
        sale(11, "2000.00", 100, ("20.00", "3.60", "1976.40")),
        sale(12, "750.00", 100, ("7.50", "1.35", "741.15")),
    )


def inr_b_booked(day: str = MON) -> tuple[Journal, ...]:
    return inr_txn(11, 11, day, "2000.00"), inr_txn(12, 12, day, "750.00")


INR_B_CREDIT: Final = credit_b(2, 2, "MID0002", "2026-01-07", "2717.55")
INR_B_SETTLED: Final = inr_settlement(
    13, 2, "2026-01-07", bank=("1102", "2717.55"), fees=("27.50", "4.95"), clearing="-2750.00"
)


# Overcharged: 140 bps instead of 100.
#   11: 2000.00 x 1.4 % -> 28.00; x 18 % -> 5.04; net 1966.96
#   12:  750.00 x 1.4 % -> 10.50; x 18 % -> 1.89; net 737.61
# Sums: mdr 38.50, gst 6.93, net 2704.57.
# B1 delta: (38.50 + 6.93) - (27.50 + 4.95) -> 45.43 - 32.45 -> 12.98 INR.


def inr_b_rows_overcharged(day: str = MON, due: str = "2026-01-07") -> tuple[GatewayRow, ...]:
    return batch(
        Terms(2, "MID0002", "NETBANKING", "INR", day, due),
        sale(11, "2000.00", 140, ("28.00", "5.04", "1966.96")),
        sale(12, "750.00", 140, ("10.50", "1.89", "737.61")),
    )


# ---------------------------------------------------------------- USD, bank B
# MID0004 CARD, contract 220 bps, batch SB00000003, sales 21 and 22, journals 21 and 22.
#   21: 100.00 x 2.2 % -> 2.20; x 18 % -> 0.396 -> 0.40; net 97.40
#   22: 250.00 x 2.2 % -> 5.50; x 18 % -> 0.99; net 243.51
# Sums: gross 350.00, mdr 7.70, gst 1.39, net 340.91.
# F at mid 83.000000 (every case states this mid for the business date):
#   8300.00 + 20750.00 -> 29050.00.


def usd_rows(day: str = MON, due: str = "2026-01-06") -> tuple[GatewayRow, ...]:
    return batch(
        Terms(3, "MID0004", "CARD", "USD", day, due),
        sale(21, "100.00", 220, ("2.20", "0.40", "97.40")),
        sale(22, "250.00", 220, ("5.50", "0.99", "243.51")),
    )


def usd_booked(day: str = MON, snapshot: str = "FXS-20260105-USD") -> tuple[Journal, ...]:
    return (
        fx_txn(21, 21, day, ("100.00", "8300.00"), fx=("USD", "83.000000", snapshot)),
        fx_txn(22, 22, day, ("250.00", "20750.00"), fx=("USD", "83.000000", snapshot)),
    )


# Settled on Tue 6 January at mid 83.250000; the bank applied 83.20 (6 bps below).
#   credit 340.91 x 83.20 -> 28363.712 -> 28363.71
#   5100: 7.70 x 83.25 -> 641.025 -> 641.02 (half-even tie); 1300: 1.39 x 83.25 -> 115.7175
#   residual: 28363.71 + 641.02 + 115.72 - 29050.00 -> 70.45, posted with the sign reversed
USD_CREDIT: Final = credit_b(
    3, 3, "MID0004", "2026-01-06", "28363.71", orig=("USD", "340.91", "83.2000000000")
)
USD_SETTLED: Final = fx_settlement(
    23,
    3,
    "2026-01-06",
    bank=("1102", "28363.71"),
    fx=("USD", "83.250000", "FXS-20260106-USD"),
    mdr=("7.70", "641.02"),
    gst=("1.39", "115.72"),
    clearing=("-350.00", "-29050.00"),
    residual=("7100", "-70.45"),
)


# Overcharged: 250 bps instead of 220.
#   21: 100.00 x 2.5 % -> 2.50; x 18 % -> 0.45; net 97.05
#   22: 250.00 x 2.5 % -> 6.25; x 18 % -> 1.125 -> 1.12 (half-even tie); net 242.63
# Sums: mdr 8.75, gst 1.57, net 339.68.
# B1 delta: (8.75 + 1.57) - (7.70 + 1.39) -> 10.32 - 9.09 -> 1.23 USD.


def usd_rows_overcharged(day: str = MON, due: str = "2026-01-06") -> tuple[GatewayRow, ...]:
    return batch(
        Terms(3, "MID0004", "CARD", "USD", day, due),
        sale(21, "100.00", 250, ("2.50", "0.45", "97.05")),
        sale(22, "250.00", 250, ("6.25", "1.12", "242.63")),
    )


# ---------------------------------------------------------------- EUR, bank A
# MID0003 CARD, contract 250 bps, batch SB00000004, sales 31 and 32, journals 31 and 32.
#   31:  80.00 x 2.5 % -> 2.00; x 18 % -> 0.36; net 77.64
#   32: 120.00 x 2.5 % -> 3.00; x 18 % -> 0.54; net 116.46
# Sums: gross 200.00, mdr 5.00, gst 0.90, net 194.10.
# F at mid 90.000000: 7200.00 + 10800.00 -> 18000.00.


def eur_rows(day: str = MON, due: str = "2026-01-07") -> tuple[GatewayRow, ...]:
    return batch(
        Terms(4, "MID0003", "CARD", "EUR", day, due),
        sale(31, "80.00", 250, ("2.00", "0.36", "77.64")),
        sale(32, "120.00", 250, ("3.00", "0.54", "116.46")),
    )


def eur_booked(day: str = MON, snapshot: str = "FXS-20260105-EUR") -> tuple[Journal, ...]:
    return (
        fx_txn(31, 31, day, ("80.00", "7200.00"), fx=("EUR", "90.000000", snapshot)),
        fx_txn(32, 32, day, ("120.00", "10800.00"), fx=("EUR", "90.000000", snapshot)),
    )


# Settled on Wed 7 January at mid 90.500000; the bank applied 90.40 (11 bps below).
#   credit 194.10 x 90.40 -> 17546.64; 5100: 5.00 x 90.5 -> 452.50; 1300: 0.90 x 90.5 -> 81.45
#   residual: 17546.64 + 452.50 + 81.45 - 18000.00 -> 80.59
EUR_CREDIT: Final = credit_a(
    4, 4, "MID0003", "2026-01-07", "17546.64", orig=("EUR", "194.10", "90.4000000000")
)
EUR_SETTLED: Final = fx_settlement(
    33,
    4,
    "2026-01-07",
    bank=("1101", "17546.64"),
    fx=("EUR", "90.500000", "FXS-20260107-EUR"),
    mdr=("5.00", "452.50"),
    gst=("0.90", "81.45"),
    clearing=("-200.00", "-18000.00"),
    residual=("7100", "-80.59"),
)


# Overcharged: 300 bps instead of 250.
#   31:  80.00 x 3 % -> 2.40; x 18 % -> 0.432 -> 0.43; net 77.17
#   32: 120.00 x 3 % -> 3.60; x 18 % -> 0.648 -> 0.65; net 115.75
# Sums: mdr 6.00, gst 1.08, net 192.92.
# B1 delta: (6.00 + 1.08) - (5.00 + 0.90) -> 7.08 - 5.90 -> 1.18 EUR.


def eur_rows_overcharged(day: str = MON, due: str = "2026-01-07") -> tuple[GatewayRow, ...]:
    return batch(
        Terms(4, "MID0003", "CARD", "EUR", day, due),
        sale(31, "80.00", 300, ("2.40", "0.43", "77.17")),
        sale(32, "120.00", 300, ("3.60", "0.65", "115.75")),
    )


# ---------------------------------------------------------------- AED, bank B
# MID0002 WALLET, contract 160 bps, batch SB00000005, sales 41 and 42, journals 41 and 42.
#   41:  400.00 x 1.6 % ->  6.40; x 18 % -> 1.152 -> 1.15; net 392.45
#   42: 1000.00 x 1.6 % -> 16.00; x 18 % -> 2.88; net 981.12
# Sums: gross 1400.00, mdr 22.40, gst 4.03, net 1373.57.
# F at mid 22.600000: 9040.00 + 22600.00 -> 31640.00.


def aed_rows(day: str = MON, due: str = "2026-01-07") -> tuple[GatewayRow, ...]:
    return batch(
        Terms(5, "MID0002", "WALLET", "AED", day, due),
        sale(41, "400.00", 160, ("6.40", "1.15", "392.45")),
        sale(42, "1000.00", 160, ("16.00", "2.88", "981.12")),
    )


def aed_booked(day: str = MON, snapshot: str = "FXS-20260105-AED") -> tuple[Journal, ...]:
    return (
        fx_txn(41, 41, day, ("400.00", "9040.00"), fx=("AED", "22.600000", snapshot)),
        fx_txn(42, 42, day, ("1000.00", "22600.00"), fx=("AED", "22.600000", snapshot)),
    )


# Settled on Wed 7 January at mid 22.700000; the bank applied 22.65 (22 bps below).
#   credit 1373.57 x 22.65 -> 31111.3605 -> 31111.36
#   5100: 22.40 x 22.7 -> 508.48; 1300: 4.03 x 22.7 -> 91.481 -> 91.48
#   residual: 31111.36 + 508.48 + 91.48 - 31640.00 -> 71.32
AED_CREDIT: Final = credit_b(
    5, 5, "MID0002", "2026-01-07", "31111.36", orig=("AED", "1373.57", "22.6500000000")
)
AED_SETTLED: Final = fx_settlement(
    43,
    5,
    "2026-01-07",
    bank=("1102", "31111.36"),
    fx=("AED", "22.700000", "FXS-20260107-AED"),
    mdr=("22.40", "508.48"),
    gst=("4.03", "91.48"),
    clearing=("-1400.00", "-31640.00"),
    residual=("7100", "-71.32"),
)
