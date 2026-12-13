"""``generate``: one seeded run, written as the dataset tree of the ledger-file contract.

The run walks the statement window one calendar day at a time, so memory holds one day of
gateway rows plus small per-batch totals. On each day it writes the gateway file (period
days only) and the GL journals of the day's rows, then books the bank lines and
settlement journals whose value date is that day. Journal ids and bank references are
numbered in that order, so every file is sorted by construction.
"""

from __future__ import annotations

import itertools
import shutil
from collections import defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Final, TypeAlias

import yaml

from ledgerproof.testing.chaos_generator import ids
from ledgerproof.testing.chaos_generator.config import (
    REPO_ROOT,
    GeneratorConfig,
    load_tolerances_config,
)
from ledgerproof.testing.chaos_generator.gateway import batch_rows
from ledgerproof.testing.chaos_generator.ledgers.bank_csv import BankCsvWriter
from ledgerproof.testing.chaos_generator.ledgers.bank_mt940 import Mt940Writer
from ledgerproof.testing.chaos_generator.ledgers.erp_gl import GlWriter
from ledgerproof.testing.chaos_generator.ledgers.gateway_csv import sort_key, write_gateway_day
from ledgerproof.testing.chaos_generator.model import (
    BankLine,
    BatchTotals,
    GenerationError,
    GlLine,
    Settlement,
)
from ledgerproof.testing.chaos_generator.plan import (
    BatchPlan,
    period_days,
    plan_batches,
    statement_window,
)
from ledgerproof.testing.chaos_generator.postings import (
    bank_line,
    batch_totals,
    settle,
    settlement_journal,
    txn_journal,
)
from ledgerproof.testing.chaos_generator.reference import ReferenceData, build_reference
from ledgerproof.testing.chaos_generator.reference_files import write_reference
from ledgerproof.testing.chaos_generator.treehash import file_hashes

DEFAULT_TOLERANCES: Final = REPO_ROOT / "config" / "recon" / "tolerances.v1.yaml"
_CONFIG_HEADER: Final = (
    "# Effective generator config of this run, written from the validated model.\n"
    "# Schema: config/schemas/generator.v1.schema.json\n"
)
_BANK_A: Final = "A_MT940"
_BANK_B: Final = "B_CSV"

Pending: TypeAlias = tuple[BatchPlan, BatchTotals, Settlement]  # noqa: UP040


@dataclass(frozen=True, slots=True)
class RunSummary:
    seed: int
    rows: int
    batches: int
    bank_lines: int
    gl_journals: int
    files: Mapping[str, str]  # posix relpath -> sha256 of every file written


@dataclass(slots=True)
class _Run:
    """State of one run while the days are written."""

    cfg: GeneratorConfig
    ref: ReferenceData
    seed: int
    gateway_dir: Path
    journal_numbers: Iterator[int] = field(default_factory=lambda: itertools.count(1))
    bank_numbers: dict[str, Iterator[int]] = field(
        default_factory=lambda: {_BANK_A: itertools.count(1), _BANK_B: itertools.count(1)}
    )
    pending: dict[date, list[Pending]] = field(default_factory=lambda: defaultdict(list))
    bank_lines: int = 0
    gl_journals: int = 0

    def next_journal_id(self) -> str:
        self.gl_journals += 1
        return ids.journal_id(next(self.journal_numbers))

    def gateway_day(self, day: date, plans: Sequence[BatchPlan]) -> list[tuple[GlLine, ...]]:
        """Write ``day``'s gateway file, queue its settlements, return its txn journals."""
        merchants = {m.merchant_id: m for m in self.ref.merchants}
        rows_by_batch = {
            plan.batch_id: batch_rows(
                plan, merchants[plan.merchant_id], self.ref, self.cfg, self.seed
            )
            for plan in plans
        }
        day_rows = sorted(itertools.chain.from_iterable(rows_by_batch.values()), key=sort_key)
        write_gateway_day(self.gateway_dir, day, day_rows)
        journals = [txn_journal(txn, self.next_journal_id(), self.ref) for txn in day_rows]
        functional = {journal[0].reference: journal[0].functional for journal in journals}
        for plan in plans:
            totals = batch_totals(plan, rows_by_batch[plan.batch_id], functional)
            settlement = settle(plan, totals, self.ref, self.cfg, self.seed)
            self.pending[settlement.value_date].append((plan, totals, settlement))
        return journals

    def settlement_day(
        self, day: date
    ) -> tuple[dict[str, list[BankLine]], list[tuple[GlLine, ...]]]:
        """Bank lines (per bank) and settlement journals with value date ``day``."""
        lines: dict[str, list[BankLine]] = {_BANK_A: [], _BANK_B: []}
        journals = []
        for plan, totals, settlement in sorted(
            self.pending.pop(day, []), key=lambda p: p[0].batch_id
        ):
            bank_ref = ids.bank_ref(plan.bank, next(self.bank_numbers[plan.bank]))
            account = self.ref.bank_account(plan.bank).account_id
            lines[plan.bank].append(bank_line(settlement, bank_ref, account))
            self.bank_lines += 1
            journals.append(
                settlement_journal(plan, totals, settlement, self.next_journal_id(), self.ref)
            )
        return lines, journals


