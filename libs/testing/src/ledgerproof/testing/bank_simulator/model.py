"""What the simulator produces. Line fields mirror ``config/sources/sim_gl.v1.yaml``.

``to_bytes`` is the canonical form. Integers that can exceed 2^53 are dumped as decimal
strings, because ``canonical_bytes`` refuses unsafe integers.

A null ``entry_id`` is a defect only ``Fault.NULL_KEY`` may produce: validation refuses it
unless it is given ``context=NULL_KEY_CONTEXT``, which only the fault path passes.
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum
from typing import Annotated, Final, Literal, TypeAlias

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    ValidationInfo,
    field_validator,
)

from ledgerproof.core.canonical import canonical_bytes

__all__ = [
    "AMOUNT_LIMIT",
    "NULL_KEY_CONTEXT",
    "Fault",
    "PeriodBalance",
    "PeriodStatus",
    "SimAmount",
    "SimLedger",
    "SimLine",
]

#: Amounts and totals have at most 38 digits: the widest ``DECIMAL(38,0)``.
AMOUNT_LIMIT: Final = 10**38


class Fault(StrEnum):
    """One injectable defect. Later phases add the rest of E7."""

    DROP_ROW = "DROP_ROW"
    WRONG_TOTAL = "WRONG_TOTAL"
    NO_TOTALS = "NO_TOTALS"
    DUPLICATE_KEY = "DUPLICATE_KEY"
    NULL_KEY = "NULL_KEY"
    EMPTY_PERIOD = "EMPTY_PERIOD"


NULL_KEY_CONTEXT: Final = {"fault": Fault.NULL_KEY}

# Classic TypeAlias: PEP 695 syntax degrades semgrep's parsing of the whole file.
_BigInt: TypeAlias = Annotated[int, PlainSerializer(str, return_type=str)]  # noqa: UP040
_Period: TypeAlias = Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]  # noqa: UP040


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class SimAmount(_Model):
    """A positive magnitude; the line's ``side`` gives the direction."""

    unscaled: Annotated[_BigInt, Field(gt=0, lt=AMOUNT_LIMIT)]
    scale: Annotated[int, Field(ge=0)]


class SimLine(_Model):
    entry_id: str | None
    line_no: Annotated[int, Field(ge=1)]
    legal_entity: str
    ledger: str
    period: _Period
    account: str
    currency: str
    side: Literal["D", "C"]
    amount: SimAmount
    posting_date: dt.date
    description: str | None

    @field_validator("entry_id")
    @classmethod
    def _null_only_by_fault(cls, value: str | None, info: ValidationInfo) -> str | None:
        if value is None and info.context != NULL_KEY_CONTEXT:
            msg = "entry_id may be null only through Fault.NULL_KEY"
            raise ValueError(msg)
        return value


class PeriodBalance(_Model):
    legal_entity: str
    ledger: str
    period: _Period
    account: str
    currency: str
    scale: Annotated[int, Field(ge=0)]
    debit_total: Annotated[_BigInt, Field(ge=0, lt=AMOUNT_LIMIT)]
    credit_total: Annotated[_BigInt, Field(ge=0, lt=AMOUNT_LIMIT)]


class PeriodStatus(_Model):
    legal_entity: str
    ledger: str
    period: _Period
    status: Literal["OPEN", "CLOSED"]
    close_epoch: Annotated[int, Field(ge=0)]


class SimLedger(_Model):
    lines: tuple[SimLine, ...]
    balances: tuple[PeriodBalance, ...]
    statuses: tuple[PeriodStatus, ...]

    def to_bytes(self) -> bytes:
        return canonical_bytes(self.model_dump())
