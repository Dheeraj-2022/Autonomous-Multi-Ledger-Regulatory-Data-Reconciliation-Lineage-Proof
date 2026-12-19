"""``generate``: one seeded run, written as the dataset tree of the ledger-file contract.

The run walks the statement window one calendar day at a time, so memory holds one day of
gateway rows plus small per-batch totals. On each day it writes the gateway file (period
days only) and the GL journals of the day's rows, then books the bank lines and
settlement journals whose value date is that day. Journal ids and bank references are
numbered in that order, so every file is sorted by construction. Breaks are injected per
batch before anything is posted (``inject``), and their labels go to ``manifest/``.
"""

from __future__ import annotations

import itertools
import shutil
from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Final

import yaml

from ledgerproof.testing.chaos_generator import ids
from ledgerproof.testing.chaos_generator.config import (
    REPO_ROOT,
    GeneratorConfig,
    load_tolerances_config,
)
from ledgerproof.testing.chaos_generator.evidence.manifest import write_documents_parquet
from ledgerproof.testing.chaos_generator.evidence.planner import plan_documents
from ledgerproof.testing.chaos_generator.evidence.render import render_all
from ledgerproof.testing.chaos_generator.evidence.spec import DocumentRecord
from ledgerproof.testing.chaos_generator.evidence.text import Parties
from ledgerproof.testing.chaos_generator.gateway import batch_rows
from ledgerproof.testing.chaos_generator.inject.allocation import select_targets
from ledgerproof.testing.chaos_generator.inject.manifest import (
    RunTotals,
    write_breaks_parquet,
    write_summary,
)
from ledgerproof.testing.chaos_generator.inject.outcome import BatchOutcome
from ledgerproof.testing.chaos_generator.inject.record import BreakRecord, number_breaks
from ledgerproof.testing.chaos_generator.inject.subtypes import Injector, require_detectable
from ledgerproof.testing.chaos_generator.ledgers.bank_csv import BankCsvWriter
from ledgerproof.testing.chaos_generator.ledgers.bank_mt940 import Mt940Writer
from ledgerproof.testing.chaos_generator.ledgers.erp_gl import GlWriter
from ledgerproof.testing.chaos_generator.ledgers.gateway_csv import sort_key, write_gateway_day
from ledgerproof.testing.chaos_generator.model import BankLine, GenerationError, GlLine
from ledgerproof.testing.chaos_generator.plan import (
    BatchPlan,
    period_days,
    plan_batches,
    statement_window,
)
from ledgerproof.testing.chaos_generator.postings import (
    bank_line,
    settlement_journal,
    txn_journal,
)
from ledgerproof.testing.chaos_generator.reference import ReferenceData, build_reference
from ledgerproof.testing.chaos_generator.reference_files import write_reference
from ledgerproof.testing.chaos_generator.run_record import RUN_JSON, run_record, write_run_json
from ledgerproof.testing.chaos_generator.treehash import file_hashes

DEFAULT_TOLERANCES: Final = REPO_ROOT / "config" / "recon" / "tolerances.v1.yaml"
_CONFIG_HEADER: Final = (
    "# Effective generator config of this run, written from the validated model.\n"
    "# Schema: config/schemas/generator.v1.schema.json\n"
)
_BANK_A: Final = "A_MT940"
_BANK_B: Final = "B_CSV"


@dataclass(frozen=True, slots=True)
class _Pending:
    """A batch waiting for its value date."""

    outcome: BatchOutcome
    refund_journal_id: str | None


@dataclass(frozen=True, slots=True)
class RunSummary:
    seed: int
    rows: int
    batches: int
    bank_lines: int
    gl_journals: int
    breaks: Mapping[str, int]  # sub-type -> injected breaks
    files: Mapping[str, str]  # posix relpath -> sha256 of every file written but run.json
    documents: int = 0


