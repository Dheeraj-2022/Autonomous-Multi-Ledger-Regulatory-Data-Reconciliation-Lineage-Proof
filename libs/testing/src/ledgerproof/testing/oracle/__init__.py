"""Independent oracle: ADR-0002 implemented in plain Python from its text alone.

Written without sight of the reference SQL or the chaos generator (plan A9), so that the
three can be compared. ``run_oracle(root)`` finds every break of one dataset.
"""

from ledgerproof.testing.oracle.oracle import classify, run_oracle
from ledgerproof.testing.oracle.readers import read_dataset
from ledgerproof.testing.oracle.records import (
    ContractViolationError,
    OracleBreak,
    OracleDataset,
    OracleFinding,
)

__all__ = [
    "ContractViolationError",
    "OracleBreak",
    "OracleDataset",
    "OracleFinding",
    "classify",
    "read_dataset",
    "run_oracle",
]
