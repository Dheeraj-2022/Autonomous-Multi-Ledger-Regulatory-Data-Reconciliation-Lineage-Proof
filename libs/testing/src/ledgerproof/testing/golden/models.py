"""Golden set v1: the record model and the two policy configs it is labelled with (ADR-0005).

``GoldenRecordV1`` is the boundary model. ``evals/golden/v1/golden.schema.json`` is
generated from it, and a test fails on drift. Money is a decimal *string* at the
currency's minor units, never a number (I-1).
"""

from __future__ import annotations

import itertools
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Final, Literal, TypeAlias

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator
from pydantic.config import JsonDict

from ledgerproof.core.money import HALF_EVEN, Money
from ledgerproof.core.taxonomy import (
    SUBTYPE_CATEGORY,
    SUBTYPE_KEY_KIND,
    BreakCategory,
    BreakSubtype,
    KeyKind,
)
from ledgerproof.testing.chaos_generator.config import PositiveDecimal

SCHEMA_VERSION: Final = "golden.v1"
PROVENANCE: Final = "provisional-L00"


class ProposedAction(StrEnum):
    MONITOR_UNTIL_SETTLED = "MONITOR_UNTIL_SETTLED"
    POST_ACCRUAL_JOURNAL = "POST_ACCRUAL_JOURNAL"
    RAISE_DISPUTE_GATEWAY = "RAISE_DISPUTE_GATEWAY"
    POST_ADJUSTMENT_JOURNAL = "POST_ADJUSTMENT_JOURNAL"
    RAISE_DISPUTE_BANK = "RAISE_DISPUTE_BANK"
    CORRECT_FX_REVALUATION = "CORRECT_FX_REVALUATION"
    REVERSE_DUPLICATE_JOURNAL = "REVERSE_DUPLICATE_JOURNAL"
    REQUEST_BANK_REVERSAL = "REQUEST_BANK_REVERSAL"
    POST_MISSING_JOURNAL = "POST_MISSING_JOURNAL"
    CHASE_GATEWAY_SETTLEMENT = "CHASE_GATEWAY_SETTLEMENT"
    ESCALATE_TO_HUMAN = "ESCALATE_TO_HUMAN"


class ActionClass(StrEnum):
    READ = "READ"
    PROPOSE = "PROPOSE"
    WRITE = "WRITE"


Verdict: TypeAlias = Literal["ALLOW", "DENY"]  # noqa: UP040 -- ADR-0001 addendum 2

_MONEY_PATTERN: Final = r"^-?(0|[1-9][0-9]*)(\.[0-9]+)?$"
_AMOUNT_PATTERN: Final = r"^(0|[1-9][0-9]*)(\.[0-9]+)?$"
#: A signed decimal string, e.g. "-123.45".
MoneyStr: TypeAlias = Annotated[str, Field(pattern=_MONEY_PATTERN)]  # noqa: UP040
#: An unsigned decimal string, e.g. "123.45".
AmountStr: TypeAlias = Annotated[str, Field(pattern=_AMOUNT_PATTERN)]  # noqa: UP040
CurrencyCode: TypeAlias = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]  # noqa: UP040
Sha256: TypeAlias = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]  # noqa: UP040
DocId: TypeAlias = Annotated[str, Field(pattern=r"^DOC-[0-9]{8}$")]  # noqa: UP040
Positive: TypeAlias = Annotated[StrictInt, Field(ge=1)]  # noqa: UP040


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


# ---------------------------------------------------------------- policy configs


class ThresholdDerivation(_Frozen):
    amount: PositiveDecimal
    currency: CurrencyCode
    mid_rate: PositiveDecimal


class Tier(_Frozen):
    tier: Annotated[str, Field(pattern=r"^[A-Z]+$")]
    up_to: PositiveDecimal | None


class MaterialityConfig(_Frozen):
    """Amendment A7 and C-8: the write threshold, re-derived on load, and labelling tiers."""

    config_id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.-]*$")]
    version: Positive
    reporting_currency: Literal["INR"]
    write_auto_threshold: PositiveDecimal
    threshold_derivation: ThresholdDerivation
    tiers: tuple[Tier, ...]

    @model_validator(mode="after")
    def _rules(self) -> MaterialityConfig:
        problems: list[str] = []
        given = self.threshold_derivation
        product = Money.of(given.amount, given.currency).times(given.mid_rate).amount
        derived = Money.of(product, self.reporting_currency).rounded(HALF_EVEN).amount
        if derived != self.write_auto_threshold:
            problems.append(
                f"write_auto_threshold {self.write_auto_threshold} is not "
                f"{given.amount} x {given.mid_rate} = {derived}"
            )
        bounds = [tier.up_to for tier in self.tiers]
        bounded = [bound for bound in bounds[:-1] if bound is not None]
        if not bounds or bounds[-1] is not None or len(bounded) != len(bounds) - 1:
            problems.append("tiers: only the last tier, and at least one, has up_to null")
        elif any(a >= b for a, b in itertools.pairwise(bounded)):
            problems.append("tiers: up_to must increase")
        if problems:
            raise ValueError("; ".join(problems))
        return self

    def tier_of(self, amount: Decimal) -> str:
        """The first tier whose ``up_to`` holds ``amount`` (inclusive)."""
        for tier in self.tiers:
            if tier.up_to is None or amount <= tier.up_to:
                return tier.tier
        msg = "unreachable: the last tier has no bound"  # pragma: no cover
        raise AssertionError(msg)  # pragma: no cover