@dataclass(slots=True)
class _Run:
    """State of one run while the days are written."""

    cfg: GeneratorConfig
    ref: ReferenceData
    seed: int
    injector: Injector
    gateway_dir: Path
    journal_numbers: Iterator[int] = field(default_factory=lambda: itertools.count(1))
    bank_numbers: dict[str, Iterator[int]] = field(
        default_factory=lambda: {_BANK_A: itertools.count(1), _BANK_B: itertools.count(1)}
    )
    pending: dict[date, list[_Pending]] = field(default_factory=lambda: defaultdict(list))
    labels: list[BreakRecord] = field(default_factory=list)
    bank_lines: int = 0
    gl_journals: int = 0

    def next_journal_id(self) -> str:
        self.gl_journals += 1
        return ids.journal_id(next(self.journal_numbers))

    def gateway_day(self, day: date, plans: Sequence[BatchPlan]) -> list[tuple[GlLine, ...]]:
        """Write ``day``'s gateway file, queue its settlements, return its txn journals."""
        merchants = {m.merchant_id: m for m in self.ref.merchants}
        outcomes = [
            self.injector.apply(
                plan,
                batch_rows(plan, merchants[plan.merchant_id], self.ref, self.cfg, self.seed),
            )
            for plan in plans
        ]
        day_rows = sorted(
            itertools.chain.from_iterable(outcome.all_rows for outcome in outcomes), key=sort_key
        )
        write_gateway_day(self.gateway_dir, day, day_rows)
        breaks = {t: b for outcome in outcomes for t, b in outcome.txn_breaks.items()}
        journals: list[tuple[GlLine, ...]] = []
        posted: dict[str, list[GlLine]] = defaultdict(list)
        for copy in (1, 2):  # duplicates follow the day's originals
            for txn in day_rows:
                injected = breaks.get(txn.gateway_txn_id)
                if copy > (1 if injected is None else injected.journals):
                    continue
                booked = txn.gross if injected is None else injected.booked
                journal = txn_journal(txn, booked, self.next_journal_id(), self.ref)
                journals.append(journal)
                posted[txn.gateway_txn_id].extend(journal)
        self.labels += [b.record(posted[txn_id]) for txn_id, b in breaks.items()]
        for outcome in outcomes:
            refund = outcome.refund
            refund_journal = None if refund is None else posted[refund.gateway_txn_id][0].journal_id
            self.pending[outcome.settlement.value_date].append(_Pending(outcome, refund_journal))
        return journals

    def settlement_day(
        self, day: date
    ) -> tuple[dict[str, list[BankLine]], list[tuple[GlLine, ...]]]:
        """Bank lines (per bank) and settlement journals with value date ``day``."""
        lines: dict[str, list[BankLine]] = {_BANK_A: [], _BANK_B: []}
        credited: dict[str, list[str]] = defaultdict(list)  # batch_id -> bank refs
        journals: list[tuple[GlLine, ...]] = []
        due = sorted(self.pending.pop(day, []), key=lambda p: p.outcome.plan.batch_id)
        for copy in (1, 2):  # duplicates follow the day's originals
            for outcome in (p.outcome for p in due if copy <= p.outcome.bank_lines):
                plan = outcome.plan
                bank_ref = ids.bank_ref(plan.bank, next(self.bank_numbers[plan.bank]))
                account = self.ref.bank_account(plan.bank).account_id
                lines[plan.bank].append(bank_line(outcome.settlement, bank_ref, account))
                credited[plan.batch_id].append(bank_ref)
                self.bank_lines += 1
        for pending in due:
            outcome = pending.outcome
            journal: tuple[GlLine, ...] = ()
            if outcome.bank_lines:
                journal = settlement_journal(
                    outcome.plan,
                    outcome.totals,
                    outcome.settlement,
                    self.next_journal_id(),
                    self.ref,
                    fx_date=outcome.fx_date,
                )
                journals.append(journal)
            if outcome.batch_break is not None:
                self.labels.append(
                    outcome.record(
                        outcome.batch_break,
                        credited[outcome.plan.batch_id],
                        journal,
                        pending.refund_journal_id,
                    )
                )
        return lines, journals


def _prepare(out: Path) -> None:
    if out.exists() and (not out.is_dir() or any(out.iterdir())):
        msg = f"output directory {out} is not empty"
        raise FileExistsError(msg)
    for sub in (
        "ledgers/gateway",
        "ledgers/bank",
        "ledgers/erp",
        "manifest",
        "reference",
        "run",
    ):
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


def _parties(ref: ReferenceData, plans: Sequence[BatchPlan]) -> dict[str, Parties]:
    merchants = {m.merchant_id: m.merchant_name for m in ref.merchants}
    return {
        plan.batch_id: Parties(merchants[plan.merchant_id], ref.bank_account(plan.bank).bank_name)
        for plan in plans
    }


def _with_documents(
    breaks: Sequence[BreakRecord], documents: Sequence[DocumentRecord]
) -> tuple[BreakRecord, ...]:
    filed: dict[str, list[str]] = defaultdict(list)
    for document in documents:
        filed[document.break_id].append(document.doc_id)
    return tuple(
        replace(record, evidence_doc_ids=tuple(sorted(filed[record.break_id]))) for record in breaks
    )


def generate(
    seed: int,
    rows: int,
    out: Path,
    cfg: GeneratorConfig,
    *,
    tolerances_path: Path = DEFAULT_TOLERANCES,
    evidence: bool = False,
    workers: int = 1,
) -> RunSummary:
    """Write the dataset for ``(seed, rows, cfg)`` under ``out`` (empty or absent).

    ``evidence`` also renders the documents of every break (``workers`` processes); without
    it, ``manifest/documents.parquet`` has no rows and ``evidence/`` is not created.
    ``run.json`` is written last, so a dataset without it is incomplete.
    """
    require_detectable(cfg, load_tolerances_config(tolerances_path))
    ref = build_reference(cfg, seed)
    targets = select_targets(plan_batches(cfg, ref, seed, rows), rows, cfg, ref.calendar, seed)
    _prepare(out)
    _write_run_configs(cfg, tolerances_path, out / "run")
    write_reference(ref, out / "reference")
    run = _Run(cfg, ref, seed, Injector(ref, cfg, targets, seed), out / "ledgers" / "gateway")
    _write_ledgers(run, targets.plans, out / "ledgers")
    breaks = number_breaks(run.labels)
    documents: tuple[DocumentRecord, ...] = ()
    if evidence:
        specs = plan_documents(breaks, _parties(ref, targets.plans), cfg, seed)
        documents = render_all(specs, out, workers)
        breaks = _with_documents(breaks, documents)
    write_breaks_parquet(breaks, out / "manifest" / "breaks.parquet")
    write_documents_parquet(documents, out / "manifest" / "documents.parquet")
    write_summary(breaks, RunTotals(rows, len(targets.plans)), out / "manifest" / "summary.json")
    files = file_hashes(out, lambda relpath: relpath != RUN_JSON)
    write_run_json(run_record(seed=seed, rows=rows, evidence=evidence, out=out, files=files), out)
    return RunSummary(
        seed=seed,
        rows=rows,
        batches=len(targets.plans),
        bank_lines=run.bank_lines,
        gl_journals=run.gl_journals,
        breaks=dict(sorted(Counter(record.subtype.value for record in breaks).items())),
        files=files,
        documents=len(documents),
    )
