"""Inert text previews of synthetic evidence (evidence.v1 section 3).

Callers verify the file's bytes against the manifest sha256 before calling in here. Text
PDFs are rebuilt on the 60-line grid from glyph positions; e-mails yield their decoded
text/plain part only (never the HTML part); scanned PDFs get no preview, because L00 has no
OCR. The result is plain strings: the API never interprets document content.
"""

from __future__ import annotations

import email.policy
import math
from collections.abc import Callable, Sequence
from decimal import ROUND_HALF_EVEN, Decimal
from email.parser import BytesParser
from io import BytesIO
from typing import Final

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from ledgerproof.api.errors import ArtifactMalformedError
from ledgerproof.api.models.documents import DocumentDetail, DocumentPreview, FactCheck

GRID_TOP: Final = Decimal(782)
GRID_LEADING: Final = Decimal(12)
GRID_LEFT: Final = Decimal(60)
GRID_COL: Final = Decimal(6)
GRID_LINES: Final = 60
MAX_PAGES: Final = 8
EMAIL_HEADERS: Final = ("From", "To", "Subject", "Date", "Message-ID")
SCANNED_REASON: Final = (
    "Scanned (image-only) PDF: it has no text layer, and OCR is not available in L00."
)

Visitor = Callable[[object, object, object, object, object], None]


def _visitor(grid: list[str]) -> Visitor:
    def visit(text: object, _cm: object, tm: object, _font: object, _size: object) -> None:
        if not isinstance(text, str) or not text.strip("\n"):
            return
        if not isinstance(tm, Sequence) or len(tm) < 6:  # noqa: PLR2004 (a PDF text matrix)
            return
        # Glyph coordinates, not money: taken exactly via their text form, never as float.
        x = Decimal(str(tm[4]))
        y = Decimal(str(tm[5]))
        line = math.floor((GRID_TOP - y) / GRID_LEADING) + 1
        col = int(((x - GRID_LEFT) / GRID_COL).to_integral_value(rounding=ROUND_HALF_EVEN))
        if 1 <= line <= GRID_LINES and col >= 0:
            current = grid[line - 1].ljust(col)
            chunk = text.rstrip("\n")
            grid[line - 1] = (current[:col] + chunk + current[col + len(chunk) :]).rstrip()

    return visit


def pdf_pages(data: bytes) -> list[list[str]]:
    try:
        reader = PdfReader(BytesIO(data))
        if len(reader.pages) > MAX_PAGES:
            msg = f"PDF has {len(reader.pages)} pages; evidence.v1 documents have at most 4"
            raise ArtifactMalformedError(msg)
        pages: list[list[str]] = []
        for page in reader.pages:
            grid = [""] * GRID_LINES
            page.extract_text(visitor_text=_visitor(grid))
            pages.append(grid)
    except PyPdfError as exc:
        msg = "PDF evidence could not be read"
        raise ArtifactMalformedError(msg, str(exc)) from exc
    return pages


def eml_pages(data: bytes) -> tuple[list[list[str]], dict[str, str]]:
    message = BytesParser(policy=email.policy.default).parsebytes(data)
    body = message.get_body(preferencelist=("plain",))
    text = str(body.get_content()) if body is not None else ""
    lines = [line.removesuffix("\r") for line in text.split("\n")]  # CRLF -> lines
    headers = {name: str(message[name]) for name in EMAIL_HEADERS if message[name] is not None}
    return [lines], headers


def fact_check(doc: DocumentDetail, pages: Sequence[Sequence[str]]) -> tuple[FactCheck, ...]:
    """Each fact's text must be the whole line at its locator (evidence.v1 section 3)."""
    checks: list[FactCheck] = []
    for fact in doc.facts:
        loc = fact.locator
        found: str | None = None
        if 1 <= loc.page <= len(pages) and 1 <= loc.line <= len(pages[loc.page - 1]):
            found = pages[loc.page - 1][loc.line - 1].strip()
        checks.append(
            FactCheck(
                fact_id=fact.fact_id,
                page=loc.page,
                line=loc.line,
                expected=fact.text_span,
                found=found,
                matches=found == fact.text_span,
            )
        )
    return tuple(checks)


def preview(doc: DocumentDetail, data: bytes) -> DocumentPreview:
    """``data`` must already match ``doc.sha256``."""
    if doc.format == "pdf_scanned":
        return DocumentPreview(
            available=False,
            reason=SCANNED_REASON,
            untrusted=True,
            headers={},
            pages=(),
            fact_check=(),
            sha256_verified=True,
        )
    headers: dict[str, str] = {}
    if doc.format == "eml":
        pages, headers = eml_pages(data)
    else:
        pages = pdf_pages(data)
    return DocumentPreview(
        available=True,
        reason=None,
        untrusted=True,
        headers=headers,
        pages=tuple(tuple(page) for page in pages),
        fact_check=fact_check(doc, pages),
        sha256_verified=True,
    )
