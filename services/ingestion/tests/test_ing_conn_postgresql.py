"""The read-only PostgreSQL connector against the simulated source (TESTED: EMULATOR).

Runs against the ``sim_bank`` database of the L01 stack (`make up-L01`). Only the simulator's
owner writes there; the connector reads as ``lpi_source_ro``. No failure message of this module
may hold a password or a connection string.
"""

from __future__ import annotations

import io
import json
import logging
import re
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from functools import partial
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from pydantic import SecretStr

from ledgerproof.ingestion.connector import base, conformance
from ledgerproof.ingestion.connector.client import HostClient
from ledgerproof.ingestion.connectors import postgresql, postgresql_keeper
from ledgerproof.ingestion.contract.model import SourceContract, load_contract
from ledgerproof.ingestion.decode.frames import iter_frames
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.states import CutStrength, Independence
from ledgerproof.ingestion.store.settings import SIM_DATABASE, database_dsn
from ledgerproof.ingestion.types import ObjectName
from ledgerproof.testing.bank_simulator.generate import simulate
from ledgerproof.testing.bank_simulator.load_postgresql import load
from ledgerproof.testing.bank_simulator.model import Fault, SimLedger

pytestmark = pytest.mark.integration_l01

ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = ROOT / "infra" / "compose" / ".env"
LINES = ObjectName("journal_lines")
CONTRACT = load_contract(
    ROOT / "config" / "sources" / "sim_gl.v1.yaml",
    ROOT / "config" / "schemas" / "source-contract.v1.schema.json",
)
COLUMNS = [field.name for field in CONTRACT.fields]
FACTORY = "ledgerproof.ingestion.connectors.postgresql:create"
SEED = 7


def dsn(role: str) -> SecretStr:
    return database_dsn(role=role, database=SIM_DATABASE, env_file=ENV_FILE)


@contextmanager
def session(role: str) -> Iterator[psycopg.Connection]:
    """One autocommit session. A failure to connect never shows the connection string."""
    try:
        connection = psycopg.connect(
            dsn(role).get_secret_value(), connect_timeout=10, autocommit=True
        )
    except psycopg.Error as error:
        raise ConnectionError(f"cannot connect as {role}: {error.sqlstate}") from None
    with connection:
        connection.execute("SET statement_timeout = '30s'")
        yield connection


def owner(statement: str) -> None:
    with session("sim_owner") as connection:
        connection.execute(statement)


def fill(faults: frozenset[Fault] = frozenset(), lines: int = 40) -> SimLedger:
    ledger = simulate(SEED, lines, faults)
    load(ledger, dsn("sim_owner"))
    return ledger


def config(
    objects: tuple[SourceContract, ...] = (CONTRACT,), **changes: object
) -> postgresql.PostgresConfig:
    made = {"dsn": dsn("lpi_source_ro"), "objects": objects, "keeper_lifetime_s": 120, **changes}
    return postgresql.PostgresConfig.model_validate(made)


def connector(
    objects: tuple[SourceContract, ...] = (CONTRACT,), **changes: object
) -> postgresql.PostgresConnector:
    return postgresql.PostgresConnector(config(objects, **changes))


@contextmanager
def cut_of(source: base.SourceConnector) -> Iterator[base.Cut]:
    cut = source.acquire_cut()
    try:
        yield cut
    finally:
        source.release_cut(cut)


def read_all(
    source: base.SourceConnector,
    cut: base.Cut,
    obj: ObjectName = LINES,
    limit: int = 7,
    after: bytes | None = None,
    *,
    max_bytes: int = base.CHUNK_BYTES,
) -> tuple[bytes, list[bytes]]:
    data, keys = b"", list[bytes]()
    for _ in range(1000):
        chunk = source.read_chunk(obj, cut, after, limit, max_bytes=max_bytes)
        if not chunk.native_keys:
            return data, keys
        data += chunk.data
        keys += chunk.native_keys
        after = chunk.native_keys[-1]
    raise AssertionError("paging did not end")


def refused(call: Callable[[], object]) -> IngestError:
    with pytest.raises(IngestError) as caught:
        call()
    return caught.value


