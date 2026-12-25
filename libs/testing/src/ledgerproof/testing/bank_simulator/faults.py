"""Defects applied to a clean ledger, after generation.

Every target is chosen from the clean ledger, whichever faults are requested, and the three
line targets are distinct. So a fault does the same thing alone or with others, and the
clean data never depends on the faults. (``NO_TOTALS`` still hides ``WRONG_TOTAL``.)
"""

from __future__ import annotations

import random
from collections.abc import Sequence

from ledgerproof.testing.bank_simulator.model import (
    NULL_KEY_CONTEXT,
    Fault,
    PeriodBalance,
    PeriodStatus,
    SimLedger,
    SimLine,
)
from ledgerproof.testing.chaos_generator.rng import derive_rng

__all__ = ["BIG_ACCOUNTS", "Fault", "apply_faults"]

#: Used by the one 38-digit entry and by no other line.
BIG_ACCOUNTS = ("SIM-ACC-BIG-D", "SIM-ACC-BIG-C")


def _rng(seed: int, fault: Fault) -> random.Random:
    return derive_rng(seed, "banksim", "fault", fault.value)


def _scope(row: SimLine | PeriodStatus) -> tuple[str, str, str]:
    return row.legal_entity, row.ledger, row.period


def _pick(rng: random.Random, candidates: Sequence[int]) -> int:
    return candidates[rng.randrange(len(candidates))]


def _duplicate(rng: random.Random, lines: Sequence[SimLine], at: int) -> SimLine:
    """Another line's fields under the key of ``lines[at]``.

    The donor comes from the same scope, so a capture of that scope sees both keys, and is
    not a 38-digit line, so the sum of the lines still fits 38 digits.
    """
    ordinary = [i for i, x in enumerate(lines) if i != at and x.account not in BIG_ACCOUNTS]
    same_scope = [i for i in ordinary if _scope(lines[i]) == _scope(lines[at])]
    others = [i for i in range(len(lines)) if i != at]
    donor = lines[_pick(rng, same_scope or ordinary or others)]
    key = {"entry_id": lines[at].entry_id, "line_no": lines[at].line_no}
    return SimLine.model_validate({**dict(donor), **key})


def _lines(clean: Sequence[SimLine], seed: int, faults: frozenset[Fault]) -> tuple[SimLine, ...]:
    free = list(range(len(clean)))
    targets: dict[Fault, int] = {}
    streams = {f: _rng(seed, f) for f in (Fault.DROP_ROW, Fault.DUPLICATE_KEY, Fault.NULL_KEY)}
    for fault, rng in streams.items():
        targets[fault] = _pick(rng, free)
        free.remove(targets[fault])

    out: list[SimLine] = []
    for index, line in enumerate(clean):
        if Fault.DROP_ROW in faults and index == targets[Fault.DROP_ROW]:
            continue
        if Fault.NULL_KEY in faults and index == targets[Fault.NULL_KEY]:
            nulled = {**dict(line), "entry_id": None}
            out.append(SimLine.model_validate(nulled, context=NULL_KEY_CONTEXT))
        else:
            out.append(line)
        if Fault.DUPLICATE_KEY in faults and index == targets[Fault.DUPLICATE_KEY]:
            out.append(_duplicate(streams[Fault.DUPLICATE_KEY], clean, index))
    return tuple(out)


def _balances(
    clean: tuple[PeriodBalance, ...], seed: int, faults: frozenset[Fault]
) -> tuple[PeriodBalance, ...]:
    if Fault.NO_TOTALS in faults:
        return ()
    if Fault.WRONG_TOTAL not in faults:
        return clean
    at = _rng(seed, Fault.WRONG_TOTAL).randrange(len(clean))
    row = clean[at]
    wrong = PeriodBalance.model_validate({**dict(row), "debit_total": row.debit_total + 1})
    return (*clean[:at], wrong, *clean[at + 1 :])


def _statuses(
    clean: tuple[PeriodStatus, ...], seed: int, faults: frozenset[Fault]
) -> tuple[PeriodStatus, ...]:
    """``EMPTY_PERIOD``: a closed period, after every generated one, with nothing in it."""
    if Fault.EMPTY_PERIOD not in faults:
        return clean
    at = clean[_rng(seed, Fault.EMPTY_PERIOD).randrange(len(clean))]
    year, month = (int(part) for part in max(s.period for s in clean).split("-"))
    after = f"{year + month // 12:04d}-{month % 12 + 1:02d}"
    empty = PeriodStatus(
        legal_entity=at.legal_entity,
        ledger=at.ledger,
        period=after,
        status="CLOSED",
        close_epoch=1,
    )
    return tuple(sorted((*clean, empty), key=_scope))


def apply_faults(clean: SimLedger, seed: int, faults: frozenset[Fault]) -> SimLedger:
    """``clean`` (at least three lines) with each requested defect."""
    return SimLedger(
        lines=_lines(clean.lines, seed, faults),
        balances=_balances(clean.balances, seed, faults),
        statuses=_statuses(clean.statuses, seed, faults),
    )
