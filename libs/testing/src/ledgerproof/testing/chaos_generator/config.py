"""Versioned YAML configs: JSON Schema first, then frozen Pydantic models (CLAUDE.md section 2).

Usage: ``python -m ledgerproof.testing.chaos_generator.config write-schemas [--out DIR]``
regenerates ``config/schemas/*.v1.schema.json`` from the models; a test fails on drift.

Fractions and FX rates are decimal *strings* in YAML and in the schema, so a bare YAML
float (``0.005``) is rejected before it can become a binary float (I-1). YAML is read with
a loader that keeps dates as text, so the schema sees exactly what the file says.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated, Final, Literal, TypeAlias, TypeVar

import jsonschema
import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    PlainValidator,
    StrictInt,
    ValidationError,
    WithJsonSchema,
    model_validator,
)

from ledgerproof.core.taxonomy import BreakSubtype

REPO_ROOT: Final = Path(__file__).resolve().parents[6]
SCHEMA_DIR: Final = REPO_ROOT / "config" / "schemas"
#: Basis points in one whole: every *_bps split sums to this.
BPS_TOTAL: Final = 10_000


class ConfigError(ValueError):
    """A config file is unreadable, fails its JSON Schema, or fails a model rule."""


# ---------------------------------------------------------------- decimal-string types

_FRACTION_PATTERN: Final = r"^(0(\.[0-9]+)?|1(\.0+)?)$"
_POSITIVE_DECIMAL_PATTERN: Final = r"^[0-9]+(\.[0-9]+)?$"


def _decimal_string(value: object, *, what: str) -> Decimal:
    """A decimal string (from YAML/JSON) or a Decimal (from Python); never a float."""
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, str):
        try:
            result = Decimal(value)
        except InvalidOperation:
            msg = f"{what} must be a decimal string, got {value!r}"
            raise ValueError(msg) from None
    else:
        msg = f"{what} must be a decimal string, got {type(value).__name__}"
        raise ValueError(msg)  # pydantic reports a ValueError as a field error
    if not result.is_finite():
        msg = f"{what} must be finite, got {value!r}"
        raise ValueError(msg)
    return result


def _fraction(value: object) -> Decimal:
    result = _decimal_string(value, what="fraction")
    if not Decimal(0) <= result <= Decimal(1):
        msg = f"fraction must be within 0..1, got {value!r}"
        raise ValueError(msg)
    return result


def _positive_decimal(value: object) -> Decimal:
    result = _decimal_string(value, what="rate")
    if result <= 0:
        msg = f"rate must be positive, got {value!r}"
        raise ValueError(msg)
    return result


def _plain(value: Decimal) -> str:
    """Positional notation: ``str`` would write ``0E-7``, which the schema patterns reject."""
    return format(value, "f")


_AS_STRING = PlainSerializer(_plain, return_type=str)

#: A decimal string in 0..1, e.g. "0.005".
Fraction: TypeAlias = Annotated[  # noqa: UP040 -- ADR-0001 addendum 2 (no PEP 695)
    Decimal,
    PlainValidator(_fraction),
    _AS_STRING,
    WithJsonSchema({"type": "string", "pattern": _FRACTION_PATTERN}),
]
#: A positive decimal string, e.g. "83.250000".
PositiveDecimal: TypeAlias = Annotated[  # noqa: UP040 -- ADR-0001 addendum 2 (no PEP 695)
    Decimal,
    PlainValidator(_positive_decimal),
    _AS_STRING,
    WithJsonSchema({"type": "string", "pattern": _POSITIVE_DECIMAL_PATTERN}),
]
Bps: TypeAlias = Annotated[StrictInt, Field(ge=0, le=10_000)]  # noqa: UP040
BatchSize: TypeAlias = Annotated[StrictInt, Field(ge=50, le=2000)]  # noqa: UP040
Weight: TypeAlias = Annotated[StrictInt, Field(ge=1)]  # noqa: UP040


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# ---------------------------------------------------------------- generator config


class BankSplit(_Frozen):
    """Share of merchants settling to each bank, in basis points (sums to 10000)."""

    A_MT940: Bps
    B_CSV: Bps

    @model_validator(mode="after")
    def _sums_to_10000(self) -> BankSplit:
        if self.A_MT940 + self.B_CSV != BPS_TOTAL:
            msg = "bank_split_bps must sum to 10000"
            raise ValueError(msg)
        return self

    def weights(self) -> dict[str, int]:
        return {"A_MT940": self.A_MT940, "B_CSV": self.B_CSV}


class CurrencyMix(_Frozen):
    """Share of settlement batches per currency, in basis points (sums to 10000)."""

    INR: Bps
    USD: Bps
    EUR: Bps
    AED: Bps

    @model_validator(mode="after")
    def _sums_to_10000(self) -> CurrencyMix:
        if self.INR + self.USD + self.EUR + self.AED != BPS_TOTAL:
            msg = "currency_mix_bps must sum to 10000"
            raise ValueError(msg)
        return self

    def weights(self) -> dict[str, int]:
        return {"INR": self.INR, "USD": self.USD, "EUR": self.EUR, "AED": self.AED}


MinorUnits: TypeAlias = Annotated[StrictInt, Field(ge=1)]  # noqa: UP040


class GrossRanges(_Frozen):
    """Gross SALE amount per currency, as an inclusive ``[lo, hi]`` range in minor units."""

    INR: tuple[MinorUnits, MinorUnits]
    USD: tuple[MinorUnits, MinorUnits]
    EUR: tuple[MinorUnits, MinorUnits]
    AED: tuple[MinorUnits, MinorUnits]

    @model_validator(mode="after")
    def _ordered(self) -> GrossRanges:
        problems = [
            f"gross_minor_range.{c}: lo > hi" for c, (lo, hi) in self.ranges().items() if lo > hi
        ]
        if problems:
            raise ValueError("; ".join(problems))
        return self

    def ranges(self) -> dict[str, tuple[int, int]]:
        return {"INR": self.INR, "USD": self.USD, "EUR": self.EUR, "AED": self.AED}


class FxStartMid(_Frozen):
    """Opening INR mid rates (6 dp) for the floating currencies."""

    USD: PositiveDecimal
    EUR: PositiveDecimal


class GeneratorConfig(_Frozen):
    """Every chaos-generator knob (L00 plan section 5.1; amendments A1, A3, A5)."""

    config_id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.-]*$")]
    version: Annotated[StrictInt, Field(ge=1)]
    start_date: date
    days: Annotated[StrictInt, Field(ge=1, le=3660)]
    statement_buffer_days: Annotated[StrictInt, Field(ge=7, le=366)]
    timezone_offset: Literal["+05:30"]
    holidays: tuple[date, ...]
    merchants: Annotated[StrictInt, Field(ge=1, le=9999)]
    bank_split_bps: BankSplit
    currency_mix_bps: CurrencyMix
    settlement_cycle_bd: tuple[Annotated[StrictInt, Field(ge=1, le=10)], ...]
    batch_size_buckets: tuple[tuple[BatchSize, BatchSize, Weight], ...]
    mdr_bps_range: tuple[Bps, Bps]
    gst_bps: Bps
    refund_ppm: Annotated[StrictInt, Field(ge=0, le=1_000_000)]
    gross_minor_range: GrossRanges
    fx_start_mid: FxStartMid
    aed_usd_peg: PositiveDecimal
    fx_daily_step_bps_max: Annotated[StrictInt, Field(ge=0, le=500)]
    fx_clean_spread_bps: tuple[Bps, Bps]
    injection_rate: Fraction
    min_per_subtype: Annotated[StrictInt, Field(ge=1)]
    max_broken_batch_fraction: Fraction
    decoy_fraction: Fraction
    prompt_injection_fraction: Fraction
    scanned_fraction: Fraction
    deep_fact_fraction: Fraction
    only_subtypes: tuple[BreakSubtype, ...] | None

    @model_validator(mode="after")
    def _cross_field_rules(self) -> GeneratorConfig:
        problems: list[str] = []
        if len(set(self.holidays)) != len(self.holidays):
            problems.append("holidays must not repeat a date")
        if not self.settlement_cycle_bd or len(set(self.settlement_cycle_bd)) != len(
            self.settlement_cycle_bd
        ):
            problems.append("settlement_cycle_bd must be a non-empty list of distinct values")
        if not self.batch_size_buckets:
            problems.append("batch_size_buckets must not be empty")
        for lo, hi, _ in self.batch_size_buckets:
            if lo > hi:
                problems.append(f"batch_size_buckets: lo {lo} > hi {hi}")
        if self.mdr_bps_range[0] > self.mdr_bps_range[1]:
            problems.append("mdr_bps_range: lo > hi")
        if self.fx_clean_spread_bps[0] > self.fx_clean_spread_bps[1]:
            problems.append("fx_clean_spread_bps: lo > hi")
        only = self.only_subtypes
        if only is not None and (not only or len(set(only)) != len(only)):
            problems.append("only_subtypes must be null or a non-empty list of distinct names")
        if problems:
            raise ValueError("; ".join(problems))
        return self


# ---------------------------------------------------------------- tolerances config

NonNegative: TypeAlias = Annotated[StrictInt, Field(ge=0)]  # noqa: UP040


class TolerancesConfig(_Frozen):
    """Reconciliation tolerances (amendment A4); ADR-0002 defines how each applies."""

    config_id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.-]*$")]
    version: Annotated[StrictInt, Field(ge=1)]
    fx_tolerance_bps: NonNegative
    amount_tolerance_minor_units: NonNegative
    settlement_date_tolerance_bd: NonNegative
    gst_rounding_band_minor_units: NonNegative
    fee_tolerance_minor_units: NonNegative


# ---------------------------------------------------------------- loading

ModelT = TypeVar("ModelT", bound=BaseModel)


class _TextDatesLoader(yaml.SafeLoader):
    """SafeLoader that leaves ``2026-01-01`` as text: the schema decides what a date is."""


_TextDatesLoader.yaml_implicit_resolvers = {
    first: [(tag, regexp) for tag, regexp in resolvers if tag != "tag:yaml.org,2002:timestamp"]
    for first, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
}


def read_yaml(path: Path) -> dict[str, object]:
    """Parse a YAML mapping with dates kept as text."""
    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=_TextDatesLoader)  # noqa: S506 -- SafeLoader subclass
    except yaml.YAMLError as exc:
        msg = f"{path.name}: not valid YAML: {exc}"
        raise ConfigError(msg) from None
    if not isinstance(data, dict):
        msg = f"{path.name}: the top level must be a mapping"
        raise ConfigError(msg)
    return data


def _schema_errors(data: dict[str, object], schema: dict[str, object]) -> list[str]:
    validator = jsonschema.Draft202012Validator(
        schema, format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER
    )
    errors = sorted(validator.iter_errors(data), key=lambda e: list(map(str, e.absolute_path)))
    return [f"{'.'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}" for e in errors]


def load_config(path: Path, model: type[ModelT], schema: Path) -> ModelT:  # noqa: UP047 -- ADR-0001 addendum 2
    """Load ``path``: JSON Schema validation first, then ``model.model_validate``."""
    data = read_yaml(path)
    schema_doc = json.loads(schema.read_text(encoding="utf-8"), parse_float=Decimal)
    problems = _schema_errors(data, schema_doc)
    if problems:
        msg = f"{path.name} fails {schema.name}: " + "; ".join(problems)
        raise ConfigError(msg)
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        msg = f"{path.name}: {exc}"
        raise ConfigError(msg) from None


def load_generator_config(path: Path) -> GeneratorConfig:
    return load_config(path, GeneratorConfig, SCHEMA_DIR / "generator.v1.schema.json")


def load_tolerances_config(path: Path) -> TolerancesConfig:
    return load_config(path, TolerancesConfig, SCHEMA_DIR / "tolerances.v1.schema.json")


@dataclass(frozen=True, slots=True)
class ConfigRef:
    """Which config a run used: id, version and the sha256 of the exact file bytes."""

    id: str
    version: int
    sha256: str


def config_fingerprint(path: Path) -> ConfigRef:
    data = read_yaml(path)
    config_id, version = data.get("config_id"), data.get("version")
    if not isinstance(config_id, str) or not isinstance(version, int):
        msg = f"{path.name}: config_id and version are required"
        raise ConfigError(msg)
    return ConfigRef(config_id, version, hashlib.sha256(path.read_bytes()).hexdigest())


# ---------------------------------------------------------------- schemas

SCHEMA_FILES: Final[dict[str, type[BaseModel]]] = {
    "generator.v1.schema.json": GeneratorConfig,
    "tolerances.v1.schema.json": TolerancesConfig,
}


def model_schema(model: type[BaseModel]) -> dict[str, object]:
    return model.model_json_schema(mode="validation")


def schema_text(model: type[BaseModel]) -> str:
    return json.dumps(model_schema(model), indent=2, sort_keys=True) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ledgerproof.testing.chaos_generator.config")
    parser.add_argument("command", choices=["write-schemas"])
    parser.add_argument("--out", type=Path, default=SCHEMA_DIR)
    args = parser.parse_args(argv)
    for name, model in SCHEMA_FILES.items():
        (args.out / name).write_text(schema_text(model), encoding="utf-8", newline="\n")
    sys.stdout.write(f"wrote {len(SCHEMA_FILES)} schemas to {args.out}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
