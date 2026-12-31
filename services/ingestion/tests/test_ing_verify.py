"""``lpi-verify`` and the formats it reads, with no platform, database or network (Task 10).

Everything here is built in memory from the proof functions and a development key, so the
offline checker is tested on its own; ``test_ing_seal.py`` runs it on what a real seal wrote.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import jsonschema
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from pydantic import ValidationError
from referencing import Registry, Resource

from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.ingestion.contract.model import load_contract
from ledgerproof.ingestion.decode.frames import MISSING, encode_frame, split_records
from ledgerproof.ingestion.proof import cli, landing, signing
from ledgerproof.ingestion.proof.bundle import (
    BundleRecord,
    ProofBundle,
    locate_fields,
    verify_record,
)
from ledgerproof.ingestion.proof.commit import (
    BatchScope,
    batch_key,
    batch_salt_message,
    leaf_entry,
    record_salt,
)
from ledgerproof.ingestion.proof.errors import Failure, VerificationError
from ledgerproof.ingestion.proof.manifest import (
    BatchFact,
    CaptureWindow,
    CutFact,
    Identity,
    Manifest,
    SignedManifest,
    SigningKey,
    Software,
    TotalFact,
    TypedFact,
    manifest_bytes,
    manifest_sha256,
    read_signed,
    signed_bytes,
    signing_message,
)
from ledgerproof.ingestion.proof.merkle import inclusion_path, leaf_hash, tree_head
from ledgerproof.ingestion.store.kms import DevKms

ROOT = Path(__file__).resolve().parents[3]
SCHEMAS = ROOT / "config" / "schemas"
CONTRACT = load_contract(
    ROOT / "config" / "sources" / "sim_gl.v1.yaml", SCHEMAS / "source-contract.v1.schema.json"
)
KMS = DevKms(bytes(range(32)), environment="ci")  # a test key, never a deployment's
SCOPE = BatchScope(
    "t-verify", "SIM-IN01", "sim_gl", "SIM-GL", "journal_lines", "2026-11", 1, "pg_snapshot", "s-1"
)
BATCH_KEY = batch_key(SCOPE)
K_BATCH = KMS.mac(batch_salt_message(BATCH_KEY))


def line(entry: str, amount: bytes, description: bytes | None = None) -> bytes:
    values: dict[str, bytes | None] = {
        "entry_id": entry.encode(),
        "line_no": b"1",
        "legal_entity": b"SIM-IN01",
        "ledger": b"SIM-GL",
        "period": b"2026-11",
        "account": b"SIM-ACC-7",
        "currency": b"INR",
        "side": b"D",
        "amount": amount,
        "posting_date": b"2026-11-30",
        "description": description,
    }
    return encode_frame([values[f.name] for f in CONTRACT.fields])


AMOUNTS = [b"101.10", b"202.20", b"303.30", b"404.40", b"505.50"]
CHUNK = b"".join(line(f"SIM-E-{i}", amount) for i, amount in enumerate(AMOUNTS))
SPANS = [span for span, _ in split_records(CHUNK, len(CONTRACT.fields), CONTRACT.key_positions)]
RAWS = [CHUNK[s.offset : s.offset + s.length] for s in SPANS]
SALTS = [record_salt(K_BATCH, pos) for pos in range(len(SPANS))]
LEAVES = [
    leaf_hash(leaf_entry(SALTS[pos], pos, s.native_key, CONTRACT.fingerprint, RAWS[pos]))
    for pos, s in enumerate(SPANS)
]
TS = "2026-11-30T18:30:00.000000Z"
TRUSTED = signing.key_fingerprint(KMS.public_key())


def batch_fact(**change: object) -> BatchFact:
    fields: dict[str, object] = {
        "object": "journal_lines",
        "batch_key": BATCH_KEY.hex(),
        "contract_version": CONTRACT.version,
        "schema_fingerprint": CONTRACT.fingerprint,
        "record_count": len(LEAVES),
        "merkle_root": tree_head(LEAVES).hex(),
        "capture_log_sha256": "0" * 64,
        "typed": TypedFact(decoder_version="python-reference/1", logical_sha256="1" * 64),
        "completeness": "COMPLETE",
        "control_totals": (
            TotalFact(
                total_name="debit",
                independence="LEDGER_BALANCE",
                legal_entity="SIM-IN01",
                ledger="SIM-GL",
                period="2026-11",
                currency="INR",
                unscaled="151650",
                scale=2,
            ),
        ),
        "quarantined": 0,
        **change,
    }
    return BatchFact.model_validate(fields)


def make_manifest(*batches: BatchFact, key_class: str = "dev-key", **change: object) -> Manifest:
    fields: dict[str, object] = {
        "tenant_id": SCOPE.tenant,
        "legal_entity": SCOPE.entity,
        "source_id": SCOPE.source,
        "ledger": SCOPE.ledger,
        "period": SCOPE.period,
        "close_epoch": SCOPE.close_epoch,
        "snapshot_version": 1,
        "supersedes": None,
        "prev_manifest_sha256": None,
        "cut": CutFact(kind=SCOPE.cut_kind, value=SCOPE.cut_value, strength="SNAPSHOT"),
        "status": "COMPLETE",
        "acting_identity": Identity(kind="workload", subject="lpi-ingest-worker"),
        "capture": CaptureWindow.model_validate({"from": TS, "to": TS}),
        "software": Software(
            connector="postgresql/1", decoder="python-reference/1", record_core="python-reference/1"
        ),
        "batches": batches or (batch_fact(),),
        "release": None,
        "signing_key": SigningKey.model_validate({"id": KMS.key_id, "class": key_class}),
        **change,
    }
    return Manifest.model_validate(fields)


Sign = Callable[[bytes], bytes]


def sign(
    manifest: Manifest, signer: Sign = KMS.sign, public: bytes | None = None
) -> SignedManifest:
    return SignedManifest(
        t="lp/l01/signed-manifest/1",
        manifest=manifest,
        signature=signer(signing_message(manifest)).hex(),
        public_key=(KMS.public_key() if public is None else public).hex(),
    )


def make_bundle(
    pos: int = 2, signed: SignedManifest | None = None, **change: object
) -> ProofBundle:
    record: dict[str, object] = {
        "object": "journal_lines",
        "pos": pos,
        "salt": SALTS[pos].hex(),
        "native_key": SPANS[pos].native_key.hex(),
        "original_bytes": RAWS[pos].hex(),
        "path": tuple(p.hex() for p in inclusion_path(LEAVES, pos)),
        **change,
    }
    return ProofBundle(
        t="lp/l01/proof-bundle/1",
        signed=sign(make_manifest()) if signed is None else signed,
        contract=CONTRACT.model_dump(mode="json"),
        record=BundleRecord.model_validate(record),
    )


def write(tmp_path: Path, name: str, data: bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data)
    return path


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, dict[str, object]]:
    code = cli.main(list(argv))
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1, out
    report: dict[str, object] = json.loads(out[0])
    return code, report


def verify_bundle(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], bundle: ProofBundle, *extra: str
) -> tuple[int, dict[str, object]]:
    path = write(
        tmp_path, "bundle.json", canonical_bytes(bundle.model_dump(mode="json", by_alias=True))
    )
    return run(capsys, "record", str(path), "--trust-key", TRUSTED, *extra)


# ---------------------------------------------------------------- the manifest


def test_manifest_bytes_are_canonical_and_survive_a_round_trip() -> None:
    signed = sign(make_manifest())
    again = read_signed(signed_bytes(signed))
    assert again == signed
    assert manifest_bytes(again.manifest) == manifest_bytes(signed.manifest)
    assert (
        manifest_sha256(signed.manifest)
        == hashlib.sha256(manifest_bytes(signed.manifest)).hexdigest()
    )
    assert signing_message(signed.manifest).startswith(b"lp/l01/manifest/1\n")
    body = json.loads(manifest_bytes(signed.manifest))
    assert body["capture"] == {"from": TS, "to": TS}
    assert body["signing_key"]["class"] == "dev-key"


def test_documents_match_their_json_schemas() -> None:
    manifest_schema = json.loads((SCHEMAS / "snapshot-manifest.v1.schema.json").read_text("utf-8"))
    bundle_schema = json.loads((SCHEMAS / "proof-bundle.v1.schema.json").read_text("utf-8"))
    signed = sign(make_manifest())
    jsonschema.validate(json.loads(manifest_bytes(signed.manifest)), manifest_schema)
    registry = Registry().with_resource(
        manifest_schema["$id"], Resource.from_contents(manifest_schema)
    )
    bundles = jsonschema.Draft202012Validator(bundle_schema, registry=registry)
    bundles.validate(make_bundle().model_dump(mode="json", by_alias=True))
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(
            {**json.loads(manifest_bytes(signed.manifest)), "extra": 1}, manifest_schema
        )


def signable(name: str) -> list[bool]:
    """Whether the model and the JSON Schema each take ``name`` as a total's scope."""
    schema = json.loads((SCHEMAS / "snapshot-manifest.v1.schema.json").read_text("utf-8"))
    total = {
        **batch_fact().control_totals[0].model_dump(mode="json"),
        "legal_entity": name,
        "ledger": name,
        "period": name,
    }
    validator = jsonschema.Draft202012Validator({"$ref": "#/$defs/total", "$defs": schema["$defs"]})
    try:
        TotalFact.model_validate(total)
    except ValidationError:
        return [False, validator.is_valid(total)]
    return [True, validator.is_valid(total)]


