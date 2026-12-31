"""The child process that runs one connector (design TB2).

Messages are a ``u32be`` length and then JSON. The first one names the connector and carries
its configuration, secrets included: neither the command line nor the environment does. The
child answers with a result or a reason code, never with the text of an exception.
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from collections.abc import Callable, Mapping
from typing import IO, Annotated, Final, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    JsonValue,
    SecretStr,
    TypeAdapter,
    ValidationError,
    field_serializer,
)

from ledgerproof.ingestion.connector import base
from ledgerproof.ingestion.errors import (
    UNSAFE_ID,
    IngestError,
    ReasonCode,
    is_safe_identifier,
)
from ledgerproof.ingestion.types import ObjectName

MAX_MESSAGE_BYTES: Final = 128 * 1024 * 1024  # a full chunk in base64, and its keys
_LENGTH: Final = 4
_PRODUCT: Final = "ledgerproof.ingestion.connectors."

ConnectorFactory = Callable[[str], base.SourceConnector]
Loader = Callable[[str], ConnectorFactory]
Method = Literal[
    "capabilities",
    "health",
    "check_read_only",
    "describe",
    "acquire_cut",
    "read_chunk",
    "control_totals",
    "close_status",
    "release_cut",
]
RESULTS: Final[Mapping[Method, TypeAdapter[object]]] = {
    "capabilities": TypeAdapter(base.Capabilities),
    "health": TypeAdapter(base.Health),
    "check_read_only": TypeAdapter(base.ReadOnlyEvidence),
    "describe": TypeAdapter(base.SchemaDescription),
    "acquire_cut": TypeAdapter(base.Cut),
    "read_chunk": TypeAdapter(base.RawChunk),
    "control_totals": TypeAdapter(tuple[base.ControlTotal, ...]),
    "close_status": TypeAdapter(base.CloseStatus),
    "release_cut": TypeAdapter(None),
}
# A reply's result, back to text, so that the method's adapter validates it in JSON mode.
RESULT_TEXT: Final[TypeAdapter[JsonValue]] = TypeAdapter(JsonValue)


class _Message(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", ser_json_bytes="base64", val_json_bytes="base64"
    )


class Init(_Message):
    factory: str
    config: SecretStr  # masked in any repr; only the wire form carries it

    @field_serializer("config", when_used="json")
    def _reveal(self, config: SecretStr) -> str:
        return config.get_secret_value()


class Request(_Message):
    method: Method
    obj: ObjectName | None = None
    cut: base.Cut | None = None
    after: bytes | None = None
    limit: int | None = None
    max_bytes: int = base.CHUNK_BYTES
    scope: base.CloseScope | None = None


def _id_name(name: str) -> str:
    """The names of a reply's ids become keyword arguments of the parent's error."""
    if name != UNSAFE_ID and (name == "code" or not is_safe_identifier(name)):
        msg = "not an id name"
        raise ValueError(msg)
    return name


class Reply(_Message):
    ok: bool
    result: JsonValue = None
    code: ReasonCode | None = None
    ids: dict[Annotated[str, AfterValidator(_id_name)], str] = {}


def _protocol() -> IngestError:
    return IngestError(ReasonCode.SOURCE_HOST_PROTOCOL)


def write_message(stream: IO[bytes], payload: bytes) -> None:
    if len(payload) > MAX_MESSAGE_BYTES:
        raise _protocol()
    stream.write(len(payload).to_bytes(_LENGTH, "big") + payload)
    stream.flush()


def _read_exactly(stream: IO[bytes], size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        more = stream.read(size - len(data))
        if not more:
            break
        data.extend(more)
    return bytes(data)


def read_message(stream: IO[bytes]) -> bytes | None:
    """The next message, or ``None`` when the stream ended between two messages."""
    header = _read_exactly(stream, _LENGTH)
    if not header:
        return None
    size = int.from_bytes(header, "big")
    if len(header) != _LENGTH or size > MAX_MESSAGE_BYTES:
        raise _protocol()
    payload = _read_exactly(stream, size)
    if len(payload) != size:
        raise _protocol()
    return payload


def load_factory(factory: str) -> ConnectorFactory:
    """``module:function`` of a product connector; nothing else can be named."""
    module, _, name = factory.partition(":")
    if not module.startswith(_PRODUCT) or not name.isidentifier():
        raise IngestError(ReasonCode.SOURCE_REQUEST_INVALID)
    try:
        made: ConnectorFactory = getattr(importlib.import_module(module), name)
    except (ImportError, AttributeError):
        raise IngestError(ReasonCode.SOURCE_REQUEST_INVALID) from None
    return made


def _call(connector: base.SourceConnector, request: Request) -> object:  # noqa: PLR0911
    obj, cut = request.obj, request.cut
    match request.method:
        case "capabilities":
            return connector.capabilities()
        case "health":
            return connector.health()
        case "check_read_only":
            return connector.check_read_only()
        case "acquire_cut":
            return connector.acquire_cut()
        case "describe" if obj is not None:
            return connector.describe(obj)
        case "read_chunk" if obj is not None and cut is not None and request.limit is not None:
            return connector.read_chunk(
                obj, cut, request.after, request.limit, max_bytes=request.max_bytes
            )
        case "control_totals" if obj is not None and cut is not None:
            return connector.control_totals(obj, cut)
        case "close_status" if request.scope is not None:
            return connector.close_status(request.scope, cut)
        case "release_cut" if cut is not None:
            connector.release_cut(cut)
            return None
    raise IngestError(ReasonCode.SOURCE_REQUEST_INVALID)


def _failure(error: Exception) -> Reply:
    """A code and identifiers. The text of any other exception may quote a row: it stays here."""
    if isinstance(error, IngestError):
        return Reply(ok=False, code=error.code, ids=error.ids)
    if isinstance(error, ValidationError | json.JSONDecodeError):
        return Reply(ok=False, code=ReasonCode.SOURCE_REQUEST_INVALID)
    return Reply(ok=False, code=ReasonCode.SOURCE_FAILED)


def _send(writer: IO[bytes], reply: Reply) -> None:
    write_message(writer, reply.model_dump_json().encode())


def serve(reader: IO[bytes], writer: IO[bytes], *, load: Loader = load_factory) -> None:
    """Build the connector the first message names, then answer until the stream ends."""
    first = read_message(reader)
    if first is None:
        return
    try:
        init = Init.model_validate_json(first)
        connector = load(init.factory)(init.config.get_secret_value())
    except Exception as error:
        _send(writer, _failure(error))
        return
    _send(writer, Reply(ok=True))
    while (message := read_message(reader)) is not None:
        try:
            request = Request.model_validate_json(message)
            result = _call(connector, request)
            reply = Reply(ok=True, result=RESULTS[request.method].dump_python(result, mode="json"))
            _send(writer, reply)
        except Exception as error:
            _send(writer, _failure(error))


def main(*, load: Loader = load_factory) -> int:
    # The protocol keeps the real stdout; anything a library prints goes nowhere near it.
    writer = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    sys.stdout = sys.stderr
    with writer:
        serve(sys.stdin.buffer, writer, load=load)
    return 0


if __name__ == "__main__":
    sys.exit(main())
