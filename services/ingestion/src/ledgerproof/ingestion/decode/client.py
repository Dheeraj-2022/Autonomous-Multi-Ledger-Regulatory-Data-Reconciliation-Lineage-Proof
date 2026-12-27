"""``RecordCore`` over a child process, and the parent's checks on what the child claims.

The child is untrusted (design TB3). Its reply is used only if its spans and its Arrow schema
message are, byte for byte, the ones the parent made itself, every span is matched to exactly
one row or reject, and the rows are valid Arrow. Values inside a row are the one thing only a
second decoder could check; the control totals do that later.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
import time
from collections.abc import Sequence
from typing import BinaryIO, Final

import pyarrow as pa

from ledgerproof.ingestion.contract.model import SourceContract
from ledgerproof.ingestion.decode.frames import MAX_CHUNK_BYTES, RecordSpan, split_records
from ledgerproof.ingestion.decode.protocol import (
    REJECT_BYTES,
    DecodeResult,
    Expected,
    decode_reply,
    encode_request,
    expect,
)
from ledgerproof.ingestion.decode.reference import arrow_schema, commit_entries
from ledgerproof.ingestion.decode.worker import EXIT_MEMORY
from ledgerproof.ingestion.errors import IngestError, ReasonCode

_WORKER: Final = "ledgerproof.ingestion.decode.worker"
_REAP_SECONDS: Final = 10  # after the kill, one allowance for everything left to end
_READ_BYTES: Final = 1024 * 1024
_LOG: Final = logging.getLogger(__name__)


def _send(pipe: BinaryIO, request: bytes) -> None:
    try:
        with pipe:  # closed even when the write fails
            pipe.write(request)
    except OSError:  # the child has gone; its exit code says why
        pass


def _reply_bound(chunk_length: int, expected: Expected, contract: SourceContract) -> int:
    """The most bytes an honest reply to this chunk has.

    The spans are the parent's own, so their message is known exactly, and there is at most
    one fixed-width reject per span. In the rows a value and its key are copies of chunk
    bytes, and every other column costs a fixed width, except that a missing field adds its
    name.
    """
    row = 64 + sum(32 + len(field.name) for field in contract.fields)
    records = len(expected.spans)
    rows = 64 * 1024 + 1024 * len(contract.fields) + 2 * chunk_length + records * row
    lengths = 3 * 4  # one length prefix per message
    return lengths + len(expected.spans_message) + records * REJECT_BYTES + rows


def expect_reply(chunk: bytes, contract: SourceContract) -> Expected:
    """The parent's own framing of the chunk: it bounds the reply and is what it is held to."""
    found = split_records(chunk, len(contract.fields), contract.key_positions)
    fields = [field.name for field in contract.fields]
    return expect([span for span, _ in found], fields, arrow_schema(contract))


def check_reply(data: bytes | bytearray, expected: Expected) -> DecodeResult:
    """Everything the parent checks in a reply before it uses any of it."""
    result = decode_reply(data, expected)
    _check(result)
    return result


class ProcessRecordCore:
    """One child per ``decode``. ``commit`` stays here: the child never sees a key.

    ``timeout_s`` bounds the exchange with the child. If the child or its pipes must then be
    collected, that takes up to 10 s more. The parent's own framing of the chunk and parsing of
    the reply are outside both.

    ``max_rss_bytes`` is not resident memory: it is the child's address space on Linux
    (``RLIMIT_AS``), which counts what is only reserved, and its committed memory on Windows.
    ``max_output_bytes`` caps the reply on top of the bound worked out from each chunk.
    """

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
        expected = expect_reply(chunk, contract)
        limit = min(_reply_bound(len(chunk), expected, contract), self._max_output_bytes)
        output = self._exchange(encode_request(chunk, contract), limit, contract.object)
        return check_reply(output, expected)

    def commit(
        self, chunk: bytes, spans: Sequence[RecordSpan], k_batch: bytes, start: int, schema: str
    ) -> list[bytes]:
        return commit_entries(chunk, spans, k_batch, start, schema)

    def _exchange(self, request: bytes, limit: int, source_object: str) -> bytearray:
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
            while len(output) <= limit:
                data = stdout.read(min(_READ_BYTES, limit + 1 - len(output)))
                if not data:
                    return
                output.extend(data)

        # Threads, because Windows cannot wait on a pipe with a timeout.
        sender = threading.Thread(target=_send, args=(child.stdin, request), daemon=True)
        receiver = threading.Thread(target=receive, daemon=True)
        deadline = time.monotonic() + self._timeout_s
        try:
            try:
                sender.start()
                receiver.start()
            except RuntimeError:  # no thread to be had: the decoder cannot be run
                raise IngestError(ReasonCode.DECODER_CRASHED) from None
            receiver.join(self._timeout_s)
            if receiver.is_alive():
                raise IngestError(ReasonCode.DECODER_TIMEOUT)
            if len(output) > limit:
                raise IngestError(ReasonCode.DECODER_OVERSIZE)
            try:
                status = child.wait(max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                raise IngestError(ReasonCode.DECODER_TIMEOUT) from None
        finally:
            reaped = _reap(child, (sender, receiver))
            if sender.ident is None:  # never started, so nothing else will close it
                child.stdin.close()
            if receiver.is_alive():  # close() would wait for its read, so the pipe stays open
                _LOG.warning(
                    "%s decoder_reader_outlived_reap object=%s pid=%d",
                    ReasonCode.DECODER_TIMEOUT.value,
                    source_object,
                    child.pid,
                )
            else:
                stdout.close()
            if not reaped:
                raise IngestError(ReasonCode.DECODER_TIMEOUT)
        if status == EXIT_MEMORY:
            raise IngestError(ReasonCode.DECODER_OVERSIZE)
        if status != 0:
            raise IngestError(ReasonCode.DECODER_CRASHED)
        return output


def _reap(child: subprocess.Popen[bytes], threads: Sequence[threading.Thread]) -> bool:
    """Kill the child and collect it and the pipe threads, within one allowance.

    ``False`` if the child's exit could not be collected.
    """
    child.kill()  # a no-op once it has been waited for
    until = time.monotonic() + _REAP_SECONDS
    reaped = True
    try:
        child.wait(_REAP_SECONDS)
    except subprocess.TimeoutExpired:
        reaped = False
    for thread in threads:
        if thread.ident is None:  # it never started
            continue
        thread.join(max(0, until - time.monotonic()))
    return reaped


def _check(result: DecodeResult) -> None:
    """Refuse rows and rejects that do not account for the parent's spans, one for one.

    ``decode_reply`` has already held the rows to the parent's own schema and their number
    to the spans less the rejects, before anything turned a row into a Python object.
    """
    spans = result.spans
    rows = result.rows
    try:
        rows.validate(full=True)
    except pa.ArrowException:
        raise _refused() from None

    unclaimed = {span.offset: span for span in spans}
    for reject in result.rejects:
        if reject.index >= len(spans):  # unsigned on the wire, so never below 0
            raise _refused()
        if unclaimed.pop(spans[reject.index].offset, None) is None:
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
    # None is left over: the counts matched, and every claim took a span of its own.


def _refused() -> IngestError:
    return IngestError(ReasonCode.DECODER_PROTOCOL)
