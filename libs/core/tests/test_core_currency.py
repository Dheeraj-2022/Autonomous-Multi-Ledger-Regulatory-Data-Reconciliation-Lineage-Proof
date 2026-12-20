"""ISO-4217 table: vendored List One, minor units per CLAUDE.md section 2."""

from __future__ import annotations

import pytest

from ledgerproof.core.currency import (
    ISO4217_TABLE_VERSION,
    Currency,
    UnknownCurrencyError,
    all_currencies,
    get_currency,
)


@pytest.mark.parametrize(
    ("code", "minor_units", "numeric"),
    [
        ("JPY", 0, "392"),
        ("INR", 2, "356"),
        ("USD", 2, "840"),
        ("EUR", 2, "978"),
        ("AED", 2, "784"),
        ("KWD", 3, "414"),
        ("BHD", 3, "048"),
        ("CLF", 4, "990"),
        ("UYW", 4, "927"),
    ],
)
def test_minor_units_match_iso4217(code: str, minor_units: int, numeric: str) -> None:
    currency = get_currency(code)
    assert currency == Currency(code, numeric, minor_units, currency.name)
    assert str(currency) == code


@pytest.mark.parametrize("code", ["XAU", "XDR", "XXX", "XTS"])
def test_non_monetary_codes_are_refused(code: str) -> None:
    with pytest.raises(UnknownCurrencyError, match="no ISO-4217 minor unit"):
        get_currency(code)


@pytest.mark.parametrize("code", ["ABC", "inr", "", "INRR", "US"])
def test_unknown_codes_are_refused(code: str) -> None:
    with pytest.raises(UnknownCurrencyError, match="unknown ISO-4217"):
        get_currency(code)


def test_table_is_complete_and_well_formed() -> None:
    currencies = all_currencies()
    assert len(currencies) == 165  # 178 List One codes minus 13 non-monetary (N.A.)
    assert len({c.code for c in currencies}) == len(currencies)
    for c in currencies:
        assert len(c.code) == 3
        assert c.code.isupper()
        assert len(c.numeric) == 3
        assert c.numeric.isdigit()
        assert 0 <= c.minor_units <= 4


def test_table_version_is_the_published_date() -> None:
    assert ISO4217_TABLE_VERSION == "2026-09-17"


def test_currency_is_immutable() -> None:
    inr = get_currency("INR")
    with pytest.raises(AttributeError):
        inr.minor_units = 3  # type: ignore[misc]
