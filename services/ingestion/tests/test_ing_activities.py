"""What an activity hands Temporal when a step fails, and the run's business time (Task 11).

The activities themselves run against the L01 stack in ``test_wf_ingest_run.py``. These
tests pin, without a stack, the two rules every activity shares: a failure leaves as its
reason code and never as text from a source, and a close's time needs a zone.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from temporalio.exceptions import ApplicationError, CancelledError
from temporalio.testing import ActivityEnvironment

from ledgerproof.ingestion import activities
from ledgerproof.ingestion.errors import IngestError, ReasonCode

SOURCE_TEXT = "ACME Holdings Ltd, 4,200.00 INR"  # stands for a value read from a source


def failing(error: BaseException) -> Callable[[], object]:
    def call() -> object:
        raise error

    return call


@pytest.mark.parametrize("code", sorted(activities.RETRYABLE))
def test_a_transient_reason_is_retried(code: ReasonCode) -> None:
    with pytest.raises(ApplicationError) as caught:
        activities._translated(failing(IngestError(code, run_id="run-1")))
    assert caught.value.type == code.value
    assert caught.value.non_retryable is False


@pytest.mark.parametrize(
    "code", [ReasonCode.CUT_LOST, ReasonCode.CAPTURE_INCONSISTENT, ReasonCode.SEAL_REFUSED]
)
def test_a_reason_about_the_data_is_final(code: ReasonCode) -> None:
    with pytest.raises(ApplicationError) as caught:
        activities._translated(failing(IngestError(code, object="gl_line")))
    assert caught.value.type == code.value
    assert caught.value.non_retryable is True
    assert caught.value.message == f"{code.value} object=gl_line"
    assert caught.value.__cause__ is None


def test_any_other_failure_leaves_as_its_type_name_only() -> None:
    with pytest.raises(ApplicationError) as caught:
        activities._translated(failing(ValueError(SOURCE_TEXT)))
    assert caught.value.type == "ValueError"
    assert SOURCE_TEXT not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__
    assert caught.value.non_retryable is False  # a crash may pass on another attempt


def on_attempt(attempt: int, error: Exception) -> ApplicationError:
    """How ``error`` leaves a step that Temporal runs for the ``attempt``-th time."""
    environment = ActivityEnvironment()
    environment.info = dataclasses.replace(environment.info, attempt=attempt)
    with pytest.raises(ApplicationError) as caught:
        environment.run(activities._translated, failing(error))
    return caught.value


@pytest.mark.parametrize("code", sorted(activities.RETRYABLE))
def test_an_outage_is_retried_however_many_attempts_it_takes(code: ReasonCode) -> None:
    """The workflow bounds it by time: a source can be down for longer than six attempts."""
    assert on_attempt(500, IngestError(code)).non_retryable is False


def test_an_unexpected_failure_is_final_after_six_attempts() -> None:
    assert on_attempt(5, ValueError(SOURCE_TEXT)).non_retryable is False
    last = on_attempt(6, ValueError(SOURCE_TEXT))
    assert (last.type, last.non_retryable) == ("ValueError", True)
    assert SOURCE_TEXT not in str(last)


def test_an_unsafe_identifier_is_not_echoed() -> None:
    with pytest.raises(ApplicationError) as caught:
        activities._translated(
            failing(IngestError(ReasonCode.IDENTIFIER_UNSAFE, run_id=SOURCE_TEXT))
        )
    assert SOURCE_TEXT not in str(caught.value)


@pytest.mark.parametrize(
    "error", [CancelledError("cancelled"), ApplicationError("x", type="T", non_retryable=True)]
)
def test_temporal_errors_pass_as_they_are(error: Exception) -> None:
    with pytest.raises(type(error)) as caught:
        activities._translated(failing(error))
    assert caught.value is error


def test_a_step_that_succeeds_returns_its_value() -> None:
    assert activities._translated(lambda: 7) == 7


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-11-30T18:30:00.000000Z", datetime(2026, 11, 30, 18, 30, tzinfo=UTC)),
        ("2026-12-01T00:00:00+05:30", datetime(2026, 11, 30, 18, 30, tzinfo=UTC)),
    ],
)
def test_business_time_is_read_as_utc(text: str, expected: datetime) -> None:
    moment = activities.business_time(text)
    assert moment == expected
    assert moment.tzinfo is UTC


@pytest.mark.parametrize("text", ["2026-11-30T18:30:00", "2026-11-30", "yesterday", ""])
def test_business_time_needs_a_zone(text: str) -> None:
    with pytest.raises(IngestError) as caught:
        activities.business_time(text)
    assert caught.value.code is ReasonCode.TIMESTAMP_NOT_AWARE
