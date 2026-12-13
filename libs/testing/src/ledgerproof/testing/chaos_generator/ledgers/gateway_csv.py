"""``ledgers/gateway/gateway_txns_YYYY-MM-DD.csv`` (contract section 2)."""

from __future__ import annotations

import csv
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Final

from ledgerproof.testing.chaos_generator import fmt
from ledgerproof.testing.chaos_generator.model import GatewayTxn

COLUMNS: Final = (
    "gateway_txn_id",
    "merchant_id",
    "merchant_name",
    "order_id",
    "txn_type",
    "original_txn_id",
    "payment_method",
    "txn_time_utc",
    "business_date",
    "currency",
    "gross_amount",
    "mdr_rate_bps",
    "mdr_fee",
    "gst_on_mdr",
    "net_amount",
    "settlement_batch_id",
    "expected_settlement_date",
)


def file_name(day: date) -> str:
    return f"gateway_txns_{day.isoformat()}.csv"


def row(txn: GatewayTxn) -> list[str]:
    return [
        txn.gateway_txn_id,
        txn.merchant_id,
        txn.merchant_name,
        txn.order_id,
        txn.txn_type,
        txn.original_txn_id or "",
        txn.payment_method,
        fmt.utc_timestamp(txn.txn_time_utc),
        txn.business_date.isoformat(),
        txn.gross.currency.code,
        fmt.amount(txn.gross),
        str(txn.mdr_rate_bps),
        fmt.amount(txn.mdr_fee),
        fmt.amount(txn.gst_on_mdr),
        fmt.amount(txn.net),
        txn.settlement_batch_id or "",
        fmt.optional_date(txn.expected_settlement_date),
    ]


def sort_key(txn: GatewayTxn) -> tuple[str, str]:
    return fmt.utc_timestamp(txn.txn_time_utc), txn.gateway_txn_id


def write_gateway_day(directory: Path, day: date, txns: Iterable[GatewayTxn]) -> Path:
    """Write one business date's rows, ordered by (txn_time_utc, gateway_txn_id)."""
    path = directory / file_name(day)
    with path.open("x", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(COLUMNS)
        for txn in sorted(txns, key=sort_key):
            if txn.business_date != day:
                msg = f"{txn.gateway_txn_id} has business date {txn.business_date}, not {day}"
                raise ValueError(msg)
            writer.writerow(row(txn))
    return path
