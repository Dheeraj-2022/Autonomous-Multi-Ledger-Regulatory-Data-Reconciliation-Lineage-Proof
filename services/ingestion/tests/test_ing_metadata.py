"""The authoritative metadata store: tenancy, insert-only rows, run states and the audit chain.

Runs against ``ledgerproof_l01_test`` in the L01 stack (`make up-L01`). The module drops and
rebuilds the two L01 schemas there, and only there. Connections are opened through helpers
that never let a DSN reach a traceback.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import threading
from collections.abc import Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from functools import partial
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from pydantic import SecretStr

from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.core.clock import SystemClock
from ledgerproof.core.uuid7 import UUIDv7Generator
from ledgerproof.ingestion.errors import IngestError, ReasonCode, is_safe_identifier
from ledgerproof.ingestion.states import LEGAL_TRANSITIONS, RunState
from ledgerproof.ingestion.store import migrate as migrate_cli
from ledgerproof.ingestion.store.metadata import MetadataStore, RunKey
from ledgerproof.ingestion.store.migrate import MIGRATIONS, migrate
from ledgerproof.ingestion.store.settings import TEST_DATABASE, database_dsn
from ledgerproof.ingestion.types import LegalEntity, TenantId

pytestmark = pytest.mark.integration_l01

ROOT = Path(__file__).resolve().parents[3]
ENV_FILE = ROOT / "infra" / "compose" / ".env"
T0 = datetime(2026, 11, 30, 18, 30, tzinfo=UTC)
ENTITY = LegalEntity("IN01")
ZEROS = "0" * 64
uuid7 = UUIDv7Generator(SystemClock()).new
# Reference tables: the same rows for every tenant, readable by the app, written by migrations.
GLOBAL_TABLES = {"ingest.legal_transition", "ingest.schema_migration"}
AUDIT_TABLE = "audit.audit_hash_chain"


def dsn(role: str) -> SecretStr:
    return database_dsn(role=role, database=TEST_DATABASE, env_file=ENV_FILE)


@contextmanager
def session(role: str, tenant: str | None = None) -> Iterator[psycopg.Connection]:
    """One transaction. A failure to connect is re-raised without the connection string."""
    try:
        connection = psycopg.connect(dsn(role).get_secret_value(), connect_timeout=10)
    except psycopg.Error as error:
        raise ConnectionError(f"cannot connect as {role}: {error.sqlstate}") from None
    with connection:
        connection.execute("SELECT set_config('statement_timeout', '30s', true)")
        if tenant is not None:
            connection.execute("SELECT set_config('ledgerproof.tenant_id', %s, true)", (tenant,))
        yield connection


@pytest.fixture(scope="module", autouse=True)
def schema() -> None:
    with session("ingest_owner") as owner:
        row = owner.execute("SELECT current_database()").fetchone()
        assert row == (TEST_DATABASE,), "refusing to drop schemas outside the test database"
        owner.execute("DROP SCHEMA IF EXISTS ingest, audit CASCADE")
    migrate(dsn("ingest_owner"))


@pytest.fixture
def tenant() -> TenantId:
    return TenantId(f"t-{uuid7().hex}")


def store(tenant: TenantId) -> MetadataStore:
    return MetadataStore(dsn("ingest_app"), tenant)


def new_run(tenant: TenantId) -> RunKey:
    """A run with its parent rows; the store has no method that writes them yet."""
    run = RunKey(legal_entity=ENTITY, run_id=str(uuid7()))
    common = {"tenant_id": tenant, "legal_entity": ENTITY, "valid_from": T0}
    with session("ingest_app", tenant) as app:
        app.execute(
            "INSERT INTO ingest.close_epoch"
            " (tenant_id, legal_entity, source_id, ledger, period, close_epoch, valid_from)"
            " VALUES (%s, %s, 'sim_gl', 'GL', '2026-11', 1, %s) ON CONFLICT DO NOTHING",
            (tenant, ENTITY, T0),
        )
        insert(app, "ingest.run", {**common, **SEEDS["ingest.run"], "run_id": run.run_id})
    return run


def tables() -> list[str]:
    """Every table of both schemas, from the catalog, so a new one cannot be forgotten."""
    with session("ingest_owner") as owner:
        rows = owner.execute(
            "SELECT n.nspname || '.' || c.relname FROM pg_class c"
            " JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname IN ('ingest', 'audit') AND c.relkind IN ('r', 'p', 'f', 'm', 'v')"
            " ORDER BY 1"
        ).fetchall()
    return [str(name) for (name,) in rows]


def identifier(table: str) -> sql.Identifier:
    return sql.Identifier(*table.split("."))


HEX = "ab" * 32
SEEDS: Mapping[str, Mapping[str, object]] = {
    "ingest.source": {"source_id": "sim_gl", "kind": "postgresql"},
    "ingest.source_object": {"source_id": "sim_gl", "object_name": "journal"},
    "ingest.schema_contract": {
        "source_id": "sim_gl",
        "object_name": "journal",
        "contract_version": 1,
        "fingerprint": HEX,
        "pii_classes": "{}",
    },
    "ingest.close_epoch": {
        "source_id": "sim_gl",
        "ledger": "GL",
        "period": "2026-11",
        "close_epoch": 1,
    },
    "ingest.run": {
        "run_id": "r-1",
        "source_id": "sim_gl",
        "ledger": "GL",
        "period": "2026-11",
        "close_epoch": 1,
    },
    "ingest.run_event": {"run_id": "r-1", "seq": 1, "state": "DETECTED"},
    "ingest.batch": {"run_id": "r-1", "object_name": "journal", "batch_key": HEX},
    "ingest.chunk": {
        "chunk_key": HEX,
        "batch_key": HEX,
        "partition_no": 0,
        "content_sha256": HEX,
        "record_count": 1,
        "byte_count": 10,
    },
    "ingest.control_total": {
        "run_id": "r-1",
        "batch_key": HEX,
        "total_name": "debit",
        "independence": "SOURCE_AGGREGATE",
        "unscaled": 110,
        "scale": 2,
        "currency": "INR",
    },
    "ingest.completeness_verdict": {"run_id": "r-1", "batch_key": HEX, "verdict": "COMPLETE"},
    "ingest.snapshot": {
        "run_id": "r-1",
        "source_id": "sim_gl",
        "ledger": "GL",
        "period": "2026-11",
        "close_epoch": 1,
        "snapshot_version": 1,
        "manifest_sha256": HEX,
    },
    "ingest.quarantine_item": {
        "run_id": "r-1",
        "batch_key": HEX,
        "reason_code": "VALUE_UNPARSEABLE",
        "vault_ref": "vault/1",
        "contract_version": 1,
    },
    # 0002_capture.sql
    "ingest.run_cut": {
        "run_id": "r-1",
        "cut_kind": "pg_snapshot",
        "cut_value": "00000003-0000001B-1@7000000000000000001:ab",
        "cut_strength": "SNAPSHOT",
    },
    "ingest.batch_capture": {
        "run_id": "r-1",
        "batch_key": HEX,
        "object_name": "journal",
        "contract_version": 1,
        "schema_fingerprint": "sha256:" + HEX,
        "wrapped_dek": bytes(40),
        "kms_key_id": "dev-0123456789abcdef",
        "kms_key_class": "dev-key",
        "totals_offered": True,
    },
    "ingest.chunk_capture": {
        "run_id": "r-1",
        "batch_key": HEX,
        "seq": 0,
        "chunk_key": HEX,
        "first_pos": 0,
        "record_count": 1,
        "last_key_sealed": bytes(33),
        "object_key": "t/IN01/sim_gl/GL/journal/b-ab/chunks/0000000000",
        "version_id": "v-1",
        "ciphertext_length": 42,
    },
    "ingest.batch_end": {
        "run_id": "r-1",
        "batch_key": HEX,
        "chunk_count": 1,
        "record_count": 1,
        "control_totals": b"[]",
    },
    "ingest.chunk_decode": {
        "run_id": "r-1",
        "batch_key": HEX,
        "seq": 0,
        "outcome": "DECODED",
        "record_count": 1,
        "row_count": 1,
        "reject_count": 0,
        "rejects": b"[]",
        "leaf_hashes": bytes(32),
        "typed_key": "t/IN01/sim_gl/GL/journal/b-ab/typed/0000000000",
        "typed_version": "v-2",
        "captured_totals": b"[]",
        "decoder": "python-reference/1",
    },
    "ingest.batch_proof": {
        "run_id": "r-1",
        "batch_key": HEX,
        "record_count": 1,
        "merkle_root": HEX,
        "verdict": "COMPLETE",
        "reason": "MATCHED",
        "grade": "LEDGER_BALANCE",
        "rejected": 0,
        "quarantined": 0,
        "verdict_json": b"{}",
    },
    # 0003_seal.sql
    "ingest.run_software": {
        "run_id": "r-1",
        "connector": "postgresql/1",
        "record_core": "python-reference/1",
    },
    "ingest.snapshot_object": {
        "run_id": "r-1",
        "manifest_sha256": HEX,
        "object_key": "t/IN01/sim_gl/manifests/" + HEX,
        "version_id": "v-3",
    },
    "ingest.batch_seal": {
        "run_id": "r-1",
        "batch_key": HEX,
        "capture_log_sha256": HEX,
        "log_key": "t/IN01/sim_gl/GL/journal/b-ab/capture-log",
        "log_version": "v-4",
    },
}


def insert(connection: psycopg.Connection, table: str, values: Mapping[str, object]) -> None:
    statement = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        identifier(table),
        sql.SQL(", ").join(map(sql.Identifier, values)),
        sql.SQL(", ").join(sql.Placeholder() * len(values)),
    )
    connection.execute(statement, list(values.values()))


def seed_every_table(tenant: TenantId) -> None:
    with session("ingest_app", tenant) as app:
        for table, values in SEEDS.items():
            common = {"tenant_id": tenant, "legal_entity": "IN01", "valid_from": T0}
            insert(app, table, {**common, **values})
    append(store(tenant), {"t": "lp/audit/blob/1"})


def count(connection: psycopg.Connection, table: str) -> int:
    row = connection.execute(
        sql.SQL("SELECT count(*) FROM {}").format(identifier(table))
    ).fetchone()
    assert row is not None
    return int(row[0])


def changes(table: str) -> list[sql.Composed]:
    """One UPDATE, DELETE and TRUNCATE of ``table``; the UPDATE sets its first column."""
    with session("ingest_owner") as owner:
        row = owner.execute(
            "SELECT attname FROM pg_attribute WHERE attrelid = %s::regclass AND attnum = 1",
            (table,),
        ).fetchone()
    assert row is not None
    name, column = identifier(table), sql.Identifier(row[0])
    return [
        sql.SQL("UPDATE {0} SET {1} = {1}").format(name, column),
        sql.SQL("DELETE FROM {}").format(name),
        # CASCADE, or a referenced table is refused for its foreign keys before the trigger.
        sql.SQL("TRUNCATE {} CASCADE").format(name),
    ]


def test_every_tenant_table_is_seeded() -> None:
    assert set(tables()) == set(SEEDS) | GLOBAL_TABLES | {AUDIT_TABLE}


def test_app_role_cannot_update_delete_or_truncate(tenant: TenantId) -> None:
    seed_every_table(tenant)
    for table in tables():
        for statement in changes(table):
            with (
                pytest.raises(psycopg.errors.InsufficientPrivilege),
                session("ingest_app", tenant) as app,
            ):
                app.execute(statement)


def test_app_role_holds_only_select_and_insert_and_no_direct_audit_insert() -> None:
    privileges = (
        "SELECT",
        "INSERT",
        "UPDATE",
        "DELETE",
        "TRUNCATE",
        "REFERENCES",
        "TRIGGER",
    )
    held: dict[str, set[str]] = {}
    with session("ingest_owner") as owner:
        for table in tables():
            held[table] = set()
            for privilege in privileges:
                row = owner.execute(
                    "SELECT has_table_privilege('ingest_app', %s, %s)", (table, privilege)
                ).fetchone()
                if row == (True,):
                    held[table].add(privilege)
        functions = owner.execute(
            "SELECT n.nspname || '.' || p.proname,"
            " has_function_privilege('ingest_app', p.oid, 'EXECUTE')"
            " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
            " WHERE n.nspname IN ('ingest', 'audit')"
        ).fetchall()
    read_only = GLOBAL_TABLES | {AUDIT_TABLE}
    assert held == {t: {"SELECT"} if t in read_only else {"SELECT", "INSERT"} for t in held}
    assert {name for name, allowed in functions if allowed} == {
        "audit.append",
        "ingest.run_current",
        "ingest.run_version",
    }


def test_neither_role_can_bypass_row_level_security() -> None:
    with session("ingest_owner") as owner:
        rows = owner.execute(
            "SELECT rolname, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb FROM pg_roles"
            " WHERE rolname IN ('ingest_owner', 'ingest_app') ORDER BY 1"
        ).fetchall()
    assert rows == [
        ("ingest_app", False, False, False, False),
        ("ingest_owner", False, False, False, False),
    ]


def test_every_table_has_forced_rls() -> None:
    with session("ingest_owner") as owner:
        rows = owner.execute(
            "SELECT n.nspname || '.' || c.relname, c.relrowsecurity, c.relforcerowsecurity,"
            " (SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid)"
            " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE n.nspname IN ('ingest', 'audit') AND c.relkind IN ('r', 'p') ORDER BY 1"
        ).fetchall()
    assert [row[0] for row in rows] == tables()
    assert [row for row in rows if row[1:] != (True, True, 1)] == []


def test_every_table_refuses_change_even_to_the_owner(tenant: TenantId) -> None:
    with session("ingest_owner") as owner:
        triggers = owner.execute(
            "SELECT n.nspname || '.' || c.relname FROM pg_trigger t"
            " JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE t.tgname IN ('refuse_row_change', 'refuse_truncate') AND t.tgenabled = 'O'"
        ).fetchall()
    assert sorted(name for (name,) in triggers) == sorted(tables() * 2)

    seed_every_table(tenant)
    for table in tables():
        for statement in changes(table):
            with (
                pytest.raises(psycopg.DatabaseError) as caught,
                session("ingest_owner", tenant) as owner,
            ):
                owner.execute(statement)
            assert caught.value.sqlstate == "LP002", table


def test_tenant_tables_carry_the_common_columns() -> None:
    with session("ingest_owner") as owner:
        rows = owner.execute(
            "SELECT table_schema || '.' || table_name, column_name, is_nullable"
            " FROM information_schema.columns WHERE table_schema IN ('ingest', 'audit')"
        ).fetchall()
    columns: dict[str, dict[str, str]] = {}
    for table, column, nullable in rows:
        columns.setdefault(table, {})[column] = nullable
    for table, found in columns.items():
        assert [c for c in found if c.endswith("_to")] == [], table
        if table in GLOBAL_TABLES:
            continue
        wanted = {"tenant_id", "system_from"}
        if table != AUDIT_TABLE:
            wanted |= {"legal_entity", "valid_from"}
        assert wanted <= set(found), table
        assert {found[column] for column in wanted} == {"NO"}, table


def test_no_column_is_a_binary_float() -> None:
    with session("ingest_owner") as owner:
        rows = owner.execute(
            "SELECT n.nspname || '.' || c.relname || '.' || a.attname,"
            " format_type(COALESCE(NULLIF(t.typbasetype, 0), t.oid), NULL)"
            " FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid"
            " JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_type t ON t.oid = a.atttypid"
            " WHERE n.nspname IN ('ingest', 'audit') AND a.attnum > 0 AND NOT a.attisdropped"
        ).fetchall()
    assert rows
    banned = ("double precision", "real", "money")
    assert [row for row in rows if str(row[1]).startswith(banned)] == []


@pytest.mark.parametrize(
    "text",
    ["a", "A.b_c-9", "x" * 64, "x" * 65, "", "*", ".a", "a..b", "a b", "a\n", "é", "a/b"],
)
def test_sql_and_python_agree_on_safe_identifiers(text: str) -> None:
    for domain, wildcard in (("safe_id", False), ("entity_id", True)):
        expected = is_safe_identifier(text) or (wildcard and text == "*")
        statement = sql.SQL("SELECT %s::ingest.{}").format(sql.Identifier(domain))
        try:
            with session("ingest_app") as app:
                app.execute(statement, (text,))
            accepted = True
        except psycopg.errors.CheckViolation:
            accepted = False
        assert accepted is expected, (domain, text)


def test_other_tenant_sees_nothing(tenant: TenantId) -> None:
    seed_every_table(tenant)
    other = TenantId(f"t-{uuid7().hex}")
    with session("ingest_app", tenant) as app:
        assert all(count(app, t) >= 1 for t in set(SEEDS) | {AUDIT_TABLE})
    with session("ingest_app", other) as app:
        assert {t: count(app, t) for t in set(SEEDS) | {AUDIT_TABLE}} == dict.fromkeys(
            set(SEEDS) | {AUDIT_TABLE}, 0
        )


@pytest.mark.parametrize("setting", [None, ""])
def test_no_tenant_set_sees_nothing(tenant: TenantId, setting: str | None) -> None:
    seed_every_table(tenant)
    for role in ("ingest_app", "ingest_owner"):
        with session(role, setting) as connection:
            for table in set(SEEDS) | {AUDIT_TABLE}:
                assert count(connection, table) == 0, (role, table)
    for table, values in SEEDS.items():
        row = {"tenant_id": tenant, "legal_entity": "IN01", "valid_from": T0, **values}
        with (
            pytest.raises(psycopg.errors.InsufficientPrivilege),
            session("ingest_app", setting) as app,
        ):
            insert(app, table, row)


def test_a_tenant_cannot_write_rows_for_another(tenant: TenantId) -> None:
    values = SEEDS["ingest.source"]
    row = {"tenant_id": "someone-else", "legal_entity": "*", "valid_from": T0, **values}
    with (
        pytest.raises(psycopg.errors.InsufficientPrivilege),
        session("ingest_app", tenant) as app,
    ):
        insert(app, "ingest.source", row)


def test_system_time_is_stamped_by_the_database(tenant: TenantId) -> None:
    row = {
        "tenant_id": tenant,
        "legal_entity": "*",
        "valid_from": T0,
        "system_from": datetime(2000, 1, 1, tzinfo=UTC),
        **SEEDS["ingest.source"],
    }
    before = SystemClock().now()
    with session("ingest_app", tenant) as app:
        insert(app, "ingest.source", row)
        stored = app.execute("SELECT system_from FROM ingest.source").fetchone()
    assert stored is not None
    assert stored[0] > before - timedelta(minutes=5)


# ------------------------------------------------------------------------------ run states


def drive(metadata: MetadataStore, run: RunKey, states: Sequence[RunState]) -> None:
    for seq, state in enumerate(states, start=1):
        metadata.append_event(run, seq, state, valid_from=T0)


def outcome(metadata: MetadataStore, run: RunKey, seq: int, state: RunState) -> ReasonCode | None:
    """None when the event was recorded, otherwise why it was not."""
    try:
        metadata.append_event(run, seq, state, valid_from=T0)
    except IngestError as error:
        return error.code
    return None


def refused(metadata: MetadataStore, run: RunKey, seq: int, state: RunState) -> ReasonCode:
    code = outcome(metadata, run, seq, state)
    assert code is not None
    return code


def test_illegal_transition_is_rejected_by_the_database(tenant: TenantId) -> None:
    metadata = store(tenant)
    run = new_run(tenant)
    illegal = ReasonCode.ILLEGAL_TRANSITION
    assert refused(metadata, run, 1, RunState.PINNED) is illegal  # must start DETECTED
    assert refused(metadata, run, 2, RunState.PINNED) is illegal  # nothing before it
    drive(metadata, run, [RunState.DETECTED, RunState.PINNED])
    assert refused(metadata, run, 3, RunState.LANDED) is illegal
    assert refused(metadata, run, 4, RunState.EXTRACTING) is illegal  # a gap
    other_entity = RunKey(legal_entity=LegalEntity("US01"), run_id=run.run_id)
    assert refused(metadata, other_entity, 3, RunState.EXTRACTING) is illegal


def test_every_pair_of_states_is_judged_as_the_python_table_says(tenant: TenantId) -> None:
    """The trigger itself, not just the table it reads: one run per (from, to) pair."""
    path = {
        RunState.DETECTED: [RunState.DETECTED],
        RunState.PINNED: [RunState.DETECTED, RunState.PINNED],
    }
    chain = [
        RunState.DETECTED,
        RunState.PINNED,
        RunState.EXTRACTING,
        RunState.LANDED,
        RunState.DECODED,
        RunState.PROVED,
    ]
    for index in range(2, len(chain)):
        path[chain[index]] = chain[: index + 1]
    path[RunState.HELD] = [*chain, RunState.HELD]
    path[RunState.SEALED] = [*chain, RunState.SEALED]
    path[RunState.PUBLISHED] = [*chain, RunState.SEALED, RunState.PUBLISHED]
    path[RunState.ABANDONED] = [RunState.DETECTED, RunState.ABANDONED]
    path[RunState.FAILED] = [RunState.DETECTED, RunState.PINNED, RunState.FAILED]
    assert set(path) == set(RunState)

    metadata = store(tenant)
    for before, states in path.items():
        for after in RunState:
            run = new_run(tenant)
            drive(metadata, run, states)
            legal = after in LEGAL_TRANSITIONS[before]
            if before is RunState.FAILED:
                legal = after in (RunState.PINNED, RunState.ABANDONED)
            expected = None if legal else ReasonCode.ILLEGAL_TRANSITION
            assert outcome(metadata, run, len(states) + 1, after) is expected, (before, after)


def test_a_failed_run_resumes_only_where_it_stopped(tenant: TenantId) -> None:
    metadata = store(tenant)
    run = new_run(tenant)
    drive(metadata, run, [RunState.DETECTED, RunState.PINNED, RunState.EXTRACTING])
    metadata.append_event(run, 4, RunState.FAILED, valid_from=T0)
    for elsewhere in (RunState.DETECTED, RunState.PINNED, RunState.LANDED, RunState.HELD):
        assert refused(metadata, run, 5, elsewhere) is ReasonCode.ILLEGAL_TRANSITION
    metadata.append_event(run, 5, RunState.EXTRACTING, valid_from=T0)
    metadata.append_event(run, 6, RunState.FAILED, valid_from=T0)
    metadata.append_event(run, 7, RunState.ABANDONED, valid_from=T0)


def test_two_writers_cannot_both_append_the_same_sequence(tenant: TenantId) -> None:
    run = new_run(tenant)
    store(tenant).append_event(run, 1, RunState.DETECTED, valid_from=T0)
    barrier = threading.Barrier(2)

    def write(state: RunState) -> ReasonCode | None:
        metadata = store(tenant)
        barrier.wait(timeout=30)
        return outcome(metadata, run, 2, state)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(write, [RunState.PINNED, RunState.FAILED]))
    assert sorted(results, key=str) == [None, ReasonCode.SEQUENCE_TAKEN]


def test_python_and_sql_transition_tables_agree() -> None:
    with session("ingest_app") as app:
        rows = app.execute("SELECT from_state, to_state FROM ingest.legal_transition").fetchall()
    in_python = {(str(a), str(b)) for a, after in LEGAL_TRANSITIONS.items() for b in after}
    assert set(rows) - in_python == set()
    assert in_python - set(rows) == set()
    assert len(rows) == len(in_python)


def test_as_of_system_returns_the_earlier_state(tenant: TenantId) -> None:
    metadata = store(tenant)
    run = new_run(tenant)
    clock = SystemClock()

    def now_in_database() -> datetime:
        with session("ingest_app") as app:
            row = app.execute("SELECT clock_timestamp()").fetchone()
        assert row is not None
        stamp: datetime = row[0]
        return stamp

    def everyone(as_of_system: datetime) -> list[tuple[object, ...]]:
        with session("ingest_app", tenant) as app:
            return app.execute(
                "SELECT * FROM ingest.run_current(%s, %s)", (later, as_of_system)
            ).fetchall()

    later = clock.now() + timedelta(hours=1)
    nothing_yet = now_in_database()
    metadata.append_event(run, 1, RunState.DETECTED, valid_from=T0)
    after_first = now_in_database()
    then = metadata.current_run(run, as_of_valid=later, as_of_system=after_first)
    all_then = everyone(after_first)
    metadata.append_event(run, 2, RunState.PINNED, valid_from=T0 + timedelta(hours=1))
    assert metadata.current_run(run, as_of_valid=later, as_of_system=after_first) == then
    assert everyone(after_first) == all_then
    assert all_then[0][-1] is None

    assert metadata.current_run(run, as_of_valid=later, as_of_system=nothing_yet) is None
    first = metadata.current_run(run, as_of_valid=later, as_of_system=after_first)
    second = metadata.current_run(run, as_of_valid=later, as_of_system=later)
    assert first is not None
    assert second is not None
    assert (first.seq, first.state) == (1, RunState.DETECTED)
    assert (second.seq, second.state) == (2, RunState.PINNED)
    assert first.system_to is None  # nothing had replaced it yet
    assert second.system_to is None
    assert second.run == run
    # The valid-time axis, on its own.
    early = metadata.current_run(run, as_of_valid=T0, as_of_system=later)
    assert early is not None
    assert early.state is RunState.DETECTED
    assert early.system_to == second.system_from  # known by then to have been replaced
    before = T0 - timedelta(seconds=1)
    assert metadata.current_run(run, as_of_valid=before, as_of_system=later) is None


def test_run_current_hides_other_tenants(tenant: TenantId) -> None:
    run = new_run(tenant)
    store(tenant).append_event(run, 1, RunState.DETECTED, valid_from=T0)
    later = SystemClock().now() + timedelta(hours=1)
    other = store(TenantId(f"t-{uuid7().hex}"))
    assert other.current_run(run, as_of_valid=later, as_of_system=later) is None


@pytest.mark.parametrize("naive", ["valid_from", "as_of_valid", "as_of_system"])
def test_a_time_without_a_zone_is_refused(tenant: TenantId, naive: str) -> None:
    metadata = store(tenant)
    bad = datetime(2026, 11, 30, 18, 30)  # noqa: DTZ001 (the refused input)
    times = {"valid_from": T0, "as_of_valid": T0, "as_of_system": T0, naive: bad}
    valid_from = times.pop("valid_from")
    call = (
        partial(metadata.append_event, new_run(tenant), 1, RunState.DETECTED, valid_from=valid_from)
        if naive == "valid_from"
        else partial(metadata.current_run, new_run(tenant), **times)
    )
    with pytest.raises(IngestError) as caught:
        call()
    assert caught.value.code is ReasonCode.TIMESTAMP_NOT_AWARE


# ------------------------------------------------------------------------------ chunks


def record(metadata: MetadataStore, chunk_key: bytes) -> bool:
    return metadata.record_chunk(
        legal_entity=ENTITY,
        chunk_key=chunk_key,
        batch_key=b"\x01" * 32,
        partition=0,
        content_sha256=b"\x02" * 32,
        record_count=3,
        byte_count=120,
        valid_from=T0,
    )


def test_record_chunk_says_whether_the_chunk_was_new(tenant: TenantId) -> None:
    metadata = store(tenant)
    assert record(metadata, b"\x07" * 32) is True
    assert record(metadata, b"\x07" * 32) is False
    assert record(metadata, b"\x08" * 32) is True
    with session("ingest_app", tenant) as app:
        assert count(app, "ingest.chunk") == 2


def test_a_database_error_carries_no_value(tenant: TenantId) -> None:
    with pytest.raises(IngestError) as caught:
        record(store(tenant), b"short")
    assert caught.value.code is ReasonCode.METADATA_STORE_FAILED
    assert caught.value.ids == {"sqlstate": "23514"}
    assert caught.value.__suppress_context__


def test_an_unreachable_database_is_reported_without_the_dsn(tenant: TenantId) -> None:
    broken = SecretStr("host=127.0.0.1 port=1 user=ingest_app password=sentinel dbname=x")
    with pytest.raises(IngestError) as caught:
        MetadataStore(broken, tenant).chain_is_intact()
    assert caught.value.code is ReasonCode.METADATA_STORE_FAILED
    assert "sentinel" not in str(caught.value)
    assert "sentinel" not in repr(broken)


def test_an_unsafe_tenant_is_refused() -> None:
    with pytest.raises(IngestError) as caught:
        MetadataStore(dsn("ingest_app"), TenantId("a'b"))
    assert caught.value.code is ReasonCode.IDENTIFIER_UNSAFE


# ------------------------------------------------------------------------------ audit chain


def key_of(payload: Mapping[str, object]) -> bytes:
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).digest()


def append(metadata: MetadataStore, payload: Mapping[str, str | int], kind: str = "blob") -> str:
    return metadata.append_audit(kind, payload, event_key=key_of(payload))


def chain(tenant: TenantId) -> list[tuple[int, str, bytes, str, str, str]]:
    with session("ingest_app", tenant) as app:
        return app.execute(
            "SELECT seq, kind, payload, created_at_iso, prev_hash, row_hash"
            " FROM audit.audit_hash_chain ORDER BY seq"
        ).fetchall()


def test_append_audit_follows_the_hash_formula(tenant: TenantId) -> None:
    metadata = store(tenant)
    assert metadata.chain_is_intact()  # empty
    payloads = [{"t": "lp/audit/blob/1", "n": n, "who": "é"} for n in (1, 2)]
    hashes = [append(metadata, payload) for payload in payloads]

    rows = chain(tenant)
    previous = ZEROS
    for number, (seq, kind, payload, created, prev, row_hash) in enumerate(rows, start=1):
        assert (seq, kind, prev) == (number, "blob", previous)
        assert payload == canonical_bytes(payloads[number - 1])
        expected = hashlib.sha256(previous.encode() + payload + created.encode()).hexdigest()
        assert row_hash == expected == hashes[number - 1]
        assert datetime.strptime(created, "%Y-%m-%dT%H:%M:%S.%f%z").year >= 2026
        assert len(created) == 27
        previous = row_hash
    assert metadata.chain_is_intact()


def test_audit_chain_does_not_fork(tenant: TenantId) -> None:
    def append_many(worker: int) -> None:
        metadata = store(tenant)
        for n in range(25):
            append(metadata, {"t": "lp/audit/blob/1", "worker": worker, "n": n})

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(append_many, range(8)))
    rows = chain(tenant)
    assert [row[0] for row in rows] == list(range(1, 201))
    assert len({row[4] for row in rows}) == 200  # no two rows share a predecessor
    assert store(tenant).chain_is_intact()


def edit_as_owner(tenant: TenantId, assignment: str, value: object) -> None:
    """A DBA's edit of row 2: the trigger has to be switched off first."""
    with session("ingest_owner", tenant) as owner:
        owner.execute("ALTER TABLE audit.audit_hash_chain DISABLE TRIGGER refuse_row_change")
        if assignment == "delete":
            owner.execute("DELETE FROM audit.audit_hash_chain WHERE seq = 2")
        else:
            owner.execute(
                sql.SQL("UPDATE audit.audit_hash_chain SET {} = %s WHERE seq = 2").format(
                    sql.Identifier(assignment)
                ),
                (value,),
            )
        owner.execute("ALTER TABLE audit.audit_hash_chain ENABLE TRIGGER refuse_row_change")