@contextmanager
def table(name: str, amount_type: str, rows: Sequence[tuple[object, ...]]) -> Iterator[None]:
    """A test-only table in the simulator's database, dropped afterwards."""
    ident = sql.Identifier(name)
    with session("sim_owner") as made:
        made.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(ident))
        made.execute(
            sql.SQL(
                "CREATE TABLE {} (entry_id text, line_no integer, currency text, amount {})"
            ).format(ident, sql.SQL(amount_type))
        )
        made.execute(sql.SQL("GRANT SELECT ON {} TO lpi_source_ro").format(ident))
        try:
            for row in rows:
                made.execute(sql.SQL("INSERT INTO {} VALUES (%s, %s, %s, %s)").format(ident), row)
            yield
        finally:
            made.execute(sql.SQL("DROP TABLE {}").format(ident))


def contract_of(name: str) -> SourceContract:
    keep = {"entry_id", "line_no", "currency", "amount"}
    return SourceContract(
        object=name,
        version=1,
        fields=tuple(f for f in CONTRACT.fields if f.name in keep),
        native_key=("entry_id", "line_no"),
    )


BIG = "12345678901234567890123456789012345678"


@contextmanager
def superuser() -> Iterator[psycopg.Connection]:
    """The stack's superuser, on the simulator's database only: to grant on a catalog function."""
    pairs = (line.partition("=") for line in ENV_FILE.read_text(encoding="utf-8").splitlines())
    password = {name: value for name, _, value in pairs}["POSTGRES_PASSWORD"]
    made = make_conninfo(dsn("sim_owner").get_secret_value(), user="postgres", password=password)
    try:
        connection = psycopg.connect(made, connect_timeout=10, autocommit=True)
    except psycopg.Error as error:
        raise ConnectionError(f"cannot connect as postgres: {error.sqlstate}") from None
    with connection:
        yield connection


# Keys whose byte order is not their order under a language collation.
MIXED_KEYS = ("a", "B", "-z", "\u00e9", "A", "b", "_a", "a-b", "ab", "Z", "e", "f", "1", "!x")


def test_text_keys_are_ordered_and_paged_by_their_bytes() -> None:
    name = ObjectName("t_keys")
    with table(name, "numeric", [(key, 1, "INR", 1) for key in MIXED_KEYS]):
        with session("sim_owner") as made:
            by_default = made.execute("SELECT entry_id FROM t_keys ORDER BY entry_id").fetchall()
        expected = sorted(key.encode() for key in MIXED_KEYS)
        # Otherwise this test could not tell the two collations apart.
        assert [row[0].encode() for row in by_default] != expected
        source = connector((contract_of(name),))
        with cut_of(source) as cut:
            data, keys = read_all(source, cut, name, limit=2)
            frames = list(iter_frames(data))
            assert [frame.columns[0] for frame in frames] == expected
            for position, key in enumerate(keys):
                _, rest = read_all(source, cut, name, limit=3, after=key)
                assert rest == keys[position + 1 :]


def test_a_cut_value_names_its_snapshot_server_and_keeper() -> None:
    fill(lines=8)
    source = connector()
    with cut_of(source) as first, cut_of(source) as second:
        with session("lpi_source_ro") as made:
            row = made.execute("SELECT system_identifier::text FROM pg_control_system()").fetchone()
        parsed = [postgresql.parse_cut(first), postgresql.parse_cut(second)]
        assert row is not None
        assert {p.system_identifier for p in parsed} == {row[0]}
        assert parsed[0].holder != parsed[1].holder
        elsewhere = first.model_copy(
            update={"value": postgresql.cut_value(parsed[0].snapshot, "1", parsed[0].holder)}
        )
        error = refused(partial(source.read_chunk, LINES, elsewhere, None, 1))
        assert error.code is ReasonCode.CUT_LOST


def test_the_keeper_session_pins_the_text_settings() -> None:
    expected = postgresql_keeper.TEXT_SETTINGS
    owner("ALTER ROLE CURRENT_USER IN DATABASE sim_bank SET DateStyle = 'SQL, DMY'")
    try:
        with session("sim_owner") as connection:
            postgresql_keeper.open_transaction(connection)
            shown = [
                connection.execute("SELECT current_setting(%s)", (name,)).fetchone()
                for name in expected
            ]
    finally:
        owner("ALTER ROLE CURRENT_USER IN DATABASE sim_bank RESET DateStyle")
    assert shown == [(value,) for value in expected.values()]


