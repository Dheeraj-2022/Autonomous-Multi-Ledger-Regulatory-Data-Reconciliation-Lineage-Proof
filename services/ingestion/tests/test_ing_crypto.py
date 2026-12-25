"""Chunk sealing, the dev KMS and object names. None of this needs the L01 stack."""

from __future__ import annotations

import hmac
from collections.abc import Callable
from dataclasses import asdict, replace

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.keywrap import aes_key_wrap

from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.proof.commit import BatchScope, batch_key
from ledgerproof.ingestion.store.crypto import (
    SEAL_OVERHEAD,
    chunk_aad,
    new_data_key,
    open_chunk,
    seal_chunk,
)
from ledgerproof.ingestion.store.kms import DevKms
from ledgerproof.ingestion.store.objects import chunk_object_key

SEED = bytes(range(32))
DEK = bytes(range(32, 64))
PLAIN = b"  original bytes, kept as they are \r\n\xff\x00"
SCOPE = BatchScope(
    tenant="tenant-a",
    entity="entity-1",
    source="sim_gl",
    ledger="GL",
    object="journal_line",
    period="2026-11",
    close_epoch=1,
    cut_kind="snapshot",
    cut_value="cut-7f3a",
)
PATH = "tenant-a/entity-1/sim_gl/GL/journal_line/b-" + "0" * 32 + "/chunks/0000000000"
BATCH = batch_key(SCOPE)
AAD = chunk_aad(PATH, BATCH, 0)

# Computed once with a from-scratch RFC 5869 HKDF (stdlib hmac), not with the code under test.
KAT_MAC = "788e23607d9ae76267163ce5535c45a339db86a8d50b408681b42d9b15352d9d"
KAT_WRAPPED = "ff9c5fa26c5802334c6df1cfb251c18131987866f16446c808b247bc41f90f9ae56fb8013ff926a3"
KAT_PUBLIC_KEY = (
    "3059301306072a8648ce3d020106082a8648ce3d03010703420004edfce15e4b3f26f55c37a9195babd77c"
    "062274341ece97cd3a0803ebc3caa86aff900e56b595484d85b77eea3e5094eede5dab6e41dc121a7fd207"
    "c228dc42e4"
)
KAT_KEY_ID = "dev-52a357a9b6be3926"


def _kms(seed: bytes = SEED) -> DevKms:
    return DevKms(seed, environment="local")


def _refusal(sealed: bytes, dek: bytes = DEK, aad: bytes = AAD) -> ReasonCode:
    with pytest.raises(IngestError) as caught:
        open_chunk(sealed, dek, aad)
    return caught.value.code


def _flipped(data: bytes, at: int) -> bytes:
    changed = bytearray(data)
    changed[at] ^= 1
    return bytes(changed)


@pytest.mark.parametrize("plain", [b"", PLAIN, bytes(100_000)])
def test_seal_then_open_returns_the_same_bytes(plain: bytes) -> None:
    sealed = seal_chunk(plain, DEK, AAD)
    assert sealed[:4] == b"LPC1"
    assert len(sealed) == len(plain) + SEAL_OVERHEAD == len(plain) + 4 + 12 + 16
    assert open_chunk(sealed, DEK, AAD) == plain


def test_every_seal_takes_a_fresh_nonce() -> None:
    sealed = [seal_chunk(PLAIN, DEK, AAD) for _ in range(50)]
    assert len({chunk[4:16] for chunk in sealed}) == 50


def test_data_keys_are_32_bytes_and_differ() -> None:
    first, second = new_data_key(), new_data_key()
    assert len(first) == len(second) == 32
    assert first != second


def test_aad_is_the_canonical_form() -> None:
    expected = (
        '{"batch_key":"' + BATCH.hex() + '","path":"' + PATH + '","seq":7,"t":"lp/l01/chunk-aad/1"}'
    )
    assert chunk_aad(PATH, BATCH, 7) == expected.encode()


