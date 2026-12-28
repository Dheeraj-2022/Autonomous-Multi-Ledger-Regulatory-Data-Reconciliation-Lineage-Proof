"""``lpi-verify``: check a sealed record or batch offline, against a key the auditor trusts.

    lpi-verify record BUNDLE --trust-key SHA256 [--allow-dev-key] [--field NAME]
    lpi-verify batch MANIFEST --landing DIR --trust-key SHA256 [--allow-dev-key]

Exit codes: 0 verified; 1 a check failed (the report names the batch when it is known);
2 key not trusted, development key without ``--allow-dev-key``, or bad usage. The report is one
line of canonical JSON on stdout. It names where a field is in the record, never its value.
Imports only ``ledgerproof.core`` and this package (import contract ``l01-verify-standalone``).
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from ledgerproof.core.canonical import CanonicalValue, canonical_bytes
from ledgerproof.ingestion.proof.bundle import check_signed as _check_signed
from ledgerproof.ingestion.proof.bundle import read_bundle, verify_record
from ledgerproof.ingestion.proof.errors import Failure, VerificationError
from ledgerproof.ingestion.proof.landing import verify_landing
from ledgerproof.ingestion.proof.manifest import Manifest, read_signed

_FINGERPRINT: Final = re.compile(r"(?:sha256:)?([0-9a-f]{64})")
_MAX_DOCUMENT: Final = 64 * 1024 * 1024
_DEV_WARNING: Final = "signed with a development key: not a production signature"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lpi-verify", description=__doc__.splitlines()[0])
    modes = parser.add_subparsers(dest="mode", required=True)
    record = modes.add_parser("record", help="one record from a proof bundle")
    record.add_argument("document", type=Path, metavar="BUNDLE")
    record.add_argument("--field", help="report only this field's location")
    batch = modes.add_parser("batch", help="every object of each batch in a landing zone")
    batch.add_argument("document", type=Path, metavar="MANIFEST")
    batch.add_argument("--landing", type=Path, required=True, metavar="DIR")
    for sub in (record, batch):
        sub.add_argument("--trust-key", required=True, metavar="SHA256")
        sub.add_argument("--allow-dev-key", action="store_true")
    return parser


def _emit(report: dict[str, CanonicalValue]) -> None:
    sys.stdout.write(canonical_bytes(report).decode("utf-8") + "\n")


def _read(path: Path) -> bytes:
    try:
        with path.open("rb") as stream:
            data = stream.read(_MAX_DOCUMENT + 1)
    except OSError:
        raise VerificationError(Failure.UNREADABLE) from None
    if len(data) > _MAX_DOCUMENT:
        raise VerificationError(Failure.UNREADABLE)
    return data


def _trusted(text: str) -> str:
    found = _FINGERPRINT.fullmatch(text.lower())
    if found is None:
        raise VerificationError(Failure.BAD_FINGERPRINT)
    return found.group(1)


def _about(manifest: Manifest) -> dict[str, CanonicalValue]:
    """Where the snapshot came from, when, and who captured it: all signed facts."""
    about: dict[str, CanonicalValue] = {
        "verdict": "VERIFIED",
        "source": {
            "tenant_id": manifest.tenant_id,
            "legal_entity": manifest.legal_entity,
            "source_id": manifest.source_id,
            "ledger": manifest.ledger,
            "period": manifest.period,
            "close_epoch": manifest.close_epoch,
        },
        "snapshot_version": manifest.snapshot_version,
        "cut": manifest.cut.model_dump(mode="json"),
        "captured": manifest.capture.model_dump(mode="json", by_alias=True),
        "acting_identity": manifest.acting_identity.model_dump(mode="json"),
        "signing_key": manifest.signing_key.model_dump(mode="json", by_alias=True),
    }
    if manifest.signing_key.key_class == "dev-key":
        about["warning"] = _DEV_WARNING
    return about


def _record(args: argparse.Namespace, trusted: str) -> dict[str, CanonicalValue]:
    report = verify_record(
        read_bundle(_read(args.document)), trusted, allow_dev_key=args.allow_dev_key
    )
    fields = [f for f in report.fields if args.field in (None, f.name)]
    if not fields:
        raise VerificationError(Failure.UNKNOWN_FIELD)
    return {
        **_about(report.manifest),
        "record": {
            "object": report.batch.object,
            "pos": report.pos,
            "batch_key": report.batch.batch_key,
        },
        "fields": [
            {"name": f.name, "state": f.state, "offset": f.offset, "length": f.length}
            for f in fields
        ],
    }


def _batch(args: argparse.Namespace, trusted: str) -> dict[str, CanonicalValue]:
    signed = read_signed(_read(args.document))
    manifest = _check_signed(signed, trusted, allow_dev_key=args.allow_dev_key)
    checked = verify_landing(manifest, args.landing)
    return {
        **_about(manifest),
        "batches": [
            {"object": b.object, "batch_key": b.batch_key, "objects": n, "records": b.record_count}
            for b, n in checked
        ],
    }


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        trusted = _trusted(args.trust_key)
        _emit(_record(args, trusted) if args.mode == "record" else _batch(args, trusted))
    except VerificationError as failed:
        report: dict[str, CanonicalValue] = {
            "verdict": "REFUSED" if failed.failure.refused else "FAILED",
            "reason": failed.failure.value,
        }
        if failed.batch is not None:
            report["batch"] = {"object": failed.batch[0], "batch_key": failed.batch[1]}
        _emit(report)
        return 2 if failed.failure.refused else 1
    return 0