def test_a_close_status_outside_the_known_ones_is_refused_without_its_text() -> None:
    fill(lines=8)
    owner("UPDATE period_status SET status = 'PAYEE-4471'")
    with session("sim_owner") as made:
        row = made.execute("SELECT legal_entity, ledger, period FROM period_status").fetchone()
    assert row is not None
    scope = base.CloseScope(legal_entity=row[0], ledger=row[1], period=row[2])
    error = refused(partial(connector().close_status, scope))
    assert error.code is ReasonCode.SOURCE_SCHEMA_MISMATCH
    leaked = "PAYEE-4471" in "".join(traceback.format_exception(error))
    assert not leaked


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT lo_create(0)",
        "SELECT lo_creat(-1)",
        "SELECT lo_from_bytea(0, '\\x00')",
        "SELECT lo_put(1, 0, '\\x00')",
    ],
)
def test_the_source_refuses_large_object_writes(statement: str) -> None:
    with session("lpi_source_ro") as connection:
        connection.execute("SET default_transaction_read_only = off")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute(statement)


def test_startup_rejects_a_large_object_function_grant() -> None:
    source = connector()
    with superuser() as granting:
        granting.execute("GRANT EXECUTE ON FUNCTION pg_catalog.lo_create(oid) TO lpi_source_ro")
        try:
            error = refused(source.check_read_only)
            assert error.code is ReasonCode.CREDENTIAL_CAN_WRITE
            assert error.ids == {"check": "LARGE_OBJECT_WRITE", "object": "lo_create"}
        finally:
            granting.execute(
                "REVOKE EXECUTE ON FUNCTION pg_catalog.lo_create(oid) FROM lpi_source_ro"
            )
    source.check_read_only()


@pytest.mark.parametrize("privilege", ["USAGE", "UPDATE"])
def test_startup_rejects_a_sequence_grant(privilege: str) -> None:
    source = connector()
    owner("DROP SEQUENCE IF EXISTS t_seq")
    owner("CREATE SEQUENCE t_seq")
    try:
        owner(f"GRANT {privilege} ON SEQUENCE t_seq TO lpi_source_ro")
        error = refused(source.check_read_only)
        assert error.ids == {"check": f"SEQUENCE_{privilege}", "object": "t_seq"}
    finally:
        owner("DROP SEQUENCE t_seq")


@pytest.mark.parametrize(
    ("amount_type", "values", "texts"),
    [
        ("numeric(18,2)", ["-1.1", "0", "9999999999999999.99"],
         [b"-1.10", b"0.00", b"9999999999999999.99"]),
        ("numeric", [BIG, "1.100", "-0.000000000000000000000001"],
         [BIG.encode(), b"1.100", b"-0.000000000000000000000001"]),
    ],
)  # fmt: skip
def test_numeric_is_always_fetched_as_text(
    amount_type: str, values: list[str], texts: list[bytes]
) -> None:
    rows = [("a", number, "INR", value) for number, value in enumerate(values)]
    name = ObjectName("t_amounts")
    with table(name, amount_type, rows):
        source = connector((contract_of(name),))
        with cut_of(source) as cut:
            data, _ = read_all(source, cut, name)
    assert [frame.columns[3] for frame in iter_frames(data)] == texts


def test_no_value_is_ever_converted_by_the_driver() -> None:
    with (
        session("lpi_source_ro") as connection,
        connection.transaction(),
        postgresql.text_cursor(connection) as cursor,
    ):
        cursor.execute(
            "SELECT 1.5::float8, 2.50::numeric, 3::int8, true, now(), ARRAY[1.5],"
            " DATE '2026-03-01', INTERVAL '1 day', NULL::numeric, 'x'::text"
        )
        row = cursor.fetchone()
    assert row is not None
    assert {type(value) for value in row} == {bytes, type(None)}


def test_the_session_settings_that_change_text_are_pinned() -> None:
    owner("ALTER ROLE CURRENT_USER IN DATABASE sim_bank SET DateStyle = 'SQL, DMY'")
    try:
        with session("sim_owner") as connection:
            postgresql.pin_session(connection, config())
            shown = {
                name: connection.execute("SELECT current_setting(%s)", (name,)).fetchone()
                for name in ("client_encoding", "DateStyle", "IntervalStyle", "TimeZone")
            }
    finally:
        owner("ALTER ROLE CURRENT_USER IN DATABASE sim_bank RESET DateStyle")
    assert shown == {
        "client_encoding": ("UTF8",),
        "DateStyle": ("ISO, YMD",),
        "IntervalStyle": ("iso_8601",),
        "TimeZone": ("UTC",),
    }


