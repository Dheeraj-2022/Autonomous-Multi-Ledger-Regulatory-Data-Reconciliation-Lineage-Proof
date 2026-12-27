"""Parts of the PostgreSQL connector that need no server: the cut's identity and the framing.

A cut's value goes into ``batch_key``, and so into the object paths and the salts.
"""

from __future__ import annotations

from functools import partial

import pytest
from pydantic import SecretStr

from ledgerproof.ingestion.connector import base
from ledgerproof.ingestion.connectors import postgresql
from ledgerproof.ingestion.contract.model import ContractField, SourceContract
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.proof.commit import BatchScope, batch_key
from ledgerproof.ingestion.states import CutStrength
from ledgerproof.ingestion.store.objects import chunk_object_key
from ledgerproof.ingestion.types import ObjectName

SNAPSHOT = "00000003-0000001B-1"
HOLDERS = ("0" * 31 + "1", "0" * 31 + "2")


def cut(value: str, kind: str = "pg_snapshot") -> base.Cut:
    return base.Cut(kind=kind, value=value, strength=CutStrength.SNAPSHOT)


def scope(made: base.Cut) -> BatchScope:
    return BatchScope(
        tenant="t1",
        entity="E",
        source="sim_gl",
        ledger="L",
        object="journal_lines",
        period="2026-01",
        close_epoch=1,
        cut_kind=made.kind,
        cut_value=made.value,
    )


def test_one_snapshot_id_under_two_keepers_is_two_batches() -> None:
    first, second = (
        cut(postgresql.cut_value(SNAPSHOT, "7718813170996281381", holder)) for holder in HOLDERS
    )
    assert postgresql.parse_cut(first).snapshot == postgresql.parse_cut(second).snapshot
    assert batch_key(scope(first)) != batch_key(scope(second))
    assert chunk_object_key(scope(first), 0) != chunk_object_key(scope(second), 0)
    other_server = cut(postgresql.cut_value(SNAPSHOT, "1", HOLDERS[0]))
    assert batch_key(scope(first)) != batch_key(scope(other_server))


GOOD = f"{SNAPSHOT}@7718813170996281381:{HOLDERS[0]}"


@pytest.mark.parametrize(
    "made",
    [
        cut(SNAPSHOT),
        cut(f"{SNAPSHOT}@1"),
        cut(GOOD + " "),
        cut(GOOD + "\n"),
        cut(GOOD.replace("@", "@@")),
        cut(GOOD.replace("B-1", "b-1")),
        cut(f"1'; DROP TABLE x; --@1:{HOLDERS[0]}"),
        cut(f"{SNAPSHOT}@x:{HOLDERS[0]}"),
        cut(GOOD[:-1]),
        cut(GOOD, kind="other"),
    ],
)
def test_a_malformed_cut_is_refused_before_the_source_is_touched(made: base.Cut) -> None:
    contract = SourceContract(
        object="t",
        version=1,
        fields=(ContractField(name="k", type="text", nullable=False),),
        native_key=("k",),
    )
    # Nothing listens here: a refusal has to come before any connection.
    source = postgresql.PostgresConnector(
        postgresql.PostgresConfig(dsn=SecretStr("host=127.0.0.1 port=1"), objects=(contract,))
    )
    obj = ObjectName("t")
    for call in (
        partial(source.read_chunk, obj, made, None, 1),
        partial(source.control_totals, obj, made),
        partial(source.release_cut, made),
    ):
        with pytest.raises(IngestError) as caught:
            call()
        assert caught.value.code is ReasonCode.SOURCE_REQUEST_INVALID


def test_a_value_that_is_not_server_text_is_never_framed_as_null() -> None:
    assert postgresql.frame_columns((b"a", None, b"")) == (b"a", None, b"")
    for value in ("a", 1, memoryview(b"a")):
        with pytest.raises(IngestError) as caught:
            postgresql.frame_columns((b"a", value))
        assert caught.value.code is ReasonCode.SOURCE_FAILED
