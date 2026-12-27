"""Put a ``SimLedger`` into the simulator's own database, ``sim_bank``. Test data only.

Amounts go in as decimal text built from ``unscaled`` and ``scale``. Rows are deleted, not
truncated: ``TRUNCATE`` would empty a table under a snapshot already taken.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Final

import psycopg
from psycopg import sql
from pydantic import SecretStr

from ledgerproof.testing.bank_simulator.model import SimLedger

__all__ = ["DATABASE", "decimal_text", "load"]

DATABASE: Final = "sim_bank"
_CONNECT_TIMEOUT_S: Final = 10


def decimal_text(unscaled: int, scale: int) -> str:
    """``unscaled * 10**-scale`` for a non-negative ``unscaled``, with all its decimals."""
    digits = str(unscaled).rjust(scale + 1, "0")
    point = len(digits) - scale
    return digits[:point] + ("." + digits[point:] if scale else "")


def _copy(
    cursor: psycopg.Cursor, table: str, columns: Sequence[str], rows: Iterable[Sequence[object]]
) -> None:
    statement = sql.SQL("COPY {} ({}) FROM STDIN").format(
        sql.Identifier("public", table), sql.SQL(", ").join(map(sql.Identifier, columns))
    )
    with cursor.copy(statement) as copy:
        for row in rows:
            copy.write_row(row)


def load(ledger: SimLedger, dsn: SecretStr) -> None:
    """Replace the three tables' rows, in one transaction. ``dsn`` is ``sim_owner``'s."""
    with (
        psycopg.connect(dsn.get_secret_value(), connect_timeout=_CONNECT_TIMEOUT_S) as made,
        made.cursor() as cursor,
    ):
        cursor.execute("SET statement_timeout = '60s'")
        row = cursor.execute("SELECT current_database()").fetchone()
        if row != (DATABASE,):
            msg = f"the simulator loads only into {DATABASE}"
            raise ValueError(msg)
        cursor.execute("DELETE FROM public.journal_lines")
        cursor.execute("DELETE FROM public.period_balances")
        cursor.execute("DELETE FROM public.period_status")
        _copy(
            cursor,
            "journal_lines",
            (
                "entry_id",
                "line_no",
                "legal_entity",
                "ledger",
                "period",
                "account",
                "currency",
                "side",
                "amount",
                "posting_date",
                "description",
            ),
            (
                (
                    x.entry_id,
                    x.line_no,
                    x.legal_entity,
                    x.ledger,
                    x.period,
                    x.account,
                    x.currency,
                    x.side,
                    decimal_text(x.amount.unscaled, x.amount.scale),
                    x.posting_date,
                    x.description,
                )
                for x in ledger.lines
            ),
        )
        _copy(
            cursor,
            "period_balances",
            (
                "legal_entity",
                "ledger",
                "period",
                "account",
                "currency",
                "scale",
                "debit_total",
                "credit_total",
            ),
            (
                (
                    b.legal_entity,
                    b.ledger,
                    b.period,
                    b.account,
                    b.currency,
                    b.scale,
                    str(b.debit_total),
                    str(b.credit_total),
                )
                for b in ledger.balances
            ),
        )
        _copy(
            cursor,
            "period_status",
            ("legal_entity", "ledger", "period", "status", "close_epoch"),
            (
                (s.legal_entity, s.ledger, s.period, s.status, s.close_epoch)
                for s in ledger.statuses
            ),
        )
