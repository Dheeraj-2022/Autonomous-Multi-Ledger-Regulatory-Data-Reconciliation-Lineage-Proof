"""Apply ``migrations/NNNN_*.sql`` in order as ``ingest_owner``, one transaction per file.

Each applied file is recorded with its SHA-256. A recorded file is skipped, and one that has
changed since is refused. ``python -m ledgerproof.ingestion.store.migrate`` migrates both local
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
            for path in sorted(directory.glob("[0-9][0-9][0-9][0-9]_*.sql")):
                if _apply(connection, path):
                    applied.append(path.name)
    except psycopg.Error as error:
        raise IngestError(ReasonCode.MIGRATION_FAILED, sqlstate=error.sqlstate or "none") from None
    return tuple(applied)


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
    table = connection.execute("SELECT to_regclass('ingest.schema_migration')").fetchone()
    if table is None or table[0] is None:  # before the first migration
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
