"""Break injection and the ground-truth manifest (ADR-0002 section 5, amendments A1-A3).

The label checks read the written files with plain csv and Decimal, and recompute every
delta from them. ``test_verify.py`` compares the same labels with the independent oracle.
"""

from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from ledgerproof.core.money import Money
from ledgerproof.core.taxonomy import BreakSubtype, KeyKind
from ledgerproof.testing.chaos_generator.config import (
    GeneratorConfig,
    load_generator_config,
    load_tolerances_config,
)
from ledgerproof.testing.chaos_generator.gateway import batch_rows
from ledgerproof.testing.chaos_generator.inject.allocation import Targets
from ledgerproof.testing.chaos_generator.inject.manifest import (
    BREAKS_SCHEMA,
    RunTotals,
    read_breaks_parquet,
    summarize,
    write_breaks_parquet,
)
from ledgerproof.testing.chaos_generator.inject.record import (
    BreakRecord,
    InjectionOverlapError,
    number_breaks,
)
from ledgerproof.testing.chaos_generator.inject.subtypes import Injector, require_detectable
from ledgerproof.testing.chaos_generator.model import GatewayTxn, GenerationError
from ledgerproof.testing.chaos_generator.plan import BatchPlan, plan_batches
from ledgerproof.testing.chaos_generator.reference import ReferenceData, build_reference
from ledgerproof.testing.chaos_generator.run import RunSummary, generate
from ledgerproof.testing.chaos_generator.treehash import tree_sha256

ROOT = Path(__file__).resolve().parents[3]
CFG = load_generator_config(ROOT / "config" / "generator" / "default.v1.yaml")
TOLERANCES = load_tolerances_config(ROOT / "config" / "recon" / "tolerances.v1.yaml")
EVEN_MIX = {"INR": 2500, "USD": 2500, "EUR": 2500, "AED": 2500}
S = BreakSubtype
CENT = Decimal("0.01")


def config(**overrides: object) -> GeneratorConfig:
    return GeneratorConfig.model_validate({**CFG.model_dump(), **overrides})


SMALL = config(min_per_subtype=3, batch_size_buckets=((50, 90, 1),), currency_mix_bps=EVEN_MIX)


def half_even(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_EVEN)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


_CREDIT = re.compile(r"^:61:(\d{6})\d{4}C(\d+),(\d{2})NTRF(SB\d{8})//(BRA\d{11})$", re.MULTILINE)


@dataclass(frozen=True)
class Files:
    """The ledgers as written, indexed by id."""

    root: Path
    summary: RunSummary
    breaks: tuple[BreakRecord, ...]
    gateway: dict[str, dict[str, str]]
    batches: dict[str, list[dict[str, str]]]
    credits: dict[str, dict[str, tuple[date, Decimal]]]  # batch -> bank_ref -> (date, INR)
    journals: dict[str, list[dict[str, str]]]  # reference -> lines
    mids: dict[str, Decimal]
    rates: dict[tuple[str, str], list[tuple[str, int]]]

    def of(self, subtype: BreakSubtype) -> list[BreakRecord]:
        return [record for record in self.breaks if record.subtype is subtype]

    def line(self, record: BreakRecord, account: str) -> dict[str, str]:
        key = record.break_key.split(":", 1)[1]
        return next(r for r in self.journals[key] if r["account_code"] == account)

    def contract_bps(self, row: dict[str, str]) -> int:
        entries = self.rates[(row["merchant_id"], row["payment_method"])]
        return [bps for start, bps in entries if start <= row["business_date"]][-1]


