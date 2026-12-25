"""Connection settings for the L01 databases, read from the local stack's ``.env``.

The result is a ``SecretStr``: its repr hides the password, so it cannot leak through a log
line or a traceback. Production supplies its own DSN; only the local stack and the tests use
this module.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

from psycopg.conninfo import make_conninfo
from pydantic import SecretStr

from ledgerproof.ingestion.errors import IngestError, ReasonCode

ENV_FILE: Final = Path("infra/compose/.env")
DATABASE: Final = "ledgerproof_l01"
TEST_DATABASE: Final = "ledgerproof_l01_test"
CONNECT_TIMEOUT_S: Final = 10
_PASSWORD_KEYS: Final = {
    "ingest_owner": "INGEST_OWNER_PASSWORD",
    "ingest_app": "INGEST_APP_PASSWORD",
}
_PORT_KEY: Final = "LP_POSTGRES_PORT"
_DEFAULT_PORT: Final = "55432"  # as in docker-compose.yml


def database_dsn(*, role: str, database: str, env_file: Path = ENV_FILE) -> SecretStr:
    """The DSN of ``role`` on the local stack's Postgres."""
    values = _read(env_file)
    password = values.get(_PASSWORD_KEYS.get(role, ""), "")
    if not password:
        raise IngestError(ReasonCode.ENV_FILE_INVALID, role=role)
    # Compose takes a port override from the shell before the file; so does this.
    port = os.environ.get(_PORT_KEY) or values.get(_PORT_KEY) or _DEFAULT_PORT
    return SecretStr(
        make_conninfo(
            host="127.0.0.1",
            port=port,
            user=role,
            password=password,
            dbname=database,
            connect_timeout=CONNECT_TIMEOUT_S,
        )
    )


def _read(path: Path) -> dict[str, str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        raise IngestError(ReasonCode.ENV_FILE_INVALID) from None
    pairs = (line.partition("=") for line in lines if not line.lstrip().startswith("#"))
    return {key.strip(): value.strip() for key, separator, value in pairs if separator}
