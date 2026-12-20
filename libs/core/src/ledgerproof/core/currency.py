"""ISO-4217 currencies and their minor units.

The table is the ISO 4217 Maintenance Agency's "List One", vendored as
``data/iso4217.csv`` (source URL, publish date and source hash in its header). Codes whose
minor unit is ``N.A.`` (gold, SDR, test/no-currency codes) are not monetary currencies and
are refused.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from importlib.resources import files
from typing import Final

__all__ = [
    "ISO4217_TABLE_VERSION",
    "Currency",
    "UnknownCurrencyError",
    "all_currencies",
    "get_currency",
]


class UnknownCurrencyError(ValueError):
    """The code is not an ISO-4217 monetary currency."""


@dataclass(frozen=True, slots=True)
class Currency:
    code: str
    numeric: str
    minor_units: int
    name: str

    def __str__(self) -> str:
        return self.code


def _load() -> tuple[dict[str, Currency], frozenset[str], str]:
    text = files("ledgerproof.core").joinpath("data/iso4217.csv").read_text(encoding="utf-8")
    lines = text.splitlines()
    published = ""
    body: list[str] = []
    for line in lines:
        if line.startswith("# published:"):
            published = line.split(":", 1)[1].strip()
        elif not line.startswith("#"):
            body.append(line)
    monetary: dict[str, Currency] = {}
    non_monetary: set[str] = set()
    for row in csv.DictReader(body):
        if row["minor_units"] == "N.A.":
            non_monetary.add(row["code"])
        else:
            monetary[row["code"]] = Currency(
                row["code"], row["numeric"], int(row["minor_units"]), row["name"]
            )
    return monetary, frozenset(non_monetary), published


_MONETARY, _NON_MONETARY, ISO4217_TABLE_VERSION = _load()
_ALL: Final[tuple[Currency, ...]] = tuple(_MONETARY[code] for code in sorted(_MONETARY))


def get_currency(code: str) -> Currency:
    """Return the ISO-4217 currency for an exact, upper-case alpha-3 ``code``."""
    currency = _MONETARY.get(code)
    if currency is not None:
        return currency
    if code in _NON_MONETARY:
        msg = f"{code} has no ISO-4217 minor unit (not a monetary currency)"
    else:
        msg = f"unknown ISO-4217 currency code {code!r}"
    raise UnknownCurrencyError(msg)


def all_currencies() -> tuple[Currency, ...]:
    """Every monetary currency in the vendored table, sorted by code."""
    return _ALL
