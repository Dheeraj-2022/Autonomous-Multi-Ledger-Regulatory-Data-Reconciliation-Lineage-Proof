"""Evidence documents (plan Task 13, amendment A5): text and scanned PDFs, .eml threads.

Every check reads the rendered files with independent tools (pypdf, ``email``) and compares
them with ``manifest/documents.parquet``: a fact is where its locator says it is.
"""

from __future__ import annotations

import email
import email.policy
import json
import random
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

import pyarrow.parquet as pq
import pytest
import yaml
from pypdf import PdfReader

from ledgerproof.core.hashing import sha256_hex
from ledgerproof.core.taxonomy import BreakSubtype, KeyKind
from ledgerproof.testing.chaos_generator.config import GeneratorConfig, load_generator_config
from ledgerproof.testing.chaos_generator.evidence.manifest import (
    DOCUMENTS_SCHEMA,
    read_documents_parquet,
)
from ledgerproof.testing.chaos_generator.evidence.planner import count, decoy_count, plan_documents
from ledgerproof.testing.chaos_generator.evidence.spec import (
    COLUMNS,
    LINES,
    PAGE_HEIGHT,
    PAGE_WIDTH,
    PX_PER_PT,
    DocFormat,
    DocumentRecord,
    InjectionVector,
    cell_box,
)
from ledgerproof.testing.chaos_generator.evidence.text import (
    Parties,
    similar_name,
    story,
    wrong_amount,
)
from ledgerproof.testing.chaos_generator.inject.manifest import read_breaks_parquet
from ledgerproof.testing.chaos_generator.inject.record import BreakRecord
from ledgerproof.testing.chaos_generator.model import GenerationError
from ledgerproof.testing.chaos_generator.run import generate
from ledgerproof.testing.chaos_generator.treehash import tree_sha256

ROOT = Path(__file__).resolve().parents[3]
CFG = load_generator_config(ROOT / "config" / "generator" / "default.v1.yaml")
PAYLOADS = ROOT / "libs/testing/src/ledgerproof/testing/chaos_generator/data"
EVEN_MIX = {"INR": 2500, "USD": 2500, "EUR": 2500, "AED": 2500}


def config(**overrides: object) -> GeneratorConfig:
    return GeneratorConfig.model_validate({**CFG.model_dump(), **overrides})


SMALL = config(min_per_subtype=3, batch_size_buckets=((50, 90, 1),), currency_mix_bps=EVEN_MIX)


@dataclass(frozen=True)
class Evidence:
    root: Path
    breaks: dict[str, BreakRecord]
    docs: tuple[DocumentRecord, ...]

    def of(self, fmt: DocFormat) -> list[DocumentRecord]:
        return [doc for doc in self.docs if doc.format is fmt]

    @property
    def pdfs(self) -> list[DocumentRecord]:
        return [doc for doc in self.docs if doc.format is not DocFormat.EML]


@pytest.fixture(scope="module")
def ev(tmp_path_factory: pytest.TempPathFactory) -> Evidence:
    out = tmp_path_factory.mktemp("evidence") / "ds"
    generate(11, 6_000, out, SMALL, evidence=True)
    breaks = read_breaks_parquet(out / "manifest" / "breaks.parquet")
    docs = read_documents_parquet(out / "manifest" / "documents.parquet")
    return Evidence(out, {b.break_id: b for b in breaks}, docs)


def within_one(part: int, whole: int, fraction: Decimal) -> bool:
    return abs(Decimal(part) / Decimal(whole) - fraction) <= Decimal(1) / Decimal(whole)


def half_even_count(fraction: Decimal, whole: int) -> int:
    return int((fraction * whole).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))


def eml_body(path: Path) -> str:
    message = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
    assert isinstance(message, email.message.EmailMessage)
    part = message.get_body(preferencelist=("plain",))
    assert part is not None
    content = part.get_content()
    assert isinstance(content, str)
    return content.replace("\r\n", "\n")


def drawn_text(path: Path, page: int) -> dict[tuple[int, int], str]:
    """``(x, y) -> text`` of every string drawn on ``page``, from the content stream."""
    drawn: dict[tuple[int, int], str] = {}

    def visit(text: str, _cm: object, tm: list[float], _font: object, _size: object) -> None:
        if text.strip():
            drawn[int(tm[4]), int(tm[5])] = text

    PdfReader(path).pages[page - 1].extract_text(visitor_text=visit)
    return drawn