@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("payload", canonical_bytes({"t": "lp/audit/blob/1", "n": 99})),
        ("payload", b'{"n": 2, "t": "lp/audit/blob/1"}'),
        ("payload", b"not json"),
        ("payload", b'{"n":2.5,"t":"lp/audit/blob/1"}'),
        ("payload", b'["lp/audit/blob/1"]'),
        ("kind", "manifest"),
        ("created_at_iso", "2026-01-01T00:00:00.000000Z"),
        ("prev_hash", "f" * 64),
        ("row_hash", "f" * 64),
        ("seq", 9),
        ("delete", None),
    ],
)
def test_audit_chain_detects_an_edited_row(tenant: TenantId, column: str, value: object) -> None:
    metadata = store(tenant)
    for n in (1, 2, 3):
        append(metadata, {"t": "lp/audit/blob/1", "n": n})
    assert metadata.chain_is_intact()
    edit_as_owner(tenant, column, value)
    assert metadata.chain_is_intact() is False


@pytest.mark.parametrize(
    "payload",
    [
        b'{"t": "lp/audit/blob/1"}',
        b'{"n":2.5,"t":"lp/audit/blob/1"}',
        b'{"n":9007199254740992,"t":"lp/audit/blob/1"}',
    ],
    ids=["spaced", "float", "unsafe-integer"],
)
def test_a_noncanonical_payload_breaks_the_chain_even_when_the_hashes_fit(
    tenant: TenantId, payload: bytes
) -> None:
    with session("ingest_app", tenant) as app:
        app.execute("SELECT audit.append('blob', %s, %s)", (payload, HEX))
    assert store(tenant).chain_is_intact() is False


