"""How many breaks of each sub-type, and where they go (amendments A1-A3, ADR-0002 section 5).

* ``allocate``: every sub-type first gets ``min_per_subtype``. The remainder of
  ``round_half_even(injection_rate x rows)`` is spread evenly; batch-level sub-types take
  from it only while at most ``max_broken_batch_fraction`` of the batches is broken, and
  the overflow goes to the transaction-level sub-types (A1). Rate 0 means no injection.
* ``select_targets``: each batch hosts at most one batch-level break, and then no
  transaction-level one (A2). Batches are matched to sub-types by augmenting paths, so a
  sub-type with a small eligible pool is never starved by one that could go elsewhere, and
  ``InjectionCapacityError`` means the minimum truly does not fit.

Transaction-level targets are chosen before any row exists: slot ``k`` of a batch is its
``k``-th SALE row. A batch has at most ``size // 10`` refunds, so slots below
``size - size // 10`` always exist.
"""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Final

from ledgerproof.core.taxonomy import SUBTYPE_KEY_KIND, BreakSubtype, KeyKind
from ledgerproof.testing.chaos_generator import fees
from ledgerproof.testing.chaos_generator.calendar import BusinessCalendar, CalendarRangeError
from ledgerproof.testing.chaos_generator.config import GeneratorConfig
from ledgerproof.testing.chaos_generator.gateway import REFUND_ROWS_PER_REFUND
from ledgerproof.testing.chaos_generator.plan import BatchPlan, statement_window, take_rows
from ledgerproof.testing.chaos_generator.rng import derive_rng

_LAGS: Final[Mapping[BreakSubtype, tuple[int, ...]]] = {
    BreakSubtype.SETTLEMENT_LAG_T_PLUS_2: (2,),
    BreakSubtype.SETTLEMENT_LAG_CROSS_MONTH: (1, 2, 3),
}
_INR_ONLY: Final = frozenset(
    {BreakSubtype.MDR_RATE_CHANGE_UNANNOUNCED, BreakSubtype.PARTIAL_REFUND_NETTED}
)
_FOREIGN_ONLY: Final = frozenset(
    {BreakSubtype.FX_SPREAD_BEYOND_TOLERANCE, BreakSubtype.FX_SNAPSHOT_MISMATCH}
)


class InjectionCapacityError(ValueError):
    """A sub-type's eligible pool, after exclusivity, is smaller than its minimum."""

    def __init__(self, subtype: BreakSubtype, needed: int, eligible: int) -> None:
        super().__init__(
            f"{subtype.value}: needs {needed} targets, but only {eligible} are eligible; "
            "use more rows, a lower min_per_subtype, or only_subtypes"
        )
        self.subtype = subtype
        self.needed = needed
        self.eligible = eligible


@dataclass(frozen=True, slots=True)
class Targets:
    """Where every break goes. ``plans`` leave room for the injected refund rows."""

    plans: tuple[BatchPlan, ...]
    counts: Mapping[BreakSubtype, int]
    batch_level: Mapping[str, BreakSubtype]  # batch_id -> sub-type
    txn_level: Mapping[str, tuple[tuple[int, BreakSubtype], ...]]  # batch_id -> (slot, sub-type)


def _is_batch_level(subtype: BreakSubtype) -> bool:
    return SUBTYPE_KEY_KIND[subtype] is KeyKind.BATCH


def _split_evenly(total: int, parts: int) -> list[int]:
    share, extra = divmod(total, parts)
    return [share + (1 if i < extra else 0) for i in range(parts)]