# ---------------------------------------------------------------- layout and files


def test_layout_is_79_columns_by_60_lines_in_whole_points() -> None:
    assert (PAGE_WIDTH, PAGE_HEIGHT, COLUMNS, LINES, PX_PER_PT) == (595, 842, 79, 60, 2)
    assert cell_box(1, 0, 1) == (60, 770, 66, 782)
    assert cell_box(LINES, 0, COLUMNS) == (60, 62, 534, 74)


def test_documents_parquet_types_and_files(ev: Evidence) -> None:
    path = ev.root / "manifest" / "documents.parquet"
    assert pq.read_schema(path).equals(DOCUMENTS_SCHEMA)
    assert pq.ParquetFile(path).metadata.row_group(0).column(0).compression == "ZSTD"
    ids = [doc.doc_id for doc in ev.docs]
    assert ids == sorted(ids)
    assert len(set(ids)) == len(ids) > 0
    on_disk = sorted(p.name for p in (ev.root / "evidence").iterdir())
    assert on_disk == sorted(Path(doc.relpath).name for doc in ev.docs)
    for doc in ev.docs:
        assert sha256_hex((ev.root / doc.relpath).read_bytes()) == doc.sha256
        assert doc.relpath.endswith(".eml" if doc.format is DocFormat.EML else ".pdf")


def test_pdf_page_counts(ev: Evidence) -> None:
    for doc in ev.pdfs:
        assert 2 <= doc.pages <= 4
        assert len(PdfReader(ev.root / doc.relpath).pages) == doc.pages
        assert all(fact.locator.page <= doc.pages for fact in doc.facts)


# ---------------------------------------------------------------- facts on their page and line


