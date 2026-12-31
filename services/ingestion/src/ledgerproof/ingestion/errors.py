"""Typed errors. A message holds a reason code and identifiers, never a data value."""

from __future__ import annotations

import re
from collections.abc import Callable
from enum import StrEnum

# Identifiers reach object-store paths, database rows and Temporal history.
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
UNSAFE_ID = "<unsafe>"


def is_safe_identifier(text: str) -> bool:
    """ASCII letters, digits, ``. _ -``; starts alphanumeric; at most 64; never ``..``."""
    return _IDENTIFIER.fullmatch(text) is not None and ".." not in text


class ReasonCode(StrEnum):
    """Why something was refused or failed. Later tasks add their own codes."""

    AMOUNT_UNREPRESENTABLE = "AMOUNT_UNREPRESENTABLE"
    CURRENCY_MALFORMED = "CURRENCY_MALFORMED"
    IDENTIFIER_UNSAFE = "IDENTIFIER_UNSAFE"
    CLOSE_EPOCH_INVALID = "CLOSE_EPOCH_INVALID"
    ILLEGAL_TRANSITION = "ILLEGAL_TRANSITION"
    KEY_NOT_UNIQUE = "KEY_NOT_UNIQUE"
    SPANS_DO_NOT_TILE = "SPANS_DO_NOT_TILE"
    DECODER_CRASHED = "DECODER_CRASHED"
    DECODER_TIMEOUT = "DECODER_TIMEOUT"
    DECODER_OVERSIZE = "DECODER_OVERSIZE"
    CREDENTIAL_CAN_WRITE = "CREDENTIAL_CAN_WRITE"
    CUT_LOST = "CUT_LOST"
    CUT_VIOLATED = "CUT_VIOLATED"
    SOURCE_HOST_CRASHED = "SOURCE_HOST_CRASHED"
    SOURCE_HOST_PROTOCOL = "SOURCE_HOST_PROTOCOL"
    SOURCE_TIMEOUT = "SOURCE_TIMEOUT"
    SOURCE_FAILED = "SOURCE_FAILED"
    SOURCE_REQUEST_INVALID = "SOURCE_REQUEST_INVALID"
    SOURCE_SCHEMA_MISMATCH = "SOURCE_SCHEMA_MISMATCH"
    CONNECTOR_NONCONFORMANT = "CONNECTOR_NONCONFORMANT"
    FRAME_MALFORMED = "FRAME_MALFORMED"
    COLUMN_COUNT_MISMATCH = "COLUMN_COUNT_MISMATCH"
    NULL_NOT_ALLOWED = "NULL_NOT_ALLOWED"
    FIELD_MISSING = "FIELD_MISSING"
    TEXT_NOT_UTF8 = "TEXT_NOT_UTF8"
    VALUE_UNPARSEABLE = "VALUE_UNPARSEABLE"
    DECODER_PROTOCOL = "DECODER_PROTOCOL"
    ENV_FILE_INVALID = "ENV_FILE_INVALID"
    MIGRATION_CHANGED = "MIGRATION_CHANGED"
    MIGRATION_FAILED = "MIGRATION_FAILED"
    METADATA_STORE_FAILED = "METADATA_STORE_FAILED"
    SEQUENCE_TAKEN = "SEQUENCE_TAKEN"
    AUDIT_PAYLOAD_REFUSED = "AUDIT_PAYLOAD_REFUSED"
    TIMESTAMP_NOT_AWARE = "TIMESTAMP_NOT_AWARE"
    AUDIT_KEY_CONFLICT = "AUDIT_KEY_CONFLICT"
    CHUNK_CONFLICT = "CHUNK_CONFLICT"
    PARENT_ROW_MISSING = "PARENT_ROW_MISSING"
    MIGRATION_MISSING = "MIGRATION_MISSING"
    MIGRATION_OUT_OF_ORDER = "MIGRATION_OUT_OF_ORDER"
    DATA_KEY_INVALID = "DATA_KEY_INVALID"
    WRAPPED_KEY_REFUSED = "WRAPPED_KEY_REFUSED"
    DEV_KMS_REFUSED = "DEV_KMS_REFUSED"
    DEV_KMS_SEED_INVALID = "DEV_KMS_SEED_INVALID"
    CHUNK_UNOPENABLE = "CHUNK_UNOPENABLE"
    CHUNK_POSITION_INVALID = "CHUNK_POSITION_INVALID"
    OBJECT_TOO_LARGE = "OBJECT_TOO_LARGE"
    OBJECT_STORE_FAILED = "OBJECT_STORE_FAILED"
    SIDE_UNRECOGNISED = "SIDE_UNRECOGNISED"
    CONTRACT_ROLE_MISSING = "CONTRACT_ROLE_MISSING"
    SOURCE_CHUNK_OVERSIZE = "SOURCE_CHUNK_OVERSIZE"
    RUN_STATE_REFUSED = "RUN_STATE_REFUSED"
    STEP_DEADLINE = "STEP_DEADLINE"
    CAPTURE_INCONSISTENT = "CAPTURE_INCONSISTENT"
    SETTINGS_INVALID = "SETTINGS_INVALID"
    SEAL_REFUSED = "SEAL_REFUSED"
    SEAL_CONFLICT = "SEAL_CONFLICT"
    CLOSE_NOT_CONFIRMED = "CLOSE_NOT_CONFIRMED"
    SOURCE_ACCESS_DENIED = "SOURCE_ACCESS_DENIED"
    TOTAL_NOT_SIGNABLE = "TOTAL_NOT_SIGNABLE"


class IngestError(Exception):
    """A Layer 01 failure.

    Pass identifiers only. An id name or value that is not a safe identifier is replaced by
    ``UNSAFE_ID``, and the exception being handled, whose text may hold a source value, is
    left out of the traceback.
    """

    def __init__(self, code: ReasonCode, /, **ids: str) -> None:
        self.code = code
        self.ids = {_shown(name): _shown(value) for name, value in ids.items()}
        super().__init__(" ".join([code.value, *(f"{k}={v}" for k, v in self.ids.items())]))
        self.__suppress_context__ = True

    def __reduce__(
        self,
    ) -> tuple[
        Callable[[ReasonCode, dict[str, str]], IngestError], tuple[ReasonCode, dict[str, str]]
    ]:
        """Pickle and copy by code and ids: the default would pass the message as the code."""
        return _rebuild, (self.code, self.ids)


def _rebuild(code: ReasonCode, ids: dict[str, str]) -> IngestError:
    return IngestError(code, **ids)


def _shown(text: str) -> str:
    return text if is_safe_identifier(text) else UNSAFE_ID
