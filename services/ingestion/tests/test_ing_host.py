"""The connector interface, the isolated host and its client, and the conformance checks.

Runs without the stack, against the small connector in ``ing_test_host.py``.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from types import ModuleType

import pytest
from pydantic import SecretStr

from ledgerproof.ingestion.connector import base, conformance, host
from ledgerproof.ingestion.connector.client import HostClient
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.types import ObjectName

SCRIPT = Path(__file__).resolve().parent / "ing_test_host.py"
ROWS = ObjectName("rows")


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("ing_test_host", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


support = _load_script()


def config(mode: str = "ok") -> SecretStr:
    return SecretStr(json.dumps({"mode": mode, "password": "hunter2"}))


@contextmanager
def client(mode: str = "ok", timeout_s: int = 30) -> Iterator[HostClient]:
    argv = [sys.executable, "-I", str(SCRIPT)]
    with HostClient(support.FACTORY, config(mode), timeout_s=timeout_s, argv=argv) as made:
        yield made


def code_of(call: Callable[[], object]) -> ReasonCode:
    with pytest.raises(IngestError) as caught:
        call()
    text = "".join(traceback.format_exception(caught.value))
    leaked = "hunter2" in text or "1.10" in text
    assert not leaked
    return caught.value.code


def test_every_method_crosses_the_process_boundary() -> None:
    with client() as remote:
        assert remote.capabilities().objects == (ROWS,)
        health = remote.health()
        assert health.ok
        assert remote.check_read_only().role == "reader"
        assert remote.describe(ROWS).native_key == ("k",)
        cut = remote.acquire_cut()
        first = remote.read_chunk(ROWS, cut, None, 4)
        local = support.RowsConnector("{}")
        local_cut = local.acquire_cut()
        assert first == local.read_chunk(ROWS, local_cut, None, 4)
        assert len(remote.read_chunk(ROWS, cut, None, 4, max_bytes=1).native_keys) == 1
        rest = remote.read_chunk(ROWS, cut, first.native_keys[-1], 100)
        assert len(rest.native_keys) == 5
        assert remote.control_totals(ROWS, cut)[0].unscaled == 10**45
        scope = base.CloseScope(legal_entity="E", ledger="L", period="2026-01")
        assert remote.close_status(scope).close_epoch == 1
        assert remote.close_status(scope, cut).close_epoch == 2  # the cut crosses too
        remote.release_cut(cut)
        assert code_of(lambda: remote.read_chunk(ROWS, cut, None, 1)) is ReasonCode.CUT_LOST


# All a child may have. Windows needs SystemRoot to open a socket. Elsewhere the child is given
# nothing, and CPython itself then sets LC_CTYPE (C locale coercion, PEP 538).
CHILD_NAMES = {"SYSTEMROOT"} if sys.platform == "win32" else {"LC_CTYPE"}
SENTINEL = "LPI_TEST_SECRET_PASSWORD"


def test_the_child_gets_an_empty_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(SENTINEL, "hunter2")
    with client() as remote:
        # Names only: the child never sends a value.
        names = {n.upper() for n in remote.health().server_version.split(",") if n}
    assert names == CHILD_NAMES
    assert SENTINEL not in names
    inherited = {name.upper() for name in os.environ} - CHILD_NAMES
    assert SENTINEL in inherited
    assert not names & inherited


def test_driver_crash_is_contained() -> None:
    with client() as remote:
        remote.kill()
        assert code_of(remote.health) is ReasonCode.SOURCE_HOST_CRASHED
        assert code_of(remote.capabilities) is ReasonCode.SOURCE_HOST_CRASHED
    with client("die") as dying:
        assert code_of(dying.health) is ReasonCode.SOURCE_HOST_CRASHED
    with client() as alive:
        assert alive.health().ok


def test_a_call_past_its_deadline_kills_the_host() -> None:
    with client("hang", timeout_s=5) as remote:
        assert code_of(remote.health) is ReasonCode.SOURCE_TIMEOUT
        assert code_of(remote.health) is ReasonCode.SOURCE_HOST_CRASHED


def test_errors_cross_as_codes_and_identifiers_only() -> None:
    with client("typed") as remote:
        with pytest.raises(IngestError) as caught:
            remote.health()
        assert caught.value.code is ReasonCode.SOURCE_TIMEOUT
        assert caught.value.ids == {"object": "rows"}
    with client("boom") as remote:
        assert code_of(remote.health) is ReasonCode.SOURCE_FAILED
        assert remote.capabilities().connector == "test-rows"


def test_a_host_that_cannot_start_is_typed() -> None:
    missing = [str(SCRIPT.parent / "no-such-python")]
    assert (
        code_of(lambda: HostClient(support.FACTORY, config(), argv=missing))
        is ReasonCode.SOURCE_HOST_CRASHED
    )
    quits = [sys.executable, "-I", "-c", "raise SystemExit(1)"]
    assert (
        code_of(lambda: HostClient(support.FACTORY, config(), argv=quits))
        is ReasonCode.SOURCE_HOST_CRASHED
    )
    argv = [sys.executable, "-I", str(SCRIPT)]
    assert (
        code_of(lambda: HostClient("test:other", config(), argv=argv))
        is ReasonCode.SOURCE_REQUEST_INVALID
    )


@pytest.mark.parametrize(
    "reply",
    [
        "sys.stdout.buffer.write(b'\\xff\\xff\\xff\\xff'); sys.stdout.flush()",
        "sys.stdout.buffer.write(b'\\0\\0\\0\\x02{{'); sys.stdout.flush()",
    ],
)
def test_a_garbled_or_oversize_reply_is_refused(reply: str) -> None:
    code = f"import sys,time; {reply}; time.sleep(30)"
    argv = [sys.executable, "-I", "-c", code]
    assert (
        code_of(lambda: HostClient(support.FACTORY, config(), argv=argv, timeout_s=20))
        is ReasonCode.SOURCE_HOST_PROTOCOL
    )


def test_the_default_host_loads_only_product_connectors() -> None:
    for factory in ("os:system", "ledgerproof.ingestion.connectors.nothing:create", "x"):
        call = partial(HostClient, factory, config())
        assert code_of(call) is ReasonCode.SOURCE_REQUEST_INVALID


def _message(payload: bytes) -> bytes:
    stream = io.BytesIO()
    host.write_message(stream, payload)
    return stream.getvalue()


def _serve(*messages: bytes, mode: str = "ok") -> list[dict[str, object]]:
    """The host loop in this process, so that its every branch is seen."""
    init = host.Init(factory=support.FACTORY, config=config(mode))
    reader = io.BytesIO(b"".join(map(_message, (init.model_dump_json().encode(), *messages))))
    writer = io.BytesIO()
    host.serve(reader, writer, load=support.load)
    writer.seek(0)
    replies = []
    while (reply := host.read_message(writer)) is not None:
        replies.append(json.loads(reply))
    return replies


def test_serve_answers_each_request_and_refuses_bad_ones() -> None:
    cut = {"kind": "test", "value": "cut-1", "strength": "SNAPSHOT"}
    scope = {"legal_entity": "E", "ledger": "L", "period": "2026-01"}
    requests = [
        {"method": "capabilities"},
        {"method": "health"},
        {"method": "check_read_only"},
        {"method": "describe", "obj": "rows"},
        {"method": "acquire_cut"},
        {"method": "read_chunk", "obj": "rows", "cut": cut, "limit": 3},
        {"method": "control_totals", "obj": "rows", "cut": cut},
        {"method": "close_status", "scope": scope},
        {"method": "release_cut", "cut": cut},
    ]
    replies = _serve(*(json.dumps(r).encode() for r in requests))
    assert [r["ok"] for r in replies] == [True] * (len(requests) + 1)
    for bad in (b"{", b'{"method": "delete_everything"}', b'{"method": "describe"}'):
        assert _serve(bad)[1]["code"] == "SOURCE_REQUEST_INVALID"
    assert _serve(b'{"method": "health"}', mode="boom")[1]["code"] == "SOURCE_FAILED"


def test_serve_ends_on_a_bad_start() -> None:
    writer = io.BytesIO()
    host.serve(io.BytesIO(), writer, load=support.load)
    assert writer.getvalue() == b""
    host.serve(io.BytesIO(_message(b"{")), writer, load=support.load)
    assert b"SOURCE_REQUEST_INVALID" in writer.getvalue()


@pytest.mark.parametrize("data", [b"\0\0", b"\0\0\0\x05ab", b"\xff\xff\xff\xff"])
def test_a_truncated_or_oversize_message_is_refused(data: bytes) -> None:
    assert code_of(lambda: host.read_message(io.BytesIO(data))) is ReasonCode.SOURCE_HOST_PROTOCOL


def test_an_oversize_message_is_not_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(host, "MAX_MESSAGE_BYTES", 4)
    assert (
        code_of(lambda: host.write_message(io.BytesIO(), b"12345"))
        is ReasonCode.SOURCE_HOST_PROTOCOL
    )


def test_conformance_passes_a_sound_connector_in_and_out_of_process() -> None:
    report = conformance.run(lambda: support.RowsConnector("{}"))
    assert report.records == {ROWS: 9}
    with client() as remote:
        assert conformance.run(lambda: remote) == report


@pytest.mark.parametrize(
    ("mode", "check"),
    [
        ("unhealthy", "health"),
        ("repeats", "keys"),
        ("wrong_key", "keys"),
        ("restart_differs", "restart"),
        ("small_restart_skips", "restart"),
        ("small_pages_end_early", "restart"),
        ("never_lost", "release"),
        ("ignores_max_bytes", "bytes"),
    ],
)
def test_conformance_catches_each_defect(mode: str, check: str) -> None:
    with pytest.raises(IngestError) as caught:
        conformance.run(lambda: support.RowsConnector(json.dumps({"mode": mode})))
    assert caught.value.code is ReasonCode.CONNECTOR_NONCONFORMANT
    assert caught.value.ids["check"] == check


@pytest.mark.parametrize("mode", ["small_restart_skips", "small_pages_end_early"])
def test_conformance_catches_small_page_defects_in_a_large_object(mode: str) -> None:
    """The small-page checks are bounded, but still see a defect at their page boundaries."""
    with pytest.raises(IngestError) as caught:
        conformance.run(lambda: support.RowsConnector(json.dumps({"mode": mode, "rows": 5000})))
    assert caught.value.ids["check"] == "restart"


def test_conformance_certifies_an_empty_object() -> None:
    assert conformance.run(lambda: support.RowsConnector('{"rows": 0}')).records == {ROWS: 0}


def test_conformance_certifies_a_large_object_in_a_bounded_number_of_reads() -> None:
    """A real ledger must pass within one cut: the reads grow with the object only at large
    pages, never at the small page (gate-L01 failed CUT_LOST at 20,000 lines on 2026-12-28)."""
    rows = 25_000
    connector = support.RowsConnector(json.dumps({"rows": rows}))
    report = conformance.run(lambda: connector)
    assert report.records == {ROWS: rows}
    assert connector.small_pages <= 2 * (conformance.SMALL_SAMPLE_PAGES + 1)
    assert connector.reads - connector.small_pages <= 2 * (rows // 1000 + 2) + 1


def test_the_child_leaves_when_its_parent_closes_the_pipe() -> None:
    init = host.Init(factory="x", config=SecretStr("{}")).model_dump_json().encode()
    done = subprocess.run(
        [sys.executable, "-I", str(SCRIPT)],
        input=_message(init),
        capture_output=True,
        env={},
        timeout=60,
        check=False,
    )
    assert done.returncode == 0
    assert b"SOURCE_REQUEST_INVALID" in done.stdout


def test_the_first_message_hides_the_configuration_in_its_repr() -> None:
    init = host.Init(factory="x", config=config())
    leaked = "hunter2" in repr(init) + str(init) + repr(init.model_dump())
    assert not leaked
    assert b"hunter2" in init.model_dump_json().encode()  # the wire does carry it


@pytest.mark.parametrize("name", ["code", "a b", "../x"])
def test_a_reply_whose_id_has_a_bad_name_is_refused(name: str) -> None:
    reply = json.dumps({"ok": False, "code": "CUT_LOST", "ids": {name: "x"}}).encode()
    script = (
        "import sys, time\n"
        f"m = {reply!r}\n"
        "sys.stdout.buffer.write(len(m).to_bytes(4, 'big') + m)\n"
        "sys.stdout.flush()\n"
        "time.sleep(30)\n"
    )
    argv = [sys.executable, "-I", "-c", script]
    call = partial(HostClient, support.FACTORY, config(), argv=argv, timeout_s=20)
    assert code_of(call) is ReasonCode.SOURCE_HOST_PROTOCOL


def test_an_unsafe_id_still_crosses_as_unsafe() -> None:
    error = IngestError(ReasonCode.CUT_LOST, **{"a b": "c d"})
    reply = host.Reply(ok=False, code=error.code, ids=error.ids)
    assert reply.ids == {"<unsafe>": "<unsafe>"}


def test_a_child_that_outlives_its_kill_is_a_typed_error(monkeypatch: pytest.MonkeyPatch) -> None:
    with client() as remote:
        process = remote._child
        wait = process.wait

        def never(timeout: float | None = None) -> int:
            raise subprocess.TimeoutExpired("host", timeout or 0)

        monkeypatch.setattr(process, "wait", never)
        assert code_of(remote.kill) is ReasonCode.SOURCE_TIMEOUT
        monkeypatch.setattr(process, "wait", wait)
