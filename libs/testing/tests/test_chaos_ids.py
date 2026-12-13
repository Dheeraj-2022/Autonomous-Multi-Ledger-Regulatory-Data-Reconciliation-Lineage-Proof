"""Identifier formats: fixed width, so lexical order equals numeric order."""

from __future__ import annotations

from datetime import date

import pytest

from ledgerproof.testing.chaos_generator import ids


@pytest.mark.parametrize(
    ("make", "n", "expected"),
    [
        (ids.merchant_id, 1, "MID0001"),
        (ids.merchant_id, 9999, "MID9999"),
        (ids.gateway_txn_id, 1, "GTX0000000001"),
        (ids.gateway_txn_id, 10_000_000, "GTX0010000000"),
        (ids.order_id, 42, "ORD0000000042"),
        (ids.batch_id, 7, "SB00000007"),
        (ids.journal_id, 3, "JE0000000003"),
        (ids.break_id, 12, "gt-000012"),
        (ids.doc_id, 5, "DOC-00000005"),
    ],
)
def test_formats(make: ids.IdMaker, n: int, expected: str) -> None:
    assert make(n) == expected


def test_bank_refs_carry_the_bank_letter() -> None:
    assert ids.bank_ref("A_MT940", 1) == "BRA00000000001"
    assert ids.bank_ref("B_CSV", 12) == "BRB00000000012"
    with pytest.raises(ValueError, match="bank"):
        ids.bank_ref("C_PDF", 1)


def test_snapshot_ids() -> None:
    assert ids.snapshot_id("USD", date(2026, 1, 2)) == "FXS-20260102-USD"


@pytest.mark.parametrize(
    ("make", "n"),
    [
        (ids.merchant_id, 0),
        (ids.merchant_id, 10_000),
        (ids.gateway_txn_id, 10**10),
        (ids.break_id, 1_000_000),
        (ids.doc_id, -3),
    ],
)
def test_out_of_range_numbers_are_rejected(make: ids.IdMaker, n: int) -> None:
    with pytest.raises(ValueError, match="out of range"):
        make(n)


def test_lexical_order_is_numeric_order() -> None:
    numbers = [1, 9, 10, 99, 100, 12345]
    assert sorted(ids.gateway_txn_id(n) for n in numbers) == [
        ids.gateway_txn_id(n) for n in numbers
    ]