def allocate(*, rows: int, batches: int, cfg: GeneratorConfig) -> dict[BreakSubtype, int]:
    """Breaks per sub-type; with only batch-level sub-types, the capped overflow is dropped."""
    if cfg.injection_rate == 0:
        return {}
    subtypes = cfg.only_subtypes or tuple(BreakSubtype)
    batch_level = [s for s in subtypes if _is_batch_level(s)]
    txn_level = [s for s in subtypes if not _is_batch_level(s)]
    counts = dict.fromkeys(subtypes, cfg.min_per_subtype)
    events = int(fees.divide_round_half_even(cfg.injection_rate * rows, Decimal(1), 0))
    remainder = max(0, events - sum(counts.values()))
    if batch_level:
        room = int(cfg.max_broken_batch_fraction * batches) - len(batch_level) * cfg.min_per_subtype
        extra = min(remainder // len(subtypes), max(0, room) // len(batch_level))
        for subtype in batch_level:
            counts[subtype] += extra
        remainder -= extra * len(batch_level)
    if txn_level:
        for subtype, extra in zip(txn_level, _split_evenly(remainder, len(txn_level)), strict=True):
            counts[subtype] += extra
    return counts


def lag_options(
    subtype: BreakSubtype, plan: BatchPlan, calendar: BusinessCalendar, last: date
) -> tuple[int, ...]:
    """The lags (business days) that give ``plan`` this timing sub-type by ``last``."""
    expected = plan.expected_settlement_date
    cross_month = subtype is BreakSubtype.SETTLEMENT_LAG_CROSS_MONTH
    options = []
    for days in _LAGS[subtype]:
        try:
            value_date = calendar.add_business_days(expected, days)
        except CalendarRangeError:
            continue
        crosses = (value_date.year, value_date.month) != (expected.year, expected.month)
        if value_date <= last and crosses == cross_month:
            options.append(days)
    return tuple(options)


def _eligible(
    subtype: BreakSubtype, plan: BatchPlan, calendar: BusinessCalendar, last: date
) -> bool:
    if subtype in _LAGS:
        return bool(lag_options(subtype, plan, calendar, last))
    if subtype in _INR_ONLY:
        return plan.currency == "INR"
    if subtype in _FOREIGN_ONLY:
        return plan.currency != "INR"
    return True


class _Matching:
    """Batches owned by sub-types, grown one batch at a time along augmenting paths."""

    def __init__(self, pools: Mapping[BreakSubtype, Sequence[str]]) -> None:
        self.pools = pools
        self.owner: dict[str, BreakSubtype] = {}

    def grow(self, subtype: BreakSubtype) -> bool:
        """Give ``subtype`` one more batch, moving other sub-types' batches if needed."""
        via: dict[BreakSubtype, tuple[BreakSubtype, str] | None] = {subtype: None}
        queue = deque([subtype])
        while queue:
            current = queue.popleft()
            free = next((b for b in self.pools[current] if b not in self.owner), None)
            if free is not None:
                self._shift(via, current, free)
                return True
            for batch_id in self.pools[current]:
                holder = self.owner[batch_id]
                if holder not in via:
                    via[holder] = (current, batch_id)
                    queue.append(holder)
        return False

    def _shift(
        self,
        via: Mapping[BreakSubtype, tuple[BreakSubtype, str] | None],
        subtype: BreakSubtype,
        batch_id: str,
    ) -> None:
        self.owner[batch_id] = subtype
        step = via[subtype]
        while step is not None:
            taker, taken = step
            self.owner[taken] = taker
            step = via[taker]


def _match_batches(
    counts: Mapping[BreakSubtype, int],
    plans: Sequence[BatchPlan],
    eligible: Callable[[BreakSubtype, BatchPlan], bool],
    minimum: int,
    seed: int,
) -> dict[str, BreakSubtype]:
    subtypes = [s for s in counts if _is_batch_level(s)]
    pools: dict[BreakSubtype, list[str]] = {}
    for subtype in subtypes:
        pool = [p.batch_id for p in plans if eligible(subtype, p)]
        derive_rng(seed, "inject", "pool", subtype.value).shuffle(pool)
        pools[subtype] = pool
    matching = _Matching(pools)
    for subtype in subtypes:  # every minimum first (A1)
        for placed in range(minimum):
            if not matching.grow(subtype):
                raise InjectionCapacityError(subtype, minimum, placed)
    for subtype in subtypes:
        for _ in range(counts[subtype] - minimum):
            if not matching.grow(subtype):
                break
    return dict(sorted(matching.owner.items()))


def _sale_slots(plan: BatchPlan) -> int:
    return plan.size - plan.size // REFUND_ROWS_PER_REFUND


def _pick_slots(
    wanted: Mapping[BreakSubtype, int], hosts: Sequence[BatchPlan], minimum: int, seed: int
) -> dict[str, tuple[tuple[int, BreakSubtype], ...]]:
    """Distinct SALE slots, uniform over the rows of the batches without a batch break."""
    capacity = sum(_sale_slots(p) for p in hosts)
    for placed, subtype in enumerate(wanted):
        if capacity < (placed + 1) * minimum:
            raise InjectionCapacityError(subtype, minimum, max(0, capacity - placed * minimum))
    labels = [subtype for subtype, count in wanted.items() for _ in range(count)]
    if len(labels) > capacity:
        msg = f"{len(labels)} transaction-level breaks do not fit {capacity} SALE rows"
        raise ValueError(msg)
    picks = derive_rng(seed, "inject", "slots").sample(range(capacity), len(labels))
    by_batch: dict[str, list[tuple[int, BreakSubtype]]] = defaultdict(list)
    ordered = iter(sorted(zip(picks, labels, strict=True)))
    pick = next(ordered, None)
    first = 0
    for plan in hosts:
        end = first + _sale_slots(plan)
        while pick is not None and pick[0] < end:
            by_batch[plan.batch_id].append((pick[0] - first, pick[1]))
            pick = next(ordered, None)
        first = end
    return {batch_id: tuple(slots) for batch_id, slots in by_batch.items()}


def select_targets(
    plans: Sequence[BatchPlan],
    rows: int,
    cfg: GeneratorConfig,
    calendar: BusinessCalendar,
    seed: int,
) -> Targets:
    """Choose every break's batch or SALE slot; ``plans`` hold ``rows`` rows before this."""
    wanted = allocate(rows=rows, batches=len(plans), cfg=cfg)
    last = statement_window(cfg)[1]
    batch_level = _match_batches(
        wanted, plans, lambda s, p: _eligible(s, p, calendar, last), cfg.min_per_subtype, seed
    )
    counts = dict.fromkeys(wanted, 0)
    for subtype in batch_level.values():
        counts[subtype] += 1
    refunds = counts.get(BreakSubtype.PARTIAL_REFUND_NETTED, 0)
    trimmed = take_rows(plans, refunds)  # each netted refund adds one gateway row
    txn_wanted = {s: n for s, n in wanted.items() if not _is_batch_level(s)}
    short = sum(wanted.values()) - sum(txn_wanted.values()) - len(batch_level)
    if short and txn_wanted:  # batches a full pool could not take (A1: overflow to txn level)
        for subtype, extra in zip(txn_wanted, _split_evenly(short, len(txn_wanted)), strict=True):
            txn_wanted[subtype] += extra
    counts.update(txn_wanted)
    hosts = [p for p in trimmed if p.batch_id not in batch_level]
    txn_level = _pick_slots(txn_wanted, hosts, cfg.min_per_subtype, seed)
    return Targets(tuple(trimmed), counts, batch_level, txn_level)