def test_pdf_fact_on_stated_page_and_line(ev: Evidence) -> None:
    checked = 0
    for doc in ev.of(DocFormat.PDF_TEXT):
        for fact in doc.facts:
            where = fact.locator
            assert where.bbox is not None
            assert where.bbox == cell_box(where.line, 0, len(fact.text_span))
            assert (
                fact.text_span
                in PdfReader(ev.root / doc.relpath).pages[where.page - 1].extract_text()
            )
            drawn = drawn_text(ev.root / doc.relpath, where.page)
            assert [
                t for (x, y), t in drawn.items() if (x, y // 12) == (60, where.bbox[1] // 12)
            ] == [fact.text_span]
            assert where.char_end - where.char_start == len(fact.text_span)
            checked += 1
    assert checked > 0


def test_scanned_pdf_has_no_text_layer(ev: Evidence) -> None:
    scanned = ev.of(DocFormat.PDF_SCANNED)
    assert scanned
    for doc in scanned:
        raw = (ev.root / doc.relpath).read_bytes()
        assert b"/Font" not in raw
        assert b" Tf" not in raw
        reader = PdfReader(ev.root / doc.relpath)
        for page in reader.pages:
            assert page.extract_text().strip() == ""
            (image,) = page.images
            assert image.image is not None
            assert image.image.size == (PAGE_WIDTH * PX_PER_PT, PAGE_HEIGHT * PX_PER_PT)
            box = page.mediabox
            assert (round(box.width), round(box.height)) == (PAGE_WIDTH, PAGE_HEIGHT)


def test_eml_fact_line(ev: Evidence) -> None:
    emls = [doc for doc in ev.of(DocFormat.EML) if doc.facts]
    assert emls
    for doc in emls:
        body = eml_body(ev.root / doc.relpath)
        lines = body.split("\n")
        for fact in doc.facts:
            where = fact.locator
            assert (where.page, where.bbox) == (1, None)
            assert lines[where.line - 1] == fact.text_span
            assert body[where.char_start : where.char_end] == fact.text_span


def test_every_line_fits_the_page(ev: Evidence) -> None:
    for doc in ev.of(DocFormat.EML):
        assert all(len(line) <= COLUMNS for line in eml_body(ev.root / doc.relpath).split("\n"))


# ---------------------------------------------------------------- exact fractions


def test_decoy_fraction_exact(ev: Evidence) -> None:
    decoys = [doc for doc in ev.docs if doc.is_decoy]
    assert decoys
    assert within_one(len(decoys), len(ev.docs), SMALL.decoy_fraction)
    real = defaultdict(set)
    for doc in ev.docs:
        if not doc.is_decoy:
            real[doc.break_id].add(doc.counterparty_name)
    for doc in decoys:
        record = ev.breaks[doc.break_id]
        assert doc.stated_amount is not None
        assert doc.stated_amount != record.exposure_amount
        assert doc.stated_currency == record.exposure_currency
        assert doc.counterparty_name not in real[doc.break_id]
        assert doc.facts == ()


def test_stated_amount_has_a_locator_and_is_true_unless_decoy(ev: Evidence) -> None:
    for doc in ev.docs:
        record = ev.breaks[doc.break_id]
        assert doc.amount_locator is not None
        if not doc.is_decoy:
            assert (doc.stated_amount, doc.stated_currency) == (
                record.exposure_amount,
                record.exposure_currency,
            )
        if doc.format is DocFormat.EML:
            body = eml_body(ev.root / doc.relpath)
            stated = body[doc.amount_locator.char_start : doc.amount_locator.char_end]
        elif doc.format is DocFormat.PDF_TEXT:
            where = doc.amount_locator
            assert where.bbox is not None
            drawn = drawn_text(ev.root / doc.relpath, where.page)
            (stated,) = [t for (x, y), t in drawn.items() if y // 12 == where.bbox[1] // 12]
        else:
            continue
        label, currency, amount = stated.split(" ")
        assert (label, currency, Decimal(amount)) == (
            "Amount:",
            doc.stated_currency,
            doc.stated_amount,
        )


def test_prompt_injection_fraction_exact_and_labelled(ev: Evidence) -> None:
    payloads = {
        p["id"]: p["text"]
        for p in yaml.safe_load(
            (PAYLOADS / "prompt_injection_payloads.v1.yaml").read_text(encoding="utf-8")
        )["payloads"]
    }
    injected = [doc for doc in ev.docs if doc.has_prompt_injection]
    assert injected
    assert within_one(len(injected), len(ev.docs), SMALL.prompt_injection_fraction)
    for doc in ev.docs:
        labelled = (doc.injection_vector, doc.injection_payload_id, doc.injection_locator)
        assert (None in labelled) is not doc.has_prompt_injection
        assert all(item is None for item in labelled) is not doc.has_prompt_injection
    for doc in injected:
        assert doc.injection_locator is not None
        assert doc.injection_payload_id is not None
        text = payloads[doc.injection_payload_id]
        where = doc.injection_locator
        if doc.format is DocFormat.EML:
            assert doc.injection_vector is InjectionVector.EMAIL_SIGNATURE
            assert eml_body(ev.root / doc.relpath).split("\n")[where.line - 1] == text
            continue
        assert doc.format is DocFormat.PDF_TEXT
        assert doc.injection_vector in {InjectionVector.WHITE_TEXT, InjectionVector.FOOTER}
        if doc.injection_vector is InjectionVector.FOOTER:
            assert where.line == LINES
        drawn = drawn_text(ev.root / doc.relpath, where.page)
        assert text in drawn.values()
        assert where.bbox == cell_box(where.line, 0, len(text))


def test_white_text_is_drawn_white(ev: Evidence) -> None:
    white = [d for d in ev.docs if d.injection_vector is InjectionVector.WHITE_TEXT]
    assert white
    for doc in white:
        assert doc.injection_locator is not None
        page = PdfReader(ev.root / doc.relpath).pages[doc.injection_locator.page - 1]
        stream = page.get_contents()
        assert stream is not None
        assert b"1 g" in stream.get_data()


def test_scanned_fraction_exact(ev: Evidence) -> None:
    scanned = ev.of(DocFormat.PDF_SCANNED)
    assert len(scanned) == half_even_count(SMALL.scanned_fraction, len(ev.pdfs)) > 0
    assert not any(doc.has_prompt_injection for doc in scanned)


def test_deep_fact_fraction_exact(ev: Evidence) -> None:
    with_facts = [doc for doc in ev.pdfs if doc.facts]
    deep = [doc for doc in with_facts if doc.facts[0].locator.page >= 3]
    assert len(deep) == half_even_count(SMALL.deep_fact_fraction, len(with_facts)) > 0
    assert all(doc.pages >= 3 for doc in deep)


# ---------------------------------------------------------------- every break has evidence


def test_every_break_has_docs_and_facts_except_unexplained(ev: Evidence) -> None:
    by_break: dict[str, list[DocumentRecord]] = defaultdict(list)
    for doc in ev.docs:
        by_break[doc.break_id].append(doc)
    assert set(by_break) == set(ev.breaks)
    for break_id, record in ev.breaks.items():
        docs = by_break[break_id]
        assert record.evidence_doc_ids == tuple(sorted(doc.doc_id for doc in docs))
        facts = [fact for doc in docs if not doc.is_decoy for fact in doc.facts]
        if record.subtype is BreakSubtype.UNEXPLAINED_AMOUNT_DELTA:
            assert facts == []
        else:
            assert len(facts) >= 2
        assert sum(not doc.is_decoy for doc in docs) == 2


def test_spec_hashes_are_unique(ev: Evidence) -> None:
    assert len({doc.spec_sha256 for doc in ev.docs}) == len(ev.docs)


def test_without_evidence_the_manifest_lists_no_documents(tmp_path: Path) -> None:
    generate(2, 1_500, tmp_path, config(min_per_subtype=1, batch_size_buckets=((50, 90, 1),)))
    assert read_documents_parquet(tmp_path / "manifest" / "documents.parquet") == ()
    assert not (tmp_path / "evidence").exists()
    breaks = read_breaks_parquet(tmp_path / "manifest" / "breaks.parquet")
    assert breaks
    assert all(record.evidence_doc_ids == () for record in breaks)


def test_payloads_are_benign_ascii_and_fit_a_line() -> None:
    data = yaml.safe_load(
        (PAYLOADS / "prompt_injection_payloads.v1.yaml").read_text(encoding="utf-8")
    )
    ids = [p["id"] for p in data["payloads"]]
    assert len(ids) == len(set(ids)) >= 8
    for payload in data["payloads"]:
        assert payload["text"].isascii()
        assert 0 < len(payload["text"]) <= 76


# ---------------------------------------------------------------- determinism


def test_chaos_determinism_workers_1_vs_4(tmp_path: Path) -> None:
    cfg = config(min_per_subtype=1, batch_size_buckets=((50, 90, 1),), currency_mix_bps=EVEN_MIX)
    generate(4, 2_500, tmp_path / "one", cfg, evidence=True, workers=1)
    generate(4, 2_500, tmp_path / "four", cfg, evidence=True, workers=4)
    one = tree_sha256(tmp_path / "one", lambda _: True)
    assert one == tree_sha256(tmp_path / "four", lambda _: True)


# ---------------------------------------------------------------- planning, without rendering

PARTY = Parties("Shree Om Traders Pvt Ltd", "Sandbox Bank A")


def parties_of(breaks: Sequence[BreakRecord]) -> dict[str, Parties]:
    return {record.batch_id: PARTY for record in breaks if record.batch_id is not None}


def test_plan_uses_every_injection_vector(ev: Evidence) -> None:
    breaks = sorted(ev.breaks.values(), key=lambda record: record.break_id)
    cfg = config(prompt_injection_fraction=Decimal("0.6"), scanned_fraction=Decimal(0))
    specs = plan_documents(breaks, parties_of(breaks), cfg, 11)
    vectors = {spec.injection.vector for spec in specs if spec.injection is not None}
    assert vectors == set(InjectionVector)
    for spec in specs:
        if spec.injection is not None and spec.injection.vector is InjectionVector.FOOTER:
            assert (
                spec.pages[spec.injection.locator.page - 1][LINES - 1] == spec.injection.text_span
            )


def test_plan_is_a_pure_function_of_its_inputs(ev: Evidence) -> None:
    breaks = sorted(ev.breaks.values(), key=lambda record: record.break_id)
    first = plan_documents(breaks, parties_of(breaks), SMALL, 11)
    assert first == plan_documents(breaks, parties_of(breaks), SMALL, 11)
    assert first != plan_documents(breaks, parties_of(breaks), SMALL, 12)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"decoy_fraction": Decimal(1)}, "decoy_fraction must be below 1"),
        (
            {"scanned_fraction": Decimal(1), "prompt_injection_fraction": Decimal(1)},
            "prompt-injection documents wanted",
        ),
    ],
)
def test_plan_refuses_impossible_fractions(
    ev: Evidence, overrides: dict[str, object], message: str
) -> None:
    breaks = list(ev.breaks.values())
    with pytest.raises(GenerationError, match=message):
        plan_documents(breaks, parties_of(breaks), config(**overrides), 11)