@pytest.mark.parametrize(
    ("kind", "payload"),
    [
        ("blob", b"not json"),
        ("blob", b"\xff"),
        ("blob", b"{}"),
        ("blob", b'["lp/audit/blob/1"]'),
        ("blob", b'{"t":"lp/audit/manifest/1"}'),
        ("blob", b'{"t":"lp/other/blob/1"}'),
        ("blob", b'{"t":"lp/audit/blob"}'),
        ("blob", b'{"t":"lp/audit/blob/1/x"}'),
        ("a/b", b'{"t":"lp/audit/a/b/1"}'),
    ],
)
def test_the_database_refuses_a_bad_audit_payload(
    tenant: TenantId, kind: str, payload: bytes
) -> None:
    with (
        pytest.raises(psycopg.DatabaseError) as caught,
        session("ingest_app", tenant) as app,
    ):
        app.execute("SELECT audit.append(%s, %s, %s)", (kind, payload, HEX))
    assert caught.value.sqlstate == "LP003"
    assert chain(tenant) == []


@pytest.mark.parametrize("setting", [None, ""])
def test_audit_append_needs_a_tenant(setting: str | None) -> None:
    with (
        pytest.raises(psycopg.DatabaseError) as caught,
        session("ingest_app", setting) as app,
    ):
        app.execute("SELECT audit.append('blob', %s, %s)", (b'{"t":"lp/audit/blob/1"}', HEX))
    assert caught.value.sqlstate == "LP004"


