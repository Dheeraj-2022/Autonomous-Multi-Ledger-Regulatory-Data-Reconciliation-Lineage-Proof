"""The proof package's own error: it may not import ``ledgerproof.ingestion.errors``."""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum


class ProofReason(StrEnum):
    """Every reason an input is refused. No free text, so a value cannot slip into a message."""

    ARGUMENT_TYPE = "argument has the wrong type"
    BATCH_KEY_LENGTH = "batch key is not 32 bytes"
    CLOSE_EPOCH_RANGE = "close_epoch is out of range"
    FINGERPRINT = "schema fingerprint is malformed"
    K_BATCH_LENGTH = "k_batch is not 32 bytes"
    LEAF_INDEX = "leaf index is outside the tree"
    POSITION = "position is out of range"
    SALT_LENGTH = "salt is not 32 bytes"
    SCOPE_FORM = "batch scope has no canonical form"
    SCOPE_TYPE = "batch scope field has the wrong type"


class Failure(StrEnum):
    """Why ``lpi-verify`` did not say "verified". The first group is a refusal (exit code 2)."""

    KEY_NOT_TRUSTED = "KEY_NOT_TRUSTED"
    DEV_KEY_REFUSED = "DEV_KEY_REFUSED"
    BAD_FINGERPRINT = "BAD_FINGERPRINT"
    UNREADABLE = "UNREADABLE"
    UNKNOWN_FIELD = "UNKNOWN_FIELD"
    # A check that failed (exit code 1).
    DOCUMENT_INVALID = "DOCUMENT_INVALID"
    SIGNATURE_INVALID = "SIGNATURE_INVALID"
    BATCH_NOT_FOUND = "BATCH_NOT_FOUND"
    CONTRACT_MISMATCH = "CONTRACT_MISMATCH"
    FRAME_INVALID = "FRAME_INVALID"
    NATIVE_KEY_MISMATCH = "NATIVE_KEY_MISMATCH"
    NOT_INCLUDED = "NOT_INCLUDED"
    RECORD_NOT_IN_CLOSE = "RECORD_NOT_IN_CLOSE"
    LOG_MISSING = "LOG_MISSING"
    LOG_MISMATCH = "LOG_MISMATCH"
    OBJECT_MISSING = "OBJECT_MISSING"
    OBJECT_MISMATCH = "OBJECT_MISMATCH"

    @property
    def refused(self) -> bool:
        return self in _REFUSALS


_REFUSALS = frozenset(
    {
        Failure.KEY_NOT_TRUSTED,
        Failure.DEV_KEY_REFUSED,
        Failure.BAD_FINGERPRINT,
        Failure.UNREADABLE,
        Failure.UNKNOWN_FIELD,
    }
)


class VerificationError(Exception):
    """A check did not pass. ``batch`` names the batch when the failure belongs to one."""

    def __init__(self, failure: Failure, batch: tuple[str, str] | None = None) -> None:
        super().__init__(failure.value)
        self.failure = failure
        self.batch = batch  # (object, batch_key hex)


class ProofError(ValueError):
    """A refused input. The message is the reason, never a data value or a hash of one."""

    def __init__(self, reason: ProofReason) -> None:
        super().__init__(reason.value)
        self.reason = reason

    def __reduce__(self) -> tuple[Callable[[ProofReason], ProofError], tuple[ProofReason]]:
        """Pickle by reason: the default would pass the message text back as the reason."""
        return ProofError, (self.reason,)
