"""The proof package's own error: it may not import ``ledgerproof.ingestion.errors``."""

from __future__ import annotations


class ProofError(ValueError):
    """A refused input. The message is a fixed reason, never a data value or a hash of one."""
