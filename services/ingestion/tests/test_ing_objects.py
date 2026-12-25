"""The write-once landing zone against the stack's MinIO (`make up-L01`).

Everything goes into ``ledgerproof-l01-test`` under a prefix of its own, locked for at most a
day. Nothing is deleted: the delete attempts here are ones that must be refused.
"""

from __future__ import annotations

import hashlib
import os
import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

import boto3
import pytest
from botocore.client import BaseClient
from botocore.config import Config
from botocore.exceptions import ClientError
from pydantic import SecretStr

from ledgerproof.core.clock import SystemClock
from ledgerproof.core.uuid7 import UUIDv7Generator
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.proof.commit import BatchScope, batch_key
from ledgerproof.ingestion.store import objects
from ledgerproof.ingestion.store.crypto import chunk_aad, open_chunk
from ledgerproof.ingestion.store.kms import DevKms
from ledgerproof.ingestion.store.objects import (
    MAX_OBJECT_BYTES,
    PutOutcome,
    S3ObjectStore,
    chunk_object_key,
    land_chunk,
    new_wrapped_data_key,
)
from ledgerproof.ingestion.store.settings import S3Access, s3_access

pytestmark = pytest.mark.integration_l01

ENV_FILE = Path(__file__).resolve().parents[3] / "infra" / "compose" / ".env"
BUCKET = "ledgerproof-l01-test"
APP_USER = "lpi-app"
RUN = f"t-{UUIDv7Generator(SystemClock()).new().hex}"


def env(name: str) -> str:
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        key, separator, value = line.partition("=")
        if separator and key == name:
            return value
    raise LookupError(f"{name} is not in the stack's .env: run make up-L01")


def endpoint() -> str:
    return f"http://127.0.0.1:{os.environ.get('LP_MINIO_PORT') or '9000'}"


def client(user: str, secret_key: str) -> BaseClient:
    """A plain boto3 client: the stop-point tests use none of our code."""
    return boto3.client(
        "s3",
        endpoint_url=endpoint(),
        region_name="us-east-1",
        aws_access_key_id=user,
        aws_secret_access_key=env(secret_key),
        config=Config(
            connect_timeout=5,
            read_timeout=30,
            retries={"total_max_attempts": 2, "mode": "standard"},
            s3={"addressing_style": "path"},
        ),
    )


def app() -> BaseClient:
    return client(APP_USER, "LPI_S3_SECRET")


def root() -> BaseClient:
    return client(env("MINIO_ROOT_USER"), "MINIO_ROOT_PASSWORD")


def soon() -> datetime:
    return SystemClock().now() + timedelta(hours=1)


def put_locked(s3: BaseClient, key: str, body: bytes, **extra: str) -> str:
    answer = s3.put_object(
        Bucket=BUCKET,
        Key=key,
        Body=body,
        ObjectLockMode="GOVERNANCE",
        ObjectLockRetainUntilDate=soon(),
        **extra,
    )
    return str(answer["VersionId"])


def refusal(error: pytest.ExceptionInfo[ClientError]) -> tuple[int, str]:
    response = error.value.response
    return response["ResponseMetadata"]["HTTPStatusCode"], response["Error"]["Code"]


# -- the stop point: does MinIO behave like S3 --------------------------------------------


def test_second_put_same_key_refused() -> None:
    s3, key = app(), f"{RUN}/stop-point/conditional"
    version = put_locked(s3, key, b"first", IfNoneMatch="*")

    with pytest.raises(ClientError) as error:
        put_locked(s3, key, b"second", IfNoneMatch="*")

    assert refusal(error) == (412, "PreconditionFailed")
    assert s3.get_object(Bucket=BUCKET, Key=key)["Body"].read() == b"first"
    listed = s3.list_objects_v2(Bucket=BUCKET, Prefix=key)["Contents"]
    assert [entry["Key"] for entry in listed] == [key]
    assert s3.head_object(Bucket=BUCKET, Key=key)["VersionId"] == version


