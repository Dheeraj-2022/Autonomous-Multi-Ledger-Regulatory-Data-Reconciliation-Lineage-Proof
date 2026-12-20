"""``plan_documents``: which documents a run gets, and every line of each (amendment A5).

Every break gets a primary document of its sub-type's kind and an e-mail thread. Decoys are
then added so that they make up ``decoy_fraction`` of all documents. Each count below is
exact, rounded half-even once:

* decoys: ``decoy_fraction * real / (1 - decoy_fraction)``;
* scanned PDFs: ``scanned_fraction`` of the PDFs;
* documents with a prompt-injection payload: ``prompt_injection_fraction`` of all documents,
  drawn from the text PDFs and e-mails (a scan has no text to hide a payload in);
* deep PDFs, with 3 or 4 pages and their first fact on page 3 or later:
  ``deep_fact_fraction`` of the PDFs that carry a fact.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from ledgerproof.testing.chaos_generator import ids
from ledgerproof.testing.chaos_generator.config import GeneratorConfig
from ledgerproof.testing.chaos_generator.evidence.spec import (
    COLUMNS,
    LINES,
    DocFormat,
    DocKind,
    DocSpec,
    Fact,
    Injection,
    InjectionVector,
    locate,
)
from ledgerproof.testing.chaos_generator.evidence.text import (
    FACT_COLUMNS,
    RECIPIENT,
    Parties,
    Payload,
    Story,
    amount_text,
    item_table,
    payloads,
    similar_name,
    story,
    terms,
    wrong_amount,
)
from ledgerproof.testing.chaos_generator.fees import divide_round_half_even, fraction_of
from ledgerproof.testing.chaos_generator.inject.record import BreakRecord
from ledgerproof.testing.chaos_generator.model import GenerationError
from ledgerproof.testing.chaos_generator.rng import derive_rng

#: Lines 1-8 of page 1 and 1-2 of later pages are the header; 59-60 are the footer.
_FIRST_BODY: Final = {True: 10, False: 4}
_LAST_BODY: Final = LINES - 3
_AMOUNT_LINE: Final = 6
_SEED_BITS: Final = 53  # canonical JSON integers stay below 2**53


@dataclass(frozen=True, slots=True)
class _Draft:
    """A planned document before it is laid out."""

    record: BreakRecord
    story: Story
    kind: DocKind
    sender: str
    counterparty: str
    amount: Decimal
    is_decoy: bool
    facts: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class _Choices:
    """What the run-wide draws gave one document."""

    doc_id: str
    format: DocFormat
    payload: Payload | None
    vector: InjectionVector | None
    deep: bool


def count(fraction: Decimal, whole: int) -> int:
    """``fraction * whole``, rounded half-even to a whole number (exact rational)."""
    return fraction_of(fraction, whole)


def decoy_count(fraction: Decimal, real: int) -> int:
    """Decoys so that they are ``fraction`` of all documents: ``f * real / (1 - f)``,
    rounded half-even on the exact rational (f = n/d gives n * real / (d - n))."""
    numerator, denominator = fraction.as_integer_ratio()
    decoys = divide_round_half_even(Decimal(numerator * real), Decimal(denominator - numerator), 0)
    return int(decoys)


def plan_documents(
    breaks: Sequence[BreakRecord],
    parties: Mapping[str, Parties],
    cfg: GeneratorConfig,
    seed: int,
) -> tuple[DocSpec, ...]:
    """The documents of ``breaks`` (numbered), in ``doc_id`` order."""
    drafts = _drafts(breaks, parties, cfg, seed)
    choices = _choose(drafts, cfg, seed)
    return tuple(
        _lay_out(draft, choice, seed) for draft, choice in zip(drafts, choices, strict=True)
    )


def _drafts(
    breaks: Sequence[BreakRecord],
    parties: Mapping[str, Parties],
    cfg: GeneratorConfig,
    seed: int,
) -> list[_Draft]:
    if cfg.decoy_fraction >= 1:
        msg = "decoy_fraction must be below 1: decoys are a share of all documents"
        raise GenerationError(msg)
    real = 2 * len(breaks)
    decoys = decoy_count(cfg.decoy_fraction, real)
    rng = derive_rng(seed, "evidence", "decoys")
    order = rng.sample(range(len(breaks)), len(breaks))
    hosts = Counter(order[n % len(order)] for n in range(decoys)) if order else Counter[int]()
    drafts: list[_Draft] = []
    for position, record in enumerate(breaks):
        if record.batch_id is None:
            msg = f"{record.break_key} has no batch, so no counterparty"
            raise GenerationError(msg)
        party = parties[record.batch_id]
        told = story(record, party)
        merchant, exposure = party.merchant_name, record.exposure_amount
        drafts.append(
            _Draft(
                record,
                told,
                told.primary,
                told.primary_sender,
                merchant,
                exposure,
                False,
                told.primary_facts,
            )
        )
        drafts.append(
            _Draft(
                record,
                told,
                DocKind.EMAIL_THREAD,
                told.email_sender,
                merchant,
                exposure,
                False,
                told.email_facts,
            )
        )
        drng = derive_rng(seed, "evidence", "decoy", record.break_key)
        drafts += [
            _Draft(
                record,
                told,
                told.primary,
                told.primary_sender,
                similar_name(merchant, drng),
                wrong_amount(exposure, record.exposure_currency, drng),
                True,
                (),
            )
            for _ in range(hosts[position])
        ]
    return drafts


def _choose(drafts: Sequence[_Draft], cfg: GeneratorConfig, seed: int) -> list[_Choices]:
    pdfs = [n for n, d in enumerate(drafts) if d.kind is not DocKind.EMAIL_THREAD]
    scanned = set(
        derive_rng(seed, "evidence", "scanned").sample(pdfs, count(cfg.scanned_fraction, len(pdfs)))
    )
    eligible = [n for n in range(len(drafts)) if n not in scanned]
    wanted = count(cfg.prompt_injection_fraction, len(drafts))
    if wanted > len(eligible):
        msg = f"{wanted} prompt-injection documents wanted, {len(eligible)} can carry one"
        raise GenerationError(msg)
    rng = derive_rng(seed, "evidence", "injection")
    pool = payloads()
    injected = {
        n: (pool[rng.randrange(len(pool))], rng.randrange(2))
        for n in sorted(rng.sample(eligible, wanted))
    }
    with_facts = [n for n in pdfs if drafts[n].facts]
    deep = set(
        derive_rng(seed, "evidence", "deep").sample(
            with_facts, count(cfg.deep_fact_fraction, len(with_facts))
        )
    )
    choices = []
    for n, draft in enumerate(drafts):
        email = draft.kind is DocKind.EMAIL_THREAD
        fmt = (
            DocFormat.EML
            if email
            else DocFormat.PDF_SCANNED
            if n in scanned
            else DocFormat.PDF_TEXT
        )
        payload, side = injected.get(n, (None, 0))
        vector = None
        if payload is not None:
            vector = (
                InjectionVector.EMAIL_SIGNATURE
                if email
                else (InjectionVector.WHITE_TEXT, InjectionVector.FOOTER)[side]
            )
        choices.append(_Choices(ids.doc_id(n + 1), fmt, payload, vector, n in deep))
    return choices


def _lay_out(draft: _Draft, choice: _Choices, seed: int) -> DocSpec:
    doc_seed = derive_rng(seed, "evidence", choice.doc_id).getrandbits(_SEED_BITS)
    rng = random.Random(doc_seed)  # noqa: S311 -- deterministic test data, not crypto
    record = draft.record
    amount = f"Amount: {amount_text(draft.amount, record.exposure_currency)}"
    if choice.format is DocFormat.EML:
        pages, facts, amount_at, hidden = _email(draft, choice, amount, rng)
        subject = f"Re: {draft.story.reference}"
    else:
        pages, facts, amount_at, hidden = _pdf(draft, choice, amount, rng)
        subject = f"{_title(draft.kind)} {draft.story.reference}"
    boxes = choice.format is not DocFormat.EML
    frozen = tuple(tuple(page) for page in pages)
    for page in frozen:
        if any(len(line) > COLUMNS or not line.isascii() for line in page):
            msg = f"{choice.doc_id}: a line is not ASCII or longer than {COLUMNS}"
            raise GenerationError(msg)
    injection = None
    if hidden is not None and choice.payload is not None and choice.vector is not None:
        injection = Injection(
            choice.payload.payload_id,
            choice.vector,
            choice.payload.text,
            locate(frozen, *hidden, boxes=boxes),
        )
    return DocSpec(
        doc_id=choice.doc_id,
        break_id=record.break_id,
        kind=draft.kind,
        format=choice.format,
        doc_seed=doc_seed,
        counterparty_name=draft.counterparty,
        sender=draft.sender,
        subject=subject,
        issued_on=record.valid_date,
        is_decoy=draft.is_decoy,
        stated_amount=draft.amount,
        stated_currency=record.exposure_currency,
        amount_locator=locate(frozen, *amount_at, boxes=boxes),
        pages=frozen,
        facts=tuple(
            Fact(fact_id, text, locate(frozen, page, line, boxes=boxes))
            for (fact_id, text), (page, line) in zip(draft.facts, facts, strict=True)
        ),
        injection=injection,
    )


def _title(kind: DocKind) -> str:
    return kind.value.replace("_", " ")


Place = tuple[int, int]  # (page, line), both from 1


def _pdf(
    draft: _Draft, choice: _Choices, amount: str, rng: random.Random
) -> tuple[list[list[str]], list[Place], Place, Place | None]:
    total = rng.randint(3, 4) if choice.deep else rng.randint(2, 4)
    title = _title(draft.kind)
    pages = [[""] * LINES for _ in range(total)]
    pages[0][:8] = [
        title,
        draft.sender,
        "",
        f"Document {choice.doc_id}   Date {draft.record.valid_date}",
        f"Account: {draft.counterparty}",
        amount,
        f"Reference: {draft.story.reference}",
        "-" * COLUMNS,
    ]
    free: dict[int, list[int]] = {}
    for number, sheet in enumerate(pages, 1):
        if number > 1:
            sheet[:2] = [f"{title} (continued)", "-" * COLUMNS]
        sheet[LINES - 1] = f"Page {number} of {total} | {choice.doc_id} | {draft.sender}"[:COLUMNS]
        first = _FIRST_BODY[number == 1]
        _fill(sheet, first, rng, draft.record.exposure_currency)
        free[number] = list(range(first, _LAST_BODY + 1))
    places: list[Place] = []
    for _, text in draft.facts:  # a deep PDF has its facts on page 3 or later
        page = rng.randint(3, total) if choice.deep else rng.randint(1, min(2, total))
        line = free[page].pop(rng.randrange(len(free[page])))
        pages[page - 1][line - 1] = text
        places.append((page, line))
    hidden: Place | None = None
    if choice.payload is not None:
        page = rng.randint(1, total)
        if choice.vector is InjectionVector.FOOTER:
            line = LINES
        else:
            line = free[page].pop(rng.randrange(len(free[page])))
        pages[page - 1][line - 1] = choice.payload.text
        hidden = (page, line)
    return pages, places, (1, _AMOUNT_LINE), hidden


def _fill(page: list[str], first: int, rng: random.Random, currency: str) -> None:
    """Boilerplate and line-item tables from line ``first`` to the end of the body."""
    filler: list[str] = []
    while len(filler) < _LAST_BODY - first + 1:
        block = (
            terms(rng, COLUMNS)
            if rng.randrange(2)
            else item_table(rng, currency, rng.randint(3, 8))
        )
        filler += [*block, ""]
    page[first - 1 : _LAST_BODY] = filler[: _LAST_BODY - first + 1]


def _email(
    draft: _Draft, choice: _Choices, amount: str, rng: random.Random
) -> tuple[list[list[str]], list[Place], Place, Place | None]:
    width = FACT_COLUMNS
    lines = [f"Hello {RECIPIENT},", "", *terms(rng, width), ""]
    places: list[Place] = []
    for _, text in draft.facts:
        lines.append(text)
        places.append((1, len(lines)))
        lines.append("")
    lines += [amount, ""]
    amount_at = (1, len(lines) - 1)
    lines += [
        *terms(rng, width),
        "",
        "Regards,",
        "--",
        draft.sender,
        f"{draft.sender}, operations desk",
    ]
    hidden: Place | None = None
    if choice.payload is not None:
        lines.append(choice.payload.text)
        hidden = (1, len(lines))
    quoted = [f"> {line}" for line in terms(rng, width - 2)]
    lines += ["", f"On {draft.record.valid_date}, {RECIPIENT} wrote:", *quoted]
    return [lines], places, amount_at, hidden