def test_append_audit_reports_a_refusal_by_reason_code(tenant: TenantId) -> None:
    with pytest.raises(IngestError) as caught:
        append(store(tenant), {"t": "lp/audit/manifest/1", "secret": "sentinel"})
    assert caught.value.code is ReasonCode.AUDIT_PAYLOAD_REFUSED
    assert "sentinel" not in str(caught.value)
    assert json.dumps(chain(tenant)) == "[]"


def test_security_definer_functions_have_a_fixed_search_path() -> None:
    with session("ingest_owner") as owner:
        rows = owner.execute(
            "SELECT n.nspname || '.' || p.proname, p.proconfig, pg_get_userbyid(p.proowner)"
            " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
            " WHERE n.nspname IN ('ingest', 'audit') AND p.prosecdef"
        ).fetchall()
    assert rows == [("audit.append", ["search_path=pg_catalog, audit, pg_temp"], "ingest_owner")]


# ------------------------------------------------------------------------------ migrations


def migration_copy(tmp_path: Path) -> Path:
    directory = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS, directory)
    return directory


def applied() -> list[tuple[str, str]]:
    with session("ingest_app") as app:
        return app.execute(
            "SELECT name, sha256 FROM ingest.schema_migration ORDER BY name"
        ).fetchall()


def test_migrate_records_each_file_and_skips_it_next_time() -> None:
    files = sorted(MIGRATIONS.glob("*.sql"))
    assert applied() == [(f.name, hashlib.sha256(f.read_bytes()).hexdigest()) for f in files]
    assert migrate(dsn("ingest_owner")) == ()