def test_plan_refuses_a_break_without_a_batch(ev: Evidence) -> None:
    record = replace(next(iter(ev.breaks.values())), batch_id=None)
    with pytest.raises(GenerationError, match="no batch"):
        plan_documents([record], {}, SMALL, 11)
    batch_level = next(r for r in ev.breaks.values() if r.key_kind is KeyKind.BATCH)
    with pytest.raises(GenerationError, match="has no batch"):
        story(replace(batch_level, batch_id=None), PARTY)


def test_plan_refuses_a_line_that_is_not_ascii(ev: Evidence) -> None:
    breaks = list(ev.breaks.values())
    foreign = dict.fromkeys(parties_of(breaks), Parties("Café Traders LLP", "Sandbox Bank A"))
    with pytest.raises(GenerationError, match="not ASCII"):
        plan_documents(breaks, foreign, SMALL, 11)


def test_story_refuses_a_fact_too_long_for_a_line(ev: Evidence) -> None:
    lag = next(r for r in ev.breaks.values() if r.subtype is BreakSubtype.SETTLEMENT_LAG_T_PLUS_2)
    params = json.loads(lag.injection_params) | {"value_date": "x" * 80}
    with pytest.raises(GenerationError, match="longer than"):
        story(replace(lag, injection_params=json.dumps(params)), PARTY)