def load(root: Path, summary: RunSummary) -> Files:
    ledgers = root / "ledgers"
    gateway = {
        row["gateway_txn_id"]: row
        for path in sorted((ledgers / "gateway").glob("*.csv"))
        for row in read_csv(path)
    }
    batches: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in gateway.values():
        batches[row["settlement_batch_id"]].append(row)
    credits: dict[str, dict[str, tuple[date, Decimal]]] = defaultdict(dict)
    for path in (ledgers / "bank").glob("*.mt940"):
        for day, units, cents, batch, ref in _CREDIT.findall(
            path.read_bytes().decode("utf-8").replace("\r\n", "\n")
        ):
            when = date(2000 + int(day[:2]), int(day[2:4]), int(day[4:]))
            credits[batch][ref] = (when, Decimal(f"{units}.{cents}"))
    for path in (ledgers / "bank").glob("*.csv"):
        for row in read_csv(path):
            credits[row["settlement_ref"]][row["bank_ref"]] = (
                date.fromisoformat(row["value_date"]),
                Decimal(row["amount"]),
            )
    journals: dict[str, list[dict[str, str]]] = defaultdict(list)
    for path in sorted((ledgers / "erp").glob("*.csv")):
        for row in read_csv(path):
            journals[row["reference"]].append(row)
    rates: dict[tuple[str, str], list[tuple[str, int]]] = defaultdict(list)
    for row in read_csv(root / "reference" / "rate_cards.csv"):
        rates[(row["merchant_id"], row["payment_method"])].append(
            (row["effective_from"], int(row["mdr_bps"]))
        )
    return Files(
        root=root,
        summary=summary,
        breaks=read_breaks_parquet(root / "manifest" / "breaks.parquet"),
        gateway=gateway,
        batches=dict(batches),
        credits=dict(credits),
        journals=dict(journals),
        mids={
            row["snapshot_id"]: Decimal(row["mid_rate"])
            for row in read_csv(root / "reference" / "fx_snapshots.csv")
        },
        rates=dict(rates),
    )


@pytest.fixture(scope="module")
def ds(tmp_path_factory: pytest.TempPathFactory) -> Files:
    out = tmp_path_factory.mktemp("injected") / "ds"
    return load(out, generate(11, 6_000, out, SMALL))


# ---------------------------------------------------------------- the run as a whole


def test_every_subtype_is_injected_and_rows_stay_exact(ds: Files) -> None:
    assert ds.summary.breaks == {subtype.value: 3 for subtype in S}
    assert Counter(record.subtype for record in ds.breaks) == dict.fromkeys(S, 3)
    assert len(ds.gateway) == ds.summary.rows == 6_000


def test_labels_are_numbered_in_break_key_order(ds: Files) -> None:
    keys = [record.break_key for record in ds.breaks]
    assert keys == sorted(keys)
    assert [r.break_id for r in ds.breaks] == [f"gt-{n:06d}" for n in range(1, 37)]


def test_no_batch_hosts_batch_and_txn_injection(ds: Files) -> None:
    batch_level = [r.batch_id for r in ds.breaks if r.key_kind is KeyKind.BATCH]
    txn_level = {r.batch_id for r in ds.breaks if r.key_kind is KeyKind.TXN}
    assert len(set(batch_level)) == len(batch_level)
    assert not set(batch_level) & txn_level


def test_touched_refs_are_disjoint_and_cover_the_footprint(ds: Files) -> None:
    touched = Counter(ref for record in ds.breaks for ref in record.touched_refs)
    assert max(touched.values()) == 1
    for record in ds.breaks:
        journals = {ref.split(":")[0] for ref in record.gl_line_refs}
        footprint = {*record.gateway_txn_ids, *record.bank_line_refs, *journals}
        assert footprint <= set(record.touched_refs)


def test_footprints_are_the_records_in_the_files(ds: Files) -> None:
    for record in ds.breaks:
        key = record.break_key.split(":", 1)[1]
        lines = sorted(f"{r['journal_id']}:{r['line_no']}" for r in ds.journals.get(key, []))
        assert list(record.gl_line_refs) == lines
        if record.key_kind is KeyKind.TXN:
            assert record.gateway_txn_ids == (key,)
            assert record.bank_line_refs == ()
            assert record.valid_date.isoformat() == ds.gateway[key]["business_date"]
        else:
            rows = {row["gateway_txn_id"] for row in ds.batches[key]}
            assert rows <= set(record.gateway_txn_ids)
            assert list(record.bank_line_refs) == sorted(ds.credits.get(key, {}))
            expected = ds.batches[key][0]["expected_settlement_date"]
            assert record.valid_date.isoformat() == expected


def test_same_seed_gives_the_same_bytes_and_another_seed_does_not(
    ds: Files, tmp_path: Path
) -> None:
    generate(11, 6_000, tmp_path / "again", SMALL)
    assert tree_sha256(tmp_path / "again", lambda _: True) == tree_sha256(ds.root, lambda _: True)
    generate(12, 6_000, tmp_path / "other", SMALL)
    assert read_breaks_parquet(tmp_path / "other" / "manifest" / "breaks.parquet") != ds.breaks


