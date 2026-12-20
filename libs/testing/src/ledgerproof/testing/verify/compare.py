"""Compares the manifest's labels with the oracle's breaks, field by field."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, fields

from ledgerproof.testing.oracle import OracleBreak


@dataclass(frozen=True, slots=True)
class FieldDifference:
    break_key: str
    field: str
    expected: str
    found: str


@dataclass(frozen=True, slots=True)
class Comparison:
    labelled: int
    found: int
    missing: tuple[OracleBreak, ...]  # labelled, not found
    extra: tuple[OracleBreak, ...]  # found, not labelled
    mismatched: tuple[FieldDifference, ...]  # same key, another value

    @property
    def is_exact(self) -> bool:
        return not (self.missing or self.extra or self.mismatched)


def _differences(expected: OracleBreak, found: OracleBreak) -> list[FieldDifference]:
    # Decimals compare by value, so 1.00 equals the parquet file's 1.0000000000.
    return [
        FieldDifference(expected.break_key, field.name, repr(want), repr(got))
        for field in fields(OracleBreak)
        if (want := getattr(expected, field.name)) != (got := getattr(found, field.name))
    ]


def compare(labels: Sequence[OracleBreak], found: Sequence[OracleBreak]) -> Comparison:
    """``break_key`` is the identity; every other field must be equal."""
    by_label = {label.break_key: label for label in labels}
    by_found = {item.break_key: item for item in found}
    shared = sorted(by_label.keys() & by_found.keys())
    return Comparison(
        labelled=len(by_label),
        found=len(by_found),
        missing=tuple(by_label[key] for key in sorted(by_label.keys() - by_found.keys())),
        extra=tuple(by_found[key] for key in sorted(by_found.keys() - by_label.keys())),
        mismatched=tuple(
            difference
            for key in shared
            for difference in _differences(by_label[key], by_found[key])
        ),
    )
