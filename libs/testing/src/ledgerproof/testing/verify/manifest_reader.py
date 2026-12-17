"""Reads the labels of ``manifest/breaks.parquet`` from docs/contracts/manifest.v1.md.

This is a second reader on purpose: it shares no code with the generator's writer, so a
mistake in the writer's schema shows up here instead of cancelling out.
"""

from __future__ import annotations

import itertools
from dataclasses import fields
from pathlib import Path
from typing import Final

import pyarrow as pa
import pyarrow.parquet as pq
from pydantic import TypeAdapter, ValidationError

from ledgerproof.testing.oracle import OracleBreak

_LABEL_COLUMNS: Final = [field.name for field in fields(OracleBreak)]
_MONEY: Final = pa.decimal128(38, 10)
_LABELS: Final = TypeAdapter(tuple[OracleBreak, ...])


class ManifestError(ValueError):
    """The manifest is missing, unreadable or not a manifest.v1 file."""


def read_manifest(dataset: Path) -> tuple[OracleBreak, ...]:
    """The breaks a correct reconciler must report for ``dataset``, by ``break_key``."""
    path = dataset / "manifest" / "breaks.parquet"
    try:
        table = pq.read_table(path)
    except (OSError, pa.ArrowInvalid) as exc:
        msg = f"cannot read {path}: {exc}"
        raise ManifestError(msg) from exc
    absent = [name for name in _LABEL_COLUMNS if name not in table.column_names]
    if absent:
        msg = f"{path} has no column {', '.join(absent)}"
        raise ManifestError(msg)
    if table.schema.field("delta_amount").type != _MONEY:
        msg = f"{path}: delta_amount is {table.schema.field('delta_amount').type}, not {_MONEY}"
        raise ManifestError(msg)
    try:
        labels = _LABELS.validate_python(table.select(_LABEL_COLUMNS).to_pylist())
    except ValidationError as exc:
        msg = f"{path} holds an invalid label: {exc}"
        raise ManifestError(msg) from exc
    ordered = tuple(sorted(labels, key=lambda label: label.break_key))
    for earlier, later in itertools.pairwise(ordered):
        if earlier.break_key == later.break_key:
            msg = f"{path} labels {later.break_key} twice"
            raise ManifestError(msg)
    return ordered