def test_rows_are_the_loaded_ledger_in_native_key_order() -> None:
    ledger = fill()
    source = connector()
    with cut_of(source) as cut:
        data, keys = read_all(source, cut)
    lines = sorted(ledger.lines, key=lambda x: (str(x.entry_id).encode(), x.line_no))
    frames = list(iter_frames(data))
    assert len(frames) == len(keys) == len(lines)
    at = {name: number for number, name in enumerate(COLUMNS)}
    for frame, line in zip(frames, lines, strict=True):
        assert frame.columns[at["entry_id"]] == str(line.entry_id).encode()
        assert frame.columns[at["posting_date"]] == line.posting_date.isoformat().encode()
        amount = frame.columns[at["amount"]]
        assert isinstance(amount, bytes)
        whole, _, fraction = amount.decode().partition(".")
        assert (int(whole + fraction), len(fraction)) == (line.amount.unscaled, line.amount.scale)
        expected = None if line.description is None else line.description.encode()
        assert frame.columns[at["description"]] == expected


def test_reads_at_one_cut_ignore_later_writes() -> None:
    fill()
    source = connector()
    with cut_of(source) as cut:
        before = read_all(source, cut)
        totals = source.control_totals(LINES, cut)
        owner("UPDATE journal_lines SET description = 'changed'")
        owner("DELETE FROM journal_lines WHERE line_no = 2")
        owner(
            "INSERT INTO journal_lines SELECT 'SIM-JE-9999999', 1, legal_entity, ledger, period,"
            " account, currency, side, amount, posting_date, description"
            " FROM journal_lines LIMIT 1"
        )
        owner("UPDATE period_balances SET debit_total = debit_total + 1")
        assert read_all(source, cut) == before
        assert source.control_totals(LINES, cut) == totals
    with cut_of(source) as later:
        assert read_all(source, later) != before
        assert source.control_totals(LINES, later) != totals


def test_chunks_resume_after_any_key() -> None:
    fill(lines=20)
    source = connector()
    with cut_of(source) as cut:
        data, keys = read_all(source, cut, limit=1000)
        frames = list(iter_frames(data))
        for position, key in enumerate(keys):
            rest = data[frames[position].offset + frames[position].length :]
            assert read_all(source, cut, limit=3, after=key) == (rest, keys[position + 1 :])


def test_duplicate_key_is_refused() -> None:
    ledger = fill(frozenset({Fault.DUPLICATE_KEY}))
    seen: dict[tuple[str | None, int], tuple[str, str, str]] = {}
    scopes = []
    for line in ledger.lines:
        scope = (line.legal_entity, line.ledger, line.period)
        first = seen.setdefault((line.entry_id, line.line_no), scope)
        if first is not scope:
            scopes.append((first, scope))
    assert len(scopes) == 1
    assert scopes[0][0] == scopes[0][1]  # both rows are inside one captured scope
    for faults in ({Fault.DUPLICATE_KEY}, {Fault.NULL_KEY}):
        fill(frozenset(faults))
        source = connector()
        with cut_of(source) as cut:
            error = refused(partial(source.read_chunk, LINES, cut, None, 2))
            assert error.code is ReasonCode.KEY_NOT_UNIQUE


def test_a_page_that_does_not_increase_is_refused() -> None:
    """The second guard: the page itself, if the one query before it were ever wrong."""
    for keys in ([(b"a", 1), (b"a", 1)], [(b"b", 1), (b"a", 2)]):
        error = refused(partial(postgresql.check_increasing, None, keys, LINES))
        assert error.code is ReasonCode.KEY_NOT_UNIQUE
    postgresql.check_increasing((b"a", 1), [(b"a", 2), (b"a", 10)], LINES)


def test_totals_use_a_separate_session_and_query() -> None:
    ledger = fill()
    source = connector()
    with cut_of(source) as cut:
        read_all(source, cut)
        totals = source.control_totals(LINES, cut)
    assert source.reader_pid is not None
    assert source.totals_pid is not None
    assert source.reader_pid != source.totals_pid

    expected: dict[tuple[str, str, str, str, str, int], int] = {}
    for row in ledger.balances:
        for name, value in (("debit", row.debit_total), ("credit", row.credit_total)):
            key = (name, row.legal_entity, row.ledger, row.period, row.currency, row.scale)
            expected[key] = expected.get(key, 0) + value
    got = {
        (t.total_name, t.legal_entity, t.ledger, t.period, t.currency, t.scale): t.unscaled
        for t in totals
        if t.independence is Independence.LEDGER_BALANCE
    }
    assert got == expected
    counts = {
        (t.legal_entity, t.ledger, t.period): t.unscaled
        for t in totals
        if t.independence is Independence.SOURCE_AGGREGATE
    }
    assert sum(counts.values()) == len(ledger.lines)