def test_minio_refuses_delete_of_a_locked_version() -> None:
    s3, key = app(), f"{RUN}/stop-point/locked"
    version = put_locked(s3, key, b"evidence")
    target = {"Bucket": BUCKET, "Key": key, "VersionId": version}
    # The lock itself: the root user may do anything, but not without asking to bypass it.
    held = root().get_object_retention(**target)["Retention"]
    assert held["Mode"] == "GOVERNANCE"

    with pytest.raises(ClientError) as as_root:
        root().delete_object(**target)
    with pytest.raises(ClientError) as as_app:
        s3.delete_object(**target)
    with pytest.raises(ClientError) as as_app_bypassing:
        s3.delete_object(**target, BypassGovernanceRetention=True)
    with pytest.raises(ClientError) as marker:
        s3.delete_object(Bucket=BUCKET, Key=key)

    assert refusal(as_root) == (400, "InvalidRequest")
    assert "WORM protected" in as_root.value.response["Error"]["Message"]
    assert refusal(as_app) == (403, "AccessDenied")
    assert refusal(as_app_bypassing) == (403, "AccessDenied")
    assert refusal(marker) == (403, "AccessDenied")
    assert s3.get_object(**target)["Body"].read() == b"evidence"


# -- land_chunk and put_once ------------------------------------------------------------


@pytest.fixture(scope="module")
def access() -> S3Access:
    return s3_access(ENV_FILE)


@pytest.fixture(scope="module")
def store(access: S3Access) -> S3ObjectStore:
    return S3ObjectStore(BUCKET, access)


@pytest.fixture(scope="module")
def kms() -> DevKms:
    return DevKms(bytes.fromhex(env("LPI_DEV_KMS_SEED")), environment="local")


@pytest.fixture
def scope() -> BatchScope:
    """A batch of its own for every test, so no test meets another's chunks."""
    return BatchScope(
        tenant=RUN,
        entity="IN01",
        source="sim-gl",
        ledger="GL",
        object=f"o-{UUIDv7Generator(SystemClock()).new().hex}",
        period="2026-11",
        close_epoch=1,
        cut_kind="snapshot",
        cut_value="cut-1",
    )


def read_back(store: S3ObjectStore, key: str) -> bytes:
    """The first version written at ``key``."""
    return store.get(key, versions(key)[-1])


def aad_of(scope: BatchScope, key: str, seq: int) -> bytes:
    return chunk_aad(key, batch_key(scope), seq)


def versions(key: str) -> list[str]:
    listed = root().list_object_versions(Bucket=BUCKET, Prefix=key)
    return [str(entry["VersionId"]) for entry in listed.get("Versions", [])]


def test_a_landed_chunk_is_sealed_and_locked(
    store: S3ObjectStore, kms: DevKms, scope: BatchScope
) -> None:
    wrapped, until, raw = new_wrapped_data_key(kms), soon(), b"ledger row 1"

    landed = land_chunk(store, kms, scope, 0, raw, wrapped_dek=wrapped, retain_until=until)

    assert landed.outcome is PutOutcome.CREATED
    assert landed.key == chunk_object_key(scope, 0)
    assert [landed.version_id] == versions(landed.key)
    assert landed.sha256 == hashlib.sha256(raw).hexdigest()
    stored = store.get(landed.key, landed.version_id)
    assert len(stored) == landed.ciphertext_length
    assert raw not in stored
    dek = kms.unwrap_key(wrapped)
    assert open_chunk(stored, dek, aad_of(scope, landed.key, 0)) == raw
    held = root().get_object_retention(Bucket=BUCKET, Key=landed.key)["Retention"]
    assert held["Mode"] == "GOVERNANCE"
    assert abs(held["RetainUntilDate"] - until) < timedelta(seconds=1)


def test_a_restarted_process_lands_and_opens_with_only_the_saved_wrapped_key(
    access: S3Access, kms: DevKms, scope: BatchScope
) -> None:
    """A crash after the first put: the wrapped key was saved before it, so nothing is lost."""
    saved, raw = new_wrapped_data_key(kms), b"ledger row 1"
    first = land_chunk(
        S3ObjectStore(BUCKET, access), kms, scope, 0, raw, wrapped_dek=saved, retain_until=soon()
    )

    restarted = DevKms(bytes.fromhex(env("LPI_DEV_KMS_SEED")), environment="local")
    store = S3ObjectStore(BUCKET, access)
    again = land_chunk(store, restarted, scope, 0, raw, wrapped_dek=saved, retain_until=soon())

    assert again.outcome is PutOutcome.EXISTS
    assert again.version_id == first.version_id
    stored = store.get(again.key, again.version_id)
    assert open_chunk(stored, restarted.unwrap_key(saved), aad_of(scope, again.key, 0)) == raw


def test_each_batch_key_is_new_and_only_returned_wrapped(kms: DevKms) -> None:
    first, second = new_wrapped_data_key(kms), new_wrapped_data_key(kms)

    assert first != second
    assert kms.wrap_key(kms.unwrap_key(first)) == first


