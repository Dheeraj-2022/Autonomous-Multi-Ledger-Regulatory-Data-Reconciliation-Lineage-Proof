"""Shared response building blocks. Money is an exact decimal string plus an ISO-4217 code."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

DecimalString = Annotated[
    str,
    Field(
        pattern=r"^-?[0-9]+(\.[0-9]+)?$",
        description="Exact decimal in plain notation. Never a binary float.",
    ),
]
Sha256Hex = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
CurrencyCode = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
DataClass = Literal["synthetic-sandbox", "repository-document", "service-disclosure"]
SourceKind = Literal["repository", "local-artifact"]


class Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Money(Frozen):
    amount: DecimalString
    currency: CurrencyCode


class SourceRef(Frozen):
    """A file a response was read from, with its sha256 at read time."""

    path: str = Field(description="Repository-relative POSIX path.")
    sha256: Sha256Hex
    kind: SourceKind


class Meta(Frozen):
    api_version: Literal["v1"] = "v1"
    layer: Literal["L00"] = "L00"
    data_class: DataClass
    temporal_model: Literal["immutable-artifact"] = Field(
        default="immutable-artifact",
        description="ADR-0006: L00 reads immutable files; no bi-temporal store exists.",
    )
    label_semantics: str | None = None
    sources: tuple[SourceRef, ...] = ()


class ErrorDetail(Frozen):
    code: str
    message: str
    detail: str | None = None


class ErrorResponse(Frozen):
    error: ErrorDetail


class PageInfo(Frozen):
    offset: int
    limit: int
    total: int