def test_an_object_without_balances_has_no_totals() -> None:
    name = ObjectName("t_amounts")
    with table(name, "numeric", [("a", 1, "INR", 1)]):
        source = connector((contract_of(name),))
        with cut_of(source) as cut:
            assert source.control_totals(name, cut) == ()


def test_describe_health_capabilities_and_close_status() -> None:
    ledger = fill()
    source = connector()
    assert source.capabilities().objects == (LINES,)
    assert source.capabilities().cut_strength is CutStrength.SNAPSHOT
    # Only the ledger object has the source's own figures; another object states none.
    assert source.capabilities().totals_objects == (LINES,)
    assert connector((contract_of("t_other"),)).capabilities().totals_objects == ()
    assert source.health().ok
    described = source.describe(LINES)
    assert [column.name for column in described.columns] == COLUMNS
    assert described.native_key == ("entry_id", "line_no")
    assert described.unlisted == ()
    assert {c.name: c.source_type for c in described.columns}["amount"] == "numeric"
    status = ledger.statuses[0]
    scope = base.CloseScope(
        legal_entity=status.legal_entity, ledger=status.ledger, period=status.period
    )
    assert source.close_status(scope) == base.CloseStatus(
        status=status.status, close_epoch=status.close_epoch
    )
    absent = base.CloseScope(legal_entity="none", ledger="none", period="2000-01")
    assert source.close_status(absent) == base.CloseStatus(status="UNKNOWN", close_epoch=0)


def test_a_close_status_can_be_read_at_a_cut() -> None:
    fill()
    source = connector()
    scope = base.CloseScope(legal_entity="SIM-ENT-A", ledger="SIM-GL", period="2026-01")
    with cut_of(source) as cut:
        owner("UPDATE period_status SET status = 'OPEN', close_epoch = 0")
        assert source.close_status(scope, cut) == base.CloseStatus(status="CLOSED", close_epoch=1)
        assert source.close_status(scope) == base.CloseStatus(status="OPEN", close_epoch=0)
    assert refused(lambda: source.close_status(scope, cut)).code is ReasonCode.CUT_LOST


@pytest.mark.parametrize("hidden", ["journal_lines", "period_balances", "period_status"])
def test_rows_a_security_policy_hides_are_an_error_not_an_empty_table(hidden: str) -> None:
    """A policy filters rows without a word: an empty read would then prove a full close empty."""
    fill()
    source = connector()
    scope = base.CloseScope(legal_entity="SIM-ENT-A", ledger="SIM-GL", period="2026-01")
    owner(f"ALTER TABLE {hidden} ENABLE ROW LEVEL SECURITY")
    try:
        with cut_of(source) as cut:
            reads: dict[str, Callable[[], object]] = {
                "journal_lines": partial(source.read_chunk, LINES, cut, None, 5),
                "period_balances": partial(source.control_totals, LINES, cut),
                "period_status": partial(source.close_status, scope),
            }
            assert refused(reads[hidden]).code.value == "SOURCE_ACCESS_DENIED"
    finally:
        owner(f"ALTER TABLE {hidden} DISABLE ROW LEVEL SECURITY")


def test_schema_drift_and_bad_requests_are_refused() -> None:
    fill()
    source = connector()
    with cut_of(source) as cut:
        for limit, max_bytes in ((0, 1), (-1, 1), (1, 0)):
            read = partial(source.read_chunk, LINES, cut, None, limit, max_bytes=max_bytes)
            assert refused(read).code is ReasonCode.SOURCE_REQUEST_INVALID
        for after in (b"junk", b"\x00\x00"):
            error = refused(partial(source.read_chunk, LINES, cut, after, 1))
            assert error.code is ReasonCode.SOURCE_REQUEST_INVALID
        forged = cut.model_copy(update={"value": "1'; DROP TABLE journal_lines; --"})
        error = refused(partial(source.read_chunk, LINES, forged, None, 1))
        assert error.code is ReasonCode.SOURCE_REQUEST_INVALID
    other = ObjectName("other")
    assert refused(lambda: source.describe(other)).code is ReasonCode.SOURCE_REQUEST_INVALID
    missing = connector((contract_of("t_missing"),))
    error = refused(lambda: missing.describe(ObjectName("t_missing")))
    assert error.code is ReasonCode.SOURCE_SCHEMA_MISMATCH
    name = ObjectName("t_amounts")
    with table(name, "numeric", [("a", 1, "INR", 1)]):
        owner("ALTER TABLE t_amounts ALTER COLUMN line_no TYPE numeric")
        owner("ALTER TABLE t_amounts ADD COLUMN extra text")
        drifted = connector((contract_of(name),))
        assert drifted.describe(name).unlisted == ("extra",)
        with cut_of(drifted) as cut:
            # A numeric key has no order this connector can check on its side.
            error = refused(lambda: drifted.read_chunk(name, cut, None, 1))
            assert error.code is ReasonCode.SOURCE_SCHEMA_MISMATCH


