"""The clean ledger, integer-only and fully determined by ``(seed, lines)``.

The ledger holds ``max(lines, MIN_LINES)`` journal lines in balanced entries of two or three
lines. The first entry is the single 38-digit one. The entries after it take the currencies
and text cases in turn, so any ledger of eight lines or more has all of them.
"""

from __future__ import annotations

import calendar
import datetime as dt
import random
from collections.abc import Iterator, Sequence
from typing import Final, Literal

from ledgerproof.testing.bank_simulator.faults import BIG_ACCOUNTS, Fault, apply_faults
from ledgerproof.testing.bank_simulator.model import (
    AMOUNT_LIMIT,
    PeriodBalance,
    PeriodStatus,
    SimAmount,
    SimLedger,
    SimLine,
)
from ledgerproof.testing.chaos_generator.rng import derive_rng

__all__ = ["MAX_LINES", "MIN_LINES", "balances_of", "simulate"]

MAX_LINES: Final = 100_000
#: The 38-digit entry and one ordinary entry: enough for every fault to have its own target.
MIN_LINES: Final = 4

_ENTITIES: Final = ("SIM-ENT-A", "SIM-ENT-B")
_LEDGERS: Final = ("SIM-GL", "SIM-SUB")
_YEAR: Final = 2026
_MONTHS: Final = (1, 2, 3)
_OPEN_PERIOD: Final = f"{_YEAR}-{_MONTHS[-1]:02d}"
#: Currency and its ISO-4217 minor units, in the order the first ordinary entries take them.
_CURRENCIES: Final = (("JPY", 0), ("KWD", 3), ("USD", 2), ("INR", 2))
_ACCOUNTS: Final = 20
#: Lines in an ordinary entry.
_PAIR: Final = 2
_WIDE: Final = 3
_MAX_PART: Final = 10**9
#: Far enough below 10**38 that summing every other line of a ledger stays under it.
_BIG_RANGE: Final = (10**37, 9 * 10**37)
#: Kept exactly as given downstream: a trailing space, an inner line break, and no text.
_TEXT_CASES: Final = (
    "SIM settlement batch ",
    "SIM gateway fee\nSIM tax line",
    None,
    "SIM transfer",
)


def _sizes(rng: random.Random, total: int) -> Iterator[int]:
    """Entry sizes of two or three lines that add up to ``total`` (which is not 1).

    The first entries have two lines, so that as few lines as possible hold them all.
    """
    pairs = len(_CURRENCIES) - 1
    while total:
        if total == _WIDE:
            size = _WIDE
        elif pairs > 0 or total in (_PAIR, 2 * _PAIR):
            size = _PAIR
        else:
            size = rng.randint(_PAIR, _WIDE)
        pairs -= 1
        total -= size
        yield size


def _entry(rng: random.Random, number: int, size: int) -> list[SimLine]:
    """Entry ``number`` of ``size`` lines. Entry 0 is the 38-digit one."""
    big = number == 0
    turn = number - 1
    if big:
        entity, ledger, month = _ENTITIES[0], _LEDGERS[0], _MONTHS[0]
        currency, scale = "INR", 2
        parts = [rng.randrange(*_BIG_RANGE)]
    else:
        entity = _ENTITIES[rng.randrange(len(_ENTITIES))]
        ledger = _LEDGERS[rng.randrange(len(_LEDGERS))]
        month = _MONTHS[rng.randrange(len(_MONTHS))]
        chosen = turn if turn < len(_CURRENCIES) else rng.randrange(len(_CURRENCIES))
        currency, scale = _CURRENCIES[chosen]
        parts = [rng.randint(1, _MAX_PART) for _ in range(size - 1)]

    # One line balances the others; which side it is on is drawn.
    many: Literal["D", "C"] = "D" if big or rng.randrange(2) else "C"
    one: Literal["D", "C"] = "C" if many == "D" else "D"
    legs = [(many, part) for part in parts] + [(one, sum(parts))]
    day = rng.randrange(calendar.monthrange(_YEAR, month)[1])
    posted = dt.date(_YEAR, month, 1) + dt.timedelta(days=day)

    lines: list[SimLine] = []
    for line_no, (side, unscaled) in enumerate(legs, start=1):
        case = turn if 0 <= turn < len(_TEXT_CASES) else rng.randrange(len(_TEXT_CASES))
        account = BIG_ACCOUNTS[line_no - 1] if big else f"SIM-ACC-{rng.randint(1, _ACCOUNTS):04d}"
        lines.append(
            SimLine(
                entry_id=f"SIM-JE-{number:07d}",
                line_no=line_no,
                legal_entity=entity,
                ledger=ledger,
                period=f"{_YEAR}-{month:02d}",
                account=account,
                currency=currency,
                side=side,
                amount=SimAmount(unscaled=unscaled, scale=scale),
                posting_date=posted,
                description=_TEXT_CASES[case],
            )
        )
    return lines


def balances_of(lines: Sequence[SimLine]) -> tuple[PeriodBalance, ...]:
    """Debit and credit totals per entity, ledger, period, account and currency.

    Raises ``ValueError`` if a total would need more than 38 digits.
    """
    totals: dict[tuple[str, str, str, str, str, int], tuple[int, int]] = {}
    for line in lines:
        key = (
            line.legal_entity,
            line.ledger,
            line.period,
            line.account,
            line.currency,
            line.amount.scale,
        )
        debit, credit = totals.get(key, (0, 0))
        if line.side == "D":
            debit += line.amount.unscaled
        else:
            credit += line.amount.unscaled
        if max(debit, credit) >= AMOUNT_LIMIT:
            msg = f"a period total would exceed 38 digits (account {line.account})"
            raise ValueError(msg)
        totals[key] = (debit, credit)
    return tuple(
        PeriodBalance(
            legal_entity=entity,
            ledger=ledger,
            period=period,
            account=account,
            currency=currency,
            scale=scale,
            debit_total=debit,
            credit_total=credit,
        )
        for (entity, ledger, period, account, currency, scale), (debit, credit) in sorted(
            totals.items()
        )
    )


def _statuses(lines: Sequence[SimLine]) -> tuple[PeriodStatus, ...]:
    """The last generated period is still open; the earlier ones closed once."""
    return tuple(
        PeriodStatus(
            legal_entity=entity,
            ledger=ledger,
            period=period,
            status="OPEN" if period == _OPEN_PERIOD else "CLOSED",
            close_epoch=0 if period == _OPEN_PERIOD else 1,
        )
        for entity, ledger, period in sorted({(x.legal_entity, x.ledger, x.period) for x in lines})
    )


def simulate(seed: int, lines: int, faults: frozenset[Fault]) -> SimLedger:
    """A ledger of ``max(lines, MIN_LINES)`` journal lines, with ``faults`` applied."""
    if not 1 <= lines <= MAX_LINES:
        msg = f"lines must be within 1..{MAX_LINES}, got {lines}"
        raise ValueError(msg)
    rng = derive_rng(seed, "banksim", "entries")
    total = max(lines, MIN_LINES)
    # The 38-digit entry takes two lines; the ordinary entries share the rest.
    sizes = [2, *_sizes(rng, total - 2)]
    journal = [line for number, size in enumerate(sizes) for line in _entry(rng, number, size)]
    journal.sort(key=lambda x: (x.legal_entity, x.ledger, x.period, str(x.entry_id), x.line_no))
    clean = SimLedger(
        lines=tuple(journal), balances=balances_of(journal), statuses=_statuses(journal)
    )
    return apply_faults(clean, seed, faults)
