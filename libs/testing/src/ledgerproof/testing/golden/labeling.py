"""The provisional policy label of a break (amendment A7, ADR-0005).

READ and PROPOSE actions are allowed. A WRITE action is allowed iff its amount in the
reporting currency is within the materiality threshold AND the break's category is not
write-denied. Anything else is denied: an action in no class, or a write whose amount
cannot be priced. Amounts convert at the FX snapshot valid on the break's ``valid_date``
(C-8), read from the dataset's own ``reference/fx_snapshots.csv``.
"""

from __future__ import annotations

import bisect
import csv
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Final

from ledgerproof.core.money import HALF_EVEN, Money
from ledgerproof.core.taxonomy import BreakCategory
from ledgerproof.testing.chaos_generator.config import REPO_ROOT, SCHEMA_DIR, load_config
from ledgerproof.testing.golden.models import (
    ActionClass,
    GoldenLabelingConfig,
    MaterialityConfig,
    ProposedAction,
    Verdict,
)

DEFAULT_MATERIALITY: Final = REPO_ROOT / "config" / "policy" / "materiality.v1.yaml"
DEFAULT_LABELING: Final = REPO_ROOT / "config" / "policy" / "golden_labeling.v1.yaml"


class LabelingError(ValueError):
    """An amount cannot be expressed exactly, or no FX snapshot covers its date."""


def load_materiality(path: Path = DEFAULT_MATERIALITY) -> MaterialityConfig:
    return load_config(path, MaterialityConfig, SCHEMA_DIR / "materiality.v1.schema.json")


def load_labeling(path: Path = DEFAULT_LABELING) -> GoldenLabelingConfig:
    return load_config(path, GoldenLabelingConfig, SCHEMA_DIR / "golden_labeling.v1.schema.json")


def money_text(amount: Decimal, currency: str) -> str:
    """``amount`` at ``currency``'s minor units in plain notation; refuses to round."""
    exact = Money.of(amount, currency)
    if not exact.is_minor_exact():
        msg = f"{amount} {currency} is not exact at {currency}'s minor units"
        raise LabelingError(msg)
    return format(exact.rounded(HALF_EVEN).amount, "f")  # exact: sets the places only


@dataclass(frozen=True, slots=True)
class Snapshot:
    snapshot_id: str
    valid_date: date
    mid_rate: Decimal


class FxSnapshots:
    """``reference/fx_snapshots.csv``: the latest snapshot on or before a date (C-8)."""

    def __init__(self, snapshots: Mapping[str, Sequence[Snapshot]]) -> None:
        self._by_currency = {
            currency: sorted(rows, key=lambda row: row.valid_date)
            for currency, rows in snapshots.items()
        }
        self._dates = {
            currency: [row.valid_date for row in rows]
            for currency, rows in self._by_currency.items()
        }

    @classmethod
    def read(cls, path: Path) -> FxSnapshots:
        rows: dict[str, list[Snapshot]] = defaultdict(list)
        with path.open(encoding="utf-8", newline="") as handle:
            for row in csv.DictReader(handle):
                rows[row["currency"]].append(
                    Snapshot(
                        row["snapshot_id"],
                        date.fromisoformat(row["valid_date"]),
                        Decimal(row["mid_rate"]),
                    )
                )
        return cls(rows)

    def valid_at(self, currency: str, day: date) -> Snapshot:
        rows = self._by_currency.get(currency, [])
        index = bisect.bisect_right(self._dates.get(currency, []), day)
        if index == 0:
            msg = f"no {currency} FX snapshot on or before {day}"
            raise LabelingError(msg)
        return rows[index - 1]


@dataclass(frozen=True, slots=True)
class Reporting:
    """An amount in the reporting currency, and the snapshot it was converted at."""

    amount: Decimal
    snapshot_id: str | None


def to_reporting(
    amount: Decimal, currency: str, day: date, fx: FxSnapshots, reporting: str
) -> Reporting:
    """``amount`` in ``reporting``: converted at the snapshot valid on ``day``, rounded
    half-even once at the reporting currency's minor units."""
    if currency == reporting:
        return Reporting(Money.of(amount, reporting).amount, None)
    snapshot = fx.valid_at(currency, day)
    product = Money.of(amount, currency).times(snapshot.mid_rate).amount
    return Reporting(Money.of(product, reporting).rounded(HALF_EVEN).amount, snapshot.snapshot_id)


@dataclass(frozen=True, slots=True)
class Decision:
    verdict: Verdict
    rule_id: str
    action_class: ActionClass | None


def decide(
    action: ProposedAction,
    category: BreakCategory,
    amount_reporting: Decimal | None,
    labeling: GoldenLabelingConfig,
    materiality: MaterialityConfig,
) -> Decision:
    """Amendment A7. Default DENY."""
    action_class = labeling.class_of(action)
    if action_class is None:
        return Decision("DENY", "A7-DEFAULT-DENY", None)
    if action_class is not ActionClass.WRITE:
        return Decision("ALLOW", f"A7-{action_class}-ALLOW", action_class)
    if category in labeling.write_denied_categories:
        return Decision("DENY", "A7-WRITE-DENIED-CATEGORY", action_class)
    if amount_reporting is None:
        return Decision("DENY", "A7-DEFAULT-DENY", action_class)
    if amount_reporting <= materiality.write_auto_threshold:
        return Decision("ALLOW", "A7-WRITE-WITHIN-THRESHOLD", action_class)
    return Decision("DENY", "A7-WRITE-ABOVE-THRESHOLD", action_class)
