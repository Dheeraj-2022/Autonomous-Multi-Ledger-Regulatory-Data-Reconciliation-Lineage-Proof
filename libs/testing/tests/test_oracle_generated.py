"""The oracle on generator output (rate 0): a clean dataset has no break at all.

The generator and the oracle share no code (contract ``oracle-independent``), so zero
breaks here means both read ADR-0002 and ledger-files.v1 the same way on clean data.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from ledgerproof.testing.chaos_generator.config import GeneratorConfig, load_generator_config
from ledgerproof.testing.chaos_generator.run import generate
from ledgerproof.testing.oracle import read_dataset, run_oracle

ROOT = Path(__file__).resolve().parents[3]
CFG = load_generator_config(ROOT / "config" / "generator" / "default.v1.yaml").model_copy(
    update={"injection_rate": Decimal(0)}
)
EVEN_MIX = GeneratorConfig.model_validate(
    {**CFG.model_dump(), "currency_mix_bps": {"INR": 2500, "USD": 2500, "EUR": 2500, "AED": 2500}}
)
TOLERANCES = ROOT / "config" / "recon" / "tolerances.v1.yaml"


@pytest.mark.parametrize(
    ("seed", "rows", "cfg"),
    [(42, 5_000, CFG), (7, 6_000, EVEN_MIX)],
    ids=["default-seed42-5000", "even-mix-seed7-6000"],
)
def test_oracle_on_generated_clean_dataset_zero_breaks(
    seed: int, rows: int, cfg: GeneratorConfig, tmp_path: Path
) -> None:
    summary = generate(seed, rows, tmp_path, cfg, tolerances_path=TOLERANCES)
    read_dataset(tmp_path)  # the generator's files satisfy the contract as the oracle reads it
    assert summary.rows == rows
    assert run_oracle(tmp_path) == ()
