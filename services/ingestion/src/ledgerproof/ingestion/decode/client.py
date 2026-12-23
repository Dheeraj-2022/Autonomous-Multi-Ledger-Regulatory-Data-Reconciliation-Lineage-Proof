"""``RecordCore`` over a child process, and the parent's checks on what the child claims.

The child is untrusted (design TB3). Its reply is used only after the parent has found the
same spans and native keys in the chunk itself, matched every span to exactly one row or
reject, and checked the rows against the contract's schema. Values inside a row are the one
thing only a second decoder could check; the control totals do that later.
"""

from __future__ import annotations

import subprocess
import sys
import threading
from collections.abc import Sequence
from typing import BinaryIO, Final

import pyarrow as pa

from ledgerproof.ingestion.contract.model import SourceContract
from ledgerproof.ingestion.decode.frames import (
    MAX_CHUNK_BYTES,
    RecordSpan,
    check_tiling,
    split_records,
)
from ledgerproof.ingestion.decode.protocol import DecodeResult, decode_reply, encode_request
from ledgerproof.ingestion.decode.reference import arrow_schema, commit_entries
from ledgerproof.ingestion.decode.worker import EXIT_MEMORY
from ledgerproof.ingestion.errors import IngestError, ReasonCode

_WORKER: Final = "ledgerproof.ingestion.decode.worker"
_REAP_SECONDS: Final = 10
_READ_BYTES: Final = 1024 * 1024


def _send(pipe: BinaryIO, request: bytes) -> None:
    try:
        with pipe:  # closed even when the write fails
            pipe.write(request)
    except OSError:  # the child has gone; its exit code says why
        pass


class ProcessRecordCore:
    """One child per ``decode``. ``commit`` stays here: the child never sees a key."""

    def __init__(
        self,
        argv: Sequence[str] | None = None,
        timeout_s: int = 120,
        max_rss_bytes: int = 2 * 1024**3,
        max_output_bytes: int = 256 * 1024**2,
    ) -> None:
        default = [sys.executable, "-I", "-m", _WORKER, "--max-rss-bytes", str(max_rss_bytes)]
        self._argv = default if argv is None else list(argv)
        self._timeout_s = timeout_s
        self._max_output_bytes = max_output_bytes

    def decode(self, chunk: bytes, contract: SourceContract) -> DecodeResult:
        if len(chunk) > MAX_CHUNK_BYTES:
            raise IngestError(ReasonCode.DECODER_OVERSIZE)
        result = decode_reply(self._exchange(encode_request(chunk, contract)))
        _check(result, chunk, contract)
        return result

    def commit(
        self, chunk: bytes, spans: Sequence[RecordSpan], k_batch: bytes, start: int, schema: str
    ) -> list[bytes]:
        return commit_entries(chunk, spans, k_batch, start, schema)

    def _exchange(self, request: bytes) -> bytes:
        """Run one child and return its stdout, within the time and size limits."""
        try:
            child = subprocess.Popen(  # noqa: S603 -- our own interpreter, no shell
                self._argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,  # never logged: it may quote source bytes
                env={},  # no credential can be inherited
                close_fds=True,
            )
        except OSError:
            raise IngestError(ReasonCode.DECODER_CRASHED) from None
        assert child.stdin is not None  # noqa: S101 -- PIPE was asked for
        assert child.stdout is not None  # noqa: S101
        stdout = child.stdout
        output = bytearray()

        def receive() -> None:
            while len(output) <= self._max_output_bytes:
                data = stdout.read(_READ_BYTES)
                if not data:
                    return
                output.extend(data)

        # Threads, because Windows cannot wait on a pipe with a timeout.
        sender = threading.Thread(target=_send, args=(child.stdin, request), daemon=True)
        receiver = threading.Thread(target=receive, daemon=True)
        try:
            sender.start()
            receiver.start()
            receiver.join(self._timeout_s)
            if receiver.is_alive():
                raise IngestError(ReasonCode.DECODER_TIMEOUT)
            if len(output) > self._max_output_bytes:
                raise IngestError(ReasonCode.DECODER_OVERSIZE)
            try:
                status = child.wait(self._timeout_s)
            except subprocess.TimeoutExpired:
                raise IngestError(ReasonCode.DECODER_TIMEOUT) from None
        finally:
            child.kill()  # a no-op once it has been waited for
            child.wait(_REAP_SECONDS)
            sender.join(_REAP_SECONDS)
            receiver.join(_REAP_SECONDS)
            if not receiver.is_alive():  # close() would wait for a read still in progress
                stdout.close()
        if status == EXIT_MEMORY:
            raise IngestError(ReasonCode.DECODER_OVERSIZE)
        if status != 0:
            raise IngestError(ReasonCode.DECODER_CRASHED)
        return bytes(output)


def _check(result: DecodeResult, chunk: bytes, contract: SourceContract) -> None:
    """Refuse a reply that does not account for the chunk the parent sent."""
    check_tiling(result.spans, len(chunk))
    # Framing is cheap and simple, so the parent redoes it: the native key goes into the
    # proof, and a child must not be able to merge, split or re-key records.
    found = split_records(chunk, len(contract.fields), contract.key_positions)
    if result.spans != tuple(span for span, _ in found):
        raise _refused()
    rows = result.rows
    if not rows.schema.equals(arrow_schema(contract), check_metadata=True):
        raise _refused()
    try:
        rows.validate(full=True)
    except pa.ArrowException:
        raise _refused() from None

    names = {field.name for field in contract.fields}
    unclaimed = {span.offset: span for span in result.spans}
    for reject in result.rejects:
        if not 0 <= reject.index < len(result.spans):
            raise _refused()
        if reject.field is not None and reject.field not in names:
            raise _refused()
        if unclaimed.pop(result.spans[reject.index].offset, None) is None:
            raise _refused()
    claims = zip(
        rows.column("_lp_offset").to_pylist(),
        rows.column("_lp_length").to_pylist(),
        rows.column("_lp_native_key").to_pylist(),
        strict=True,
    )
    for offset, length, key in claims:
        span = unclaimed.pop(offset, None)
        # No native key means the record could not be framed to the contract: never a row.
        if span is None or not span.native_key or (length, key) != (span.length, span.native_key):
            raise _refused()
    if unclaimed:
        raise _refused()


def _refused() -> IngestError:
    return IngestError(ReasonCode.DECODER_PROTOCOL)