def test_a_wrapped_key_the_kms_refuses_stores_nothing(
    store: S3ObjectStore, kms: DevKms, scope: BatchScope
) -> None:
    with pytest.raises(IngestError) as error:
        land_chunk(store, kms, scope, 0, b"row", wrapped_dek=bytes(40), retain_until=soon())

    assert error.value.code is ReasonCode.WRAPPED_KEY_REFUSED
    assert versions(chunk_object_key(scope, 0)) == []


def test_landing_twice_returns_exists_and_checks_content(
    store: S3ObjectStore, kms: DevKms, scope: BatchScope
) -> None:
    wrapped, raw = new_wrapped_data_key(kms), b"ledger row 1"
    first = land_chunk(store, kms, scope, 0, raw, wrapped_dek=wrapped, retain_until=soon())

    second = land_chunk(store, kms, scope, 0, raw, wrapped_dek=wrapped, retain_until=soon())

    assert second.outcome is PutOutcome.EXISTS
    assert (second.key, second.version_id, second.sha256) == (
        first.key,
        first.version_id,
        first.sha256,
    )
    assert second.ciphertext_length == first.ciphertext_length
    assert len(versions(first.key)) == 1


def test_same_position_with_different_bytes_is_cut_violated(
    store: S3ObjectStore, kms: DevKms, scope: BatchScope
) -> None:
    key_ = new_wrapped_data_key(kms)
    first = land_chunk(store, kms, scope, 3, b"amount 100", wrapped_dek=key_, retain_until=soon())
    stored = read_back(store, first.key)

    with pytest.raises(IngestError) as error:
        land_chunk(store, kms, scope, 3, b"amount 101", wrapped_dek=key_, retain_until=soon())

    assert error.value.code is ReasonCode.CUT_VIOLATED
    assert error.value.ids == {"object": scope.object, "seq": "3"}
    assert read_back(store, first.key) == stored
    assert len(versions(first.key)) == 1


def test_a_retry_with_another_data_key_is_unopenable_not_a_cut_violation(
    store: S3ObjectStore, kms: DevKms, scope: BatchScope
) -> None:
    first, other = new_wrapped_data_key(kms), new_wrapped_data_key(kms)
    land_chunk(store, kms, scope, 0, b"row", wrapped_dek=first, retain_until=soon())

    with pytest.raises(IngestError) as error:
        land_chunk(store, kms, scope, 0, b"row", wrapped_dek=other, retain_until=soon())

    assert error.value.code is ReasonCode.CHUNK_UNOPENABLE


def test_ciphertext_moved_to_another_path_does_not_open(
    store: S3ObjectStore, kms: DevKms, scope: BatchScope
) -> None:
    wrapped, raw = new_wrapped_data_key(kms), b"ledger row 1"
    landed = land_chunk(store, kms, scope, 0, raw, wrapped_dek=wrapped, retain_until=soon())
    elsewhere = chunk_object_key(scope, 1)
    moved = store.put_once(elsewhere, store.get(landed.key, landed.version_id), soon())
    assert moved.outcome is PutOutcome.CREATED

    # Under the path it now has, and when the pipeline lands that position.
    with pytest.raises(IngestError) as opened:
        open_chunk(
            store.get(elsewhere, moved.version_id),
            kms.unwrap_key(wrapped),
            aad_of(scope, elsewhere, 1),
        )
    with pytest.raises(IngestError) as landed_over:
        land_chunk(store, kms, scope, 1, raw, wrapped_dek=wrapped, retain_until=soon())

    assert opened.value.code is ReasonCode.CHUNK_UNOPENABLE
    assert landed_over.value.code is ReasonCode.CHUNK_UNOPENABLE


def test_a_later_plain_put_does_not_change_what_is_read(
    store: S3ObjectStore, kms: DevKms, scope: BatchScope
) -> None:
    """The server does not require ``If-None-Match``, so reads name the landed version."""
    wrapped, raw = new_wrapped_data_key(kms), b"ledger row 1"
    landed = land_chunk(store, kms, scope, 0, raw, wrapped_dek=wrapped, retain_until=soon())
    original = store.get(landed.key, landed.version_id)

    newer = put_locked(app(), landed.key, b"put over it, without If-None-Match")

    assert newer != landed.version_id
    assert app().get_object(Bucket=BUCKET, Key=landed.key)["Body"].read() != original
    assert store.get(landed.key, landed.version_id) == original
    again = land_chunk(store, kms, scope, 0, raw, wrapped_dek=wrapped, retain_until=soon())
    assert (again.outcome, again.version_id) == (PutOutcome.EXISTS, landed.version_id)