def test_migrate_refuses_an_applied_file_that_changed(tmp_path: Path) -> None:
    directory = migration_copy(tmp_path)
    path = directory / "0001_ingest.sql"
    path.write_bytes(path.read_bytes() + b"-- edited\n")
    with pytest.raises(IngestError) as caught:
        migrate(dsn("ingest_owner"), directory=directory)
    assert caught.value.code is ReasonCode.MIGRATION_CHANGED
    assert caught.value.ids == {"migration": "0001_ingest.sql"}


def test_a_failing_migration_leaves_nothing_behind(tmp_path: Path) -> None:
    directory = migration_copy(tmp_path)
    (directory / "9999_broken.sql").write_text(
        "CREATE TABLE ingest.half_done (x int);\nSELECT 1 FROM ingest.no_such_table;\n",
        encoding="utf-8",
    )
    before = applied()
    with pytest.raises(IngestError) as caught:
        migrate(dsn("ingest_owner"), directory=directory)
    assert caught.value.code is ReasonCode.MIGRATION_FAILED
    assert caught.value.ids == {"migration": "9999_broken.sql", "sqlstate": "42P01"}
    assert applied() == before
    assert "ingest.half_done" not in tables()


def test_migrate_reports_an_unreachable_database_by_reason_code() -> None:
    broken = SecretStr("host=127.0.0.1 port=1 user=ingest_owner password=sentinel dbname=x")
    with pytest.raises(IngestError) as caught:
        migrate(broken)
    assert caught.value.code is ReasonCode.MIGRATION_FAILED
    assert "sentinel" not in str(caught.value)


