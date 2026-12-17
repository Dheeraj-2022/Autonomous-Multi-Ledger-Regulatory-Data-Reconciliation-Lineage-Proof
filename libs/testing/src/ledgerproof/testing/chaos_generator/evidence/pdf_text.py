"""Text-layer PDFs with reportlab (``invariant=1``: no wall-clock date, fixed document id).

Each non-blank line is one ``drawString`` at its cell's baseline in Courier 10 pt. A
``white_text`` payload is drawn in white: invisible on paper, present in the text layer.
"""

from __future__ import annotations

import io
from pathlib import Path

from reportlab.pdfgen.canvas import Canvas

from ledgerproof.testing.chaos_generator.evidence.spec import (
    BASELINE_RISE,
    FONT_SIZE,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    DocSpec,
    cell_box,
)

_FONT = "Courier"


def render_text_pdf(spec: DocSpec, path: Path) -> None:
    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=(PAGE_WIDTH, PAGE_HEIGHT), invariant=1, pageCompression=0)
    canvas.setTitle(f"{spec.subject} ({spec.doc_id})")
    canvas.setAuthor(spec.sender)
    canvas.setCreator("ledgerproof chaos generator")
    white = spec.white_line
    for number, lines in enumerate(spec.pages, 1):
        canvas.setFont(_FONT, FONT_SIZE)
        for index, text in enumerate(lines, 1):
            if not text:
                continue
            canvas.setFillGray(1 if white == (number, index) else 0)
            x0, y0, _, _ = cell_box(index, 0, len(text))
            canvas.drawString(x0, y0 + BASELINE_RISE, text)
        canvas.showPage()
    canvas.save()
    path.write_bytes(buffer.getvalue())
