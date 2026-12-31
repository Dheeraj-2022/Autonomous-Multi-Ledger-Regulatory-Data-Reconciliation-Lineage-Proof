"""The read-only PostgreSQL connector. TESTED: EMULATOR (the simulated ledger, not a bank's).

* Every column is fetched as the server's own text bytes: the driver converts nothing.
* A cut is an exported snapshot, held open by ``postgresql_keeper``. Its value is
  ``<snapshot id>@<system identifier>:<holder>``. A snapshot id alone recurs after a server
  restart, so the value adds the server's ``pg_control_system().system_identifier`` and the
  holder, a UUIDv7 made for that one keeper. Only the snapshot id goes to the server.
* Paging is by native key. A null or repeated key would make paging skip rows, so it is
  refused before the first chunk.
* It never writes, and refuses a credential that could. LIMITS of that check: it looks at
  the connected database only, so it does not see what the role may do in other databases of
  the server (PUBLIC grants CONNECT and TEMPORARY there by default), and it does not inspect
  ``SECURITY DEFINER`` functions. A source must revoke the large object functions that write
  from PUBLIC, or its credential is refused.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Final, LiteralString, NamedTuple

import psycopg
from psycopg import sql
from psycopg.adapt import Buffer, Loader
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from ledgerproof.core.clock import SystemClock
from ledgerproof.core.uuid7 import UUIDv7Generator
from ledgerproof.ingestion.connector import base
from ledgerproof.ingestion.connector.client import child_environment
from ledgerproof.ingestion.connectors.postgresql_keeper import (
    APPLICATION_NAME,
    HOLDER_PATTERN,
    MAX_LIFETIME_S,
    TEXT_SETTINGS,
    KeeperAnswer,
)
from ledgerproof.ingestion.contract.model import SourceContract
from ledgerproof.ingestion.decode.frames import Frame, encode_frame, iter_frames, native_key
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.states import CutStrength, Independence
from ledgerproof.ingestion.types import ObjectName

MAX_LIMIT: Final = 10_000  # the most records one read gives, whatever it is asked for
KEEPER_ARGV: Sequence[str] = (
    sys.executable,
    "-I",
    "-m",
    "ledgerproof.ingestion.connectors.postgresql_keeper",
)
_CUT_KIND: Final = "pg_snapshot"
_REAP_SECONDS: Final = 10
_MAX_ANSWER_BYTES: Final = 64 * 1024
_FETCH_ROWS: Final = 500
_CUT_VALUE: Final = re.compile(
    rf"([0-9A-F]{{8}}-[0-9A-F]{{8}}-[1-9][0-9]*)@([1-9][0-9]{{0,19}}):({HOLDER_PATTERN})"
)
_new_holder: Final = UUIDv7Generator(SystemClock()).new
_INTEGER: Final = re.compile(r"-?[0-9]{1,20}")
# Key types whose order this side can check: integers by value, the rest by their bytes.
_INTEGER_TYPES: Final = frozenset({20, 21, 23})  # int8, int2, int4
_BYTE_ORDER_TYPES: Final = frozenset({25, 1043, 1082, 2950})  # text, varchar, date, uuid
# What a vanished snapshot id is answered with, by server version.
_NO_SNAPSHOT: Final = frozenset({"22023", "42704", "55000"})

_TABLE_PRIVILEGES: Final = ("INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
_CHECKS: Final = (
    "SUPERUSER",
    "CREATEROLE",
    "CREATEDB",
    "BYPASSRLS",
    "REPLICATION",
    "PREDEFINED_ROLE",
    *_TABLE_PRIVILEGES,
    "SEQUENCE_UPDATE",
    "SEQUENCE_USAGE",
    "LARGE_OBJECT_WRITE",
    "OWNERSHIP",
    "SCHEMA_CREATE",
    "DATABASE_CREATE",
)
# The first way the role, or any role it can become, could write. PUBLIC may update the view
# pg_settings, which only changes the session's own settings.
_CAN_WRITE: Final[LiteralString] = """
WITH role AS (
    SELECT * FROM pg_roles WHERE pg_has_role(current_user, oid, 'MEMBER')
), relation AS (
    SELECT c.oid, c.relname, c.relkind, c.relowner, n.nspname
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
), privilege AS (
    SELECT name, position FROM unnest(
        ARRAY['INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER']
    ) WITH ORDINALITY AS p(name, position)
)
SELECT found, object FROM (
    SELECT 1 AS rank, a.found, role.rolname AS object FROM role CROSS JOIN LATERAL (VALUES
        ('SUPERUSER', rolsuper), ('CREATEROLE', rolcreaterole), ('CREATEDB', rolcreatedb),
        ('BYPASSRLS', rolbypassrls), ('REPLICATION', rolreplication),
        ('PREDEFINED_ROLE', rolname IN
            ('pg_write_all_data', 'pg_write_server_files', 'pg_execute_server_program'))
    ) AS a(found, holds) WHERE a.holds
    UNION ALL
    SELECT 1 + p.position, p.name, r.relname FROM role, relation r, privilege p
    WHERE r.relkind <> 'S'
        AND NOT (r.nspname = 'pg_catalog' AND r.relname = 'pg_settings' AND p.name = 'UPDATE')
        AND CASE WHEN p.name IN ('INSERT', 'UPDATE', 'REFERENCES')
            THEN has_any_column_privilege(role.oid, r.oid, p.name)
            ELSE has_table_privilege(role.oid, r.oid, p.name) END
    UNION ALL
    SELECT 20, 'SEQUENCE_UPDATE', r.relname FROM role, relation r
    WHERE CASE WHEN r.relkind = 'S'
        THEN has_sequence_privilege(role.oid, r.oid, 'UPDATE') ELSE false END
    UNION ALL
    SELECT 20.5, 'SEQUENCE_USAGE', r.relname FROM role, relation r
    WHERE CASE WHEN r.relkind = 'S'
        THEN has_sequence_privilege(role.oid, r.oid, 'USAGE') ELSE false END
    UNION ALL
    SELECT 24, 'LARGE_OBJECT_WRITE', p.proname FROM role, pg_proc p
    WHERE p.pronamespace = 'pg_catalog'::regnamespace
        AND p.proname IN ('lo_create', 'lo_creat', 'lo_from_bytea', 'lo_import', 'lo_put',
            'lo_truncate', 'lo_truncate64', 'lo_unlink', 'lowrite')
        AND has_function_privilege(role.oid, p.oid, 'EXECUTE')
    UNION ALL
    SELECT 21, 'OWNERSHIP', r.relname FROM role, relation r WHERE r.relowner = role.oid
    UNION ALL
    SELECT 22, 'SCHEMA_CREATE', n.nspname FROM role, pg_namespace n
    WHERE n.nspowner = role.oid OR has_schema_privilege(role.oid, n.oid, 'CREATE')
    UNION ALL
    SELECT 23, 'DATABASE_CREATE', current_database() FROM role
    WHERE has_database_privilege(role.oid, current_database(), 'CREATE')
        OR has_database_privilege(role.oid, current_database(), 'TEMPORARY')
) AS findings ORDER BY rank, object LIMIT 1
"""
_COLUMNS: Final[LiteralString] = """
SELECT a.attname, format_type(a.atttypid, a.atttypmod), a.atttypid::int8, a.attnotnull,
    a.attcollation <> 0
