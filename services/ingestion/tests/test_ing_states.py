"""Run states (design.md section 2), identifiers and typed errors."""

from __future__ import annotations

import copy
import itertools
import pickle
import traceback
from collections.abc import Callable

import pytest

from ledgerproof.ingestion.errors import UNSAFE_ID, IngestError, ReasonCode
from ledgerproof.ingestion.states import (
    LEGAL_TRANSITIONS,
    Completeness,
    CutStrength,
    Independence,
    RunState,
    assert_transition,
)
from ledgerproof.ingestion.types import checked_close_epoch, checked_identifier

# Transcribed by hand from design.md section 2, not derived from the implementation.
BEFORE_SEAL = ("DETECTED", "PINNED", "EXTRACTING", "LANDED", "DECODED", "PROVED", "HELD")
FORWARD = (
    ("DETECTED", "PINNED"),
    ("PINNED", "EXTRACTING"),
    ("EXTRACTING", "LANDED"),
    ("LANDED", "DECODED"),
    ("DECODED", "PROVED"),
    ("PROVED", "SEALED"),
    ("PROVED", "HELD"),
    ("HELD", "SEALED"),
    ("SEALED", "PUBLISHED"),
)
LEGAL = frozenset(
    [
        *FORWARD,
        *((state, "FAILED") for state in BEFORE_SEAL),
        *((state, "ABANDONED") for state in BEFORE_SEAL),
        *(("FAILED", state) for state in BEFORE_SEAL),
        ("FAILED", "ABANDONED"),
    ]
)


def test_run_states() -> None:
    assert [state.value for state in RunState] == [
        "DETECTED",
        "PINNED",
        "EXTRACTING",
        "LANDED",
        "DECODED",
        "PROVED",
        "HELD",
        "SEALED",
        "PUBLISHED",
        "FAILED",
        "ABANDONED",
    ]
    assert set(LEGAL_TRANSITIONS) == set(RunState)


def test_every_transition_is_legal_or_raises() -> None:
    for before, after in itertools.product(RunState, RunState):
        if (before.value, after.value) in LEGAL:
            assert after in LEGAL_TRANSITIONS[before]
            assert_transition(before, after)
        else:
            assert after not in LEGAL_TRANSITIONS[before]
            with pytest.raises(IngestError) as caught:
                assert_transition(before, after)
            assert caught.value.code is ReasonCode.ILLEGAL_TRANSITION
            assert str(caught.value) == f"ILLEGAL_TRANSITION from_state={before} to_state={after}"


def test_transition_table_cannot_be_changed() -> None:
    with pytest.raises(TypeError):
        LEGAL_TRANSITIONS[RunState.PUBLISHED] = frozenset()  # type: ignore[index]


def test_verdict_enums() -> None:
    assert [v.value for v in Completeness] == ["COMPLETE", "INCOMPLETE", "UNPROVABLE"]
    assert [v.value for v in CutStrength] == ["SNAPSHOT", "QUIESCED", "HIGH_WATER"]
    assert [v.value for v in Independence] == [
        "LEDGER_BALANCE",
        "FILE_TRAILER",
        "SOURCE_AGGREGATE",
    ]


def test_reason_codes_are_their_names() -> None:
    assert all(code.value == code.name for code in ReasonCode)
    assert {
        "AMOUNT_UNREPRESENTABLE",
        "KEY_NOT_UNIQUE",
        "SPANS_DO_NOT_TILE",
        "DECODER_CRASHED",
        "DECODER_TIMEOUT",
        "DECODER_OVERSIZE",
        "CREDENTIAL_CAN_WRITE",
        "CUT_LOST",
        "CUT_VIOLATED",
        "SOURCE_HOST_CRASHED",
    } <= {code.value for code in ReasonCode}


# ---------------------------------------------------------------- identifiers

SAFE = ["a", "7", "acme", "IN-KA.gl_01", "2026-11", "a.b.c", "x" * 64]
UNSAFE = [
    "",
    "x" * 65,
    "..",
    "a..b",
    ".hidden",
    "-rf",
    "_a",
    "a/b",
    "a\\b",
    "a b",
    "a\n",
    "a\x00",
    "a:b",
    "a%2e",
    "a'b",
    "\u00e9",
    "a\u0661",
]