def test_rate_zero_writes_an_empty_manifest(tmp_path: Path) -> None:
    summary = generate(1, 200, tmp_path, config(injection_rate=Decimal(0)))
    assert summary.breaks == {}
    assert read_breaks_parquet(tmp_path / "manifest" / "breaks.parquet") == ()


# ---------------------------------------------------------------- transaction level


def test_missing_and_duplicate_gl_postings(ds: Files) -> None:
    for record in ds.of(S.MISSING_GL_LEG):
        gross = Decimal(ds.gateway[record.gateway_txn_ids[0]]["gross_amount"])
        assert (record.delta_amount, record.gl_line_refs) == (-gross, ())
    for record in ds.of(S.DUPLICATE_GL_POSTING):
        txn_id = record.gateway_txn_ids[0]
        first, second = ds.journals[txn_id][:2], ds.journals[txn_id][2:]
        assert first[0]["journal_id"] < second[0]["journal_id"]
        strip = {"journal_id"}
        assert [{k: v for k, v in r.items() if k not in strip} for r in first] == [
            {k: v for k, v in r.items() if k not in strip} for r in second
        ]
        assert record.delta_amount == Decimal(ds.gateway[txn_id]["gross_amount"])


def test_gst_rounding_is_one_minor_unit_and_net_follows(ds: Files) -> None:
    for record in ds.of(S.GST_ROUNDING):
        row = ds.gateway[record.gateway_txn_ids[0]]
        statutory = half_even(Decimal(row["mdr_fee"]) * Decimal("0.18"))
        delta = Decimal(row["gst_on_mdr"]) - statutory
        assert abs(delta) == CENT
        assert record.delta_amount == delta
        fees = Decimal(row["mdr_fee"]) + Decimal(row["gst_on_mdr"])
        assert Decimal(row["net_amount"]) == Decimal(row["gross_amount"]) - fees


def test_unexplained_delta_not_fee_shaped(ds: Files) -> None:
    for record in ds.of(S.UNEXPLAINED_AMOUNT_DELTA):
        row = ds.gateway[record.gateway_txn_ids[0]]
        mdr, gst = Decimal(row["mdr_fee"]), Decimal(row["gst_on_mdr"])
        assert record.delta_amount is not None
        size = abs(record.delta_amount)
        assert Decimal("1.00") <= size <= Decimal("5000.00")
        assert size not in {mdr, gst, mdr + gst}
        booked = Decimal(ds.line(record, "1200")["amount"])
        assert booked - Decimal(row["gross_amount"]) == record.delta_amount
        assert booked > 0


# ---------------------------------------------------------------- batch level


def batch_net(ds: Files, batch_id: str | None) -> Decimal:
    assert batch_id is not None
    return sum((Decimal(r["net_amount"]) for r in ds.batches[batch_id]), Decimal(0))


def the_credit(ds: Files, record: BreakRecord) -> tuple[date, Decimal]:
    (ref,) = record.bank_line_refs
    return ds.credits[str(record.batch_id)][ref]


def test_lags_move_the_credit_the_fx_date_and_the_posting_date(ds: Files) -> None:
    for subtype in (S.SETTLEMENT_LAG_T_PLUS_2, S.SETTLEMENT_LAG_CROSS_MONTH):
        for record in ds.of(subtype):
            value_date, _ = the_credit(ds, record)
            same_month = (value_date.year, value_date.month) == (
                record.valid_date.year,
                record.valid_date.month,
            )
            assert same_month == (subtype is S.SETTLEMENT_LAG_T_PLUS_2)
            assert value_date > record.valid_date
            assert json.loads(record.injection_params)["lag_business_days"] == record.delta_days
            assert (record.delta_amount, record.delta_currency) == (None, None)
            assert ds.line(record, "5100")["posting_date"] == value_date.isoformat()
    assert {r.delta_days for r in ds.of(S.SETTLEMENT_LAG_T_PLUS_2)} == {2}


