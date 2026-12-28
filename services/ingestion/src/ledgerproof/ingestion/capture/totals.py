"""Captured totals and the completeness verdict (F7). A totals module: 100 % covered.

Arithmetic is exact. DuckDB sums ``DECIMAL(38,0)`` columns; a group whose sum passes 38 digits
makes DuckDB raise, and then that query is answered again from the values' own text, summed as
Python integers. Scales are aligned by multiplying up, never by dividing. A verdict names
scopes, never an amount.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

import duckdb
import pyarrow as pa

from ledgerproof.core.canonical import CanonicalValue
from ledgerproof.ingestion.connector.base import ControlTotal
from ledgerproof.ingestion.contract.model import SCALE_SUFFIX, SourceContract
from ledgerproof.ingestion.errors import IngestError, ReasonCode
from ledgerproof.ingestion.states import Completeness, Independence

_SIDES: Final = {"D": "debit", "C": "credit"}
_SUMS: Final = frozenset({"debit", "credit"})
_COUNTS: Final = frozenset({"line_count"})
_SCOPE_ROLES: Final = ("entity", "ledger", "period")
_SUM_ROLES: Final = ("currency", "side", "amount")
# Weakest first: the grade of a verdict is the weakest kind of sum it relied on (Q3).
_WEAKEST_FIRST: Final = (
    Independence.SOURCE_AGGREGATE,
    Independence.FILE_TRAILER,
    Independence.LEDGER_BALANCE,
)

Key = tuple[str, str, str, str, str | None]  # total name, entity, ledger, period, currency


@dataclass(frozen=True, slots=True, repr=False)
class Total:
    """A figure computed from captured rows. Unlike a ``ControlTotal`` it has no grade."""

    total_name: str
    legal_entity: str
    ledger: str
    period: str
    currency: str | None
    unscaled: int
    scale: int

    def __repr__(self) -> str:
        """Never the figure: this text reaches logs and errors."""
        return (
            f"Total({self.total_name}, entity={self.legal_entity!r}, ledger={self.ledger!r},"
            f" period={self.period!r}, currency={self.currency!r}, scale={self.scale})"
        )

    def key(self) -> Key:
        return (self.total_name, self.legal_entity, self.ledger, self.period, self.currency)


@dataclass(frozen=True, slots=True)
class Difference:
    """A scope whose captured figure is not the source's. It holds no amount."""

    total_name: str
    legal_entity: str
    ledger: str
    period: str
    currency: str | None


class VerdictReason(StrEnum):
    MATCHED = "MATCHED"
    EMPTY = "EMPTY"
    DIFFERENCE = "DIFFERENCE"
    REJECTED = "REJECTED"
    QUARANTINED = "QUARANTINED"
    NO_TOTALS = "NO_TOTALS"
    NO_SUMS = "NO_SUMS"


@dataclass(frozen=True, slots=True)
class CompletenessVerdict:
    object: str
    status: Completeness
    reason: VerdictReason
    grade: Independence | None
    differences: tuple[Difference, ...]

    def to_canonical(self) -> dict[str, CanonicalValue]:
        return {
            "object": self.object,
            "status": self.status.value,
            "reason": self.reason.value,
            "grade": None if self.grade is None else self.grade.value,
            "differences": [
                {
                    "total_name": d.total_name,
                    "legal_entity": d.legal_entity,
                    "ledger": d.ledger,
                    "period": d.period,
                    "currency": d.currency,
                }
                for d in self.differences
            ],
        }


def _order(key: Key) -> tuple[str, ...]:
    return (*key[:4], "" if key[4] is None else key[4])


def _column(name: str) -> str:
    """A contract field name is a safe identifier, so it never holds a quote."""
    return f'"{name}"'


def _scope_terms(roles: Mapping[str, str]) -> str:
    return ", ".join(f"coalesce(CAST({_column(roles[r])} AS VARCHAR), '')" for r in _SCOPE_ROLES)


def captured_totals(rows: pa.Table, contract: SourceContract) -> tuple[Total, ...]:
    """Lines per scope, and debits and credits per scope and currency, from typed rows.

    The scope is the contract's ``entity``, ``ledger`` and ``period`` fields; a null there is
    the empty text, as in the source's own count. Sums need ``currency``, ``side`` and
    ``amount`` as well; ``side`` is ``D`` or ``C``.
    """
    roles: dict[str, str] = {f.role: f.name for f in contract.fields if f.role is not None}
    if not all(role in roles for role in _SCOPE_ROLES):
        raise IngestError(ReasonCode.CONTRACT_ROLE_MISSING, object=contract.object)
    connection = duckdb.connect()
    try:
        connection.register("captured", rows)
        found = _counts(connection, roles)
        if all(role in roles for role in _SUM_ROLES):
            found += _sums(connection, roles, contract.object)
    finally:
        connection.close()
    return tuple(sorted(found, key=lambda total: _order(total.key())))


def _counts(connection: duckdb.DuckDBPyConnection, roles: Mapping[str, str]) -> list[Total]:
    query = f"SELECT {_scope_terms(roles)}, count(*) FROM captured GROUP BY 1, 2, 3"  # noqa: S608
    return [
        Total("line_count", entity, ledger, period, None, lines, 0)
        for entity, ledger, period, lines in connection.execute(query).fetchall()
    ]


