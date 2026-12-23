"""Exact amounts (design.md section 3, ADR-0009 "Amount")."""

from __future__ import annotations

import dataclasses
import traceback
from collections.abc import Callable

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.types import Amount

LIMIT = 10**38


def assert_refused(error: IngestError, code: ReasonCode) -> None:
    """The message is the code alone, so no part of the refused value can be in it."""
    assert error.code is code
    assert error.ids == {}
    assert str(error) == code.value
    assert error.args == (code.value,)
    assert repr(error) == f"IngestError('{code.value}')"


@pytest.mark.parametrize(
    ("text", "scale", "unscaled"),
    [
        ("9" * 38, 0, int("9" * 38)),
        ("-" + "9" * 38, 0, -int("9" * 38)),
        ("-0.01", 2, -1),
        ("1.1", 2, 110),  # some drivers drop the zero
        ("1234", 0, 1234),
        ("-5.125", 3, -5125),
        ("0", 2, 0),
        ("007.50", 2, 750),
        ("0." + "9" * 38, 38, int("9" * 38)),
    ],
)
def test_amount_round_trip(text: str, scale: int, unscaled: int) -> None:
    amount = Amount.from_text(text, "INR", scale)
    assert (amount.unscaled, amount.scale, amount.currency) == (unscaled, scale, "INR")
    assert Amount.from_text(amount.to_text(), "INR", scale) == amount
    assert Amount.from_text(amount.to_text(), "INR", None) == amount


@pytest.mark.parametrize(
    ("unscaled", "scale", "text"),
    [
        (-1, 2, "-0.01"),
        (110, 2, "1.10"),
        (0, 0, "0"),
        (0, 3, "0.000"),
        (-5, 0, "-5"),
        (1, 38, "0." + "0" * 37 + "1"),
    ],
)
def test_amount_to_text(unscaled: int, scale: int, text: str) -> None:
    assert Amount(unscaled, scale, "INR").to_text() == text


@pytest.mark.parametrize(
    ("text", "unscaled", "scale"),
    [("1.10", 110, 2), ("1.1", 11, 1), ("5", 5, 0), ("-0.000", 0, 3)],
)
def test_undeclared_scale_is_the_decimals_in_the_text(text: str, unscaled: int, scale: int) -> None:
    assert Amount.from_text(text, "INR", None) == Amount(unscaled, scale, "INR")


@pytest.mark.parametrize("text", ["-0", "-0.00"])
def test_minus_zero_becomes_zero(text: str) -> None:
    amount = Amount.from_text(text, "INR", 2)
    assert amount.unscaled == 0
    assert amount.to_text() == "0.00"


@pytest.mark.parametrize(
    "bad",
    [
        "9" * 39,
        "-" + "9" * 39,
        "1E5",
        "NaN",
        "Infinity",
        "",
        " 1",
        "1 ",
        "1\n",
        "1.5\n",
        "1,0",
        "0x1",
        "\u0661",
        "\uff11",
        "+1",
        "--1",
        "1.",
        ".5",
        "1_000",
        "-",
        "0." + "0" * 39,
        "0" * 10_000 + "1",
        "9" * 10_000,
    ],
)
def test_amount_refuses(bad: str) -> None:
    with pytest.raises(IngestError) as caught:
        Amount.from_text(bad, "INR", None)
    assert_refused(caught.value, ReasonCode.AMOUNT_UNREPRESENTABLE)


@pytest.mark.parametrize(
    ("text", "scale"),
    [
        ("1.234", 2),  # never rounds
        ("1.230", 2),  # extra decimals are refused even when they are zeros
        ("1.0", 0),
        ("9" * 38, 2),  # 38 digits before scaling, 40 after
        ("1", 38),
        ("1", -1),
        ("1", 39),
        ("1", 10**9),  # refused before any power of ten is built
    ],
)
def test_text_that_does_not_fit_the_declared_scale_is_refused(text: str, scale: int) -> None:
    with pytest.raises(IngestError) as caught:
        Amount.from_text(text, "INR", scale)
    assert_refused(caught.value, ReasonCode.AMOUNT_UNREPRESENTABLE)