@pytest.mark.parametrize("text", SAFE)
def test_identifier_is_accepted(text: str) -> None:
    assert checked_identifier(text) == text


@pytest.mark.parametrize("text", UNSAFE)
def test_identifier_is_refused(text: str) -> None:
    with pytest.raises(IngestError) as caught:
        checked_identifier(text)
    assert caught.value.code is ReasonCode.IDENTIFIER_UNSAFE
    assert str(caught.value) == "IDENTIFIER_UNSAFE"


@pytest.mark.parametrize("number", [1, 2, 10**6])
def test_close_epoch_is_accepted(number: int) -> None:
    assert checked_close_epoch(number) == number


@pytest.mark.parametrize("number", [0, -1, True, 1.0, "1"])
def test_close_epoch_is_refused(number: object) -> None:
    with pytest.raises(IngestError) as caught:
        checked_close_epoch(number)  # type: ignore[arg-type]
    assert str(caught.value) == "CLOSE_EPOCH_INVALID"


# ---------------------------------------------------------------- errors


def test_error_shows_the_code_and_safe_ids() -> None:
    error = IngestError(ReasonCode.CUT_LOST, run="r-1", object="gl_lines")
    assert error.code is ReasonCode.CUT_LOST
    assert error.ids == {"run": "r-1", "object": "gl_lines"}
    assert str(error) == "CUT_LOST run=r-1 object=gl_lines"
    assert error.args == (str(error),)


SOURCE_TEXT = "Jane Doe 4111 1111"


def _as_value() -> IngestError:
    return IngestError(ReasonCode.CUT_LOST, run=SOURCE_TEXT)


def _as_name() -> IngestError:
    return IngestError(ReasonCode.CUT_LOST, **{SOURCE_TEXT: "r-1"})


@pytest.mark.parametrize("build", [_as_value, _as_name])
def test_unsafe_id_is_never_echoed(build: Callable[[], IngestError]) -> None:
    error = build()
    for shown in (str(error), repr(error), repr(error.args), repr(error.ids)):
        assert SOURCE_TEXT not in shown
        assert UNSAFE_ID in shown


def _raise_while_handling_a_value_error() -> None:
    try:
        raise ValueError(SOURCE_TEXT)
    except ValueError:
        raise IngestError(ReasonCode.CUT_LOST, run="r-1")  # noqa: B904


def test_cause_text_never_reaches_the_traceback() -> None:
    """A caller that raises inside ``except`` without ``from None`` must still be safe."""
    with pytest.raises(IngestError) as caught:
        _raise_while_handling_a_value_error()
    assert SOURCE_TEXT not in "".join(traceback.format_exception(caught.value))


def _pickled(error: IngestError) -> IngestError:
    loaded = pickle.loads(pickle.dumps(error))  # noqa: S301 - bytes made on the line itself
    assert isinstance(loaded, IngestError)
    return loaded


@pytest.mark.parametrize("duplicate", [_pickled, copy.copy, copy.deepcopy])
@pytest.mark.parametrize(
    "error",
    [
        IngestError(ReasonCode.DECODER_CRASHED),
        IngestError(ReasonCode.CUT_LOST, run="r-1", object="gl_lines"),
        _as_value(),
        _as_name(),
    ],
    ids=["no-ids", "ids", "unsafe-value", "unsafe-name"],
)
def test_error_survives_a_copy_unchanged(
    duplicate: Callable[[IngestError], IngestError], error: IngestError
) -> None:
    rebuilt = duplicate(error)
    assert rebuilt is not error
    assert rebuilt.code is error.code
    assert rebuilt.ids == error.ids
    assert str(rebuilt) == str(error)
    assert rebuilt.args == error.args
    assert rebuilt.__suppress_context__
    assert SOURCE_TEXT not in repr(rebuilt) + repr(rebuilt.ids)


def test_pickled_error_does_not_carry_the_refused_value() -> None:
    assert SOURCE_TEXT.encode() not in pickle.dumps(_as_value())
