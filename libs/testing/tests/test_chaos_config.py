"""Generator and tolerance configs: JSON Schema first, then the frozen Pydantic models."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from ledgerproof.core.taxonomy import BreakSubtype
from ledgerproof.testing.chaos_generator import config as cfgmod
from ledgerproof.testing.chaos_generator.config import (
    ConfigError,
    ConfigRef,
    FxStartMid,
    GeneratorConfig,
    TolerancesConfig,
    config_fingerprint,
    load_config,
    load_generator_config,
    load_tolerances_config,
)

ROOT = Path(__file__).resolve().parents[3]
GENERATOR_YAML = ROOT / "config" / "generator" / "default.v1.yaml"
TOLERANCES_YAML = ROOT / "config" / "recon" / "tolerances.v1.yaml"
GENERATOR_SCHEMA = ROOT / "config" / "schemas" / "generator.v1.schema.json"
TOLERANCES_SCHEMA = ROOT / "config" / "schemas" / "tolerances.v1.schema.json"


def _variant(tmp_path: Path, old: str, new: str, source: Path = GENERATOR_YAML) -> Path:
    text = source.read_text(encoding="utf-8")
    assert old in text, old
    path = tmp_path / source.name
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return path


def test_default_generator_config_loads_with_exact_values() -> None:
    cfg = load_generator_config(GENERATOR_YAML)
    assert cfg.config_id == "generator.default"
    assert cfg.version == 1
    assert cfg.start_date == date(2026, 1, 1)
    assert cfg.days == 90
    assert cfg.statement_buffer_days == 30
    assert cfg.timezone_offset == "+05:30"
    assert date(2026, 1, 26) in cfg.holidays
    assert cfg.merchants == 40
    assert (cfg.bank_split_bps.A_MT940, cfg.bank_split_bps.B_CSV) == (6000, 4000)
    assert cfg.currency_mix_bps.weights() == {"INR": 7000, "USD": 1500, "EUR": 1000, "AED": 500}
    assert cfg.settlement_cycle_bd == (1, 2, 3)
    assert cfg.batch_size_buckets[0] == (50, 99, 40)
    assert cfg.batch_size_buckets[-1] == (1000, 2000, 5)
    assert cfg.mdr_bps_range == (150, 250)
    assert cfg.gst_bps == 1800
    assert cfg.refund_ppm == 20000
    assert cfg.gross_minor_range.ranges() == {
        "INR": (10000, 1000000),
        "USD": (500, 50000),
        "EUR": (500, 50000),
        "AED": (2000, 200000),
    }
    assert cfg.fx_start_mid == FxStartMid(USD=Decimal("83.250000"), EUR=Decimal("90.100000"))
    assert cfg.aed_usd_peg == Decimal("3.6725")
    assert cfg.fx_daily_step_bps_max == 25
    assert cfg.fx_clean_spread_bps == (0, 15)
    assert cfg.injection_rate == Decimal("0.005")
    assert cfg.min_per_subtype == 6
    assert cfg.max_broken_batch_fraction == Decimal("0.25")
    assert cfg.decoy_fraction == Decimal("0.10")
    assert cfg.prompt_injection_fraction == Decimal("0.05")
    assert cfg.scanned_fraction == Decimal("0.10")
    assert cfg.deep_fact_fraction == Decimal("0.25")
    assert cfg.only_subtypes is None


def test_default_tolerances_config_loads_with_exact_values() -> None:
    tol = load_tolerances_config(TOLERANCES_YAML)
    assert tol == TolerancesConfig(
        config_id="recon.tolerances",
        version=1,
        fx_tolerance_bps=25,
        amount_tolerance_minor_units=0,
        settlement_date_tolerance_bd=0,
        gst_rounding_band_minor_units=1,
        fee_tolerance_minor_units=0,
    )


@pytest.mark.parametrize(
    ("model", "schema"),
    [(GeneratorConfig, GENERATOR_SCHEMA), (TolerancesConfig, TOLERANCES_SCHEMA)],
)
def test_committed_schema_matches_the_model(model: type[object], schema: Path) -> None:
    committed = json.loads(schema.read_text(encoding="utf-8"))
    assert committed == cfgmod.model_schema(model), (  # type: ignore[arg-type]
        "schema drift: run `uv run python -m ledgerproof.testing.chaos_generator.config "
        "write-schemas`"
    )


def test_a_yaml_float_is_rejected_by_the_schema(tmp_path: Path) -> None:
    path = _variant(tmp_path, 'injection_rate: "0.005"', "injection_rate: 0.005")
    with pytest.raises(ConfigError, match=r"injection_rate.*not of type 'string'"):
        load_generator_config(path)


def test_a_yaml_float_rate_is_rejected_by_the_schema(tmp_path: Path) -> None:
    path = _variant(tmp_path, 'USD: "83.250000"', "USD: 83.25")
    with pytest.raises(ConfigError, match=r"fx_start_mid\.USD"):
        load_generator_config(path)


def test_a_float_is_rejected_by_the_model_even_without_the_schema() -> None:
    data = cfgmod.read_yaml(GENERATOR_YAML)
    data["injection_rate"] = 0.005
    with pytest.raises(ValidationError, match="decimal string"):
        GeneratorConfig.model_validate(data)


@pytest.mark.parametrize("value", ["abc", "NaN", "Infinity", 3])
def test_non_decimal_or_non_finite_strings_are_rejected(value: object) -> None:
    with pytest.raises(ValidationError, match="rate must be"):
        FxStartMid(USD=value, EUR=Decimal("90.1"))  # type: ignore[arg-type]


def test_a_fraction_above_one_is_rejected_by_the_model_too() -> None:
    data = cfgmod.read_yaml(GENERATOR_YAML)
    data["injection_rate"] = Decimal("1.5")
    with pytest.raises(ValidationError, match=r"within 0\.\.1"):
        GeneratorConfig.model_validate(data)


def test_empty_batch_buckets_are_rejected(tmp_path: Path) -> None:
    text = GENERATOR_YAML.read_text(encoding="utf-8")
    start = text.index("batch_size_buckets:")
    end = text.index("mdr_bps_range:")
    path = tmp_path / "no-buckets.yaml"
    path.write_text(text[:start] + "batch_size_buckets: []\n" + text[end:], encoding="utf-8")
    with pytest.raises(ConfigError, match="batch_size_buckets must not be empty"):
        load_generator_config(path)


def test_an_unknown_key_is_rejected(tmp_path: Path) -> None:
    path = _variant(tmp_path, "merchants: 40\n", "merchants: 40\nmerchant_count: 40\n")
    with pytest.raises(ConfigError, match="merchant_count"):
        load_generator_config(path)


def test_an_unquoted_yaml_date_is_read_as_text_not_as_a_timestamp(tmp_path: Path) -> None:
    path = _variant(tmp_path, 'start_date: "2026-01-01"', "start_date: 2026-01-01")
    assert load_generator_config(path).start_date == date(2026, 1, 1)


def test_an_invalid_date_is_rejected_by_the_schema(tmp_path: Path) -> None:
    path = _variant(tmp_path, 'start_date: "2026-01-01"', 'start_date: "2026-02-30"')
    with pytest.raises(ConfigError, match="start_date"):
        load_generator_config(path)


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("A_MT940: 6000", "A_MT940: 6001", "bank_split_bps must sum to 10000"),
        ("INR: 7000", "INR: 6999", "currency_mix_bps must sum to 10000"),
        ("mdr_bps_range: [150, 250]", "mdr_bps_range: [250, 150]", "mdr_bps_range"),
        ("fx_clean_spread_bps: [0, 15]", "fx_clean_spread_bps: [16, 15]", "fx_clean_spread"),
        ("[50, 99, 40]", "[99, 50, 40]", "batch_size_buckets"),
        ('  - "2026-03-04"\n', '  - "2026-03-04"\n  - "2026-03-04"\n', "holidays"),
        ("settlement_cycle_bd: [1, 2, 3]", "settlement_cycle_bd: [1, 1]", "settlement_cycle"),
        ("settlement_cycle_bd: [1, 2, 3]", "settlement_cycle_bd: []", "settlement_cycle"),
        ("USD: [500, 50000]", "USD: [50000, 500]", "gross_minor_range.USD: lo > hi"),
    ],
)
def test_cross_field_rules(tmp_path: Path, old: str, new: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        load_generator_config(_variant(tmp_path, old, new))


@pytest.mark.parametrize(
    ("old", "new", "field"),
    [
        ("[1000, 2000, 5]", "[1000, 2001, 5]", "batch_size_buckets"),
        ("[50, 99, 40]", "[49, 99, 40]", "batch_size_buckets"),
        ("[50, 99, 40]", "[50, 99, 0]", "batch_size_buckets"),
        ('injection_rate: "0.005"', 'injection_rate: "1.5"', "injection_rate"),
        ('injection_rate: "0.005"', 'injection_rate: "-0.1"', "injection_rate"),
        ('aed_usd_peg: "3.6725"', 'aed_usd_peg: "0"', "aed_usd_peg"),
        ("merchants: 40", "merchants: 0", "merchants"),
        ("INR: [10000, 1000000]", "INR: [0, 1000000]", "gross_minor_range"),
        ("gst_bps: 1800", "gst_bps: 10001", "gst_bps"),
        ('timezone_offset: "+05:30"', 'timezone_offset: "+00:00"', "timezone_offset"),
        ("only_subtypes: null", "only_subtypes: [not_a_subtype]", "only_subtypes"),
        ("version: 1", 'version: "1"', "version"),
    ],
)
def test_schema_bounds(tmp_path: Path, old: str, new: str, field: str) -> None:
    with pytest.raises(ConfigError, match=field):
        load_generator_config(_variant(tmp_path, old, new))


def test_only_subtypes_accepts_brief_names(tmp_path: Path) -> None:
    path = _variant(
        tmp_path, "only_subtypes: null", 'only_subtypes: ["settlement_lag_T+2", gst_rounding]'
    )
    cfg = load_generator_config(path)
    assert cfg.only_subtypes == (BreakSubtype.SETTLEMENT_LAG_T_PLUS_2, BreakSubtype.GST_ROUNDING)


def test_tolerances_reject_negative_and_unknown(tmp_path: Path) -> None:
    neg = _variant(tmp_path, "fx_tolerance_bps: 25", "fx_tolerance_bps: -1", TOLERANCES_YAML)
    with pytest.raises(ConfigError, match="fx_tolerance_bps"):
        load_tolerances_config(neg)
    extra = _variant(tmp_path, "version: 1\n", "version: 1\nslack: 3\n", TOLERANCES_YAML)
    with pytest.raises(ConfigError, match="slack"):
        load_tolerances_config(extra)


def test_config_errors_name_the_file(tmp_path: Path) -> None:
    bad = tmp_path / "broken.yaml"
    bad.write_text("config_id: [unclosed\n", encoding="utf-8")
    with pytest.raises(ConfigError, match=r"broken\.yaml"):
        load_generator_config(bad)
    not_a_mapping = tmp_path / "list.yaml"
    not_a_mapping.write_text("- 1\n- 2\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="mapping"):
        load_generator_config(not_a_mapping)


def test_model_validation_errors_become_config_errors(tmp_path: Path) -> None:
    # Passes the schema (a well-formed integer) but fails a model rule.
    path = _variant(tmp_path, "B_CSV: 4000", "B_CSV: 3000")
    with pytest.raises(ConfigError, match=r"default\.v1\.yaml"):
        load_config(path, GeneratorConfig, GENERATOR_SCHEMA)


def test_models_are_frozen() -> None:
    cfg = load_generator_config(GENERATOR_YAML)
    with pytest.raises(ValidationError, match="frozen"):
        cfg.days = 1  # type: ignore[misc]


def test_config_fingerprint_hashes_the_exact_file_bytes() -> None:
    ref = config_fingerprint(GENERATOR_YAML)
    assert ref == ConfigRef(
        id="generator.default",
        version=1,
        sha256=hashlib.sha256(GENERATOR_YAML.read_bytes()).hexdigest(),
    )
    assert config_fingerprint(TOLERANCES_YAML).id == "recon.tolerances"


def test_config_fingerprint_needs_id_and_version(tmp_path: Path) -> None:
    path = tmp_path / "anon.yaml"
    path.write_text("days: 3\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="config_id and version"):
        config_fingerprint(path)


def test_write_schemas_cli_reproduces_the_committed_files(tmp_path: Path) -> None:
    assert cfgmod.main(["write-schemas", "--out", str(tmp_path)]) == 0
    for name in ("generator.v1.schema.json", "tolerances.v1.schema.json"):
        assert (tmp_path / name).read_bytes() == (ROOT / "config" / "schemas" / name).read_bytes()


def test_cli_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        cfgmod.main(["frobnicate"])
    assert excinfo.value.code == 2
    assert "invalid choice" in capsys.readouterr().err