@pytest.mark.parametrize(
    "name",
    ["", "SIM-ENT-A", "Société Générale Zürich", "मुंबई शाखा", "क्\u200dष", "東京支店", "x" * 256],
)
def test_a_total_may_be_about_any_name_a_source_has(name: str) -> None:
    assert signable(name) == [True, True]


@pytest.mark.parametrize(
    "name",
    ["a\nb", "\x00", "a\x1b[31mb", "\x7f", "a\u202eb", "a\u200bb", "\ufeffa", "x" * 257],
    ids=["newline", "nul", "escape", "delete", "bidi", "zero-width", "bom", "too long"],
)
def test_a_total_never_holds_text_that_hides_or_reorders_itself(name: str) -> None:
    assert signable(name) == [False, False]


@pytest.mark.parametrize(
    "document",
    [
        b"not json",
        b'{"t":"lp/l01/signed-manifest/1"}',
        b'{"t":"lp/l01/signed-manifest/1","manifest":{},"signature":"00","public_key":"00","x":1}',
    ],
)
def test_a_malformed_signed_manifest_is_refused(document: bytes) -> None:
    with pytest.raises(VerificationError) as caught:
        read_signed(document)
    assert caught.value.failure is Failure.DOCUMENT_INVALID


# ---------------------------------------------------------------- signatures and keys