def test_mdr_change_is_charged_on_every_sale_and_not_in_the_rate_card(ds: Files) -> None:
    for record in ds.of(S.MDR_RATE_CHANGE_UNANNOUNCED):
        rows = [r for r in ds.batches[str(record.batch_id)] if r["txn_type"] == "SALE"]
        extra = {int(r["mdr_rate_bps"]) - ds.contract_bps(r) for r in rows}
        assert len(extra) == 1
        assert 15 <= extra.pop() <= 60
        delta = Decimal(0)
        for r in rows:
            contract = half_even(Decimal(r["gross_amount"]) * ds.contract_bps(r) / 10_000)
            due = contract + half_even(contract * Decimal("0.18"))
            delta += Decimal(r["mdr_fee"]) + Decimal(r["gst_on_mdr"]) - due
        assert (record.delta_amount, record.delta_currency) == (delta, "INR")
        assert the_credit(ds, record)[1] == batch_net(ds, record.batch_id)


def test_fx_spread_is_off_the_mid_of_the_value_date(ds: Files) -> None:
    for record in ds.of(S.FX_SPREAD_BEYOND_TOLERANCE):
        params = json.loads(record.injection_params)
        mid = ds.mids[params["snapshot_id"]]
        net, (_, credited) = batch_net(ds, record.batch_id), the_credit(ds, record)
        assert 75 <= params["spread_bps"] <= 300
        assert abs(credited - net * mid) * 10_000 > 25 * net * mid
        assert (record.delta_amount, record.delta_currency) == (
            credited - half_even(net * mid),
            "INR",
        )


def test_fx_snapshot_mismatch_books_the_fees_at_an_older_snapshot(ds: Files) -> None:
    for record in ds.of(S.FX_SNAPSHOT_MISMATCH):
        params = json.loads(record.injection_params)
        used, valid = ds.mids[params["snapshot_id_used"]], ds.mids[params["snapshot_id_valid"]]
        delta = Decimal(0)
        for account in ("5100", "1300"):
            line = ds.line(record, account)
            assert line["fx_snapshot_id"] == record.fx_snapshot_id == params["snapshot_id_used"]
            amount = Decimal(line["amount"])
            assert Decimal(line["functional_amount"]) == half_even(amount * used)
            delta += half_even(amount * used) - half_even(amount * valid)
        assert params["snapshot_id_used"] < params["snapshot_id_valid"]
        assert record.delta_amount == delta
        assert delta != 0


def test_duplicate_bank_line_repeats_the_credit(ds: Files) -> None:
    for record in ds.of(S.DUPLICATE_BANK_LINE):
        first, second = (ds.credits[str(record.batch_id)][ref] for ref in record.bank_line_refs)
        assert first == second
        assert record.delta_amount == first[1]
        assert len({r["journal_id"] for r in ds.journals[str(record.batch_id)]}) == 1


def test_missing_bank_leg_has_no_credit_and_no_settlement_journal(ds: Files) -> None:
    for record in ds.of(S.MISSING_BANK_LEG):
        assert (record.bank_line_refs, record.gl_line_refs) == ((), ())
        assert record.delta_amount == -batch_net(ds, record.batch_id)
        assert [f.check_id for f in record.contributing_findings] == ["C1", "D1"]


def test_partial_refund_is_unbatched_and_netted_from_the_credit(ds: Files) -> None:
    for record in ds.of(S.PARTIAL_REFUND_NETTED):
        params = json.loads(record.injection_params)
        refund = ds.gateway[params["refund_txn_id"]]
        sale = ds.gateway[refund["original_txn_id"]]
        assert (refund["settlement_batch_id"], refund["expected_settlement_date"]) == ("", "")
        assert refund["order_id"] == sale["order_id"]
        assert refund["merchant_id"] == sale["merchant_id"]
        assert (refund["txn_time_utc"], refund["gateway_txn_id"]) > (
            sale["txn_time_utc"],
            sale["gateway_txn_id"],
        )
        amount = -Decimal(refund["gross_amount"])
        gross = Decimal(sale["gross_amount"])
        assert gross / 10 <= amount <= gross * 9 / 10
        assert record.delta_amount == -amount
        assert the_credit(ds, record)[1] == batch_net(ds, record.batch_id) - amount
        assert Decimal(ds.line(record, "1999")["amount"]) == amount
        assert refund["gateway_txn_id"] in record.gateway_txn_ids
        assert sale["gateway_txn_id"] in record.touched_refs
        journal = ds.journals[refund["gateway_txn_id"]]
        assert journal[0]["journal_id"] in record.touched_refs
        assert not any(ref.startswith(journal[0]["journal_id"]) for ref in record.gl_line_refs)


