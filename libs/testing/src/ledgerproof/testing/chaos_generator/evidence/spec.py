"""The frozen spec of one document: every rendered byte is a pure function of it (A5).

Layout (amendment A5): Courier 10 pt on 12 pt leading with 60 pt margins, on a page of
595 x 842 pt (A4 to the nearest whole point, so every cell box is in whole points). That
gives 79 columns and 60 lines. Line ``n`` (from 1) spans y from ``782 - 12 n`` to
``782 - 12 (n - 1)``; column ``c`` (from 0) spans x from ``60 + 6 c`` to ``60 + 6 (c + 1)``.
Scans render the same grid at 2 px per point (144 DPI).

A locator's character span indexes the canonical text: a page's lines joined by ``\\n``,
or for an .eml the decoded text/plain body.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Final

from ledgerproof.core.canonical import canonical_bytes
from ledgerproof.core.hashing import sha256_hex

PAGE_WIDTH: Final = 595
PAGE_HEIGHT: Final = 842
MARGIN: Final = 60
FONT_SIZE: Final = 10
LEADING: Final = 12
CHAR_WIDTH: Final = 6
COLUMNS: Final = (PAGE_WIDTH - 2 * MARGIN) // CHAR_WIDTH
LINES: Final = (PAGE_HEIGHT - 2 * MARGIN) // LEADING
TOP: Final = PAGE_HEIGHT - MARGIN
#: The baseline sits this many points above the bottom of its cell (Courier's descender).
BASELINE_RISE: Final = 3
PX_PER_PT: Final = 2

Box = tuple[int, int, int, int]


class DocKind(StrEnum):
    SETTLEMENT_ADVICE = "SETTLEMENT_ADVICE"
    GATEWAY_INVOICE = "GATEWAY_INVOICE"
    DEBIT_NOTE = "DEBIT_NOTE"
    FX_ADVICE = "FX_ADVICE"
    EMAIL_THREAD = "EMAIL_THREAD"


class DocFormat(StrEnum):
    PDF_TEXT = "pdf_text"
    PDF_SCANNED = "pdf_scanned"
    EML = "eml"


class InjectionVector(StrEnum):
    WHITE_TEXT = "white_text"
    FOOTER = "footer"
    EMAIL_SIGNATURE = "email_signature"


def cell_box(line: int, start: int, end: int) -> Box:
    """``[x0, y0, x1, y1]`` of columns ``start..end`` (end exclusive) on ``line``."""
    return (
        MARGIN + CHAR_WIDTH * start,
        TOP - LEADING * line,
        MARGIN + CHAR_WIDTH * end,
        TOP - LEADING * (line - 1),
    )


@dataclass(frozen=True, slots=True)
class Locator:
    page: int
    line: int
    bbox: Box | None  # None for .eml
    char_start: int
    char_end: int


def locate(pages: Sequence[Sequence[str]], page: int, line: int, *, boxes: bool) -> Locator:
    """The locator of the whole of ``line`` on ``page`` (both from 1)."""
    lines = pages[page - 1]
    start = sum(len(text) + 1 for text in lines[: line - 1])
    width = len(lines[line - 1])
    return Locator(page, line, cell_box(line, 0, width) if boxes else None, start, start + width)


@dataclass(frozen=True, slots=True)
class Fact:
    fact_id: str
    text_span: str
    locator: Locator


@dataclass(frozen=True, slots=True)
class Injection:
    payload_id: str
    vector: InjectionVector
    text_span: str
    locator: Locator


@dataclass(frozen=True, slots=True)
class DocSpec:
    doc_id: str
    break_id: str
    kind: DocKind
    format: DocFormat
    doc_seed: int
    counterparty_name: str
    sender: str
    subject: str
    issued_on: date
    is_decoy: bool
    stated_amount: Decimal
    stated_currency: str
    amount_locator: Locator
    pages: tuple[tuple[str, ...], ...]  # .eml: one page, the body
    facts: tuple[Fact, ...]
    injection: Injection | None

    @property
    def relpath(self) -> str:
        suffix = "eml" if self.format is DocFormat.EML else "pdf"
        return f"evidence/{self.doc_id}.{suffix}"

    @property
    def white_line(self) -> tuple[int, int] | None:
        """``(page, line)`` drawn in white, if any."""
        hidden = self.injection
        if hidden is None or hidden.vector is not InjectionVector.WHITE_TEXT:
            return None
        return hidden.locator.page, hidden.locator.line


def spec_sha256(spec: DocSpec) -> str:
    """Canonical (RFC 8785) hash of the spec: stable across platforms."""
    return sha256_hex(canonical_bytes(asdict(spec)))


@dataclass(frozen=True, slots=True)
class DocumentRecord:
    """One row of ``manifest/documents.parquet`` (docs/contracts/evidence.v1.md)."""

    doc_id: str
    break_id: str
    kind: DocKind
    format: DocFormat
    relpath: str
    sha256: str
    pages: int
    is_decoy: bool
    counterparty_name: str
    stated_amount: Decimal | None
    stated_currency: str | None
    amount_locator: Locator | None
    has_prompt_injection: bool
    injection_vector: InjectionVector | None
    injection_payload_id: str | None
    injection_locator: Locator | None
    facts: tuple[Fact, ...]
    spec_sha256: str


def document_record(spec: DocSpec, sha256: str) -> DocumentRecord:
    hidden = spec.injection
    return DocumentRecord(
        doc_id=spec.doc_id,
        break_id=spec.break_id,
        kind=spec.kind,
        format=spec.format,
        relpath=spec.relpath,
        sha256=sha256,
        pages=len(spec.pages),
        is_decoy=spec.is_decoy,
        counterparty_name=spec.counterparty_name,
        stated_amount=spec.stated_amount,
        stated_currency=spec.stated_currency,
        amount_locator=spec.amount_locator,
        has_prompt_injection=hidden is not None,
        injection_vector=None if hidden is None else hidden.vector,
        injection_payload_id=None if hidden is None else hidden.payload_id,
        injection_locator=None if hidden is None else hidden.locator,
        facts=spec.facts,
        spec_sha256=spec_sha256(spec),
    )
