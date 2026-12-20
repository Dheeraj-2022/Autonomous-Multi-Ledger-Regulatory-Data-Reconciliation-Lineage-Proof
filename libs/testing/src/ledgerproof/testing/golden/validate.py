"""Validates a golden JSONL file against its JSON Schema, its model and the labelling rule.

A line passes when it is exactly ``canonical_bytes(record) + "\\n"``, the Draft 2020-12
validator accepts it, ``GoldenRecordV1`` accepts it, and re-applying amendment A7 to its own
``verdict_basis`` gives its verdict, rule and action. The file passes when every line does,
ids and keys are unique, and every sub-type has at least ``min_per_subtype`` records.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

import jsonschema
from pydantic import ValidationError

from ledgerproof.core.canonical import CanonicalizationError, canonical_bytes
from ledgerproof.core.taxonomy import BreakSubtype
from ledgerproof.testing.golden.labeling import decide
from ledgerproof.testing.golden.models import (
    GoldenLabelingConfig,
    GoldenRecordV1,
    MaterialityConfig,
)


@dataclass(frozen=True, slots=True)
class Report:
    records: int
    per_subtype: Mapping[str, int]
    problems: tuple[str, ...] = field(default=())

    @property
    def ok(self) -> bool:
        return not self.problems


def _relabel(
    record: GoldenRecordV1, labeling: GoldenLabelingConfig, materiality: MaterialityConfig
) -> list[str]:
    basis = record.verdict_basis
    problems = []
    expected_action = labeling.subtype_actions[record.subtype]
    if record.expected_proposed_action is not expected_action:
        given = record.expected_proposed_action
        problems.append(f"action {given}, the rule gives {expected_action}")
    if Decimal(basis.write_auto_threshold) != materiality.write_auto_threshold:
        problems.append(f"threshold {basis.write_auto_threshold} is not the configured one")
    amount = Decimal(basis.action_amount_reporting)
    decision = decide(
        record.expected_proposed_action, record.category, amount, labeling, materiality
    )
    if (decision.verdict, decision.rule_id, decision.action_class) != (
        record.expected_cedar_verdict,
        basis.rule_id,
        basis.action_class,
    ):
        problems.append(
            f"verdict {record.expected_cedar_verdict} ({basis.rule_id}), the rule gives "
            f"{decision.verdict} ({decision.rule_id})"
        )
    if basis.materiality_tier != materiality.tier_of(amount):
        tier = materiality.tier_of(amount)
        problems.append(f"tier {basis.materiality_tier}, the rule gives {tier}")
    return problems


def _line(
    number: int,
    raw: bytes,
    validator: jsonschema.Draft202012Validator,
    labeling: GoldenLabelingConfig,
    materiality: MaterialityConfig,
) -> tuple[GoldenRecordV1 | None, list[str]]:
    where = f"line {number}"
    try:
        data = json.loads(raw, parse_float=Decimal)
        canonical = canonical_bytes(data)
    except (ValueError, CanonicalizationError) as exc:
        return None, [f"{where}: not JSON: {exc}"]
    problems = []
    if canonical != raw:
        problems.append(f"{where}: not in canonical form (RFC 8785)")
    problems += [
        f"{where}: {'.'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}"
        for e in sorted(validator.iter_errors(data), key=lambda e: list(map(str, e.path)))
    ]
    try:
        record = GoldenRecordV1.model_validate(data)
    except ValidationError as exc:
        return None, [*problems, f"{where}: {exc.error_count()} model error(s): {exc}"]
    relabelled = _relabel(record, labeling, materiality)
    problems += [f"{where} ({record.golden_id}): {problem}" for problem in relabelled]
    return record, problems


def validate_golden(
    path: Path,
    schema: Path,
    *,
    labeling: GoldenLabelingConfig,
    materiality: MaterialityConfig,
    expect_records: int | None = 100,
    min_per_subtype: int = 6,
) -> Report:
    validator = jsonschema.Draft202012Validator(
        json.loads(schema.read_text(encoding="utf-8"), parse_float=Decimal),
        format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER,
    )
    data = path.read_bytes()
    problems: list[str] = []
    if data and not data.endswith(b"\n"):
        problems.append("the file does not end with a newline")
    records: list[GoldenRecordV1] = []
    for number, line in enumerate(data.splitlines(), 1):
        record, found = _line(number, line, validator, labeling, materiality)
        problems += found
        if record is not None:
            records.append(record)
    counts = Counter(record.subtype.value for record in records)
    per_subtype = {subtype.value: counts[subtype.value] for subtype in BreakSubtype}
    for name in ("golden_id", "break_key"):
        repeated = sorted(k for k, c in Counter(getattr(r, name) for r in records).items() if c > 1)
        if repeated:
            problems.append(f"repeated {name}: {', '.join(repeated)}")
    expected_ids = [f"golden-v1-{n:04d}" for n in range(1, len(records) + 1)]
    if [record.golden_id for record in records] != expected_ids:
        problems.append("golden_id must run golden-v1-0001, golden-v1-0002, ... in file order")
    if [r.break_key for r in records] != sorted(r.break_key for r in records):
        problems.append("records must be sorted by break_key")
    total = len(data.splitlines())
    if expect_records is not None and total != expect_records:
        problems.append(f"{total} records, {expect_records} expected")
    short = [f"{name} ({count})" for name, count in per_subtype.items() if count < min_per_subtype]
    if short:
        problems.append(f"fewer than {min_per_subtype} records: {', '.join(short)}")
    return Report(records=total, per_subtype=per_subtype, problems=tuple(problems))