@pytest.mark.parametrize(
    "aad",
    [
        chunk_aad(PATH.replace("tenant-a", "tenant-b"), BATCH, 0),
        chunk_aad(PATH, batch_key(replace(SCOPE, cut_value="cut-2")), 0),
        chunk_aad(PATH, BATCH, 1),
        b"",
    ],
    ids=["path", "batch_key", "seq", "empty"],
)
def test_ciphertext_moved_to_another_path_does_not_open(aad: bytes) -> None:
    assert _refusal(seal_chunk(PLAIN, DEK, AAD), aad=aad) is ReasonCode.CHUNK_UNOPENABLE


@pytest.mark.parametrize(
    "at", [0, 4, 15, 16, -17, -16, -1], ids=["magic", "n0", "n11", "ct0", "ct-end", "tag0", "tag"]
)
def test_a_flipped_bit_does_not_open(at: int) -> None:
    sealed = seal_chunk(PLAIN, DEK, AAD)
    assert _refusal(_flipped(sealed, at)) is ReasonCode.CHUNK_UNOPENABLE


@pytest.mark.parametrize("keep", [0, 3, 4, 16, 31, -1])
def test_a_truncated_chunk_does_not_open(keep: int) -> None:
    assert _refusal(seal_chunk(PLAIN, DEK, AAD)[:keep]) is ReasonCode.CHUNK_UNOPENABLE


def test_a_wrong_data_key_does_not_open() -> None:
    sealed = seal_chunk(PLAIN, DEK, AAD)
    assert _refusal(sealed, dek=bytes(32)) is ReasonCode.CHUNK_UNOPENABLE


@pytest.mark.parametrize("dek", [b"", bytes(16), bytes(24), bytes(31), bytes(33)])
def test_only_a_256_bit_data_key_is_used(dek: bytes) -> None:
    # AESGCM would take 16 or 24 bytes and quietly run AES-128 or AES-192.
    calls: tuple[Callable[[], bytes], ...] = (
        lambda: seal_chunk(PLAIN, dek, AAD),
        lambda: open_chunk(seal_chunk(PLAIN, DEK, AAD), dek, AAD),
        lambda: _kms().wrap_key(dek),
    )
    for call in calls:
        with pytest.raises(IngestError) as caught:
            call()
        assert caught.value.code is ReasonCode.DATA_KEY_INVALID


def test_dev_kms_known_answers() -> None:
    kms = _kms()
    assert kms.key_class == "dev-key"
    assert kms.mac(b"message").hex() == KAT_MAC
    assert kms.wrap_key(DEK).hex() == KAT_WRAPPED
    assert kms.public_key().hex() == KAT_PUBLIC_KEY
    assert kms.key_id == KAT_KEY_ID


def test_wrapped_data_key_unwraps_to_itself() -> None:
    dek = new_data_key()
    wrapped = _kms().wrap_key(dek)
    assert dek not in wrapped
    assert _kms().unwrap_key(wrapped) == dek


@pytest.mark.parametrize(
    "wrapped",
    [b"", bytes(7), bytes(40), _flipped(bytes.fromhex(KAT_WRAPPED), 0), bytes(41)],
    ids=["empty", "short", "zeros", "flipped", "odd-length"],
)
def test_a_damaged_wrapped_key_is_refused(wrapped: bytes) -> None:
    with pytest.raises(IngestError) as caught:
        _kms().unwrap_key(wrapped)
    assert caught.value.code is ReasonCode.WRAPPED_KEY_REFUSED


def test_another_seed_gives_unrelated_keys() -> None:
    other = _kms(bytes(32))
    assert other.mac(b"message") != _kms().mac(b"message")
    assert other.public_key() != _kms().public_key()
    with pytest.raises(IngestError):
        other.unwrap_key(_kms().wrap_key(DEK))