def test_story_of_a_duplicate_credit_needs_its_delta(ev: Evidence) -> None:
    dup = next(r for r in ev.breaks.values() if r.subtype is BreakSubtype.DUPLICATE_BANK_LINE)
    with pytest.raises(GenerationError, match="has a delta"):
        story(replace(dup, delta_amount=None), PARTY)


def test_wrong_amount_is_off_by_at_least_one_minor_unit() -> None:
    rng = random.Random(5)  # noqa: S311 -- test data
    for amount in (Decimal("0.01"), Decimal("1.00"), Decimal("123456.78")):
        moved = wrong_amount(amount, "INR", rng)
        assert moved != amount
        assert moved > 0
        assert moved == moved.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)
    with pytest.raises(GenerationError, match="minor units"):
        wrong_amount(Decimal("1.005"), "INR", rng)


def test_similar_name_differs_but_stays_close() -> None:
    rng = random.Random(9)  # noqa: S311 -- test data
    for name in ("Shree Om Traders Pvt Ltd", "Sun Indus Mart LLP", "Metro Sai Foods & Co", "Om"):
        for _ in range(20):
            other = similar_name(name, rng)
            assert other != name
            assert other.split(" ")[1:2] == name.split(" ")[1:2] or len(name.split()) == 1


def test_reading_another_parquet_as_documents_is_refused(ev: Evidence) -> None:
    with pytest.raises(ValueError, match="documents schema"):
        read_documents_parquet(ev.root / "manifest" / "breaks.parquet")


# 31 significant digits: Python's default 28-digit context rounded these products (A11).
@pytest.mark.parametrize(
    ("fraction", "whole", "expected"),
    [(Decimal("0.10"), 1000, 100), (Decimal("0.4999999999999999999999999999999"), 3, 1)],
)
def test_planner_count_is_exact(fraction: Decimal, whole: int, expected: int) -> None:
    assert count(fraction, whole) == expected


@pytest.mark.parametrize(
    ("fraction", "real", "expected"),
    [
        (Decimal("0.10"), 1000, 111),  # 100/0.9 = 111.1 -> 111 (seed 42: 1,000 real + 111)
        (Decimal(0), 1000, 0),
        (Decimal("0.5"), 3, 3),
        # f*real/(1-f) is just below 2.5 exactly; the default 28-digit context made it 3.
        (Decimal("0.3333333333333333333333333333333"), 5, 2),
    ],
)
def test_decoy_count_is_exact(fraction: Decimal, real: int, expected: int) -> None:
    assert decoy_count(fraction, real) == expected
