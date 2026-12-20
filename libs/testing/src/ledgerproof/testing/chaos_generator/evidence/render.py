"""``render`` one document, or ``render_all`` of them in worker processes.

Every file is a pure function of its spec, so the result does not depend on the number of
workers or on the order they finish in (``test_chaos_determinism_workers_1_vs_4``).
"""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Final

from ledgerproof.core.hashing import sha256_hex
from ledgerproof.testing.chaos_generator.evidence.eml import render_eml
from ledgerproof.testing.chaos_generator.evidence.pdf_scanned import render_scanned_pdf
from ledgerproof.testing.chaos_generator.evidence.pdf_text import render_text_pdf
from ledgerproof.testing.chaos_generator.evidence.spec import (
    DocFormat,
    DocSpec,
    DocumentRecord,
    document_record,
)

_CHUNK: Final = 8
_RENDERERS: Final = {
    DocFormat.PDF_TEXT: render_text_pdf,
    DocFormat.PDF_SCANNED: render_scanned_pdf,
    DocFormat.EML: render_eml,
}


def render(spec: DocSpec, root: Path) -> DocumentRecord:
    """Write ``spec`` to ``root / spec.relpath`` and describe it."""
    path = root / spec.relpath
    _RENDERERS[spec.format](spec, path)
    return document_record(spec, sha256_hex(path.read_bytes()))


def render_all(
    specs: Sequence[DocSpec], root: Path, workers: int = 1
) -> tuple[DocumentRecord, ...]:
    """Every document under ``root / "evidence"``, described in ``doc_id`` order."""
    (root / "evidence").mkdir(parents=True, exist_ok=True)
    if workers <= 1 or len(specs) <= 1:
        records = [render(spec, root) for spec in specs]
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            records = list(pool.map(render, specs, itertools.repeat(root), chunksize=_CHUNK))
    return tuple(sorted(records, key=lambda record: record.doc_id))
