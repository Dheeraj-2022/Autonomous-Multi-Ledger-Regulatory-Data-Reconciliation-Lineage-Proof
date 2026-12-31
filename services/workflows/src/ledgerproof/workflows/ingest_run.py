"""The durable ingest run (I-4): one ledger close, from pinning a cut to a sealed snapshot.

The workflow only orders the steps. Every read, write, clock and key lives in an activity
(``ledgerproof.ingestion.activities``), and each activity is idempotent, so Temporal may run
any of them again after a crash and the run ends with the same snapshot. Inputs, results and
failures are identifiers, counts, state names and hashes: the history never holds a source
value, a key or a credential.

This module imports nothing but ``temporalio`` and the standard library, so the workflow
sandbox loads it as it is. Activities are called by name; the names below are the contract
between the two packages.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Final, TypeVar

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

__all__ = [
    "DECODE",
    "EXTRACT_NEXT",
    "FAIL_RUN",
    "FINISH_EXTRACT",
    "LANDED_CHUNKS",
    "MARK_DECODED",
    "MAX_STEPS_PER_OBJECT",
    "OPEN_RUN",
    "PIN",
    "PROVE",
    "SEAL",
    "TASK_QUEUE",
    "ChunkRef",
    "Extracted",
    "IngestRunWorkflow",
    "RunOutcome",
    "RunRef",
]

TASK_QUEUE: Final = "lpi-ingest"
OPEN_RUN: Final = "lpi.open_run"
PIN: Final = "lpi.pin"
EXTRACT_NEXT: Final = "lpi.extract_next"
FINISH_EXTRACT: Final = "lpi.finish_extract"
LANDED_CHUNKS: Final = "lpi.landed_chunks"
DECODE: Final = "lpi.decode_chunk"
MARK_DECODED: Final = "lpi.mark_decoded"
PROVE: Final = "lpi.prove"
SEAL: Final = "lpi.seal"
FAIL_RUN: Final = "lpi.fail_run"

# A bound on the history of one run: 10,000 chunks of one object is 500 million records at
# the 50,000-record chunk cap. Past it the run fails rather than growing without end.
MAX_STEPS_PER_OBJECT: Final = 10_000
_STEP_TIMEOUT: Final = timedelta(minutes=10)
# A step is retried until its window closes, not a number of times: a source or a store can be
# down for longer than a few attempts take. What no retry can cure, the activity marks final.
_WINDOW: Final = timedelta(hours=1)
# Recording that a run failed is worth waiting for: until it is, the run looks as if it works.
_FAIL_WINDOW: Final = timedelta(hours=24)
_RETRY: Final = RetryPolicy(
    initial_interval=timedelta(seconds=1),
    # backoff doubles: Temporal's default coefficient (a float, banned from these paths)
    maximum_interval=timedelta(seconds=10),
)
_T = TypeVar("_T")  # not PEP 695: semgrep cannot read it (tools/tests/test_tools_syntax_guard)
_COMPLETE: Final = "COMPLETE"


@dataclass(frozen=True)
class RunRef:
    """A run by identifiers only. ``valid_from`` is the close's business time, ISO 8601 UTC
    with microseconds and a ``Z`` (``2026-11-30T18:30:00.000000Z``).
    """

    tenant_id: str
    legal_entity: str
    run_id: str
    source_id: str
    ledger: str
    period: str
    close_epoch: int
    valid_from: str


@dataclass(frozen=True)
class ChunkRef:
    object_name: str
    seq: int


@dataclass(frozen=True)
class Extracted:
    done: bool
    chunks: int
    records: int


@dataclass(frozen=True)
class RunOutcome:
    """How the run ended.

    ``state`` is ``SEALED``, ``HELD`` (proved, not complete: nothing sealed), ``FAILED`` or
    ``ABANDONED`` (the cut was lost). ``reason`` is the failing step's reason code, or empty.
    """

    run_id: str
    state: str
    completeness: str
    manifest_sha256: str
    reason: str = ""


class _StepFailedError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _reason(error: ActivityError) -> str:
    cause = error.cause
    if isinstance(cause, ApplicationError) and cause.type:
        return cause.type
    return type(cause).__name__ if cause is not None else "ActivityError"


@workflow.defn(name="lpi.IngestRun")
class IngestRunWorkflow:
    """Pin, extract, decode, prove, seal. A step that fails for good fails the run."""

    @workflow.run
    async def run(self, ref: RunRef) -> RunOutcome:
        try:
            return await self._capture(ref)
        except ActivityError as error:
            reason = _reason(error)
        except _StepFailedError as error:
            reason = error.reason
        state = await self._step(FAIL_RUN, ref, result_type=str, window=_FAIL_WINDOW)
        return RunOutcome(ref.run_id, state, "", "", reason)

    async def _step(
        self, name: str, *args: object, result_type: type[_T], window: timedelta = _WINDOW
    ) -> _T:
        result: _T = await workflow.execute_activity(
            name,
            args=list(args),
            result_type=result_type,
            start_to_close_timeout=_STEP_TIMEOUT,
            schedule_to_close_timeout=window,
            retry_policy=_RETRY,
        )
        return result

    async def _capture(self, ref: RunRef) -> RunOutcome:
        await self._step(OPEN_RUN, ref, result_type=type(None))
        objects = await self._step(PIN, ref, result_type=list[str])
        for name in objects:
            for _ in range(MAX_STEPS_PER_OBJECT):
                extracted = await self._step(EXTRACT_NEXT, ref, name, result_type=Extracted)
                if extracted.done:
                    break
            else:
                raise _StepFailedError("RUN_TOO_LONG")
        if not await self._step(FINISH_EXTRACT, ref, result_type=bool):
            raise _StepFailedError("CAPTURE_INCONSISTENT")
        for chunk in await self._step(LANDED_CHUNKS, ref, result_type=list[ChunkRef]):
            await self._step(DECODE, ref, chunk, result_type=str)
        if not await self._step(MARK_DECODED, ref, result_type=bool):
            raise _StepFailedError("CAPTURE_INCONSISTENT")
        completeness = await self._step(PROVE, ref, result_type=str)
        if completeness != _COMPLETE:
            return RunOutcome(ref.run_id, "HELD", completeness, "")
        manifest = await self._step(SEAL, ref, result_type=str)
        return RunOutcome(ref.run_id, "SEALED", completeness, manifest)