def test_signature_checks() -> None:
    message = b"lp/l01/manifest/1\n{}"
    signature = KMS.sign(message)
    assert signing.verify_signature(KMS.public_key(), message, signature)
    assert not signing.verify_signature(KMS.public_key(), message + b" ", signature)
    assert not signing.verify_signature(b"not a key", message, signature)
    other_curve = ec.generate_private_key(ec.SECP384R1()).public_key()
    assert not signing.verify_signature(der(other_curve), message, signature)
    edwards = ed25519.Ed25519PrivateKey.generate().public_key()
    assert not signing.verify_signature(der(edwards), message, signature)
    assert signing.key_fingerprint(KMS.public_key()) == hashlib.sha256(KMS.public_key()).hexdigest()


def der(key: ec.EllipticCurvePublicKey | ed25519.Ed25519PublicKey) -> bytes:
    return key.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )


# ---------------------------------------------------------------- lpi-verify record


def test_verify_output_names_source_object_field_time_and_identity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, report = verify_bundle(
        tmp_path, capsys, make_bundle(), "--allow-dev-key", "--field", "amount"
    )
    assert code == 0
    assert report["verdict"] == "VERIFIED"
    assert report["source"] == {
        "tenant_id": "t-verify",
        "legal_entity": "SIM-IN01",
        "source_id": "sim_gl",
        "ledger": "SIM-GL",
        "period": "2026-11",
        "close_epoch": 1,
    }
    assert report["record"] == {"object": "journal_lines", "pos": 2, "batch_key": BATCH_KEY.hex()}
    assert report["captured"] == {"from": TS, "to": TS}
    assert report["acting_identity"] == {"kind": "workload", "subject": "lpi-ingest-worker"}
    assert report["cut"] == {"kind": "pg_snapshot", "value": "s-1", "strength": "SNAPSHOT"}
    (field,) = cast("list[dict[str, Any]]", report["fields"])
    assert field["name"] == "amount"
    # The report locates values; it never prints one.
    assert b"303.30" not in json.dumps(report).encode()