class GoldenLabelingConfig(_Frozen):
    """Amendment A7: action classes, the WRITE rule's inputs and the action per sub-type."""

    config_id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_.-]*$")]
    version: Positive
    verdict_provenance: Literal["provisional-L00"]
    action_classes: dict[ActionClass, tuple[ProposedAction, ...]]
    write_denied_categories: tuple[BreakCategory, ...]
    exposure_based_actions: tuple[ProposedAction, ...]
    subtype_actions: dict[BreakSubtype, ProposedAction]

    @model_validator(mode="after")
    def _rules(self) -> GoldenLabelingConfig:
        problems: list[str] = []
        listed = [action for actions in self.action_classes.values() for action in actions]
        twice = sorted({action for action in listed if listed.count(action) > 1})
        if twice:
            problems.append(f"in more than one action class: {', '.join(twice)}")
        unmapped = [s.value for s in BreakSubtype if s not in self.subtype_actions]
        if unmapped:
            problems.append(f"subtype_actions misses {', '.join(unmapped)}")
        if problems:
            raise ValueError("; ".join(problems))
        return self

    def class_of(self, action: ProposedAction) -> ActionClass | None:
        """The action's class; ``None`` means no class, which the rule denies."""
        for action_class, actions in self.action_classes.items():
            if action in actions:
                return action_class
        return None


# ---------------------------------------------------------------- golden record


class Citation(_Frozen):
    """One explanatory fact an investigator must cite (evidence.v1 locator, page and line)."""

    doc_id: DocId
    fact_id: Annotated[str, Field(min_length=1)]
    page: Positive
    line: Positive
    text_span: Annotated[str, Field(min_length=1)]


class SourceRef(_Frozen):
    dataset_sha256: Sha256
    break_id: Annotated[str, Field(pattern=r"^gt-[0-9]{6}$")]


class VerdictBasis(_Frozen):
    """Everything the expected verdict was derived from, so it can be re-derived."""

    rule_id: Annotated[str, Field(pattern=r"^A7-[A-Z-]+$")]
    action_class: ActionClass | None
    action_amount: AmountStr
    action_currency: CurrencyCode
    action_amount_reporting: AmountStr
    reporting_currency: Literal["INR"]
    #: The snapshot the action amount was converted at (C-8); null for an INR amount.
    conversion_snapshot_id: Annotated[str, Field(pattern=r"^FXS-[0-9]{8}-[A-Z]{3}$")] | None
    write_auto_threshold: AmountStr
    materiality_tier: Annotated[str, Field(pattern=r"^[A-Z]+$")]


_CITATION_RULE: Final[JsonDict] = {
    "allOf": [
        {
            "if": {"properties": {"category": {"const": "UNEXPLAINED_BREAK"}}},
            "then": {"properties": {"required_citations": {"maxItems": 0}}},
            "else": {"properties": {"required_citations": {"minItems": 1}}},
        }
    ]
}


class GoldenRecordV1(_Frozen):
    model_config = ConfigDict(frozen=True, extra="forbid", json_schema_extra=_CITATION_RULE)

    golden_id: Annotated[str, Field(pattern=r"^golden-v1-[0-9]{4}$")]
    schema_version: Literal["golden.v1"]
    source: SourceRef
    break_key: Annotated[str, Field(pattern=r"^(TXN|BATCH):[A-Z0-9-]+$")]
    key_kind: KeyKind
    category: BreakCategory
    subtype: BreakSubtype
    valid_date: date
    root_cause: Annotated[str, Field(min_length=1)]
    required_citations: tuple[Citation, ...]
    expected_proposed_action: ProposedAction
    expected_cedar_verdict: Verdict
    verdict_provenance: Literal["provisional-L00"]
    verdict_basis: VerdictBasis
    expected_delta: MoneyStr | None
    expected_delta_currency: CurrencyCode | None
    expected_delta_days: StrictInt | None
    expected_fx_snapshot_id: str | None
    #: Documents filed with the break that are not decoys, sorted.
    evidence_doc_ids: tuple[DocId, ...]
    decoy_doc_ids: tuple[DocId, ...]
    prompt_injection_doc_ids: tuple[DocId, ...]

    @model_validator(mode="after")
    def _rules(self) -> GoldenRecordV1:
        problems: list[str] = []
        if self.category is not SUBTYPE_CATEGORY[self.subtype]:
            problems.append(f"{self.subtype} is a {SUBTYPE_CATEGORY[self.subtype]}")
        if self.key_kind is not SUBTYPE_KEY_KIND[self.subtype]:
            problems.append(f"{self.subtype} has {SUBTYPE_KEY_KIND[self.subtype]} keys")
        if not self.break_key.startswith(f"{self.key_kind}:"):
            problems.append("break_key does not start with key_kind")
        unexplained = self.category is BreakCategory.UNEXPLAINED_BREAK
        if unexplained == bool(self.required_citations):
            problems.append("citations are required, except for UNEXPLAINED_BREAK, which has none")
        cited = {citation.doc_id for citation in self.required_citations}
        if cited - set(self.evidence_doc_ids):
            problems.append("a citation points outside evidence_doc_ids")
        if set(self.evidence_doc_ids) & set(self.decoy_doc_ids):
            problems.append("a decoy is listed as evidence")
        if set(self.prompt_injection_doc_ids) - {*self.evidence_doc_ids, *self.decoy_doc_ids}:
            problems.append("a prompt-injection document is not filed with the break")
        if (self.expected_delta is None) != (self.expected_delta_currency is None):
            problems.append("expected_delta and expected_delta_currency go together")
        if problems:
            raise ValueError("; ".join(problems))
        return self