def test_the_migrate_command_covers_both_local_databases(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Both names point at the test database: a test never migrates the application's one.
    monkeypatch.chdir(ROOT)
    monkeypatch.setattr(migrate_cli, "DATABASE", TEST_DATABASE)
    assert migrate_cli.main() == 0
    assert capsys.readouterr().out == f"{TEST_DATABASE}: applied 0 migration(s)\n" * 2


@pytest.mark.parametrize(
    ("content", "role"),
    [(None, "ingest_app"), ("INGEST_APP_PASSWORD=\n", "ingest_app"), ("A=b\n", "postgres")],
    ids=["no-file", "empty-password", "unknown-role"],
)
def test_settings_refuse_a_file_without_the_password(
    tmp_path: Path, content: str | None, role: str
) -> None:
    path = tmp_path / ".env"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    with pytest.raises(IngestError) as caught:
        database_dsn(role=role, database=TEST_DATABASE, env_file=path)
    assert caught.value.code is ReasonCode.ENV_FILE_INVALID


def test_settings_take_the_port_override_and_hide_the_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / ".env"
    path.write_text("# c\nINGEST_APP_PASSWORD=sentinel\nLP_POSTGRES_PORT=6001\n", encoding="utf-8")
    monkeypatch.delenv("LP_POSTGRES_PORT", raising=False)
    built = database_dsn(role="ingest_app", database=TEST_DATABASE, env_file=path)
    assert "port=6001" in built.get_secret_value()
    assert "connect_timeout=10" in built.get_secret_value()
    assert "sentinel" not in f"{built!r} {built}"
    monkeypatch.setenv("LP_POSTGRES_PORT", "6002")
    built = database_dsn(role="ingest_app", database=TEST_DATABASE, env_file=path)
    assert "port=6002" in built.get_secret_value()


# ------------------------------------------------------------------------------ exact amounts


def insert_total(tenant: TenantId, unscaled: Decimal | int) -> None:
    """A control total under a fresh run and batch."""
    run = new_run(tenant)
    common = {"tenant_id": tenant, "legal_entity": ENTITY, "valid_from": T0}
    with session("ingest_app", tenant) as app:
        insert(app, "ingest.batch", {**common, **SEEDS["ingest.batch"], "run_id": run.run_id})
        total = {**SEEDS["ingest.control_total"], "run_id": run.run_id, "unscaled": unscaled}
        insert(app, "ingest.control_total", {**common, **total})


@pytest.mark.parametrize("amount", [0, -110, 10**38 - 1, -(10**38 - 1)])
def test_a_whole_amount_of_38_digits_is_stored_exactly(tenant: TenantId, amount: int) -> None:
    insert_total(tenant, Decimal(amount))
    with session("ingest_app", tenant) as app:
        stored = app.execute("SELECT unscaled FROM ingest.control_total").fetchall()
    assert stored == [(Decimal(amount),)]


@pytest.mark.parametrize(
    "amount",
    ["110.5", "-0.4", "1E+38", "-1E+38", "NaN", "Infinity"],
)
def test_an_amount_that_would_need_rounding_is_refused(tenant: TenantId, amount: str) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_total(tenant, Decimal(amount))


def test_no_numeric_column_carries_a_rounding_type_modifier() -> None:
    with session("ingest_owner") as owner:
        rows = owner.execute(
            "SELECT n.nspname || '.' || c.relname || '.' || a.attname, t.typname,"
            " a.atttypmod, t.typtypmod FROM pg_attribute a"
            " JOIN pg_class c ON c.oid = a.attrelid"
            " JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_type t ON t.oid = a.atttypid"
            " WHERE n.nspname IN ('ingest', 'audit') AND c.relkind = 'r' AND a.attnum > 0"
            " AND COALESCE(NULLIF(t.typbasetype, 0), t.oid) = 'numeric'::regtype"
        ).fetchall()
    assert rows == [("ingest.control_total.unscaled", "unscaled_amount", -1, -1)]


# ------------------------------------------------------------------------------ idempotent audit


def test_a_retried_audit_append_adds_nothing(tenant: TenantId) -> None:
    metadata = store(tenant)
    payload: dict[str, str | int] = {"t": "lp/audit/blob/1", "n": 1}
    first = append(metadata, payload)
    append(metadata, {"t": "lp/audit/blob/1", "n": 2})
    assert append(metadata, payload) == first
    assert len(chain(tenant)) == 2
    assert metadata.chain_is_intact()


def test_an_event_key_reused_for_another_payload_is_refused(tenant: TenantId) -> None:
    metadata = store(tenant)
    metadata.append_audit("blob", {"t": "lp/audit/blob/1", "n": 1}, event_key=b"\x05" * 32)
    others: list[tuple[str, dict[str, str | int]]] = [
        ("blob", {"t": "lp/audit/blob/1", "n": 2}),
        ("manifest", {"t": "lp/audit/manifest/1", "n": 1}),
    ]
    for kind, payload in others:
        with pytest.raises(IngestError) as caught:
            metadata.append_audit(kind, payload, event_key=b"\x05" * 32)
        assert caught.value.code is ReasonCode.AUDIT_KEY_CONFLICT
    assert len(chain(tenant)) == 1


def test_racing_retries_add_one_row(tenant: TenantId) -> None:
    barrier = threading.Barrier(8)

    def retry(_: int) -> str:
        metadata = store(tenant)
        barrier.wait(timeout=30)
        return append(metadata, {"t": "lp/audit/blob/1"})

    with ThreadPoolExecutor(max_workers=8) as pool:
        hashes = set(pool.map(retry, range(8)))
    assert len(hashes) == 1
    assert len(chain(tenant)) == 1


def test_an_event_key_belongs_to_one_tenant(tenant: TenantId) -> None:
    other = TenantId(f"t-{uuid7().hex}")
    payload: dict[str, str | int] = {"t": "lp/audit/blob/1"}
    append(store(tenant), payload)
    append(store(other), payload)
    assert len(chain(tenant)) == 1
    assert len(chain(other)) == 1


def test_an_event_key_that_is_not_a_digest_is_refused(tenant: TenantId) -> None:
    with pytest.raises(IngestError) as caught:
        store(tenant).append_audit("blob", {"t": "lp/audit/blob/1"}, event_key=b"short")
    assert caught.value.code is ReasonCode.AUDIT_PAYLOAD_REFUSED
    assert chain(tenant) == []


# ------------------------------------------------------------------------------ referential links


CHILDREN = [
    "ingest.run",
    "ingest.run_event",
    "ingest.batch",
    "ingest.control_total",
    "ingest.completeness_verdict",
    "ingest.snapshot",
    "ingest.quarantine_item",
]


def row_of(table: str, tenant: TenantId, **changes: object) -> dict[str, object]:
    common = {"tenant_id": tenant, "legal_entity": "IN01", "valid_from": T0}
    return {**common, **SEEDS[table], **changes}


@pytest.mark.parametrize("table", CHILDREN)
def test_a_row_without_its_parent_is_refused(tenant: TenantId, table: str) -> None:
    with (
        pytest.raises(psycopg.errors.ForeignKeyViolation),
        session("ingest_app", tenant) as app,
    ):
        insert(app, table, row_of(table, tenant))


@pytest.mark.parametrize("table", CHILDREN[1:])
def test_a_parent_of_another_tenant_or_entity_does_not_count(tenant: TenantId, table: str) -> None:
    seed_every_table(tenant)
    other = TenantId(f"t-{uuid7().hex}")
    # Keys that no seeded row holds, so that only the parent link can refuse the row.
    fresh: dict[str, object] = {}
    if table == "ingest.run_event":
        fresh["run_id"] = new_run(tenant).run_id  # a run with no event yet
    if table == "ingest.batch":
        fresh["object_name"] = "other"
    if table == "ingest.snapshot":  # 0003: one snapshot per run, per manifest, per predecessor
        fresh.update(run_id=new_run(tenant).run_id, manifest_sha256="ef" * 32)
        fresh["prev_manifest_sha256"] = "12" * 32
    for writer, changes in ((other, {}), (tenant, {"legal_entity": "US01"})):
        with (
            pytest.raises(psycopg.errors.ForeignKeyViolation),
            session("ingest_app", writer) as app,
        ):
            insert(app, table, row_of(table, writer, **fresh, **changes))


def test_a_snapshot_cannot_name_another_epoch_than_its_run(tenant: TenantId) -> None:
    seed_every_table(tenant)
    fresh = {  # 0003: keys no seeded snapshot holds, so only the epoch link can refuse it
        "run_id": new_run(tenant).run_id,
        "manifest_sha256": "ef" * 32,
        "prev_manifest_sha256": "12" * 32,
    }
    row = row_of("ingest.snapshot", tenant, period="2026-12", **fresh)
    with (
        pytest.raises(psycopg.errors.ForeignKeyViolation),
        session("ingest_app", tenant) as app,
    ):
        insert(app, "ingest.snapshot", row)


def test_an_event_for_an_unknown_run_is_refused_by_reason_code(tenant: TenantId) -> None:
    run = RunKey(legal_entity=ENTITY, run_id=str(uuid7()))
    code = refused(store(tenant), run, 1, RunState.DETECTED)
    assert code is ReasonCode.PARENT_ROW_MISSING


# ------------------------------------------------------------------------------ run_version


def test_run_version_looks_only_at_its_run(tenant: TenantId) -> None:
    metadata = store(tenant)
    wanted, other = new_run(tenant), new_run(tenant)
    drive(metadata, wanted, [RunState.DETECTED])
    drive(metadata, other, [RunState.DETECTED, RunState.PINNED])
    later = SystemClock().now() + timedelta(hours=1)
    with session("ingest_app", tenant) as app:
        rows = app.execute(
            "SELECT legal_entity, seq, state FROM ingest.run_version(%s, %s, %s)",
            (wanted.run_id, later, later),
        ).fetchall()
        app.execute("SELECT set_config('enable_seqscan', 'off', true)")
        plan = app.execute(
            "EXPLAIN SELECT * FROM ingest.run_version(%s, %s, %s)", (wanted.run_id, later, later)
        ).fetchall()
    assert rows == [("IN01", 1, "DETECTED")]
    # The run is part of the index lookup, not a filter over the tenant's whole history.
    conditions = [line for (line,) in plan if "Index Cond" in line]
    assert any("run_id" in line for line in conditions), plan


# ------------------------------------------------------------------------------ chunk conflicts


@pytest.mark.parametrize(
    "changes",
    [
        {"legal_entity": "US01"},
        {"batch_key": b"\x09" * 32},
        {"partition": 1},
        {"content_sha256": b"\x09" * 32},
        {"record_count": 4},
        {"byte_count": 121},
    ],
    ids=lambda changes: next(iter(changes)),
)
def test_a_stored_chunk_that_differs_is_not_reported_as_recorded(
    tenant: TenantId, changes: dict[str, object]
) -> None:
    metadata = store(tenant)
    chunk: dict[str, object] = {
        "legal_entity": ENTITY,
        "chunk_key": b"\x07" * 32,
        "batch_key": b"\x01" * 32,
        "partition": 0,
        "content_sha256": b"\x02" * 32,
        "record_count": 3,
        "byte_count": 120,
        "valid_from": T0,
    }
    assert metadata.record_chunk(**chunk) is True  # type: ignore[arg-type]
    # A retry at a later time is the same chunk.
    again = {**chunk, "valid_from": T0 + timedelta(hours=1)}
    assert metadata.record_chunk(**again) is False  # type: ignore[arg-type]
    with pytest.raises(IngestError) as caught:
        metadata.record_chunk(**{**chunk, **changes})  # type: ignore[arg-type]
    assert caught.value.code is ReasonCode.CHUNK_CONFLICT


# ------------------------------------------------------------------------------ stamp triggers


def test_every_table_with_system_time_stamps_it() -> None:
    with session("ingest_owner") as owner:
        timed = owner.execute(
            "SELECT table_schema || '.' || table_name FROM information_schema.columns"
            " WHERE table_schema IN ('ingest', 'audit') AND column_name = 'system_from' ORDER BY 1"
        ).fetchall()
        stamped = owner.execute(
            "SELECT n.nspname || '.' || c.relname FROM pg_trigger t"
            " JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace"
            " WHERE t.tgname = 'stamp_system_from' AND t.tgenabled = 'O' ORDER BY 1"
        ).fetchall()
    assert timed == stamped
    assert {name for (name,) in timed} == set(tables()) - GLOBAL_TABLES


# ------------------------------------------------------------------------------ migration history


@pytest.mark.parametrize(
    ("change", "code", "name"),
    [
        ("remove", ReasonCode.MIGRATION_MISSING, "0001_ingest.sql"),
        ("insert-before", ReasonCode.MIGRATION_OUT_OF_ORDER, "0000_early.sql"),
    ],
)
def test_migrate_refuses_a_history_that_does_not_match(
    tmp_path: Path, change: str, code: ReasonCode, name: str
) -> None:
    directory = migration_copy(tmp_path)
    if change == "remove":
        (directory / "0001_ingest.sql").unlink()
    else:
        (directory / name).write_text("CREATE TABLE ingest.early (x int);\n", encoding="utf-8")
    (directory / "9999_next.sql").write_text("CREATE TABLE ingest.next (x int);\n", "utf-8")
    before = applied()
    with pytest.raises(IngestError) as caught:
        migrate(dsn("ingest_owner"), directory=directory)
    assert caught.value.code is code
    assert caught.value.ids == {"migration": name}
    assert applied() == before
    assert not {"ingest.early", "ingest.next"} & set(tables())