@pytest.mark.parametrize(
    ("field", "other"),
    [("legal_entity", "SIM-IN02"), ("ledger", "SIM-SUB"), ("period", "2026-10")],
)
def test_a_record_of_another_close_is_not_verified(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], field: str, other: str
) -> None:
    """A batch may hold other periods and entities. Such a record is in the batch, but the
    manifest's close is not its close, so "verified" would say something false about it.
    """
    manifest = make_manifest().model_copy(update={field: other})
    signed = sign(manifest)
    code, report = verify_bundle(tmp_path, capsys, make_bundle(signed=signed), "--allow-dev-key")
    assert (code, report["verdict"], report["reason"]) == (1, "FAILED", "RECORD_NOT_IN_CLOSE")
    assert report["batch"] == {"object": "journal_lines", "batch_key": BATCH_KEY.hex()}


def test_a_contract_that_does_not_say_where_the_close_is_cannot_verify(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    contract = CONTRACT.model_dump(mode="json")
    for field in contract["fields"]:
        field["role"] = None if field["role"] == "period" else field["role"]
    fingerprint = "sha256:" + hashlib.sha256(canonical_bytes(contract)).hexdigest()
    leaves = [
        leaf_hash(leaf_entry(SALTS[pos], pos, s.native_key, fingerprint, RAWS[pos]))
        for pos, s in enumerate(SPANS)
    ]
    batch = batch_fact(schema_fingerprint=fingerprint, merkle_root=tree_head(leaves).hex())
    path = tuple(p.hex() for p in inclusion_path(leaves, 2))
    bundle = make_bundle(signed=sign(make_manifest(batch)), path=path)
    bundle = bundle.model_copy(update={"contract": contract})
    code, report = verify_bundle(tmp_path, capsys, bundle, "--allow-dev-key")
    assert (code, report["reason"]) == (1, "RECORD_NOT_IN_CLOSE")


def test_field_resolves_to_source_bytes() -> None:
    raw = line("SIM-E-9", b"12.5", description=None)
    entries = locate_fields(raw, len(CONTRACT.fields))
    by_name = dict(zip((f.name for f in CONTRACT.fields), entries, strict=True))
    amount = by_name["amount"]
    assert amount.state == "value"
    assert raw[amount.offset : amount.offset + amount.length] == b"12.5"
    assert by_name["entry_id"].state == "value"
    assert by_name["description"].state == "null"
    missing = encode_frame([MISSING] + [b"x"] * (len(CONTRACT.fields) - 1))
    assert locate_fields(missing, len(CONTRACT.fields))[0].state == "missing"
    # Every field of a verified record is located, value or not.
    report = verify_record(make_bundle(), TRUSTED, allow_dev_key=True)
    assert [f.name for f in report.fields] == [f.name for f in CONTRACT.fields]
    pos2 = RAWS[2]
    for location in report.fields:
        if location.state == "value":
            assert pos2[location.offset : location.offset + location.length]


def test_untrusted_key_is_never_verified(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(
        tmp_path, "b.json", canonical_bytes(make_bundle().model_dump(mode="json", by_alias=True))
    )
    code, report = run(capsys, "record", str(path), "--trust-key", "ab" * 32, "--allow-dev-key")
    assert (code, report["verdict"], report["reason"]) == (2, "REFUSED", "KEY_NOT_TRUSTED")
    # An attacker's own key, signing a manifest of their own, is still not the trusted key.
    attacker = ec.generate_private_key(ec.SECP256R1())
    forged = sign(
        make_manifest(key_class="kms"),
        lambda m: attacker.sign(m, ec.ECDSA(hashes.SHA256())),
        der(attacker.public_key()),
    )
    code, report = verify_bundle(tmp_path, capsys, make_bundle(signed=forged))
    assert (code, report["reason"]) == (2, "KEY_NOT_TRUSTED")


def test_dev_key_needs_an_explicit_flag(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, report = verify_bundle(tmp_path, capsys, make_bundle())
    assert (code, report["verdict"], report["reason"]) == (2, "REFUSED", "DEV_KEY_REFUSED")
    code, report = verify_bundle(tmp_path, capsys, make_bundle(), "--allow-dev-key")
    assert code == 0
    assert report["signing_key"] == {"id": KMS.key_id, "class": "dev-key"}
    assert "development key" in str(report["warning"])


def test_a_production_key_needs_no_flag(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    public = der(key.public_key())
    signed = sign(
        make_manifest(key_class="kms"), lambda m: key.sign(m, ec.ECDSA(hashes.SHA256())), public
    )
    path = write(
        tmp_path,
        "b.json",
        canonical_bytes(make_bundle(signed=signed).model_dump(mode="json", by_alias=True)),
    )
    code, report = run(capsys, "record", str(path), "--trust-key", signing.key_fingerprint(public))
    assert (code, report["verdict"]) == (0, "VERIFIED")
    assert "warning" not in report


def test_flipped_byte_in_a_bundle_fails_and_names_the_batch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    raw = RAWS[2]
    for at in range(len(raw)):
        flipped = bytearray(raw)
        flipped[at] ^= 0x01
        bundle = make_bundle(original_bytes=bytes(flipped).hex())
        code, report = verify_bundle(tmp_path, capsys, bundle, "--allow-dev-key")
        assert code == 1, at
        assert report["verdict"] == "FAILED"
        assert report["batch"] == {"object": "journal_lines", "batch_key": BATCH_KEY.hex()}


@pytest.mark.parametrize(
    ("change", "failure"),
    [
        ({"pos": 3}, Failure.NOT_INCLUDED),
        ({"salt": SALTS[1].hex()}, Failure.NOT_INCLUDED),
        ({"path": ()}, Failure.NOT_INCLUDED),
        ({"native_key": SPANS[1].native_key.hex()}, Failure.NATIVE_KEY_MISMATCH),
        ({"object": "other_object"}, Failure.BATCH_NOT_FOUND),
        ({"pos": len(LEAVES)}, Failure.NOT_INCLUDED),
    ],
)
def test_a_wrong_record_fails(change: dict[str, object], failure: Failure) -> None:
    bundle = make_bundle(pos=2)
    wrong = bundle.model_copy(update={"record": bundle.record.model_copy(update=change)})
    with pytest.raises(VerificationError) as caught:
        verify_record(wrong, TRUSTED, allow_dev_key=True)
    assert caught.value.failure is failure


def test_a_changed_manifest_fails_its_signature(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    signed = sign(make_manifest())
    changed = signed.model_copy(update={"manifest": make_manifest(snapshot_version=2)})
    code, report = verify_bundle(tmp_path, capsys, make_bundle(signed=changed), "--allow-dev-key")
    assert (code, report["reason"]) == (1, "SIGNATURE_INVALID")
    assert "batch" not in report


def test_a_contract_other_than_the_signed_fingerprint_fails() -> None:
    bundle = make_bundle()
    contract = {**bundle.contract, "version": 2}
    with pytest.raises(VerificationError) as caught:
        verify_record(bundle.model_copy(update={"contract": contract}), TRUSTED, allow_dev_key=True)
    assert caught.value.failure is Failure.CONTRACT_MISMATCH
    unreadable = {**bundle.contract, "native_key": ["no_such_field"]}
    signed = sign(make_manifest(batch_fact(schema_fingerprint=fingerprint_of(unreadable))))
    with pytest.raises(VerificationError) as caught:
        verify_record(
            make_bundle(signed=signed).model_copy(update={"contract": unreadable}),
            TRUSTED,
            allow_dev_key=True,
        )
    assert caught.value.failure is Failure.CONTRACT_MISMATCH


def fingerprint_of(contract: object) -> str:
    return "sha256:" + hashlib.sha256(canonical_bytes(contract)).hexdigest()  # type: ignore[arg-type]


def frame(*entries: bytes, count: int | None = None) -> bytes:
    body = (len(entries) if count is None else count).to_bytes(2, "big") + b"".join(entries)
    return len(body).to_bytes(4, "big") + body


@pytest.mark.parametrize(
    "raw",
    [
        b"\x00\x00",  # shorter than a header
        b"\x00\x00\x00\x09\x00\x01\x00",  # body length disagrees
        frame(b"\x00", count=2),  # fewer entries than the count
        frame(b"\x03"),  # unknown tag
        frame(b"\x01\x00\x00"),  # a length cut short
        frame(b"\x01\x00\x00\x00\x05ab"),  # a value past the end
        frame(b"\x00", b"\x00", count=1),  # trailing bytes
    ],
)
def test_a_malformed_frame_is_refused(raw: bytes) -> None:
    with pytest.raises(VerificationError) as caught:
        locate_fields(raw, 1 if raw.startswith(b"\x00\x00\x00") else 2)
    assert caught.value.failure is Failure.FRAME_INVALID


def test_a_frame_with_another_column_count_fails_the_record() -> None:
    short = frame(b"\x00")
    with pytest.raises(VerificationError) as caught:
        verify_record(make_bundle(original_bytes=short.hex()), TRUSTED, allow_dev_key=True)
    assert caught.value.failure is Failure.FRAME_INVALID


def test_bundle_reveals_nothing_about_neighbours() -> None:
    document = canonical_bytes(make_bundle(pos=2).model_dump(mode="json", by_alias=True))
    for pos in (0, 1, 3, 4):
        assert SALTS[pos].hex().encode() not in document
        assert SPANS[pos].native_key.hex().encode() not in document
        assert RAWS[pos].hex().encode() not in document
        assert AMOUNTS[pos] not in document
        assert f"SIM-E-{pos}".encode().hex().encode() not in document
    assert K_BATCH.hex().encode() not in document


def test_bundle_verifies_with_no_network_or_database(tmp_path: Path) -> None:
    clean = tmp_path / "clean"
    clean.mkdir()
    path = write(
        clean, "bundle.json", canonical_bytes(make_bundle().model_dump(mode="json", by_alias=True))
    )
    script = (
        "import socket, sys\n"
        "def refuse(*a, **k):\n"
        "    raise OSError('network blocked by the test')\n"
        "socket.socket.connect = refuse\n"
        "socket.create_connection = refuse\n"
        "socket.getaddrinfo = refuse\n"
        "from ledgerproof.ingestion.proof.cli import main\n"
        "code = main(sys.argv[1:])\n"
        "loaded = sorted({'psycopg', 'boto3', 'botocore', 'duckdb', 'pyarrow', 'temporalio'}"
        " & set(sys.modules))\n"
        "sys.stderr.write(repr(loaded))\n"
        "sys.exit(code)\n"
    )
    done = subprocess.run(  # the interpreter running these tests
        [
            sys.executable,
            "-I",
            "-c",
            script,
            "record",
            "bundle.json",
            "--trust-key",
            TRUSTED,
            "--allow-dev-key",
        ],
        cwd=clean,
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stdout
    assert done.stderr.decode().endswith("[]")
    assert json.loads(done.stdout)["verdict"] == "VERIFIED"
    assert path.exists()


# ---------------------------------------------------------------- command line


def test_bad_usage_is_exit_code_two(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        cli.main(["record"])
    assert caught.value.code == 2
    capsys.readouterr()
    code, report = run(capsys, "record", str(tmp_path / "absent.json"), "--trust-key", TRUSTED)
    assert (code, report["verdict"], report["reason"]) == (2, "REFUSED", "UNREADABLE")
    code, report = run(capsys, "record", str(tmp_path), "--trust-key", "not-a-fingerprint")
    assert (code, report["reason"]) == (2, "BAD_FINGERPRINT")


def test_a_malformed_bundle_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write(tmp_path, "b.json", b'{"t":"lp/l01/proof-bundle/1"}')
    code, report = run(capsys, "record", str(path), "--trust-key", TRUSTED)
    assert (code, report["verdict"], report["reason"]) == (1, "FAILED", "DOCUMENT_INVALID")


def test_the_trusted_fingerprint_may_carry_its_prefix(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write(
        tmp_path, "b.json", canonical_bytes(make_bundle().model_dump(mode="json", by_alias=True))
    )
    code, _ = run(
        capsys, "record", str(path), "--trust-key", "SHA256:" + TRUSTED.upper(), "--allow-dev-key"
    )
    assert code == 0


def test_an_unknown_field_name_is_bad_usage(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, report = verify_bundle(
        tmp_path, capsys, make_bundle(), "--allow-dev-key", "--field", "nope"
    )
    assert (code, report["reason"]) == (2, "UNKNOWN_FIELD")


# ---------------------------------------------------------------- lpi-verify batch


@dataclasses.dataclass
class Landing:
    directory: Path
    manifest: Path
    chunk: Path
    log: Path


def make_landing(
    tmp_path: Path, *, objects: list[dict[str, object]] | None = None, **log_change: object
) -> Landing:
    directory = tmp_path / "landing"
    folder = f"t-verify/SIM-IN01/sim_gl/SIM-GL/journal_lines/b-{BATCH_KEY.hex()[:32]}"
    sealed = b"LPC1" + bytes(12) + CHUNK + bytes(16)  # stands in for a sealed chunk
    typed = b"PAR1-typed-stand-in"
    stored = {f"{folder}/chunks/0000000000": sealed, f"{folder}/typed/0000000000": typed}
    for key, data in stored.items():
        (directory / "objects" / key).parent.mkdir(parents=True, exist_ok=True)
        (directory / "objects" / key).write_bytes(data)
    listed = (
        objects
        if objects is not None
        else [
            {
                "role": role,
                "seq": 0,
                "key": key,
                "version_id": "v-1",
                "sha256": hashlib.sha256(data).hexdigest(),
                "length": len(data),
            }
            for role, (key, data) in zip(("chunk", "typed"), stored.items(), strict=True)
        ]
    )
    log = landing.CaptureLog.model_validate(
        {
            "t": "lp/l01/capture-log/1",
            "batch_key": BATCH_KEY.hex(),
            "record_count": len(LEAVES),
            "objects": tuple(listed),
            **log_change,
        }
    )
    data = landing.capture_log_bytes(log)
    digest = hashlib.sha256(data).hexdigest()
    (directory / "logs").mkdir(parents=True, exist_ok=True)
    log_path = write(directory / "logs", f"{digest}.json", data)
    signed = sign(make_manifest(batch_fact(capture_log_sha256=digest)))
    manifest = write(tmp_path, "manifest.json", signed_bytes(signed))
    return Landing(directory, manifest, directory / "objects" / next(iter(stored)), log_path)


def verify_landing(
    capsys: pytest.CaptureFixture[str], built: Landing
) -> tuple[int, dict[str, object]]:
    return run(
        capsys,
        "batch",
        str(built.manifest),
        "--landing",
        str(built.directory),
        "--trust-key",
        TRUSTED,
        "--allow-dev-key",
    )


def test_an_intact_landing_zone_verifies(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, report = verify_landing(capsys, make_landing(tmp_path))
    assert (code, report["verdict"]) == (0, "VERIFIED")
    assert report["batches"] == [
        {"object": "journal_lines", "batch_key": BATCH_KEY.hex(), "objects": 2, "records": 5}
    ]


def test_flipped_byte_in_the_landing_zone_names_the_batch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    built = make_landing(tmp_path)
    original = built.chunk.read_bytes()
    for at in (0, 4, 16, len(original) // 2, len(original) - 1):
        flipped = bytearray(original)
        flipped[at] ^= 0x80
        built.chunk.write_bytes(bytes(flipped))
        code, report = verify_landing(capsys, built)
        assert (code, report["reason"]) == (1, "OBJECT_MISMATCH"), at
        assert report["batch"] == {"object": "journal_lines", "batch_key": BATCH_KEY.hex()}
    built.chunk.write_bytes(original + b"\x00")
    assert verify_landing(capsys, built)[1]["reason"] == "OBJECT_MISMATCH"
    built.chunk.unlink()
    assert verify_landing(capsys, built)[1]["reason"] == "OBJECT_MISSING"


def test_a_changed_or_missing_log_names_the_batch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    built = make_landing(tmp_path)
    data = built.log.read_bytes()
    built.log.write_bytes(data.replace(b'"v-1"', b'"v-2"', 1))
    code, report = verify_landing(capsys, built)
    assert (code, report["reason"]) == (1, "LOG_MISMATCH")
    built.log.unlink()
    assert verify_landing(capsys, built)[1]["reason"] == "LOG_MISSING"


@pytest.mark.parametrize(
    ("log_change", "objects"),
    [
        ({"record_count": 4}, None),
        ({"batch_key": "ab" * 32}, None),
        ({}, []),
        (
            {},
            [
                {
                    "role": "chunk",
                    "seq": 1,
                    "key": "x/chunks/0000000001",
                    "version_id": "v",
                    "sha256": "0" * 64,
                    "length": 0,
                }
            ],
        ),
    ],
)
def test_a_log_that_disagrees_with_the_manifest_fails(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    log_change: dict[str, object],
    objects: list[dict[str, object]] | None,
) -> None:
    code, report = verify_landing(capsys, make_landing(tmp_path, objects=objects, **log_change))
    assert (code, report["reason"]) == (1, "LOG_MISMATCH")


@pytest.mark.parametrize(
    "key",
    ["../outside", "/absolute/b-x/chunks/0", "t/b-0000/chunks/0000000000", "a//b", "a/./b", "a\\b"],
)
def test_an_object_key_outside_its_batch_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], key: str
) -> None:
    listed = [
        {"role": "chunk", "seq": 0, "key": key, "version_id": "v", "sha256": "0" * 64, "length": 0}
    ]
    code, report = verify_landing(capsys, make_landing(tmp_path, objects=listed))
    assert (code, report["reason"]) == (1, "LOG_MISMATCH")


def test_a_log_that_is_not_a_log_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    built = make_landing(tmp_path)
    junk = b"[1, 2]"
    digest = hashlib.sha256(junk).hexdigest()
    write(built.directory / "logs", f"{digest}.json", junk)
    signed = sign(make_manifest(batch_fact(capture_log_sha256=digest)))
    built.manifest.write_bytes(signed_bytes(signed))
    code, report = verify_landing(capsys, built)
    assert (code, report["reason"]) == (1, "LOG_MISMATCH")


def test_batch_mode_checks_the_key_and_signature_first(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    built = make_landing(tmp_path)
    code, report = run(
        capsys,
        "batch",
        str(built.manifest),
        "--landing",
        str(built.directory),
        "--trust-key",
        TRUSTED,
    )
    assert (code, report["reason"]) == (2, "DEV_KEY_REFUSED")
    built.manifest.write_bytes(b"{}")
    code, report = verify_landing(capsys, built)
    assert (code, report["reason"]) == (1, "DOCUMENT_INVALID")


def test_a_contract_the_checker_cannot_read_fails() -> None:
    unreadable: dict[str, object] = {"fields": [], "native_key": []}
    signed = sign(make_manifest(batch_fact(schema_fingerprint=fingerprint_of(unreadable))))
    bundle = make_bundle(signed=signed)
    with pytest.raises(VerificationError) as caught:
        verify_record(
            bundle.model_copy(update={"contract": unreadable}), TRUSTED, allow_dev_key=True
        )
    assert caught.value.failure is Failure.CONTRACT_MISMATCH


def test_an_oversized_document_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write(
        tmp_path, "b.json", canonical_bytes(make_bundle().model_dump(mode="json", by_alias=True))
    )
    monkeypatch.setattr(cli, "_MAX_DOCUMENT", 100)
    code, report = run(capsys, "record", str(path), "--trust-key", TRUSTED, "--allow-dev-key")
    assert (code, report["reason"]) == (2, "UNREADABLE")
