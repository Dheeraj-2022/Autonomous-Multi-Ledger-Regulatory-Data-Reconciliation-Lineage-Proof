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


class ProofError(ValueError):
    """A refused input. The message is the reason, never a data value or a hash of one."""

    def __init__(self, reason: ProofReason) -> None:
        super().__init__(reason.value)
        self.reason = reason

    def __reduce__(self) -> tuple[Callable[[ProofReason], ProofError], tuple[ProofReason]]:
        """Pickle by reason: the default would pass the message text back as the reason."""
        return ProofError, (self.reason,)
