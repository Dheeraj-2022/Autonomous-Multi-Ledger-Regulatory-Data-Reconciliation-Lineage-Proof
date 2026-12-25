"""``RecordCore`` over a child process, and the parent's checks on what the child claims.

The child is untrusted (design TB3). Its reply is used only after the parent has found the
same spans and native keys in the chunk itself, matched every span to exactly one row or
reject, and checked the rows against the contract's schema. Values inside a row are the one
thing only a second decoder could check; the control totals do that later.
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
_REAP_SECONDS: Final = 10  # after the kill, one allowance for everything left to end
_READ_BYTES: Final = 1024 * 1024
_LOG: Final = logging.getLogger(__name__)


def _send(pipe: BinaryIO, request: bytes) -> None:
    try:
        with pipe:  # closed even when the write fails
            pipe.write(request)
    except OSError:  # the child has gone; its exit code says why
        pass


def _reply_bounds(
    chunk_length: int, spans: Sequence[RecordSpan], contract: SourceContract
) -> tuple[int, int]:
    """The most bytes an honest reply to this chunk has: its header, and the whole of it.

    ``spans`` are the parent's own. In the header a span is its two numbers and its key in
    hex, and at most one reject names one field. In the rows a value and its key are copies
    of chunk bytes, and every other column costs a fixed width, except that a missing field
    adds its name.
    """
    longest = max(len(field.name) for field in contract.fields)
    header = 256 + sum(160 + longest + 2 * len(span.native_key) for span in spans)
    row = 64 + sum(32 + len(field.name) for field in contract.fields)
    rows = 64 * 1024 + 1024 * len(contract.fields) + 2 * chunk_length + len(spans) * row
    return header, header + rows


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
        # Framed here first: it bounds the reply, and it is what the reply is held to.
        found = split_records(chunk, len(contract.fields), contract.key_positions)
        spans = tuple(span for span, _ in found)
        header_bytes, reply_bytes = _reply_bounds(len(chunk), spans, contract)
        limit = min(reply_bytes, self._max_output_bytes)
        output = self._exchange(encode_request(chunk, contract), limit, contract.object)
        result = decode_reply(output, max_header_bytes=header_bytes, max_records=len(spans))
        _check(result, chunk, spans, contract)
        return result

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


def _check(
    result: DecodeResult, chunk: bytes, spans: tuple[RecordSpan, ...], contract: SourceContract
) -> None:
    """Refuse a reply that does not account for the chunk the parent sent."""
    check_tiling(result.spans, len(chunk))
    # Framing is cheap and simple, so the parent redoes it: the native key goes into the
    # proof, and a child must not be able to merge, split or re-key records.
    if result.spans != spans:
        raise _refused()
    rows = result.rows
    # Counted before anything turns a row into a Python object.
    if rows.num_rows + len(result.rejects) != len(spans):
        raise _refused()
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
    # None is left over: the counts matched, and every claim took a span of its own.


def _refused() -> IngestError:
    return IngestError(ReasonCode.DECODER_PROTOCOL)