def test_different_info_labels_give_unrelated_keys() -> None:
    def derived(label: str) -> bytes:
        info = f"lp/l01/dev-kms/{label}/1".encode()
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(SEED)

    mac_key, wrap_key, sign_key = derived("mac"), derived("wrap"), derived("sign")

    assert len({mac_key, wrap_key, sign_key}) == 3
    # And each use takes its own: the MAC key does not wrap, the wrap key does not MAC.
    assert _kms().mac(b"message") == hmac.digest(mac_key, b"message", "sha256")
    assert _kms().mac(b"message") != hmac.digest(wrap_key, b"message", "sha256")
    assert _kms().wrap_key(DEK) == aes_key_wrap(wrap_key, DEK)
    assert _kms().wrap_key(DEK) != aes_key_wrap(mac_key, DEK)


def test_signatures_verify_with_the_public_key() -> None:
    signature = _kms().sign(b"manifest")
    public = serialization.load_der_public_key(_kms().public_key())
    assert isinstance(public, ec.EllipticCurvePublicKey)
    assert isinstance(public.curve, ec.SECP256R1)
    public.verify(signature, b"manifest", ec.ECDSA(hashes.SHA256()))
    with pytest.raises(InvalidSignature):
        public.verify(signature, b"manifest!", ec.ECDSA(hashes.SHA256()))


@pytest.mark.parametrize("environment", ["local", "ci"])
def test_dev_kms_runs_locally_and_in_ci(environment: str) -> None:
    assert DevKms(SEED, environment=environment).key_id == KAT_KEY_ID


@pytest.mark.parametrize("environment", ["production", "prod", "staging", "", "LOCAL", "local "])
def test_dev_kms_refuses_production_mode(environment: str) -> None:
    with pytest.raises(IngestError) as caught:
        DevKms(SEED, environment=environment)
    assert caught.value.code is ReasonCode.DEV_KMS_REFUSED


def test_dev_kms_refuses_the_environment_before_it_looks_at_the_seed() -> None:
    with pytest.raises(IngestError) as caught:
        DevKms(b"", environment="production")
    assert caught.value.code is ReasonCode.DEV_KMS_REFUSED


@pytest.mark.parametrize("seed", [b"", bytes(31), bytes(33)])
def test_dev_kms_needs_a_32_byte_seed(seed: bytes) -> None:
    with pytest.raises(IngestError) as caught:
        DevKms(seed, environment="ci")
    assert caught.value.code is ReasonCode.DEV_KMS_SEED_INVALID


def test_object_names_reveal_no_plain_hash() -> None:
    # The builder takes no content, so a name cannot depend on it. The only hex in a name
    # is the front of the batch key, and the raw cut value stays out of the path.
    key = chunk_object_key(SCOPE, 12)
    assert key == (
        f"tenant-a/entity-1/sim_gl/GL/journal_line/b-{BATCH.hex()[:32]}/chunks/0000000012"
    )
    assert SCOPE.cut_value not in key
    assert BATCH.hex() not in key


def test_another_cut_has_another_name() -> None:
    assert chunk_object_key(replace(SCOPE, cut_value="cut-2"), 0) != chunk_object_key(SCOPE, 0)


@pytest.mark.parametrize("field", ["tenant", "entity", "source", "ledger", "object"])
@pytest.mark.parametrize("value", ["", "..", "a/b", "a b", "x" * 65])
def test_a_scope_that_is_not_a_safe_path_is_refused(field: str, value: str) -> None:
    with pytest.raises(IngestError) as caught:
        chunk_object_key(BatchScope(**{**asdict(SCOPE), field: value}), 0)
    assert caught.value.code is ReasonCode.IDENTIFIER_UNSAFE


@pytest.mark.parametrize("seq", [-1, 10**10, True])
def test_a_position_outside_the_name_format_is_refused(seq: int) -> None:
    with pytest.raises(IngestError) as caught:
        chunk_object_key(SCOPE, seq)
    assert caught.value.code is ReasonCode.CHUNK_POSITION_INVALID