def _prepare(out: Path) -> None:
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        msg = f"output directory {out} is not empty"
        raise FileExistsError(msg)
    for sub in ("ledgers/gateway", "ledgers/bank", "ledgers/erp", "reference", "run"):
        (out / sub).mkdir(parents=True, exist_ok=True)


def _write_run_configs(cfg: GeneratorConfig, tolerances: Path, run_dir: Path) -> None:
    body = yaml.safe_dump(cfg.model_dump(mode="json"), sort_keys=False, allow_unicode=True)
    (run_dir / "generator.config.yaml").write_text(
        _CONFIG_HEADER + body, encoding="utf-8", newline="\n"
    )
    shutil.copyfile(tolerances, run_dir / "tolerances.config.yaml")


def _write_ledgers(run: _Run, plans: Sequence[BatchPlan], ledgers: Path) -> None:
    by_date: dict[date, list[BatchPlan]] = defaultdict(list)
    for plan in plans:
        by_date[plan.business_date].append(plan)
    period = set(period_days(run.cfg))
    first, last = statement_window(run.cfg)
    ref = run.ref
    with (
        Mt940Writer(ledgers / "bank", ref.bank_account(_BANK_A), ref.calendar) as bank_a,
        BankCsvWriter(ledgers / "bank", ref.bank_account(_BANK_B)) as bank_b,
        GlWriter(ledgers / "erp") as gl,
    ):
        for offset in range((last - first).days + 1):
            day = first + timedelta(days=offset)
            journals = run.gateway_day(day, by_date[day]) if day in period else []
            lines, settlement_journals = run.settlement_day(day)
            bank_a.day(day, lines[_BANK_A])
            bank_b.day(day, lines[_BANK_B])
            gl.day(day, journals + settlement_journals)
    if run.pending:
        late = min(run.pending)
        msg = f"a settlement falls on {late}, after the statement window ends on {last}"
        raise GenerationError(msg)


def generate(
    seed: int,
    rows: int,
    out: Path,
    cfg: GeneratorConfig,
    *,
    tolerances_path: Path = DEFAULT_TOLERANCES,
) -> RunSummary:
    """Write the clean dataset for ``(seed, rows, cfg)`` under ``out`` (empty or absent)."""
    load_tolerances_config(tolerances_path)  # never copy a config that fails its schema
    ref = build_reference(cfg, seed)
    plans = plan_batches(cfg, ref, seed, rows)
    _prepare(out)
    _write_run_configs(cfg, tolerances_path, out / "run")
    write_reference(ref, out / "reference")
    run = _Run(cfg, ref, seed, out / "ledgers" / "gateway")
    _write_ledgers(run, plans, out / "ledgers")
    return RunSummary(
        seed=seed,
        rows=sum(plan.size for plan in plans),
        batches=len(plans),
        bank_lines=run.bank_lines,
        gl_journals=run.gl_journals,
        files=file_hashes(out, lambda _: True),
    )
