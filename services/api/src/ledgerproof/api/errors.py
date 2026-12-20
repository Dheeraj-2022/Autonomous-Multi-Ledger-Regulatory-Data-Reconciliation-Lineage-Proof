"""Typed API errors. Each maps to one HTTP status and one stable ``code``.

Readers raise these; the app turns them into ``{"error": {code, message, detail}}``. Missing or
broken artifacts are reported as such, never replaced with defaults.
"""

from __future__ import annotations

from typing import ClassVar


class ApiError(Exception):
    status: ClassVar[int] = 500
    code: ClassVar[str] = "internal_error"

    def __init__(self, message: str, detail: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


class NotFoundError(ApiError):
    """The requested id does not exist."""

    status = 404
    code = "not_found"


class ArtifactUnavailableError(ApiError):
    """The artifact that would answer the request is absent (e.g. no dataset generated)."""

    status = 404
    code = "artifact_unavailable"


class InvalidParameterError(ApiError):
    status = 400
    code = "invalid_parameter"


class BitemporalUnavailableError(ApiError):
    """ADR-0006: L00 has no bi-temporal store, so as_of_* is refused, never ignored."""

    status = 400
    code = "bitemporal_unavailable"


class IntegrityMismatchError(ApiError):
    """A file's bytes do not match the hash its run record or manifest states."""

    status = 409
    code = "integrity_mismatch"


class ArtifactMalformedError(ApiError):
    """An artifact exists but cannot be parsed or breaks its contract."""

    status = 500
    code = "artifact_malformed"