def _sums(connection: duckdb.DuckDBPyConnection, roles: Mapping[str, str], obj: str) -> list[Total]:
    amount = _column(roles["amount"])
    columns = ", ".join(
        (
            _scope_terms(roles),
            _column(roles["currency"]),
            _column(roles["side"]),
            _column(roles["amount"] + SCALE_SUFFIX),
        )
    )

    def query(aggregate: str) -> str:
        return (
            f"SELECT {columns}, {aggregate} FROM captured"  # noqa: S608 -- names from the contract
            f" WHERE {amount} IS NOT NULL GROUP BY 1, 2, 3, 4, 5, 6"
        )

    try:
        rows = connection.execute(query(f"CAST(sum({amount}) AS VARCHAR)")).fetchall()
        groups = [(*row[:6], int(row[6])) for row in rows]
    except duckdb.OutOfRangeException:
        # Past 38 digits: the same groups, each value as its exact text, summed here.
        rows = connection.execute(query(f"list(CAST({amount} AS VARCHAR))")).fetchall()
        groups = [(*row[:6], sum(int(text) for text in row[6])) for row in rows]

    parts: dict[Key, list[tuple[int, int]]] = {}
    for entity, ledger, period, currency, side, scale, unscaled in groups:
        name = _SIDES.get(side)
        if name is None:
            raise IngestError(ReasonCode.SIDE_UNRECOGNISED, object=obj)
        parts.setdefault((name, entity, ledger, period, currency), []).append((unscaled, scale))
    return [Total(*key, *_aligned(found)) for key, found in parts.items()]


def _up(unscaled: int, places: int) -> int:
    """``unscaled`` moved ``places`` (never negative) decimal places up, exactly."""
    return unscaled * int(10**places)


def _aligned(parts: Iterable[tuple[int, int]]) -> tuple[int, int]:
    """The exact sum of ``unscaled * 10**-scale`` terms, at the largest scale among them."""
    terms = list(parts)
    scale = max((s for _, s in terms), default=0)
    return sum(_up(u, scale - s) for u, s in terms), scale


def _by_key(figures: Iterable[ControlTotal | Total]) -> dict[Key, tuple[int, int]]:
    parts: dict[Key, list[tuple[int, int]]] = {}
    for f in figures:
        key = (f.total_name, f.legal_entity, f.ledger, f.period, f.currency)
        parts.setdefault(key, []).append((f.unscaled, f.scale))
    return {key: _aligned(found) for key, found in parts.items()}


def _equal(a: tuple[int, int], b: tuple[int, int]) -> bool:
    scale = max(a[1], b[1])
    return _up(a[0], scale - a[1]) == _up(b[0], scale - b[1])


def judge(
    obj: str,
    expected: Sequence[ControlTotal],
    captured: Sequence[Total],
    *,
    records: int,
    rejected: int,
    quarantined: int,
    totals_offered: bool,
) -> CompletenessVerdict:
    """``COMPLETE`` only if every figure the source states is matched, both ways, exactly.

    A family of figures (debits and credits; line counts) is compared only if the source
    states at least one of it; inside a stated family a scope absent on one side is zero.
    A rejected record or a quarantined chunk is never complete. Without stated sums the
    result is ``UNPROVABLE``, unless a difference already proves a loss. An object with no
    records and no figures is complete only if its source states figures for it at all.
    """
    if min(records, rejected, quarantined) < 0:
        msg = "records, rejected and quarantined are counts"
        raise ValueError(msg)
    stated: list[frozenset[str]] = []
    differences: list[Difference] = []
    for family in (_SUMS, _COUNTS):
        wanted = _by_key(t for t in expected if t.total_name in family)
        if not wanted:
            continue
        stated.append(family)
        got = _by_key(t for t in captured if t.total_name in family)
        for key in sorted(wanted.keys() | got.keys(), key=_order):
            if not _equal(wanted.get(key, (0, 0)), got.get(key, (0, 0))):
                differences.append(Difference(*key))

    def verdict(
        status: Completeness, reason: VerdictReason, grade: Independence | None = None
    ) -> CompletenessVerdict:
        return CompletenessVerdict(obj, status, reason, grade, tuple(differences))

    # The first rule that applies decides; a proven loss outranks a lack of proof.
    rules = (
        (quarantined > 0, Completeness.INCOMPLETE, VerdictReason.QUARANTINED),
        (rejected > 0, Completeness.INCOMPLETE, VerdictReason.REJECTED),
        (bool(differences), Completeness.INCOMPLETE, VerdictReason.DIFFERENCE),
        (
            not stated and records == 0 and totals_offered,
            Completeness.COMPLETE,
            VerdictReason.EMPTY,
        ),
        (not stated, Completeness.UNPROVABLE, VerdictReason.NO_TOTALS),
        (_SUMS not in stated, Completeness.UNPROVABLE, VerdictReason.NO_SUMS),
    )
    for applies, status, reason in rules:
        if applies:
            return verdict(status, reason)
    grades = {t.independence for t in expected if t.total_name in _SUMS}
    weakest = min(grades, key=_WEAKEST_FIRST.index)
    return verdict(Completeness.COMPLETE, VerdictReason.MATCHED, weakest)
