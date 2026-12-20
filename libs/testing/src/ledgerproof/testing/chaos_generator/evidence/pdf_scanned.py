"""Scanned-image PDFs: Pillow rasters, one image per page, no text layer (amendment A5).

Each page is drawn at 2 px per point (144 DPI) with every glyph on its character cell, so
the cell boxes of the text layout stay exact. It is then blurred and speckled from the
spec's ``doc_seed``. There is no rotation: it would move glyphs off their boxes.

Pillow writes the PDF itself. reportlab adds a ``/Font`` resource to every page, even a page
with only an image, and A5 forbids any font in a scan.
"""

from __future__ import annotations

import functools
import io
import random
from datetime import UTC, datetime, time
from pathlib import Path
from typing import Final

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from ledgerproof.testing.chaos_generator.evidence.spec import (
    BASELINE_RISE,
    CHAR_WIDTH,
    FONT_SIZE,
    LEADING,
    MARGIN,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    PX_PER_PT,
    TOP,
    DocSpec,
)

_SIZE: Final = (PAGE_WIDTH * PX_PER_PT, PAGE_HEIGHT * PX_PER_PT)
_CELL: Final = (CHAR_WIDTH * PX_PER_PT, LEADING * PX_PER_PT)
_PAPER: Final = 255
_INK: Final = 0
_BLUR_PX: Final = 1
_SPECKLES: Final = 1500
_DPI: Final = 72 * PX_PER_PT


@functools.cache
def _glyph(char: str) -> Image.Image:
    """``char`` centred on one character cell, baseline ``BASELINE_RISE`` above its bottom."""
    font = ImageFont.load_default(size=FONT_SIZE * PX_PER_PT)
    tile = Image.new("L", _CELL, _PAPER)
    anchor = (_CELL[0] // 2, _CELL[1] - BASELINE_RISE * PX_PER_PT)
    ImageDraw.Draw(tile).text(anchor, char, fill=_INK, font=font, anchor="ms")
    return tile


def raster(lines: tuple[str, ...], rng: random.Random) -> Image.Image:
    page = Image.new("L", _SIZE, _PAPER)
    for index, text in enumerate(lines, 1):
        top = (PAGE_HEIGHT - (TOP - LEADING * (index - 1))) * PX_PER_PT
        for column, char in enumerate(text):
            if char != " ":
                left = (MARGIN + CHAR_WIDTH * column) * PX_PER_PT
                page.paste(_glyph(char), (left, top))
    page = page.filter(ImageFilter.GaussianBlur(_BLUR_PX))
    draw = ImageDraw.Draw(page)
    for _ in range(_SPECKLES):
        spot = (rng.randrange(_SIZE[0]), rng.randrange(_SIZE[1]))
        draw.point(spot, fill=rng.randrange(40, 200))
    return page


def render_scanned_pdf(spec: DocSpec, path: Path) -> None:
    rng = random.Random(spec.doc_seed)  # noqa: S311 -- deterministic test data, not crypto
    first, *rest = [raster(lines, rng) for lines in spec.pages]
    issued = datetime.combine(
        spec.issued_on, time(0), UTC
    ).utctimetuple()  # Pillow wants struct_time
    buffer = io.BytesIO()
    first.save(
        buffer,
        "PDF",
        save_all=True,
        append_images=rest,
        resolution=_DPI,
        title=f"{spec.subject} ({spec.doc_id})",
        # Pillow stamps the wall clock unless told otherwise: use the document's own date.
        creationDate=issued,
        modDate=issued,
    )
    path.write_bytes(buffer.getvalue())