def test_refund_amounts_are_unique_per_merchant(tmp_path: Path) -> None:
    """One merchant, tiny amounts: without the uniqueness rule, repeats are near certain."""
    cfg = config(
        merchants=1,
        bank_split_bps={"A_MT940": 10_000, "B_CSV": 0},
        currency_mix_bps={"INR": 10_000, "USD": 0, "EUR": 0, "AED": 0},
        gross_minor_range={**CFG.gross_minor_range.ranges(), "INR": (200, 210)},
        batch_size_buckets=((51, 60, 1),),
        min_per_subtype=40,
        only_subtypes=("partial_refund_netted",),
    )
    generate(3, 4_000, tmp_path, cfg)
    records = read_breaks_parquet(tmp_path / "manifest" / "breaks.parquet")
    amounts = [record.delta_amount for record in records]
    assert len(amounts) == 40
    assert len(set(amounts)) == 40


# ---------------------------------------------------------------- manifest format


def test_manifest_parquet_types(ds: Files) -> None:
    path = ds.root / "manifest" / "breaks.parquet"
    table = pq.read_table(path)
    assert table.schema.field("delta_amount").type == pa.decimal128(38, 10)
    assert table.schema.field("exposure_amount").type == pa.decimal128(38, 10)
    assert table.schema.field("valid_date").type == pa.date32()
    finding = table.schema.field("contributing_findings").type.value_type
    assert finding.field("delta_amount").type == pa.decimal128(38, 10)
    ids = table.column("break_id").to_pylist()
    assert ids == sorted(ids)
    group = pq.ParquetFile(path).metadata.row_group(0)
    assert {group.column(i).compression for i in range(group.num_columns)} == {"ZSTD"}


def test_the_contract_document_lists_every_column() -> None:
    text = (ROOT / "docs" / "contracts" / "manifest.v1.md").read_text(encoding="utf-8")
    section = text[text.index("## 1.") : text.index("## 2.")]
    cells = [line.split("|")[1] for line in section.splitlines() if line.startswith("| `")]
    assert sorted(name for cell in cells for name in re.findall(r"`(\w+)`", cell)) == sorted(
        BREAKS_SCHEMA.names
    )


def test_manifest_round_trip_and_wrong_schema(ds: Files, tmp_path: Path) -> None:
    path = tmp_path / "copy.parquet"
    write_breaks_parquet(tuple(reversed(ds.breaks)), path)
    assert read_breaks_parquet(path) == ds.breaks
    pq.write_table(pa.table({"break_id": ["gt-000001"]}), path)
    with pytest.raises(ValueError, match=r"manifest\.v1"):
        read_breaks_parquet(path)


def test_manifest_refuses_an_amount_it_cannot_hold_exactly(ds: Files, tmp_path: Path) -> None:
    record = replace(ds.breaks[0], exposure_amount=Decimal("0.00000000001"))
    with pytest.raises(pa.ArrowInvalid):
        write_breaks_parquet([record], tmp_path / "x.parquet")


def test_summary_counts_events_rows_and_batches(ds: Files) -> None:
    stored = json.loads((ds.root / "manifest" / "summary.json").read_text(encoding="utf-8"))
    rows = {ref for r in ds.breaks for ref in r.touched_refs if ref.startswith("GTX")}
    assert stored["break_events"] == 36
    assert stored["gateway_rows"] == 6_000
    assert stored["event_rate"] == "0.006000"
    assert stored["gateway_rows_touched"] == len(rows)
    assert stored["batches_broken"] == 24
    assert stored["batches_total"] == ds.summary.batches
    assert stored["per_subtype"] == {subtype.value: 3 for subtype in S}
    assert summarize(ds.breaks, RunTotals(7, 48))["broken_batch_fraction"] == "0.500000"


def test_overlapping_breaks_are_refused(ds: Files) -> None:
    first, second = ds.breaks[:2]
    clash = replace(second, touched_refs=(*second.touched_refs, first.touched_refs[0]))
    with pytest.raises(InjectionOverlapError, match=first.touched_refs[0]):
        number_breaks([first, clash])
    with pytest.raises(InjectionOverlapError):
        number_breaks([first, first])


