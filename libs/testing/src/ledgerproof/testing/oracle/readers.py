"""``read_dataset``: every ledger of a dataset, checked against ledger-files.v1.

ADR-0002 section 2: a departure from the contract that no section 3 check compares is a
``ContractViolationError``. It is never classified as a break and never skipped. The rules
sit next to the files they are about: ``fields`` (formats), ``reference``, ``gateway``,
``bank_statements`` and ``journals``. Only ``ledgers/``, ``reference/`` and
``run/tolerances.config.yaml`` are ever opened.
"""

from __future__ import annotations

from decimal import localcontext
from pathlib import Path

from ledgerproof.core.money import MONEY_CONTEXT
from ledgerproof.testing.oracle.bank_statements import check_against_batches, read_bank_lines
from ledgerproof.testing.oracle.fields import expect_names
from ledgerproof.testing.oracle.gateway import read_gateway
from ledgerproof.testing.oracle.journals import read_journals
from ledgerproof.testing.oracle.records import OracleDataset
from ledgerproof.testing.oracle.reference import read_reference, read_tolerances

__all__ = ["read_dataset"]


def read_dataset(root: Path) -> OracleDataset:
    """Read ``root``; raise ``ContractViolationError`` on the first rule it breaks."""
    with localcontext(MONEY_CONTEXT):
        tolerances = read_tolerances(root)
        reference = read_reference(root)
        expect_names(root, "ledgers", ("bank", "erp", "gateway"))
        rows = read_gateway(root, reference)
        bank_lines = read_bank_lines(root, reference)
        check_against_batches(bank_lines, rows, reference)
        txn_journals, settlement_journals = read_journals(root, reference)
    return OracleDataset(tolerances, reference, rows, bank_lines, txn_journals, settlement_journals)