FROM pg_attribute a
JOIN pg_class c ON c.oid = a.attrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = %s AND c.relname = %s AND a.attnum > 0 AND NOT a.attisdropped
ORDER BY a.attnum
"""
# The session that holds one cut, on the server that cut names.
_KEEPER_SESSION: Final[LiteralString] = (
    "FROM pg_control_system() AS server, pg_stat_activity AS keeper"
    " WHERE server.system_identifier::text = %s AND keeper.application_name = %s"
    " AND keeper.usename = current_user"
)


class CutValue(NamedTuple):
    snapshot: str
    system_identifier: str
    holder: str


def cut_value(snapshot: str, system_identifier: str, holder: str) -> str:
    return f"{snapshot}@{system_identifier}:{holder}"


def parse_cut(cut: base.Cut) -> CutValue:
    """The three parts of a cut's value. Anything else is ``SOURCE_REQUEST_INVALID``."""
    match = _CUT_VALUE.fullmatch(cut.value) if cut.kind == _CUT_KIND else None
    if match is None:
        raise IngestError(ReasonCode.SOURCE_REQUEST_INVALID)
    return CutValue(match[1], match[2], match[3])


def frame_columns(row: Sequence[object]) -> tuple[bytes | None, ...]:
    """A row of the text cursor. Any other type would reach the frame as a wrong NULL."""
    columns: list[bytes | None] = []
    for value in row:
        if value is not None and not isinstance(value, bytes):
            raise IngestError(ReasonCode.SOURCE_FAILED)
        columns.append(value)
    return tuple(columns)


