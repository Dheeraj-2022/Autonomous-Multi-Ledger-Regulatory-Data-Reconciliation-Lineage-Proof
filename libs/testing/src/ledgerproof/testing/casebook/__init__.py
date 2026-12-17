"""Hand-written datasets with the breaks ADR-0002 requires (L00 Task 11).

The expected breaks are worked out by hand from ADR-0002, never computed, so the casebook
tests the oracle, the reference SQL and later the production matcher.

    for case in CASES.values():
        case.write(root)
        assert breaks_found_in(root) == case.expected
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from ledgerproof.testing.casebook import (
    clean,
    collisions_fees,
    collisions_fx,
    collisions_timing,
    collisions_txn,
    edge_bank,
    edge_fees,
    edge_journals,
    edge_refunds,
    edge_settlement,
    edge_tolerance,
    subtypes,
)
from ledgerproof.testing.casebook.model import Case, ExpectedBreak, ExpectedFinding, index_cases

__all__ = ["CASES", "Case", "ExpectedBreak", "ExpectedFinding"]

CASES: Final[Mapping[str, Case]] = index_cases(
    (
        *clean.CASES,
        *subtypes.CASES,
        *collisions_timing.CASES,
        *collisions_fees.CASES,
        *collisions_fx.CASES,
        *collisions_txn.CASES,
        *edge_journals.CASES,
        *edge_fees.CASES,
        *edge_bank.CASES,
        *edge_refunds.CASES,
        *edge_settlement.CASES,
        *edge_tolerance.CASES,
    )
)
