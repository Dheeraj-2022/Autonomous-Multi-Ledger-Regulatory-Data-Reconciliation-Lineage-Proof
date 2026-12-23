"""The schema contract of one source object, and its fingerprint.

A contract is configuration (``config/sources``): its errors may quote it, never source data.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal, Self

import jsonschema
import yaml
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError, model_validator

from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.core.hashing import sha256_hex
from ledgerproof.ingestion.errors import is_safe_identifier
from ledgerproof.ingestion.types import MAX_DIGITS

SCALE_SUFFIX = "__scale"  # the second Arrow column of an amount


class ContractError(ValueError):
    """A contract file that cannot be used."""


def _identifier(text: str) -> str:
    if not is_safe_identifier(text):
        msg = "not a safe identifier"
        raise ValueError(msg)
    return text


Identifier = Annotated[str, AfterValidator(_identifier)]


class ContractField(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    name: Identifier
    type: Literal["text", "integer", "amount", "date"]
    nullable: bool
    scale: int | None = Field(default=None, ge=0, le=MAX_DIGITS)
    currency_field: Identifier | None = None
    # Unclassified is sensitive: forgetting the class must never expose a value.
    pii_class: Literal["PUBLIC", "INTERNAL", "SENSITIVE", "PERSONAL"] = "SENSITIVE"
    role: Literal["entity", "ledger", "period", "account", "currency", "side", "amount"] | None = (
        None
    )


class SourceContract(BaseModel):
    """The columns of a frame are ``fields``, in this order."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    object: Identifier
    version: int = Field(ge=1)
    fields: tuple[ContractField, ...] = Field(min_length=1)
    native_key: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        by_name = {f.name: f for f in self.fields}
        columns = [f.name for f in self.fields]
        columns += [f.name + SCALE_SUFFIX for f in self.fields if f.type == "amount"]
        problems: list[str] = []
        if len(set(columns)) != len(columns):
            problems.append("field names collide")
        if len(set(self.native_key)) != len(self.native_key):
            problems.append("native_key repeats a field")
        if any(k not in by_name or by_name[k].nullable for k in self.native_key):
            problems.append("native_key needs existing, non-nullable fields")
        for f in self.fields:
            if f.type == "amount":
                currency = by_name.get(f.currency_field or "")
                if currency is None or currency.type != "text":
                    problems.append(f"{f.name}: an amount needs a text currency_field")
            elif f.scale is not None or f.currency_field is not None:
                problems.append(f"{f.name}: scale and currency_field are for amounts")
        if problems:
            raise ValueError("; ".join(problems))
        return self

    @property
    def key_positions(self) -> tuple[int, ...]:
        names = [f.name for f in self.fields]
        return tuple(names.index(k) for k in self.native_key)

    @property
    def fingerprint(self) -> str:
        """Over the contract with its defaults filled in; computed, never read from a file."""
        return "sha256:" + sha256_hex(canonical_bytes(self.model_dump(mode="json")))


def load_contract(path: Path, schema_path: Path) -> SourceContract:
    """Read a YAML contract: JSON Schema first, then the model."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError:
        msg = f"{path.name}: not valid YAML"
        raise ContractError(msg) from None
    schema = json.loads(schema_path.read_text(encoding="utf-8"), parse_float=Decimal)
    errors = [e.message for e in jsonschema.Draft202012Validator(schema).iter_errors(data)]
    if errors:
        msg = f"{path.name} fails {schema_path.name}: " + "; ".join(sorted(errors))
        raise ContractError(msg)
    try:
        return SourceContract.model_validate_json(json.dumps(data))
    except ValidationError as exc:
        msg = f"{path.name}: {exc}"
        raise ContractError(msg) from None