def test_put_once_keeps_the_first_object(store: S3ObjectStore) -> None:
    key = f"{RUN}/put-once"

    first = store.put_once(key, b"first", soon())
    second = store.put_once(key, b"second", soon())

    assert (first.outcome, second.outcome) == (PutOutcome.CREATED, PutOutcome.EXISTS)
    assert second.version_id == first.version_id
    assert store.get(key, first.version_id) == b"first"


def test_the_first_version_is_found_across_listing_pages(
    store: S3ObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(objects, "_LIST_PAGE", 1)
    key = f"{RUN}/paged"
    first = store.put_once(key, b"first", soon())
    for body in (b"second", b"third"):
        put_locked(app(), key, body)
    put_locked(app(), f"{key}-longer", b"another key with the same prefix")

    assert store.put_once(key, b"x", soon()) == objects.Stored(PutOutcome.EXISTS, first.version_id)


def test_known_gap_minio_lets_the_application_lift_a_lock_with_the_bypass_header(
    store: S3ObjectStore,
) -> None:
    """NOT the behaviour we want: the owner-accepted known gap R33, for local and CI only.

    ``lpi-app`` has no ``s3:BypassGovernanceRetention``, yet this MinIO lets it shorten or
    remove a governance lock. AWS documents that S3 refuses that; we have not tested it. It
    still cannot delete, but whoever may delete then needs no bypass. This test fails if
    MinIO ever starts refusing. See ADR-0010.
    """
    key = f"{RUN}/known-gap"
    store.put_once(key, b"evidence", soon())
    s3 = app()
    target = {"Bucket": BUCKET, "Key": key, "VersionId": versions(key)[0]}
    sooner = {"Mode": "GOVERNANCE", "RetainUntilDate": SystemClock().now() + timedelta(minutes=1)}

    with pytest.raises(ClientError) as without_header:
        s3.put_object_retention(**target, Retention=sooner)
    s3.put_object_retention(**target, Retention=sooner, BypassGovernanceRetention=True)
    held = root().get_object_retention(**target)["Retention"]
    s3.put_object_retention(**target, Retention={}, BypassGovernanceRetention=True)
    with pytest.raises(ClientError) as lifted:
        root().get_object_retention(**target)
    with pytest.raises(ClientError) as delete:
        s3.delete_object(**target, BypassGovernanceRetention=True)

    assert refusal(without_header) == (400, "InvalidRequest")
    assert held["RetainUntilDate"] < SystemClock().now() + timedelta(minutes=2)
    assert lifted.value.response["Error"]["Code"] == "NoSuchObjectLockConfiguration"
    assert refusal(delete) == (403, "AccessDenied")


# -- refusals and failures --------------------------------------------------------------


def test_more_versions_than_the_listing_bound_is_a_typed_failure(
    store: S3ObjectStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(objects, "_LIST_PAGE", 1)
    monkeypatch.setattr(objects, "_LIST_PAGES", 2)
    key = f"{RUN}/too-many"
    store.put_once(key, b"first", soon())
    for body in (b"second", b"third"):
        put_locked(app(), key, body)

    with pytest.raises(IngestError) as error:
        store.put_once(key, b"x", soon())

    failure(error.value, key, "versions")


def test_data_over_the_limit_is_refused_before_it_is_sent(
    store: S3ObjectStore, kms: DevKms, scope: BatchScope
) -> None:
    over = bytes(MAX_OBJECT_BYTES + 1)
    key = f"{RUN}/too-large"

    with pytest.raises(IngestError) as put:
        store.put_once(key, over, soon())
    wrapped = new_wrapped_data_key(kms)
    with pytest.raises(IngestError) as landed:
        land_chunk(store, kms, scope, 0, over, wrapped_dek=wrapped, retain_until=soon())

    assert put.value.code is ReasonCode.OBJECT_TOO_LARGE
    assert landed.value.code is ReasonCode.OBJECT_TOO_LARGE
    assert versions(key) == []
    assert versions(chunk_object_key(scope, 0)) == []


def test_an_oversize_object_in_the_bucket_is_not_read(store: S3ObjectStore) -> None:
    # One fixed name for every run, so the bucket holds one such object and not one a run.
    key = "fixtures/oversize"
    if not versions(key):
        put_locked(app(), key, bytes(MAX_OBJECT_BYTES + 1), IfNoneMatch="*")

    with pytest.raises(IngestError) as refused:
        store.get(key, versions(key)[-1])

    assert refused.value.code is ReasonCode.OBJECT_TOO_LARGE


def test_a_retention_time_without_a_zone_is_refused(store: S3ObjectStore) -> None:
    with pytest.raises(IngestError) as error:
        store.put_once(f"{RUN}/naive", b"x", soon().replace(tzinfo=None))

    assert error.value.code is ReasonCode.TIMESTAMP_NOT_AWARE


def failure(error: IngestError, key: str, status: str) -> None:
    """The error names the bucket, a hash of the key and the status, and nothing else."""
    assert error.code is ReasonCode.OBJECT_STORE_FAILED
    assert error.ids == {
        "bucket": BUCKET,
        "key_sha256": hashlib.sha256(key.encode()).hexdigest(),
        "status": status,
    }


def test_a_missing_object_is_a_typed_failure(store: S3ObjectStore) -> None:
    key = f"{RUN}/nothing-here"

    with pytest.raises(IngestError) as error:
        store.get(key, str(UUIDv7Generator(SystemClock()).new()))

    failure(error.value, key, "404")


def test_a_refused_put_is_not_taken_for_an_existing_object(access: S3Access) -> None:
    wrong = S3Access(access.endpoint_url, access.access_key, SecretStr("not-the-secret-key"))
    key = f"{RUN}/refused"

    with pytest.raises(IngestError) as error:
        S3ObjectStore(BUCKET, wrong).put_once(key, b"x", soon())

    failure(error.value, key, "403")


def test_an_unreachable_store_is_a_typed_failure(access: S3Access) -> None:
    nowhere = S3Access("http://127.0.0.1:1", access.access_key, access.secret_key)
    unreachable = S3ObjectStore(BUCKET, nowhere)
    key = f"{RUN}/unreachable"

    with pytest.raises(IngestError) as put:
        unreachable.put_once(key, b"x", soon())
    with pytest.raises(IngestError) as got:
        unreachable.get(key, "any-version")

    failure(put.value, key, "none")
    failure(got.value, key, "none")


def test_the_settings_hide_the_secret(access: S3Access) -> None:
    # Compared before asserting: a failing assert would otherwise print the secret.
    secret = env("LPI_S3_SECRET")
    matches = access.secret_key.get_secret_value() == secret
    hidden = secret not in repr(access)

    assert access.access_key == APP_USER
    assert matches, "the secret is not the one in the .env"
    assert hidden, "the secret shows in the repr"


@contextmanager
def dripping_minio() -> Iterator[str]:
    """A relay to the real MinIO that sends a reply's headers at once, then its body slowly."""
    target = ("127.0.0.1", int(endpoint().rsplit(":", 1)[1]))
    listener = socket.create_server(("127.0.0.1", 0))
    stop = threading.Event()

    def relay() -> None:
        client_side, _ = listener.accept()
        with client_side, socket.create_connection(target, timeout=10) as server_side:
            client_side.settimeout(10)
            request = b""
            while b"\r\n\r\n" not in request:
                request += client_side.recv(65536)
            server_side.sendall(request)
            reply = b""
            while b"\r\n\r\n" not in reply:
                reply += server_side.recv(65536)
            head, _, body = reply.partition(b"\r\n\r\n")
            client_side.sendall(head + b"\r\n\r\n")
            for at in range(0, len(body), 8):
                if stop.wait(0.1):
                    return
                try:
                    client_side.sendall(body[at : at + 8])
                except OSError:  # the reader gave up and closed
                    return

    thread = threading.Thread(target=relay, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    finally:
        stop.set()
        listener.close()
        thread.join(timeout=10)


def test_a_read_that_drips_is_cut_off_at_the_deadline(
    store: S3ObjectStore, access: S3Access
) -> None:
    key = f"{RUN}/drip"
    stored = store.put_once(key, bytes(2000), soon())  # 25 s at 8 bytes per 0.1 s

    with dripping_minio() as url:
        slow = S3Access(url, access.access_key, access.secret_key)
        started = SystemClock().now()
        with pytest.raises(IngestError) as error:
            S3ObjectStore(BUCKET, slow, get_deadline_s=1).get(key, stored.version_id)
        took = SystemClock().now() - started

    failure(error.value, key, "deadline")
    assert took < timedelta(seconds=10)


def test_an_env_file_without_the_secret_is_refused(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text("LP_MINIO_PORT=9000\n", encoding="utf-8")

    with pytest.raises(IngestError) as error:
        s3_access(path)

    assert error.value.code is ReasonCode.ENV_FILE_INVALID
