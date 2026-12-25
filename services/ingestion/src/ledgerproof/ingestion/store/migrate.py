"""Apply ``migrations/NNNN_*.sql`` in order as ``ingest_owner``, one transaction per file.

Each applied file is recorded with its SHA-256. A recorded file is skipped, and one that has
changed since is refused. So is a recorded file that is gone, and a new file numbered below an
applied one; both before anything is applied.
``python -m ledgerproof.ingestion.store.migrate`` migrates both local
databases.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Final

import psycopg
from pydantic import SecretStr

from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.store.settings import (
    CONNECT_TIMEOUT_S,
    DATABASE,
    TEST_DATABASE,
    database_dsn,
)

MIGRATIONS: Final = Path(__file__).resolve().parent / "migrations"
_STATEMENT_TIMEOUT: Final = "120s"


def migrate(dsn: SecretStr, *, directory: Path = MIGRATIONS) -> tuple[str, ...]:
    """Return the names applied by this call. No error carries SQL text or the DSN."""
    applied: list[str] = []
    try:
        with psycopg.connect(
            dsn.get_secret_value(), connect_timeout=CONNECT_TIMEOUT_S, autocommit=True
        ) as connection:
            paths = sorted(directory.glob("[0-9][0-9][0-9][0-9]_*.sql"))
            _check_history(connection, [path.name for path in paths])
            for path in paths:
                if _apply(connection, path):
                    applied.append(path.name)
    except psycopg.Error as error:
        raise IngestError(ReasonCode.MIGRATION_FAILED, sqlstate=error.sqlstate or "none") from None
    return tuple(applied)


def _check_history(connection: psycopg.Connection, names: list[str]) -> None:
    """The recorded files must all be here, and every new one must come after them."""
    if not _has_history(connection):
        return
    rows = connection.execute("SELECT name FROM ingest.schema_migration ORDER BY name")
    recorded = [str(name) for (name,) in rows.fetchall()]
    for name in recorded:
        if name not in names:
            raise IngestError(ReasonCode.MIGRATION_MISSING, migration=name)
    for name in names:
        if name not in recorded and recorded and name < recorded[-1]:
            raise IngestError(ReasonCode.MIGRATION_OUT_OF_ORDER, migration=name)


def _has_history(connection: psycopg.Connection) -> bool:
    """False before the first migration."""
    row = connection.execute("SELECT to_regclass('ingest.schema_migration')").fetchone()
    return row is not None and row[0] is not None


def _apply(connection: psycopg.Connection, path: Path) -> bool:
    script = path.read_bytes()
    digest = hashlib.sha256(script).hexdigest()
    try:
        with connection.transaction():
            connection.execute(
                "SELECT set_config('statement_timeout', %s, true)", (_STATEMENT_TIMEOUT,)
            )
            # Two runners at once: the second waits, then sees the file as applied.
            connection.execute("SELECT pg_advisory_xact_lock(hashtextextended('lp-migrate', 0))")
            recorded = _recorded_digest(connection, path.name)
            if recorded is not None:
                if recorded != digest:
                    raise IngestError(ReasonCode.MIGRATION_CHANGED, migration=path.name)
                return False
            connection.execute(script)
            connection.execute(
                "INSERT INTO ingest.schema_migration (name, sha256) VALUES (%s, %s)",
                (path.name, digest),
            )
    except psycopg.Error as error:
        raise IngestError(
            ReasonCode.MIGRATION_FAILED, migration=path.name, sqlstate=error.sqlstate or "none"
        ) from None
    return True


def _recorded_digest(connection: psycopg.Connection, name: str) -> str | None:
    if not _has_history(connection):
        return None
    row = connection.execute(
        "SELECT sha256 FROM ingest.schema_migration WHERE name = %s", (name,)
    ).fetchone()
    return None if row is None else str(row[0])


def main() -> int:
    for database in (DATABASE, TEST_DATABASE):
        applied = migrate(database_dsn(role="ingest_owner", database=database))
        print(f"{database}: applied {len(applied)} migration(s)")  # noqa: T201 (CLI output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
