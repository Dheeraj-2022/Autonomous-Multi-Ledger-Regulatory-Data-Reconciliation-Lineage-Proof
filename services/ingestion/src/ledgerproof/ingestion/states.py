"""Run states and verdict enums (design.md sections 2 and 3)."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType

from ledgerproof.ingestion.errors import IngestError, ReasonCode


class RunState(StrEnum):
    DETECTED = "DETECTED"
    PINNED = "PINNED"
    EXTRACTING = "EXTRACTING"
    LANDED = "LANDED"
    DECODED = "DECODED"
    PROVED = "PROVED"
    HELD = "HELD"
    SEALED = "SEALED"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"
    ABANDONED = "ABANDONED"


class Completeness(StrEnum):
    COMPLETE = "COMPLETE"
    INCOMPLETE = "INCOMPLETE"
    UNPROVABLE = "UNPROVABLE"


class CutStrength(StrEnum):
    SNAPSHOT = "SNAPSHOT"
    QUIESCED = "QUIESCED"
    HIGH_WATER = "HIGH_WATER"


class Independence(StrEnum):
    LEDGER_BALANCE = "LEDGER_BALANCE"
    FILE_TRAILER = "FILE_TRAILER"
    SOURCE_AGGREGATE = "SOURCE_AGGREGATE"


_FORWARD: Mapping[RunState, frozenset[RunState]] = {
    RunState.DETECTED: frozenset({RunState.PINNED}),
    RunState.PINNED: frozenset({RunState.EXTRACTING}),
    RunState.EXTRACTING: frozenset({RunState.LANDED}),
    RunState.LANDED: frozenset({RunState.DECODED}),
    RunState.DECODED: frozenset({RunState.PROVED}),
    RunState.PROVED: frozenset({RunState.SEALED, RunState.HELD}),
    RunState.HELD: frozenset({RunState.SEALED}),
}
_BEFORE_SEAL = frozenset(_FORWARD)

LEGAL_TRANSITIONS: Mapping[RunState, frozenset[RunState]] = MappingProxyType(
    {
        **{s: after | {RunState.FAILED, RunState.ABANDONED} for s, after in _FORWARD.items()},
        RunState.SEALED: frozenset({RunState.PUBLISHED}),
        RunState.PUBLISHED: frozenset(),
        RunState.FAILED: _BEFORE_SEAL | {RunState.ABANDONED},
        RunState.ABANDONED: frozenset(),
    }
)


def assert_transition(before: RunState, after: RunState) -> None:
    """Refuse a move that is never legal.

    This sees one step only. A failed run must also resume exactly where it stopped, which
    needs the run's history: the database trigger on ``run_event`` enforces that.
    """
    if after not in LEGAL_TRANSITIONS[before]:
        raise IngestError(ReasonCode.ILLEGAL_TRANSITION, from_state=before, to_state=after)
