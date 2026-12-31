"""The Temporal activities of one ingest run: each capture step, by identifiers only (I-4).

Every activity is one idempotent step of ``capture.pipeline`` or ``capture.seal``: run again
after it succeeded, it finds its work done and returns the same answer. Inputs and results
are identifiers, counts, verdicts and hashes, so the workflow's history never holds a source
value. A failure reaches Temporal as its reason code alone: an ``IngestError`` carries only
safe identifiers, and any other exception is reported by its type name, without its text.

``IngestActivities`` is given a factory that builds the run's ``Capture`` for a tenant, so a
worker, a test or the gate chooses the source, the stores and the KMS.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Final, TypeVar

from temporalio import activity
from temporalio.exceptions import ApplicationError, TemporalError

from ledgerproof.ingestion.capture import pipeline
from ledgerproof.ingestion.capture import seal as sealing
from ledgerproof.ingestion.capture.pipeline import Capture
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.proof.manifest import Identity
from ledgerproof.ingestion.states import RunState
from ledgerproof.ingestion.store.capture_store import RunSpec
from ledgerproof.ingestion.store.metadata import RunKey
from ledgerproof.ingestion.types import LegalEntity
from ledgerproof.workflows import ingest_run as names
from ledgerproof.workflows.ingest_run import ChunkRef, Extracted, RunRef

__all__ = ["NOT_OPENED", "RETRYABLE", "IngestActivities", "business_time"]

# Transient: a retry may succeed, so the workflow retries them for as long as its window lasts.
# Any other code is a fact about the data or the code, and final at once. Decoder timeouts and
# crashes never get here: the pipeline retries them, then quarantines the chunk.
RETRYABLE: Final = frozenset(
    {
        ReasonCode.SOURCE_HOST_CRASHED,
        ReasonCode.SOURCE_TIMEOUT,
        ReasonCode.SOURCE_FAILED,
        ReasonCode.METADATA_STORE_FAILED,
        ReasonCode.OBJECT_STORE_FAILED,
        ReasonCode.SEQUENCE_TAKEN,
        ReasonCode.SEAL_CONFLICT,
        ReasonCode.STEP_DEADLINE,
    }
)
NOT_OPENED: Final = "NOT_OPENED"
# An exception nobody expected may be a passing fault, or a defect no retry will cure.
_UNEXPECTED_ATTEMPTS: Final = 6
_ENDED: Final = frozenset(
    {RunState.ABANDONED, RunState.FAILED, RunState.HELD, RunState.SEALED, RunState.PUBLISHED}
)
_T = TypeVar("_T")


def _translated(call: Callable[[], _T]) -> _T:  # noqa: UP047 -- semgrep cannot read PEP 695
    """Run one step; a failure leaves as its reason code, never as text from a source."""
    try:
        return call()
    except TemporalError:  # cancellation and Temporal's own errors pass as they are
        raise
    except IngestError as error:
        raise ApplicationError(
            str(error), type=error.code.value, non_retryable=error.code not in RETRYABLE
        ) from None
    except Exception as error:
        name = type(error).__name__
        last = activity.in_activity() and activity.info().attempt >= _UNEXPECTED_ATTEMPTS
        raise ApplicationError(name, type=name, non_retryable=last) from None


def business_time(text: str) -> datetime:
    """A run's ``valid_from``: ISO 8601 with a zone, as UTC. A time with no zone is refused,
    never read as the worker's local time.
    """
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise IngestError(ReasonCode.TIMESTAMP_NOT_AWARE) from None
    if moment.tzinfo is None:
        raise IngestError(ReasonCode.TIMESTAMP_NOT_AWARE)
    return moment.astimezone(UTC)


class IngestActivities:
    """The activities, bound to a factory of captures. Register its ``all`` with a worker."""

    def __init__(
        self,
        captures: Callable[[str], Capture],
        *,
        identity: Identity,
        step_budget: timedelta = timedelta(minutes=5),
    ) -> None:
        self._captures = captures
        self._identity = identity
        self._budget = step_budget

    @property
    def all(self) -> list[Callable[..., object]]:
        return [
            self.open_run,
            self.pin,
            self.extract_next,
            self.finish_extract,
            self.landed_chunks,
            self.decode_chunk,
            self.mark_decoded,
            self.prove,
            self.seal,
            self.fail_run,
        ]

    def _capture(self, ref: RunRef) -> tuple[Capture, RunKey, datetime]:
        capture = self._captures(ref.tenant_id)
        run = RunKey(LegalEntity(ref.legal_entity), ref.run_id)
        return capture, run, capture.clock.now() + self._budget

    @activity.defn(name=names.OPEN_RUN)
    def open_run(self, ref: RunRef) -> None:
        def call() -> None:
            capture, run, _ = self._capture(ref)
            valid_from = business_time(ref.valid_from)
            spec = RunSpec(run, ref.source_id, ref.ledger, ref.period, ref.close_epoch, valid_from)
            pipeline.open_run(capture, spec)

        _translated(call)

    @activity.defn(name=names.PIN)
    def pin(self, ref: RunRef) -> list[str]:
        """Pin the cut; return the objects whose batches it made, in order."""

        def call() -> list[str]:
            capture, run, deadline = self._capture(ref)
            pipeline.pin(capture, run, deadline=deadline)
            return [b.object_name for b in capture.store.batches(run)]

        return _translated(call)

    @activity.defn(name=names.EXTRACT_NEXT)
    def extract_next(self, ref: RunRef, object_name: str) -> Extracted:
        def call() -> Extracted:
            capture, run, deadline = self._capture(ref)
            done = pipeline.extract_next(capture, run, object_name, deadline=deadline)
            return Extracted(done.done, done.chunks, done.records)

        return _translated(call)

    @activity.defn(name=names.FINISH_EXTRACT)
    def finish_extract(self, ref: RunRef) -> bool:
        def call() -> bool:
            capture, run, deadline = self._capture(ref)
            return pipeline.finish_extract(capture, run, deadline=deadline)

        return _translated(call)

    @activity.defn(name=names.LANDED_CHUNKS)
    def landed_chunks(self, ref: RunRef) -> list[ChunkRef]:
        def call() -> list[ChunkRef]:
            capture, run, _ = self._capture(ref)
            return [
                ChunkRef(batch.object_name, chunk.seq)
                for batch in capture.store.batches(run)
                for chunk in capture.store.landed(run, batch.batch_key)
            ]

        return _translated(call)

    @activity.defn(name=names.DECODE)
    def decode_chunk(self, ref: RunRef, chunk: ChunkRef) -> str:
        def call() -> str:
            capture, run, deadline = self._capture(ref)
            decoded = pipeline.decode_chunk(
                capture, run, chunk.object_name, chunk.seq, deadline=deadline
            )
            return decoded.outcome

        return _translated(call)

    @activity.defn(name=names.MARK_DECODED)
    def mark_decoded(self, ref: RunRef) -> bool:
        def call() -> bool:
            capture, run, deadline = self._capture(ref)
            return pipeline.mark_decoded(capture, run, deadline=deadline)

        return _translated(call)

    @activity.defn(name=names.PROVE)
    def prove(self, ref: RunRef) -> str:
        def call() -> str:
            capture, run, deadline = self._capture(ref)
            return pipeline.prove(capture, run, deadline=deadline).value

        return _translated(call)

    @activity.defn(name=names.SEAL)
    def seal(self, ref: RunRef) -> str:
        """Seal the run; return its manifest's SHA-256."""

        def call() -> str:
            capture, run, deadline = self._capture(ref)
            sealed = sealing.seal(capture, run, identity=self._identity, deadline=deadline)
            return sealed.manifest_sha256

        return _translated(call)

    @activity.defn(name=names.FAIL_RUN)
    def fail_run(self, ref: RunRef) -> str:
        """After a step failed for good: record ``FAILED``, unless the run already ended
        (``ABANDONED``, ``HELD``, ``SEALED``), then release its cut if the source can be
        reached. A source that is down is the likeliest reason to be here, so it comes last and
        cannot stop the record. Returns the run's state, or ``NOT_OPENED`` when the run was
        never recorded.
        """

        def call() -> str:
            capture, run, _ = self._capture(ref)
            try:
                seq, state = capture.store.latest_state(run)
            except IngestError as error:
                if error.code is not ReasonCode.PARENT_ROW_MISSING:
                    raise
                return NOT_OPENED
            if state not in _ENDED:
                now = capture.clock.now()
                capture.store.append_event(run, seq + 1, RunState.FAILED, valid_from=now)
                state = RunState.FAILED
            cut = capture.store.cut(run)
            if cut is not None:
                pipeline.release_cut(capture, cut)
            return state.value

        return _translated(call)