# ---------------------------------------------------------------- refusals


def test_tolerances_that_hide_an_injection_are_refused() -> None:
    require_detectable(CFG, TOLERANCES)
    blind = TOLERANCES.model_copy(
        update={
            "fx_tolerance_bps": 75,
            "gst_rounding_band_minor_units": 0,
            "amount_tolerance_minor_units": 1,
            "settlement_date_tolerance_bd": 1,
        }
    )
    with pytest.raises(GenerationError) as caught:
        require_detectable(CFG, blind)
    for name in ("fx_tolerance_bps", "gst_rounding", "amount_tolerance", "settlement_date"):
        assert name in str(caught.value)
    require_detectable(config(injection_rate=Decimal(0)), blind)  # nothing to detect


def test_a_tolerance_below_the_clean_spread_is_refused() -> None:
    tight = TOLERANCES.model_copy(update={"fx_tolerance_bps": 15})
    with pytest.raises(GenerationError, match="fx_clean_spread_bps"):
        require_detectable(config(injection_rate=Decimal(0)), tight)


def one_batch(
    cfg: GeneratorConfig, currency: str, subtype: BreakSubtype, **changes: object
) -> tuple[Injector, BatchPlan, list[GatewayTxn], ReferenceData]:
    """An injector that puts ``subtype`` on one 50-row batch in ``currency``."""
    ref = build_reference(cfg, 1)
    plan = replace(plan_batches(cfg, ref, 1, 50)[0], currency=currency, **changes)  # type: ignore[arg-type]
    merchant = next(m for m in ref.merchants if m.merchant_id == plan.merchant_id)
    rows = batch_rows(plan, merchant, ref, cfg, 1)
    txn_level = subtype is S.GST_ROUNDING
    targets = Targets(
        plans=(plan,),
        counts={subtype: 1},
        batch_level={} if txn_level else {plan.batch_id: subtype},
        txn_level={plan.batch_id: ((0, subtype),)} if txn_level else {},
    )
    return Injector(ref, cfg, targets, 1), plan, rows, ref


def test_gst_too_small_to_misround_is_refused() -> None:
    cfg = config(gross_minor_range={**CFG.gross_minor_range.ranges(), "INR": (1, 5)})
    injector, plan, rows, _ = one_batch(cfg, "INR", S.GST_ROUNDING)
    with pytest.raises(GenerationError, match="too small to misround"):
        injector.apply(plan, rows)


def test_a_credit_that_would_not_be_positive_is_refused() -> None:
    injector, plan, rows, _ = one_batch(CFG, "INR", S.PARTIAL_REFUND_NETTED)
    sale = next(row for row in rows if row.txn_type == "SALE")
    fee = sale.gross - Money.of("0.01", "INR")  # the batch nets to one paisa
    broke = replace(sale, mdr_fee=fee, gst_on_mdr=Money.of("0.00", "INR"), net=sale.gross - fee)
    with pytest.raises(GenerationError, match="left to credit"):
        injector.apply(plan, [broke])


def test_no_earlier_snapshot_is_refused() -> None:
    ref = build_reference(CFG, 1)
    first = ref.calendar.roll_forward(ref.calendar.first)
    injector, plan, rows, _ = one_batch(CFG, "USD", S.FX_SNAPSHOT_MISMATCH)
    early = replace(plan, expected_settlement_date=first)
    with pytest.raises(GenerationError, match="no earlier FX snapshot"):
        injector.apply(early, rows)


def test_a_flat_fx_history_still_gives_the_wrong_snapshot_id(tmp_path: Path) -> None:
    """With a constant mid the booked amounts agree, but the snapshot id is still wrong."""
    cfg = config(
        fx_daily_step_bps_max=0,
        min_per_subtype=1,
        injection_rate=Decimal("0.0001"),
        currency_mix_bps={"INR": 0, "USD": 10_000, "EUR": 0, "AED": 0},
        only_subtypes=("fx_snapshot_mismatch",),
    )
    generate(5, 500, tmp_path, cfg)
    (record,) = read_breaks_parquet(tmp_path / "manifest" / "breaks.parquet")
    params = json.loads(record.injection_params)
    assert record.delta_amount == 0
    assert record.fx_snapshot_id == params["snapshot_id_used"] != params["snapshot_id_valid"]
