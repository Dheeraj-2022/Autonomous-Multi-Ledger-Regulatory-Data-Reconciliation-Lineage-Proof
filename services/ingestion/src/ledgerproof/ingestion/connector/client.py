"""``HostClient``: any connector, run in a child process, behind the same protocol.

The child gets an empty environment and its configuration over stdin. Every call has one
overall deadline; a child that misses it, dies or answers nonsense is killed, and the parent
carries on with a typed error.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
import threading
from collections.abc import Sequence
from types import TracebackType
from typing import Final, Self, TypeVar

from pydantic import SecretStr, ValidationError

from ledgerproof.ingestion.connector import base, host
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.types import ObjectName

_HOST: Final = "ledgerproof.ingestion.connector.host"
_REAP_SECONDS: Final = 10
_T = TypeVar("_T")


def child_environment() -> dict[str, str]:
    """Nothing is inherited. Windows alone needs ``SystemRoot`` to open a socket."""
    root = os.environ.get("SYSTEMROOT")
    return {} if root is None else {"SYSTEMROOT": root}


class HostClient:
    """``factory`` is ``module:function``; ``config`` is the text that function takes."""

    def __init__(
        self,
        factory: str,
        config: SecretStr,
        *,
        timeout_s: int = 120,
        argv: Sequence[str] | None = None,
    ) -> None:
        self._timeout_s = timeout_s
        self._lock = threading.Lock()
        try:
            self._child = subprocess.Popen(  # noqa: S603 -- our own interpreter, no shell
                [sys.executable, "-I", "-m", _HOST] if argv is None else list(argv),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,  # never logged: it may quote source values
                env=child_environment(),
                close_fds=True,
            )
        except OSError:
            raise IngestError(ReasonCode.SOURCE_HOST_CRASHED) from None
        init = host.Init(factory=factory, config=config)
        try:
            self._exchange(init.model_dump_json().encode())
        except IngestError:
            self.close()
            raise

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self.close()

    def kill(self) -> None:
        self._child.kill()
        try:
            self._child.wait(_REAP_SECONDS)
        except subprocess.TimeoutExpired:
            raise IngestError(ReasonCode.SOURCE_TIMEOUT) from None

    def close(self) -> None:
        """Close the pipes; a child that does not then leave is killed."""
        stdin, stdout = self._child.stdin, self._child.stdout
        assert stdin is not None  # noqa: S101 -- PIPE was asked for
        assert stdout is not None  # noqa: S101
        with contextlib.suppress(OSError):  # unsent bytes to a child that has gone
            stdin.close()
        try:
            self._child.wait(_REAP_SECONDS)
        except subprocess.TimeoutExpired:
            self.kill()
        stdout.close()

    def _exchange(self, payload: bytes) -> host.Reply:
        """Send one message and take one reply, within the deadline."""
        with self._lock:
            stdin, stdout = self._child.stdin, self._child.stdout
            assert stdin is not None  # noqa: S101
            assert stdout is not None  # noqa: S101
            if self._child.poll() is not None or stdin.closed:
                raise IngestError(ReasonCode.SOURCE_HOST_CRASHED)
            received: list[bytes | None] = []
            failures: list[IngestError] = []

            def talk() -> None:
                try:
                    host.write_message(stdin, payload)
                    received.append(host.read_message(stdout))
                except IngestError as error:
                    failures.append(error)
                except OSError:  # the child has gone
                    received.append(None)

            # A thread, because Windows cannot wait on a pipe with a timeout.
            talker = threading.Thread(target=talk, daemon=True)
            talker.start()
            talker.join(self._timeout_s)
            if talker.is_alive():
                self.kill()
                talker.join(_REAP_SECONDS)
                raise IngestError(ReasonCode.SOURCE_TIMEOUT)
            if failures:
                self.kill()
                raise failures[0]
            if not received or received[0] is None:
                self.kill()
                raise IngestError(ReasonCode.SOURCE_HOST_CRASHED)
            try:
                reply = host.Reply.model_validate_json(received[0])
            except ValidationError:
                self.kill()
                raise IngestError(ReasonCode.SOURCE_HOST_PROTOCOL) from None
        if not reply.ok:
            code = reply.code or ReasonCode.SOURCE_HOST_PROTOCOL
            raise IngestError(code, **reply.ids)
        return reply

    def _call(self, request: host.Request) -> object:
        reply = self._exchange(request.model_dump_json().encode())
        try:
            return host.RESULTS[request.method].validate_json(
                host.RESULT_TEXT.dump_json(reply.result)
            )
        except ValidationError:
            self.kill()
            raise IngestError(ReasonCode.SOURCE_HOST_PROTOCOL) from None

    def capabilities(self) -> base.Capabilities:
        return _as(base.Capabilities, self._call(host.Request(method="capabilities")))

    def health(self) -> base.Health:
        return _as(base.Health, self._call(host.Request(method="health")))

    def check_read_only(self) -> base.ReadOnlyEvidence:
        return _as(base.ReadOnlyEvidence, self._call(host.Request(method="check_read_only")))

    def describe(self, obj: ObjectName) -> base.SchemaDescription:
        request = host.Request(method="describe", obj=obj)
        return _as(base.SchemaDescription, self._call(request))

    def acquire_cut(self) -> base.Cut:
        return _as(base.Cut, self._call(host.Request(method="acquire_cut")))

    def read_chunk(
        self,
        obj: ObjectName,
        cut: base.Cut,
        after: bytes | None,
        limit: int,
        *,
        max_bytes: int = base.CHUNK_BYTES,
    ) -> base.RawChunk:
        request = host.Request(
            method="read_chunk", obj=obj, cut=cut, after=after, limit=limit, max_bytes=max_bytes
        )
        return _as(base.RawChunk, self._call(request))

    def control_totals(self, obj: ObjectName, cut: base.Cut) -> tuple[base.ControlTotal, ...]:
        made = self._call(host.Request(method="control_totals", obj=obj, cut=cut))
        assert isinstance(made, tuple)  # noqa: S101 -- the adapter built it
        return tuple(_as(base.ControlTotal, total) for total in made)

    def close_status(self, scope: base.CloseScope, cut: base.Cut | None = None) -> base.CloseStatus:
        request = host.Request(method="close_status", scope=scope, cut=cut)
        return _as(base.CloseStatus, self._call(request))

    def release_cut(self, cut: base.Cut) -> None:
        self._call(host.Request(method="release_cut", cut=cut))


def _as(kind: type[_T], value: object) -> _T:  # noqa: UP047 -- semgrep cannot read PEP 695
    """The adapter of the method already validated the value; this only tells mypy."""
    assert isinstance(value, kind)  # noqa: S101
    return value