@pytest.mark.parametrize(
    ("unscaled", "scale"),
    [
        (LIMIT, 0),
        (-LIMIT, 0),
        (1, -1),
        (1, 39),
        (True, 0),
        (1, True),
        (1.5, 0),
        ("1", 0),
        (1, 2.0),
    ],
)
def test_no_invalid_amount_can_be_constructed(unscaled: object, scale: object) -> None:
    with pytest.raises(IngestError) as caught:
        Amount(unscaled, scale, "INR")  # type: ignore[arg-type]
    assert_refused(caught.value, ReasonCode.AMOUNT_UNREPRESENTABLE)


def test_replace_is_checked_like_the_constructor() -> None:
    with pytest.raises(IngestError):
        dataclasses.replace(Amount(1, 2, "INR"), unscaled=LIMIT)


def test_amount_is_immutable() -> None:
    amount = Amount(1, 2, "INR")
    with pytest.raises(dataclasses.FrozenInstanceError):
        amount.unscaled = 2  # type: ignore[misc]


@pytest.mark.parametrize(
    "currency", ["", "IN", "INRR", "inr", "IN1", "INR\n", " INR", "\u0130NR", 356]
)
def test_currency_shape_is_refused(currency: object) -> None:
    with pytest.raises(IngestError) as caught:
        Amount(1, 2, currency)  # type: ignore[arg-type]
    assert_refused(caught.value, ReasonCode.CURRENCY_MALFORMED)
    with pytest.raises(IngestError) as from_text:
        Amount.from_text("1", currency, 2)  # type: ignore[arg-type]
    assert_refused(from_text.value, ReasonCode.CURRENCY_MALFORMED)


def test_currency_unknown_to_iso_4217_is_captured() -> None:
    """A source may hold codes the core table refuses; capture must not lose them."""
    assert Amount(1, 2, "ZZZ").currency == "ZZZ"


@pytest.mark.parametrize(
    "show", [repr, str, "{}".format, lambda a: repr([a]), lambda a: str({a: a})]
)
def test_amount_never_shows_its_figure(show: Callable[[Amount], str]) -> None:
    shown = show(Amount(-987654321, 2, "INR"))
    assert "987" not in shown
    assert "INR" in shown


def test_amount_repr_holds_scale_and_currency_only() -> None:
    assert repr(Amount(-987654321, 2, "INR")) == "Amount(scale=2, currency='INR')"


def test_equal_amounts_still_hash_alike_and_differing_figures_do_not_compare_equal() -> None:
    assert Amount(1, 2, "INR") == Amount(1, 2, "INR")
    assert hash(Amount(1, 2, "INR")) == hash(Amount(1, 2, "INR"))
    assert Amount(1, 2, "INR") != Amount(2, 2, "INR")


def test_text_of_exactly_128_characters_is_accepted() -> None:
    text = "0" * 127 + "1"
    assert len(text) == 128
    assert Amount.from_text(text, "INR", 0) == Amount(1, 0, "INR")


def test_text_of_129_characters_is_refused() -> None:
    text = "0" * 128 + "1"
    assert len(text) == 129
    with pytest.raises(IngestError) as caught:
        Amount.from_text(text, "INR", 0)
    assert_refused(caught.value, ReasonCode.AMOUNT_UNREPRESENTABLE)


def test_scale_is_part_of_identity() -> None:
    assert Amount(110, 2, "INR") != Amount(11, 1, "INR")


def test_to_canonical_is_the_adr_shape() -> None:
    canonical = Amount(-110, 2, "INR").to_canonical()
    assert canonical == {"unscaled": "-110", "scale": 2, "currency": "INR"}
    assert canonical_bytes(canonical) == b'{"currency":"INR","scale":2,"unscaled":"-110"}'


def test_error_text_never_contains_the_value() -> None:
    value = "4111111111111111.99"
    try:
        Amount.from_text(value, "INR", 0)
    except IngestError as error:
        shown = "".join(traceback.format_exception(error))
    else:
        pytest.fail("accepted")
    assert value not in shown
    assert "AMOUNT_UNREPRESENTABLE" in shown


@given(
    unscaled=st.integers(min_value=-(LIMIT - 1), max_value=LIMIT - 1),
    scale=st.integers(min_value=0, max_value=38),
    currency=st.text("ABCDEFGHIJKLMNOPQRSTUVWXYZ", min_size=3, max_size=3),
)
def test_every_amount_round_trips_through_text(unscaled: int, scale: int, currency: str) -> None:
    amount = Amount(unscaled, scale, currency)
    assert Amount.from_text(amount.to_text(), currency, scale) == amount
    assert Amount.from_text(amount.to_text(), currency, None) == amount
