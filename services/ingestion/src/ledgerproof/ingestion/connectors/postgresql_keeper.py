"""The process that keeps one PostgreSQL snapshot open (TESTED: EMULATOR).

It opens a ``REPEATABLE READ READ ONLY`` transaction, exports its snapshot, says which on
stdout and waits. It is its own process so that a killed connector host does not lose the cut.
It ends when its session is terminated (``release_cut``) or after its maximum lifetime; from
then on a reader gets ``CUT_LOST``. Its request, DSN included, arrives on stdin.
"""

from __future__ import annotations

import sys
import time
from typing import BinaryIO, Final, LiteralString

import psycopg
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from ledgerproof.ingestion.errors import ReasonCode

APPLICATION_NAME: Final = "lpi-keeper:"  # followed by the keeper's holder id
HOLDER_PATTERN: Final = "[0-9a-f]{32}"
# Every session of this connector states values as the same text.
TEXT_SETTINGS: Final = {
    "client_encoding": "UTF8",
    "DateStyle": "ISO, YMD",
    "IntervalStyle": "iso_8601",
    "TimeZone": "UTC",
}
MAX_LIFETIME_S: Final = 24 * 60 * 60
_CONNECT_TIMEOUT_S: Final = 10
_PING_SECONDS: Final = 1
_MAX_REQUEST_BYTES: Final = 64 * 1024
# The server ends a keeper that stops pinging, so a frozen one cannot hold vacuum back.
_SESSION: Final[tuple[LiteralString, ...]] = (
    "SET statement_timeout = '30s'",
    "SET idle_in_transaction_session_timeout = '60s'",
    "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY",
)
# pg_control_system() is executable by PUBLIC: the read-only role needs no grant for it.
_CUT: Final = "SELECT pg_export_snapshot(), system_identifier::text FROM pg_control_system()"


class KeeperRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    dsn: SecretStr
    lifetime_s: int = Field(ge=1, le=MAX_LIFETIME_S)
    holder: str = Field(pattern=f"^{HOLDER_PATTERN}$")


class KeeperAnswer(BaseModel):
    """The one line a keeper says: the cut it holds, or why it holds none."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    snapshot: str | None = None
    system_identifier: str | None = None
    error: ReasonCode | None = None


def _say(writer: BinaryIO, answer: KeeperAnswer) -> None:
    writer.write(answer.model_dump_json(exclude_none=True).encode() + b"\n")
    writer.flush()


def open_transaction(connection: psycopg.Connection) -> None:
    """Pin the text settings and the time limits, then start the transaction that is exported."""
    for name, value in TEXT_SETTINGS.items():
        connection.execute("SELECT set_config(%s, %s, false)", (name, value))
    for statement in _SESSION:
        connection.execute(statement)


def run(reader: BinaryIO, writer: BinaryIO) -> None:
    try:
        request = KeeperRequest.model_validate_json(reader.readline(_MAX_REQUEST_BYTES))
    except ValidationError:
        _say(writer, KeeperAnswer(error=ReasonCode.SOURCE_REQUEST_INVALID))
        return
    held = False
    try:
        with psycopg.connect(
            request.dsn.get_secret_value(),
            connect_timeout=_CONNECT_TIMEOUT_S,
            autocommit=True,
            application_name=APPLICATION_NAME + request.holder,
        ) as connection:
            open_transaction(connection)
            row = connection.execute(_CUT).fetchone()
            assert row is not None  # noqa: S101 -- one server, one control file
            _say(writer, KeeperAnswer(snapshot=row[0], system_identifier=row[1]))
            held = True
            deadline = time.monotonic() + request.lifetime_s
            while time.monotonic() < deadline:
                time.sleep(_PING_SECONDS)
                connection.execute("SELECT 1")
    except psycopg.Error:  # once the cut is out, a lost session needs no message
        if not held:
            _say(writer, KeeperAnswer(error=ReasonCode.SOURCE_FAILED))


if __name__ == "__main__":
    run(sys.stdin.buffer, sys.stdout.buffer)
