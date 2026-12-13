"""ADR-0002 defines what a break is; the configs it relies on must agree with it.

The ADR states the default tolerances twice (the section 4.4 table and the reference SQL's
settings) and fixes the statutory GST rate itself. The generator's GST rate and the
tolerances config are checked against both, so changing one side alone fails here.
"""

from __future__ import annotations

import re
from pathlib import Path

from ledgerproof.testing.chaos_generator.config import (
    TolerancesConfig,
    load_generator_config,
    load_tolerances_config,
)

ROOT = Path(__file__).resolve().parents[3]
ADR = (ROOT / "docs" / "adr" / "0002-break-taxonomy-semantics.md").read_text(encoding="utf-8")
TOLERANCES = load_tolerances_config(ROOT / "config" / "recon" / "tolerances.v1.yaml")
GENERATOR = load_generator_config(ROOT / "config" / "generator" / "default.v1.yaml")
SET_VARIABLE = re.compile(r"^SET VARIABLE (\w+) = (\d+);", re.MULTILINE)
CELL_BORDER = re.compile(r"(?<!\\)\|")  # Markdown cells may hold escaped pipes: \|a - b\|
TOLERANCE_KEYS = sorted(set(TolerancesConfig.model_fields) - {"config_id", "version"})


def sql_settings() -> dict[str, int]:
    return {name: int(value) for name, value in SET_VARIABLE.findall(ADR)}


def tolerance_table() -> dict[str, int]:
    section = ADR[ADR.index("#### 4.4 Tolerances") : ADR.index("### 5. The 12 sub-types")]
    rows: dict[str, int] = {}
    for line in section.splitlines():
        cells = [c.strip() for c in CELL_BORDER.split(line.strip().strip("|"))]
        if len(cells) == 4 and cells[0].startswith("`"):
            rows[cells[0].strip("`")] = int(cells[1])
    return rows


def config_defaults() -> dict[str, int]:
    return {key: getattr(TOLERANCES, key) for key in TOLERANCE_KEYS}


def test_tolerance_table_lists_every_config_key_with_its_default() -> None:
    assert len(TOLERANCE_KEYS) == 5
    assert tolerance_table() == config_defaults()


def test_reference_sql_settings_equal_the_tolerances_config() -> None:
    settings = sql_settings()
    assert {key: settings[key] for key in TOLERANCE_KEYS} == config_defaults()


def test_generator_gst_rate_is_the_adr_statutory_rate() -> None:
    assert sql_settings()["gst_bps"] == 1800
    assert "`round_half_even(m \u00d7 1800 / 10\u2074, 2)`" in ADR  # as the ADR spells it
    assert GENERATOR.gst_bps == 1800
