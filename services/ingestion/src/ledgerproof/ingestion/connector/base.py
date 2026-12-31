"""What every source connector offers, and the values that cross its boundary.

A connector reads one source at one cut and never writes. Its errors are ``IngestError``: a
reason code and identifiers, never a row value or a credential.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer

from ledgerproof.ingestion.states import CutStrength, Independence
from ledgerproof.ingestion.types import ObjectName

CHUNK_BYTES: Final = 16 * 1024 * 1024  # what a reader takes at once if it does not say


class _Model(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", ser_json_bytes="base64", val_json_bytes="base64"
    )


class Capabilities(_Model):
    """``totals_objects`` are the objects whose own figures the source states, even if none:
    for them an empty answer means "nothing there", not "no figures offered".
    """

    connector: str
    version: str
    objects: tuple[ObjectName, ...]
    cut_strength: CutStrength
    totals_objects: tuple[ObjectName, ...] = ()


class Health(_Model):
    ok: bool
    server_version: str


class ReadOnlyEvidence(_Model):
    """What was checked, for the role that was checked. It holds no secret."""

    role: str
    checks: tuple[str, ...]


class SchemaColumn(_Model):
    name: str
    source_type: str
    nullable: bool


class SchemaDescription(_Model):
    """``columns`` in frame order; ``unlisted`` are source columns the contract does not name."""

    object: ObjectName
    columns: tuple[SchemaColumn, ...]
    native_key: tuple[str, ...]
    unlisted: tuple[str, ...] = ()


class Cut(_Model):
    """One consistent point of the source.

    ``value`` names this cut and no other, on any server and after any restart: ``batch_key``
    hashes it, and the object paths and salts follow from that. A connector states its format.
    """

    kind: str
    value: str
    strength: CutStrength


class RawChunk(_Model):
    """``raw-frame/1`` records in native-key order, and each record's native key."""

    data: bytes
    native_keys: tuple[bytes, ...]


class ControlTotal(_Model):
    """A figure the source states about one scope. ``unscaled`` has no upper bound."""

    total_name: Literal["debit", "credit", "line_count"]
    independence: Independence
    legal_entity: str
    ledger: str
    period: str
    currency: str | None
    unscaled: Annotated[int, PlainSerializer(str, return_type=str, when_used="json")]
    scale: int = Field(ge=0)


class CloseScope(_Model):
    legal_entity: str
    ledger: str
    period: str


class CloseStatus(_Model):
    status: Literal["OPEN", "CLOSED", "UNKNOWN"]
    close_epoch: int = Field(ge=0)


class SourceConnector(Protocol):
    def capabilities(self) -> Capabilities: ...

    def health(self) -> Health: ...

    def check_read_only(self) -> ReadOnlyEvidence:
        """Raises ``CREDENTIAL_CAN_WRITE``."""
        ...

    def describe(self, obj: ObjectName) -> SchemaDescription: ...

    def acquire_cut(self) -> Cut: ...

    def read_chunk(
        self,
        obj: ObjectName,
        cut: Cut,
        after: bytes | None,
        limit: int,
        *,
        max_bytes: int = CHUNK_BYTES,
    ) -> RawChunk:
        """Records with a native key above ``after``: at most ``limit`` of them, and at most
        ``max_bytes`` of frames, but always one if there is one. The connector may stop sooner.
        Empty only when none is left.
        """
        ...

    def control_totals(self, obj: ObjectName, cut: Cut) -> tuple[ControlTotal, ...]: ...

    def close_status(self, scope: CloseScope, cut: Cut | None = None) -> CloseStatus:
        """What the source says about the close: at ``cut``, or now if none is given."""
        ...

    def release_cut(self, cut: Cut) -> None: ...