def test_a_chunk_stops_at_the_bytes_it_is_given() -> None:
    fill(lines=10)
    source = connector()
    with cut_of(source) as cut:
        data, keys = read_all(source, cut)
        small = source.read_chunk(LINES, cut, None, 100, max_bytes=300)
        assert 0 < len(small.native_keys) < len(keys)
        assert len(small.data) <= 300
        assert read_all(source, cut, limit=100, max_bytes=300) == (data, keys)
        # A record wider than that still comes, alone: the caller must see it to refuse it.
        assert len(source.read_chunk(LINES, cut, None, 100, max_bytes=1).native_keys) == 1


def test_a_limit_above_the_connectors_own_gives_fewer_records(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The settings allow 50,000 records a chunk; a run must not fail on a legal setting."""
    fill(lines=10)
    source = connector()
    monkeypatch.setattr(postgresql, "MAX_LIMIT", 4)
    with cut_of(source) as cut:
        assert len(source.read_chunk(LINES, cut, None, 100).native_keys) == 4
        assert len(read_all(source, cut, limit=100)[1]) == 10


def test_a_slow_query_times_out() -> None:
    name = ObjectName("t_slow")
    owner("CREATE OR REPLACE VIEW t_slow AS SELECT 'a'::text AS entry_id, 1 AS line_no,"
          " 'INR'::text AS currency, (SELECT 1::numeric FROM pg_sleep(5)) AS amount")  # fmt: skip
    owner("GRANT SELECT ON t_slow TO lpi_source_ro")
    try:
        source = connector((contract_of(name),), statement_timeout_s=1)
        with cut_of(source) as cut:
            error = refused(lambda: source.read_chunk(name, cut, None, 1))
            assert error.code is ReasonCode.SOURCE_TIMEOUT
    finally:
        owner("DROP VIEW t_slow")


# The five refusals of AT-11, each as the server itself answers lpi_source_ro.
WRITES = (
    "INSERT INTO journal_lines (entry_id) VALUES ('x')",
    "UPDATE journal_lines SET description = 'x'",
    "DELETE FROM journal_lines",
    "TRUNCATE journal_lines",
    "CREATE TABLE t_new (a integer)",
    "CREATE TEMPORARY TABLE t_temp (a integer)",
    "DROP TABLE journal_lines",
    "ALTER TABLE journal_lines ADD COLUMN x integer",
    "SELECT * FROM journal_lines FOR UPDATE",
)


@pytest.mark.parametrize("statement", WRITES)
def test_write_is_refused_by_the_source(statement: str) -> None:
    with session("lpi_source_ro") as connection:
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            connection.execute(statement)
        # The default can be switched off by the session: the grants must refuse on their own.
        connection.execute("SET default_transaction_read_only = off")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute(statement)


def test_a_read_only_credential_gives_evidence_without_secrets() -> None:
    evidence = connector().check_read_only()
    assert evidence.role == "lpi_source_ro"
    assert {"INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER"} <= set(
        evidence.checks
    )
    password = str(conninfo_to_dict(dsn("lpi_source_ro").get_secret_value())["password"])
    leaked = password in evidence.model_dump_json()
    assert not leaked


@pytest.mark.parametrize(
    ("grant", "revoke", "check"),
    [
        ("GRANT INSERT ON journal_lines TO lpi_source_ro",
         "REVOKE INSERT ON journal_lines FROM lpi_source_ro", "INSERT"),
        ("GRANT UPDATE (description) ON journal_lines TO lpi_source_ro",
         "REVOKE UPDATE (description) ON journal_lines FROM lpi_source_ro", "UPDATE"),
        ("GRANT TRIGGER ON period_status TO lpi_source_ro",
         "REVOKE TRIGGER ON period_status FROM lpi_source_ro", "TRIGGER"),
        ("GRANT CREATE ON SCHEMA public TO lpi_source_ro",
         "REVOKE CREATE ON SCHEMA public FROM lpi_source_ro", "SCHEMA_CREATE"),
        ("GRANT TEMPORARY ON DATABASE sim_bank TO lpi_source_ro",
         "REVOKE TEMPORARY ON DATABASE sim_bank FROM lpi_source_ro", "DATABASE_CREATE"),
    ],
)  # fmt: skip
def test_startup_rejects_writable_grant(grant: str, revoke: str, check: str) -> None:
    source = connector()
    owner(grant)
    try:
        for call in (source.check_read_only, source.acquire_cut):
            error = refused(call)
            assert error.code is ReasonCode.CREDENTIAL_CAN_WRITE
            assert error.ids["check"] == check
    finally:
        owner(revoke)
    source.check_read_only()


def test_an_owner_credential_is_rejected() -> None:
    error = refused(connector(dsn=dsn("sim_owner")).check_read_only)
    assert error.code is ReasonCode.CREDENTIAL_CAN_WRITE


def test_expired_cut_raises_cut_lost() -> None:
    fill(lines=8)
    source = connector(keeper_lifetime_s=2)
    with cut_of(source) as cut:
        assert source.read_chunk(LINES, cut, None, 1).native_keys
        deadline = time.monotonic() + 30

        def readable() -> bool:
            try:
                source.read_chunk(LINES, cut, None, 1)
            except IngestError:
                return False
            return True

        while readable():
            assert time.monotonic() < deadline
            time.sleep(1)
        assert refused(partial(source.read_chunk, LINES, cut, None, 1)).code is ReasonCode.CUT_LOST
        assert refused(lambda: source.control_totals(LINES, cut)).code is ReasonCode.CUT_LOST


def test_a_released_or_foreign_cut_is_lost() -> None:
    fill(lines=8)
    source = connector()
    cut = source.acquire_cut()
    # The same snapshot id from another keeper session, as after a server restart, is not this cut.
    parsed = postgresql.parse_cut(cut)
    value = postgresql.cut_value(parsed.snapshot, parsed.system_identifier, "0" * 32)
    reused = cut.model_copy(update={"value": value})
    assert refused(lambda: source.read_chunk(LINES, reused, None, 1)).code is ReasonCode.CUT_LOST
    source.release_cut(cut)
    source.release_cut(cut)  # idempotent
    assert refused(lambda: source.read_chunk(LINES, cut, None, 1)).code is ReasonCode.CUT_LOST


def host() -> HostClient:
    return HostClient(FACTORY, config().to_wire(), timeout_s=60)


def test_cut_survives_a_killed_host() -> None:
    fill()
    with host() as first:
        cut = first.acquire_cut()
        before = read_all(first, cut)
        totals = first.control_totals(LINES, cut)
        first.kill()
        assert refused(first.health).code is ReasonCode.SOURCE_HOST_CRASHED
    owner("DELETE FROM journal_lines")
    with host() as second:
        try:
            assert read_all(second, cut) == before
            assert second.control_totals(LINES, cut) == totals
        finally:
            second.release_cut(cut)
        assert refused(lambda: second.read_chunk(LINES, cut, None, 1)).code is ReasonCode.CUT_LOST


def test_the_connector_conforms_in_and_out_of_process() -> None:
    ledger = fill(lines=12)
    report = conformance.run(connector)
    assert report.records == {LINES: len(ledger.lines)}
    with host() as remote:
        assert conformance.run(lambda: remote) == report


def _keeper(lifetime_s: int, made: str, holder: str) -> tuple[threading.Thread, io.BytesIO]:
    request = {"dsn": made, "lifetime_s": lifetime_s, "holder": holder}
    wire = json.dumps(request).encode() + b"\n"
    out = io.BytesIO()
    thread = threading.Thread(
        target=postgresql_keeper.run, args=(io.BytesIO(wire), out), daemon=True
    )
    thread.start()
    return thread, out


def test_the_keeper_holds_until_its_session_ends_or_its_time_is_up() -> None:
    """The keeper loop in this process, so that each way it ends is seen."""
    real = dsn("lpi_source_ro").get_secret_value()
    thread, out = _keeper(1, real, "a" * 32)
    thread.join(30)
    assert not thread.is_alive()
    assert set(json.loads(out.getvalue())) == {"snapshot", "system_identifier"}

    thread, out = _keeper(120, real, "b" * 32)
    deadline = time.monotonic() + 30
    while not out.getvalue():
        assert time.monotonic() < deadline
        time.sleep(1)
    said = json.loads(out.getvalue())
    value = postgresql.cut_value(said["snapshot"], said["system_identifier"], "b" * 32)
    cut = base.Cut(kind="pg_snapshot", value=value, strength=CutStrength.SNAPSHOT)
    connector().release_cut(cut)
    thread.join(30)
    assert not thread.is_alive()

    wrong = make_conninfo(real, password="wrong")  # noqa: S106 -- meant to fail
    thread, out = _keeper(1, wrong, "c" * 32)
    thread.join(30)
    assert json.loads(out.getvalue()) == {"error": "SOURCE_FAILED"}
    bad = io.BytesIO()
    postgresql_keeper.run(io.BytesIO(b"{\n"), bad)
    assert json.loads(bad.getvalue()) == {"error": "SOURCE_REQUEST_INVALID"}


def test_a_keeper_that_cannot_start_is_typed(monkeypatch: pytest.MonkeyPatch) -> None:
    source = connector()
    for argv in ([str(ROOT / "no-such-python")], [sys.executable, "-I", "-c", "pass"]):
        monkeypatch.setattr(postgresql, "KEEPER_ARGV", argv)
        assert refused(source.acquire_cut).code is ReasonCode.SOURCE_FAILED


def test_a_keeper_that_never_answers_is_a_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    source = connector(connect_timeout_s=2, statement_timeout_s=3)
    silent = [sys.executable, "-I", "-c", "import time; time.sleep(60)"]
    monkeypatch.setattr(postgresql, "KEEPER_ARGV", silent)
    assert refused(source.acquire_cut).code is ReasonCode.SOURCE_TIMEOUT


def _keeper_sessions() -> int:
    with session("lpi_source_ro") as made:
        row = made.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE application_name LIKE 'lpi-keeper:%'"
        ).fetchone()
    assert row is not None
    return int(row[0])


def test_a_keeper_whose_cut_cannot_be_read_is_ended(monkeypatch: pytest.MonkeyPatch) -> None:
    """A real keeper holds a real snapshot; only the accepted form of a cut is narrowed."""
    source = connector()
    before = _keeper_sessions()
    monkeypatch.setattr(postgresql, "_CUT_VALUE", re.compile(r"(?!)"))
    assert refused(source.acquire_cut).code is ReasonCode.SOURCE_SCHEMA_MISMATCH
    # Far inside the keeper's lifetime: only ending it can bring the count back down.
    deadline = time.monotonic() + 20
    while _keeper_sessions() > before:
        assert time.monotonic() < deadline
        time.sleep(1)


def test_errors_contain_no_row_values_or_password(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    ledger = fill(frozenset({Fault.DUPLICATE_KEY}))
    real = dsn("lpi_source_ro").get_secret_value()
    password = str(conninfo_to_dict(real)["password"])
    wrong = SecretStr(make_conninfo(real, password="not-the-password-4471"))  # noqa: S106
    source = connector()
    errors: list[BaseException] = []
    errors.append(refused(connector(dsn=wrong).health))
    errors.append(refused(connector(dsn=wrong).acquire_cut))
    with cut_of(source) as cut:
        errors.append(refused(lambda: source.read_chunk(LINES, cut, None, 5)))
        owner("REVOKE SELECT ON period_status FROM lpi_source_ro")
        try:
            scope = base.CloseScope(legal_entity="SIM-ENT-A", ledger="SIM-GL", period="2026-01")
            errors.append(refused(lambda: source.close_status(scope)))
        finally:
            owner("GRANT SELECT ON period_status TO lpi_source_ro")
        with host() as remote:
            errors.append(refused(lambda: remote.read_chunk(LINES, cut, None, 5)))
    text = caplog.text + "".join(
        "".join(traceback.format_exception(e)) + repr(e) for e in errors
    )  # fmt: skip
    text += repr(source) + repr(source.config) + source.config.model_dump_json()
    values = [password, "not-the-password-4471"]
    values += [line.entry_id or "SIM-JE" for line in ledger.lines]
    values += [line.account for line in ledger.lines]
    leaks = sum(value in text for value in values)
    assert leaks == 0
    assert [type(e) for e in errors] == [IngestError] * 5