class PostgresConfig(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    dsn: SecretStr
    objects: tuple[SourceContract, ...] = Field(min_length=1)
    schema_name: str = "public"
    ledger_object: str = "journal_lines"  # the one object period_balances speaks about
    balances_table: str = "period_balances"
    status_table: str = "period_status"
    connect_timeout_s: int = Field(default=10, ge=1)
    statement_timeout_s: int = Field(default=60, ge=1)
    idle_timeout_s: int = Field(default=60, ge=1)
    # How long a cut may stay open. COST: while a snapshot is open, vacuum on the source
    # cannot remove rows deleted or updated after it was taken, so tables there bloat. Keep
    # this no longer than a capture needs, and agree it with the source's operators.
    keeper_lifetime_s: int = Field(default=2 * 60 * 60, ge=1, le=MAX_LIFETIME_S)

    def to_wire(self) -> SecretStr:
        """The whole configuration, password included, for the host's first message."""
        plain = self.model_dump(mode="json") | {"dsn": self.dsn.get_secret_value()}
        return SecretStr(json.dumps(plain))


class _ServerText(Loader):
    """The server's text for a value, as it sent it."""

    def load(self, data: Buffer) -> bytes:
        return bytes(data)


@contextmanager
def text_cursor(
    connection: psycopg.Connection,
) -> Iterator[psycopg.ServerCursor[tuple[object, ...]]]:
    """A server-side cursor that gives ``bytes`` or ``None``, whatever the column's type."""
    types = connection.execute("SELECT oid::int8 FROM pg_catalog.pg_type").fetchall()
    with connection.cursor(name="lpi_text", binary=False) as cursor:
        for oid in (0, *(row[0] for row in types)):  # 0 catches a type made since
            cursor.adapters.register_loader(oid, _ServerText)
        yield cursor


def pin_session(connection: psycopg.Connection, config: PostgresConfig) -> None:
    """Fix every setting that changes the text of a value, and every time limit."""
    settings = {
        **TEXT_SETTINGS,
        # A row-security policy that applies to this role raises an error. By default it would
        # hide rows without a word, and an empty read of a full ledger would prove "complete".
        "row_security": "off",
        "bytea_output": "hex",
        "extra_float_digits": "1",
        "search_path": "",
        "default_transaction_read_only": "on",
        "statement_timeout": f"{config.statement_timeout_s}s",
        "idle_in_transaction_session_timeout": f"{config.idle_timeout_s}s",
    }
    for name, value in settings.items():
        connection.execute("SELECT set_config(%s, %s, false)", (name, value))


Key = tuple[bytes | int, ...]


def check_increasing(previous: Key | None, keys: Sequence[Key], obj: ObjectName) -> None:
    """Each key is above the one before it, or paging by key cannot be trusted."""

    def order(key: Key) -> tuple[tuple[int, bytes], ...]:
        return tuple((part, b"") if isinstance(part, int) else (0, part) for part in key)

    last = None if previous is None else order(previous)
    for key in keys:
        now = order(key)
        if last is not None and now <= last:
            raise IngestError(ReasonCode.KEY_NOT_UNIQUE, object=obj)
        last = now


class _Column(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    source_type: str
    type_oid: int
    not_null: bool
    collatable: bool


class _Object:
    """One source table as the contract and the catalog describe it together."""

    def __init__(self, contract: SourceContract, schema: str, found: Sequence[_Column]) -> None:
        by_name = {column.name: column for column in found}
        names = [field.name for field in contract.fields]
        if not set(names) <= set(by_name):
            raise IngestError(ReasonCode.SOURCE_SCHEMA_MISMATCH, object=contract.object)
        self.name = ObjectName(contract.object)
        self.contract = contract
        self.table = sql.Identifier(schema, contract.object)
        self.columns = [by_name[name] for name in names]
        self.unlisted = tuple(column.name for column in found if column.name not in names)
        self.keys = [by_name[name] for name in contract.native_key]

    def key_terms(self) -> sql.Composed:
        """The key columns as they are ordered and compared: text by its bytes."""
        terms = [
            sql.SQL('{} COLLATE "C"').format(sql.Identifier(k.name))
            if k.collatable
            else sql.Composed([sql.Identifier(k.name)])
            for k in self.keys
        ]
        return sql.SQL(", ").join(terms)

    def check_key_types(self) -> None:
        if any(k.type_oid not in _INTEGER_TYPES | _BYTE_ORDER_TYPES for k in self.keys):
            raise IngestError(ReasonCode.SOURCE_SCHEMA_MISMATCH, object=self.name)

    def key_values(self, columns: Sequence[object]) -> Key:
        """The key of one record's columns, typed for comparison."""
        values: list[bytes | int] = []
        for position, column in zip(self.contract.key_positions, self.keys, strict=True):
            value = columns[position]
            if not isinstance(value, bytes):
                raise IngestError(ReasonCode.KEY_NOT_UNIQUE, object=self.name)
            values.append(int(value) if column.type_oid in _INTEGER_TYPES else value)
        return tuple(values)

    def parse_after(self, after: bytes) -> tuple[Key, list[str]]:
        """A native key back to what to compare with, and what to bind."""
        refused = IngestError(ReasonCode.SOURCE_REQUEST_INVALID, object=self.name)
        body = len(self.keys).to_bytes(2, "big") + after
        try:
            (frame,) = iter_frames(len(body).to_bytes(4, "big") + body)
            texts = [value.decode() for value in frame.columns if isinstance(value, bytes)]
        except (IngestError, UnicodeDecodeError, ValueError):
            raise refused from None
        if len(texts) != len(self.keys):
            raise refused
        key: list[bytes | int] = []
        for text, column in zip(texts, self.keys, strict=True):
            if column.type_oid not in _INTEGER_TYPES:
                key.append(text.encode())
            elif _INTEGER.fullmatch(text):
                key.append(int(text))
            else:
                raise refused
        return tuple(key), texts


class PostgresConnector:
    def __init__(self, config: PostgresConfig) -> None:
        self.config = config
        self.reader_pid: int | None = None  # the backends of the last read and the last
        self.totals_pid: int | None = None  # totals: they are never the same session
        self._contracts = {ObjectName(c.object): c for c in config.objects}
        self._keys_checked: set[tuple[str, ObjectName]] = set()
        self._keepers: dict[str, subprocess.Popen[bytes]] = {}

    # ---------------------------------------------------------------- sessions

    @contextmanager
    def _session(self) -> Iterator[psycopg.Connection]:
        """One pinned session. A server error keeps its SQLSTATE and loses its text."""
        try:
            with psycopg.connect(
                self.config.dsn.get_secret_value(),
                connect_timeout=self.config.connect_timeout_s,
                autocommit=True,
                application_name="lpi-source",
            ) as connection:
                pin_session(connection, self.config)
                yield connection
        except psycopg.errors.QueryCanceled:
            raise IngestError(ReasonCode.SOURCE_TIMEOUT) from None
        except psycopg.errors.InsufficientPrivilege:  # a grant or a policy: no retry helps
            raise IngestError(ReasonCode.SOURCE_ACCESS_DENIED) from None
        except psycopg.Error as error:
            raise IngestError(ReasonCode.SOURCE_FAILED, sqlstate=error.sqlstate or "none") from None

    @contextmanager
    def _at(self, cut: base.Cut) -> Iterator[psycopg.Connection]:
        """A new session reading at ``cut``, or ``CUT_LOST``."""
        parsed = parse_cut(cut)
        lost = IngestError(ReasonCode.CUT_LOST)
        with self._session() as connection:
            connection.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
            connection.read_only = True
            with connection.transaction():
                try:
                    connection.execute(
                        sql.SQL("SET TRANSACTION SNAPSHOT {}").format(sql.Literal(parsed.snapshot))
                    )
                except psycopg.Error as error:
                    if error.sqlstate in _NO_SNAPSHOT:
                        raise lost from None
                    raise
                # After the import: if this keeper is alive now, the snapshot was its own.
                alive = connection.execute(
                    "SELECT 1 " + _KEEPER_SESSION + " AND keeper.xact_start IS NOT NULL",
                    (parsed.system_identifier, APPLICATION_NAME + parsed.holder),
                ).fetchone()
                if alive is None:
                    raise lost
                yield connection

    def _object(self, connection: psycopg.Connection, obj: ObjectName) -> _Object:
        contract = self._contracts.get(obj)
        if contract is None:
            raise IngestError(ReasonCode.SOURCE_REQUEST_INVALID, object=obj)
        rows = connection.execute(_COLUMNS, (self.config.schema_name, obj)).fetchall()
        found = [
            _Column(name=n, source_type=t, type_oid=o, not_null=r, collatable=c)
            for n, t, o, r, c in rows
        ]
        return _Object(contract, self.config.schema_name, found)

    # ---------------------------------------------------------------- the protocol

    def capabilities(self) -> base.Capabilities:
        ledger = ObjectName(self.config.ledger_object)
        return base.Capabilities(
            connector="postgresql",
            version="1",
            objects=tuple(self._contracts),
            cut_strength=CutStrength.SNAPSHOT,
            # The count and balance queries run for this object, so an empty answer is a zero.
            totals_objects=(ledger,) if ledger in self._contracts else (),
        )

    def health(self) -> base.Health:
        with self._session() as connection:
            row = connection.execute("SELECT current_setting('server_version_num')").fetchone()
        assert row is not None  # noqa: S101
        return base.Health(ok=True, server_version=row[0])

    def check_read_only(self) -> base.ReadOnlyEvidence:
        with self._session() as connection:
            found = connection.execute(_CAN_WRITE).fetchone()
            role = connection.execute("SELECT current_user::text").fetchone()
        if found is not None:
            raise IngestError(ReasonCode.CREDENTIAL_CAN_WRITE, check=found[0], object=found[1])
        assert role is not None  # noqa: S101
        return base.ReadOnlyEvidence(role=role[0], checks=_CHECKS)

    def describe(self, obj: ObjectName) -> base.SchemaDescription:
        with self._session() as connection:
            source = self._object(connection, obj)
        return base.SchemaDescription(
            object=obj,
            columns=tuple(
                base.SchemaColumn(name=c.name, source_type=c.source_type, nullable=not c.not_null)
                for c in source.columns
            ),
            native_key=source.contract.native_key,
            unlisted=source.unlisted,
        )

    def acquire_cut(self) -> base.Cut:
        """Start a keeper. A credential that could write gets no cut."""
        self.check_read_only()
        holder = _new_holder().hex
        request = {
            "dsn": self.config.dsn.get_secret_value(),
            "lifetime_s": self.config.keeper_lifetime_s,
            "holder": holder,
        }
        try:
            keeper = subprocess.Popen(  # noqa: S603 -- our own interpreter, no shell
                list(KEEPER_ARGV),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=child_environment(),
                close_fds=True,
                # Its own group: whatever stops the host's group leaves the cut open.
                start_new_session=True,
                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
        except OSError:
            raise IngestError(ReasonCode.SOURCE_FAILED) from None
        answer = self._first_line(keeper, json.dumps(request).encode() + b"\n")
        if answer is None:
            _reap(keeper)
            raise IngestError(ReasonCode.SOURCE_TIMEOUT)
        try:
            said = KeeperAnswer.model_validate_json(answer)
        except ValidationError:
            said = KeeperAnswer()
        if said.snapshot is None or said.system_identifier is None:
            _reap(keeper)
            raise IngestError(said.error or ReasonCode.SOURCE_FAILED)
        cut = base.Cut(
            kind=_CUT_KIND,
            value=cut_value(said.snapshot, said.system_identifier, holder),
            strength=CutStrength.SNAPSHOT,
        )
        try:
            parse_cut(cut)  # a server that states its snapshot another way fails here
        except IngestError:
            keeper.kill()  # nobody could release it, and it holds vacuum back
            _reap(keeper)
            raise IngestError(ReasonCode.SOURCE_SCHEMA_MISMATCH) from None
        self._keepers[holder] = keeper
        return cut

    def _first_line(self, keeper: subprocess.Popen[bytes], request: bytes) -> bytes | None:
        """The keeper's one answer to the request, or ``None`` if the deadline passed."""
        stdin, stdout = keeper.stdin, keeper.stdout
        assert stdin is not None  # noqa: S101 -- PIPE was asked for
        assert stdout is not None  # noqa: S101
        lines: list[bytes] = []

        def talk() -> None:
            try:
                with stdin:
                    stdin.write(request)
                lines.append(stdout.readline(_MAX_ANSWER_BYTES))
            except OSError:  # the keeper has gone
                pass

        talker = threading.Thread(target=talk, daemon=True)
        talker.start()
        talker.join(self.config.connect_timeout_s + self.config.statement_timeout_s)
        late = talker.is_alive()
        if late:
            keeper.kill()
            talker.join(_REAP_SECONDS)
        if not talker.is_alive():  # close() would wait for a read still in progress
            stdout.close()
        if late:
            return None
        return lines[0] if lines else b""

    def read_chunk(
        self,
        obj: ObjectName,
        cut: base.Cut,
        after: bytes | None,
        limit: int,
        *,
        max_bytes: int = base.CHUNK_BYTES,
    ) -> base.RawChunk:
        if limit < 1 or max_bytes < 1:
            raise IngestError(ReasonCode.SOURCE_REQUEST_INVALID, object=obj)
        with self._at(cut) as connection:
            self.reader_pid = connection.info.backend_pid
            source = self._object(connection, obj)
            source.check_key_types()
            self._check_keys(connection, source, cut)
            previous, bound = (None, []) if after is None else source.parse_after(after)
            columns = sql.SQL(", ").join(sql.Identifier(c.name) for c in source.columns)
            where: sql.Composable = sql.SQL("")
            if previous is not None:
                where = sql.SQL("WHERE ({}) > ({})").format(
                    source.key_terms(), sql.SQL(", ").join(sql.Placeholder() * len(bound))
                )
            query = sql.SQL("SELECT {} FROM {} {} ORDER BY {} LIMIT %s").format(
                columns, source.table, where, source.key_terms()
            )
            with text_cursor(connection) as cursor:
                cursor.execute(query, [*bound, min(limit, MAX_LIMIT)])
                records, keys, ordered = _frame_rows(cursor, source, max_bytes)
        check_increasing(previous, ordered, obj)
        return base.RawChunk(data=b"".join(records), native_keys=tuple(keys))

    def _check_keys(self, connection: psycopg.Connection, source: _Object, cut: base.Cut) -> None:
        """Once per cut and object: no key column is null and no key repeats."""
        checked = (cut.value, source.name)
        if checked in self._keys_checked:
            return
        nulls = sql.SQL(" OR ").join(
            sql.SQL("{} IS NULL").format(sql.Identifier(k.name)) for k in source.keys
        )
        query = sql.SQL(
            "SELECT EXISTS (SELECT 1 FROM {table} WHERE {nulls})"
            " OR EXISTS (SELECT 1 FROM {table} GROUP BY {keys} HAVING count(*) > 1)"
        ).format(table=source.table, nulls=nulls, keys=source.key_terms())
        row = connection.execute(query).fetchone()
        if row is None or row[0]:
            raise IngestError(ReasonCode.KEY_NOT_UNIQUE, object=source.name)
        self._keys_checked.add(checked)

    def control_totals(self, obj: ObjectName, cut: base.Cut) -> tuple[base.ControlTotal, ...]:
        """The source's own figures, by another session and another query than the rows."""
        with self._at(cut) as connection:
            self.totals_pid = connection.info.backend_pid
            source = self._object(connection, obj)
            if obj != self.config.ledger_object:
                return ()
            try:
                return (*self._balances(connection), *self._counts(connection, source))
            except ValueError:  # a total that is not a whole number of units
                raise IngestError(ReasonCode.SOURCE_SCHEMA_MISMATCH, object=obj) from None

    def _balances(self, connection: psycopg.Connection) -> Iterator[base.ControlTotal]:
        query = sql.SQL(
            "SELECT legal_entity, ledger, period, currency, scale,"
            " sum(debit_total)::text, sum(credit_total)::text FROM {}"
            " GROUP BY 1, 2, 3, 4, 5 ORDER BY 1, 2, 3, 4, 5"
        ).format(sql.Identifier(self.config.schema_name, self.config.balances_table))
        for entity, ledger, period, currency, scale, debit, credit in connection.execute(query):
            stated = base.ControlTotal(
                total_name="debit",
                independence=Independence.LEDGER_BALANCE,
                legal_entity=entity,
                ledger=ledger,
                period=period,
                currency=currency,
                unscaled=int(debit),
                scale=scale,
            )
            yield stated
            yield stated.model_copy(update={"total_name": "credit", "unscaled": int(credit)})

    def _counts(
        self, connection: psycopg.Connection, source: _Object
    ) -> Iterator[base.ControlTotal]:
        """Lines per scope: the source counting itself, the weaker grade."""
        by_role = {f.role: f.name for f in source.contract.fields}
        scope = sql.SQL(", ").join(
            sql.SQL("coalesce({}::text, '')").format(sql.Identifier(by_role[role]))
            for role in ("entity", "ledger", "period")
        )
        query = sql.SQL("SELECT {}, count(*) FROM {} GROUP BY 1, 2, 3 ORDER BY 1, 2, 3").format(
            scope, source.table
        )
        for entity, ledger, period, lines in connection.execute(query):
            yield base.ControlTotal(
                total_name="line_count",
                independence=Independence.SOURCE_AGGREGATE,
                legal_entity=entity,
                ledger=ledger,
                period=period,
                currency=None,
                unscaled=lines,
                scale=0,
            )

    def close_status(self, scope: base.CloseScope, cut: base.Cut | None = None) -> base.CloseStatus:
        query = sql.SQL(
            "SELECT status, close_epoch FROM {}"
            " WHERE legal_entity = %s AND ledger = %s AND period = %s"
        ).format(sql.Identifier(self.config.schema_name, self.config.status_table))
        with self._session() if cut is None else self._at(cut) as connection:
            rows = connection.execute(
                query, (scope.legal_entity, scope.ledger, scope.period)
            ).fetchall()
        if not rows:
            return base.CloseStatus(status="UNKNOWN", close_epoch=0)
        if len(rows) != 1:
            raise IngestError(ReasonCode.SOURCE_SCHEMA_MISMATCH)
        try:
            return base.CloseStatus(status=rows[0][0], close_epoch=rows[0][1])
        except ValidationError:  # its text quotes the source's value
            raise IngestError(ReasonCode.SOURCE_SCHEMA_MISMATCH) from None

    def release_cut(self, cut: base.Cut) -> None:
        """End the keeper's session, from whichever process. A cut already gone is fine."""
        parsed = parse_cut(cut)
        with self._session() as connection:
            # Waits for the backend to end, so the cut is gone when this returns.
            connection.execute(
                "SELECT pg_terminate_backend(keeper.pid, 10000) " + _KEEPER_SESSION,
                (parsed.system_identifier, APPLICATION_NAME + parsed.holder),
            )
        keeper = self._keepers.pop(parsed.holder, None)
        if keeper is not None:
            _reap(keeper)


def _reap(keeper: subprocess.Popen[bytes]) -> None:
    try:
        keeper.wait(_REAP_SECONDS)
    except subprocess.TimeoutExpired:
        keeper.kill()
        try:
            keeper.wait(_REAP_SECONDS)
        except subprocess.TimeoutExpired:
            raise IngestError(ReasonCode.SOURCE_TIMEOUT) from None


def _frame_rows(
    cursor: psycopg.ServerCursor[tuple[object, ...]], source: _Object, max_bytes: int
) -> tuple[list[bytes], list[bytes], list[Key]]:
    """Each row as a frame and its native key: the first, then as many as fit ``max_bytes``."""
    records: list[bytes] = []
    keys: list[bytes] = []
    ordered: list[Key] = []
    size = 0
    positions = source.contract.key_positions
    while rows := cursor.fetchmany(_FETCH_ROWS):
        for row in rows:
            columns = frame_columns(row)
            record = encode_frame(columns)
            if records and size + len(record) > max_bytes:
                return records, keys, ordered
            ordered.append(source.key_values(columns))
            keys.append(native_key(Frame(0, len(record), columns), positions))
            records.append(record)
            size += len(record)
    return records, keys, ordered


def create(config: str) -> PostgresConnector:
    """What the connector host calls, with the configuration from its first message."""
    return PostgresConnector(PostgresConfig.model_validate_json(config))
