"""ADR-0002 defines what a break is; the configs it relies on must agree with it.

The ADR states the default tolerances twice (the section 4.4 table and the reference SQL's
settings) and fixes the statutory GST rate itself. The generator's GST rate and the
tolerances config are checked against both, so changing one side alone fails here.
"""

from __future__ import annotations

import re
from pathlib import Path

from ledgerproof.core.currency import get_currency
from ledgerproof.testing.chaos_generator.config import (
    TolerancesConfig,
    load_generator_config,
    load_tolerances_config,
)
from ledgerproof.testing.chaos_generator.reference import CHART_OF_ACCOUNTS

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
    section = ADR[ADR.index("#### 4.4 Tolerances") : ADR.index("#### 4.5 ")]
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
    assert "`rhe(m \u00d7 1800 / 10\u2074, c)`" in ADR  # as the ADR spells it
    assert "| Statutory GST | rhe(mdr \u00d7 1800 / 10\u2074, c) | row |" in ADR  # section 3.1
    assert GENERATOR.gst_bps == 1800


def test_residual_account_classes_are_the_generator_chart_of_accounts() -> None:
    """Section 3 (condition 3) states the class of the residual accounts 1999 and 7100."""
    chart = {a.account_code: a.account_type for a in CHART_OF_ACCOUNTS}
    assert "`1999 Suspense` has `account_type` **`ASSET`**" in ADR
    assert "`7100 Realised FX gain/loss` has `account_type` `EXPENSE`" in ADR
    assert (chart["1999"], chart["7100"]) == ("ASSET", "EXPENSE")


def test_reference_sql_minor_units_equal_the_core_currency_table() -> None:
    """Section 3.2: per-currency minor units in the SQL come from libs/core, not a guess."""
    macro = ADR[ADR.index("CREATE MACRO minor_units(ccy)") : ADR.index("CREATE MACRO money(")]
    table = {code: int(units) for code, units in re.findall(r"WHEN '([A-Z]{3})' THEN (\d)", macro)}
    contract = (ROOT / "docs" / "contracts" / "ledger-files.v1.md").read_text(encoding="utf-8")
    ledger_currencies = re.search(r"Ledgers use (\w+), (\w+), (\w+) and (\w+)\.", contract)
    assert ledger_currencies is not None
    assert sorted(table) == sorted(ledger_currencies.groups())
    assert table == {code: get_currency(code).minor_units for code in table}
    money_branches = ADR[ADR.index("CREATE MACRO money(") : ADR.index("CREATE MACRO minor_unit(")]
    cast_branch = re.compile(r"WHEN (\d) THEN round_even\(x, \1\)::DECIMAL\(38,10\)")
    assert set(table.values()) <= {int(n) for n in cast_branch.findall(money_branches)}
