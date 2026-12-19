"""Clean ledgers (no injections): every file obeys docs/contracts/ledger-files.v1.md.

The tests read the generated files with their own parsers (csv + Decimal) and recompute
every amount from the reference files, so they check the output, not the generator's
in-memory objects.
"""

from __future__ import annotations

import bisect
import csv
import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from pathlib import Path

import pytest

from ledgerproof.testing.chaos_generator.config import GeneratorConfig, load_generator_config
from ledgerproof.testing.chaos_generator.plan import period_days, statement_window
from ledgerproof.testing.chaos_generator.run import RunSummary, generate
from ledgerproof.testing.chaos_generator.treehash import tree_sha256

ROOT = Path(__file__).resolve().parents[3]
CFG_PATH = ROOT / "config" / "generator" / "default.v1.yaml"
TOL_PATH = ROOT / "config" / "recon" / "tolerances.v1.yaml"
CONTRACT = ROOT / "docs" / "contracts" / "ledger-files.v1.md"
#: The default config without breaks: these tests are about clean data.
CFG = load_generator_config(CFG_PATH).model_copy(update={"injection_rate": Decimal(0)})
EVEN_MIX = GeneratorConfig.model_validate(
    {**CFG.model_dump(), "currency_mix_bps": {"INR": 2500, "USD": 2500, "EUR": 2500, "AED": 2500}}
)
#: (name, seed, rows, config): the default config, and an even currency mix so every
#: foreign currency (AED is 5 % of batches by default) is certainly present.
DATASETS = {"default": (42, 5_000, CFG), "even-mix": (7, 6_000, EVEN_MIX)}
IST = timezone(timedelta(hours=5, minutes=30))
ZERO = Decimal("0.00")


# ---------------------------------------------------------------- independent readers


def half_even(value: Decimal, places: int = 2) -> Decimal:
    with localcontext(Context(prec=80)):
        return value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_EVEN)


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def header(path: Path) -> list[str]:
    with path.open(encoding="utf-8", newline="") as handle:
        return next(csv.reader(handle))


@dataclass(frozen=True)
class Statement:
    day: date
    account: str
    number: int
    opening: Decimal
    closing: Decimal
    lines: list[dict[str, str]]


_61 = re.compile(r"^:61:(\d{6})(\d{4})C(\d+,\d{2})NTRF(SB\d{8})//(BRA\d{11})$")
_86 = re.compile(
    r"^:86:/SETL/(SB\d{8})/MID/(MID\d{4})(?:/ORIG/([A-Z]{3}) (\d+\.\d{2})/RATE/(\d+\.\d+))?$"
)
_BAL = re.compile(r"^:6[02]F:C(\d{6})INR(\d+,\d{2})$")


def mt940_amount(text: str) -> Decimal:
    return Decimal(text.replace(",", "."))


def yymmdd(text: str) -> date:
    return datetime.strptime(text, "%y%m%d").replace(tzinfo=UTC).date()


def parse_mt940(path: Path) -> list[Statement]:
    text = path.read_bytes().decode("utf-8")
    assert text.endswith("-\r\n")
    statements: list[Statement] = []
    for block in text.split("-\r\n")[:-1]:
        tags = block.split("\r\n")[:-1]
        assert tags[0].startswith(":20:STM")
        assert tags[2].startswith(":28C:")
        assert tags[2].endswith("/1")
        opening = _BAL.match(tags[3])
        closing = _BAL.match(tags[-1])
        assert opening
        assert closing
        assert tags[3].startswith(":60F:")
        assert tags[-1].startswith(":62F:")
        day = datetime.strptime(tags[0][7:], "%Y%m%d").replace(tzinfo=UTC).date()
        assert yymmdd(opening.group(1)) == day
        assert yymmdd(closing.group(1)) == day
        lines: list[dict[str, str]] = []
        body = tags[4:-1]
        assert len(body) % 2 == 0
        for tag61, tag86 in zip(body[::2], body[1::2], strict=True):
            m61, m86 = _61.match(tag61), _86.match(tag86)
            assert m61, tag61
            assert m86, tag86
            assert m61.group(4) == m86.group(1)
            value = yymmdd(m61.group(1))
            assert m61.group(2) == value.strftime("%m%d")
            lines.append(
                {
                    "bank_ref": m61.group(5),
                    "value_date": value.isoformat(),
                    "amount": str(mt940_amount(m61.group(3))),
                    "settlement_ref": m61.group(4),
                    "merchant_id": m86.group(2),
                    "orig_currency": m86.group(3) or "",
                    "orig_amount": m86.group(4) or "",
                    "fx_rate_applied": m86.group(5) or "",
                }
            )
        statements.append(
            Statement(
                day=day,
                account=tags[1].removeprefix(":25:"),
                number=int(tags[2].removeprefix(":28C:").split("/")[0]),
                opening=mt940_amount(opening.group(2)),
                closing=mt940_amount(closing.group(2)),
                lines=lines,
            )
        )
    return statements


@dataclass(frozen=True)
class Dataset:
    seed: int
    rows: int
    cfg: GeneratorConfig
    root: Path
    summary: RunSummary
    gateway: list[dict[str, str]]
    bank_a: list[Statement]
    bank_b: list[dict[str, str]]
    gl: list[dict[str, str]]
    ref: dict[str, list[dict[str, str]]]

    def batches(self) -> dict[str, list[dict[str, str]]]:
        grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
        for row in self.gateway:
            grouped[row["settlement_batch_id"]].append(row)
        return dict(grouped)

    def bank_lines(self) -> list[dict[str, str]]:
        lines = [line for st in self.bank_a for line in st.lines]
        return lines + self.bank_b

    def journals(self) -> dict[str, list[dict[str, str]]]:
        grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
        for line in self.gl:
            grouped[line["journal_id"]].append(line)
        return dict(grouped)


def load(root: Path, summary: RunSummary, cfg: GeneratorConfig) -> Dataset:
    ledgers = root / "ledgers"
    return Dataset(
        seed=summary.seed,
        rows=summary.rows,
        cfg=cfg,
        root=root,
        summary=summary,
        gateway=[
            row for path in sorted((ledgers / "gateway").glob("*.csv")) for row in read_csv(path)
        ],
        bank_a=[
            st
            for path in sorted((ledgers / "bank").glob("bank_a_*.mt940"))
            for st in parse_mt940(path)
        ],
        bank_b=[
            row
            for path in sorted((ledgers / "bank").glob("bank_b_*.csv"))
            for row in read_csv(path)
        ],
        gl=[row for path in sorted((ledgers / "erp").glob("*.csv")) for row in read_csv(path)],
        ref={p.stem: read_csv(p) for p in sorted((root / "reference").glob("*.csv"))},
    )


class Reference:
    """Lookups rebuilt from reference/*.csv only."""

    def __init__(self, ds: Dataset) -> None:
        self.merchants = {m["merchant_id"]: m for m in ds.ref["merchants"]}
        self.business = {
            date.fromisoformat(r["date"]): r["is_business_day"] == "true"
            for r in ds.ref["business_calendar"]
        }
        self.rates: dict[tuple[str, str], list[tuple[date, int]]] = defaultdict(list)
        for r in ds.ref["rate_cards"]:
            key = (r["merchant_id"], r["payment_method"])
            self.rates[key].append((date.fromisoformat(r["effective_from"]), int(r["mdr_bps"])))
        self.fx: dict[str, list[tuple[date, str, Decimal]]] = defaultdict(list)
        for r in ds.ref["fx_snapshots"]:
            self.fx[r["currency"]].append(
                (date.fromisoformat(r["valid_date"]), r["snapshot_id"], Decimal(r["mid_rate"]))
            )

    def mdr_bps(self, merchant: str, method: str, d: date) -> int:
        entries = sorted(self.rates[(merchant, method)])
        effective = [bps for start, bps in entries if start <= d]
        return effective[-1]

    def snapshot(self, currency: str, d: date) -> tuple[str, Decimal]:
        entries = self.fx[currency]
        position = bisect.bisect_right([e[0] for e in entries], d)
        assert position > 0
        _, snapshot_id, mid = entries[position - 1]
        return snapshot_id, mid

    def add_business_days(self, d: date, n: int) -> date:
        current = d
        while n:
            current += timedelta(days=1)
            if self.business[current]:
                n -= 1
        return current


@pytest.fixture(scope="module", params=sorted(DATASETS))
def ds(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Dataset:
    seed, rows, cfg = DATASETS[request.param]
    out = tmp_path_factory.mktemp("clean") / "ds"
    summary = generate(seed, rows, out, cfg)
    assert summary.rows == rows
    return load(out, summary, cfg)


@pytest.fixture(scope="module")
def ref(ds: Dataset) -> Reference:
    return Reference(ds)


def d(text: str) -> date:
    return date.fromisoformat(text)


# ---------------------------------------------------------------- gateway


def test_gateway_row_count_exact(ds: Dataset) -> None:
    assert len(ds.gateway) == ds.rows
    assert ds.summary.rows == ds.rows
    ids = [row["gateway_txn_id"] for row in ds.gateway]
    assert len(set(ids)) == ds.rows
    assert all(re.fullmatch(r"GTX\d{10}", i) for i in ids)


def test_gateway_files_one_per_period_day_sorted_by_time(ds: Dataset) -> None:
    gateway_dir = ds.root / "ledgers" / "gateway"
    names = sorted(p.name for p in gateway_dir.iterdir())
    assert names == [f"gateway_txns_{day.isoformat()}.csv" for day in period_days(ds.cfg)]
    for path in gateway_dir.iterdir():
        rows = read_csv(path)
        file_day = path.stem.removeprefix("gateway_txns_")
        keys = [(r["txn_time_utc"], r["gateway_txn_id"]) for r in rows]
        assert keys == sorted(keys)
        for row in rows:
            assert row["business_date"] == file_day
            stamp = datetime.strptime(row["txn_time_utc"], "%Y-%m-%dT%H:%M:%S%z")
            assert stamp.utcoffset() == timedelta(0)
            assert stamp.astimezone(IST).date().isoformat() == file_day


def test_fees_match_rate_card_and_gst(ds: Dataset, ref: Reference) -> None:
    sales = 0
    for row in ds.gateway:
        gross = Decimal(row["gross_amount"])
        if row["txn_type"] == "SALE":
            sales += 1
            bps = ref.mdr_bps(row["merchant_id"], row["payment_method"], d(row["business_date"]))
            assert int(row["mdr_rate_bps"]) == bps
            mdr = half_even(gross * bps / Decimal(10_000))
            assert Decimal(row["mdr_fee"]) == mdr
            assert Decimal(row["gst_on_mdr"]) == half_even(mdr * ds.cfg.gst_bps / Decimal(10_000))
            assert gross > 0
        else:
            assert row["txn_type"] == "REFUND"
            assert (row["mdr_rate_bps"], row["mdr_fee"], row["gst_on_mdr"]) == ("0", "0.00", "0.00")
            assert gross < 0
    assert sales < ds.rows  # the clean data has refunds too


def test_net_equals_gross_minus_fees(ds: Dataset) -> None:
    for row in ds.gateway:
        expected = (
            Decimal(row["gross_amount"]) - Decimal(row["mdr_fee"]) - Decimal(row["gst_on_mdr"])
        )
        assert Decimal(row["net_amount"]) == expected


def test_amounts_are_plain_two_decimal_strings(ds: Dataset) -> None:
    pattern = re.compile(r"-?\d+\.\d{2}")
    for row in ds.gateway:
        for column in ("gross_amount", "mdr_fee", "gst_on_mdr", "net_amount"):
            assert pattern.fullmatch(row[column]), row[column]
            assert row[column] != "-0.00"


def test_gross_amounts_are_within_the_configured_ranges(ds: Dataset) -> None:
    ranges = ds.cfg.gross_minor_range.ranges()
    for row in ds.gateway:
        if row["txn_type"] == "SALE":
            lo, hi = ranges[row["currency"]]
            assert lo <= int(Decimal(row["gross_amount"]) * 100) <= hi


def test_refunds_reverse_an_earlier_sale_of_the_same_batch(ds: Dataset) -> None:
    by_id = {row["gateway_txn_id"]: row for row in ds.gateway}
    refunded: set[str] = set()
    refunds = [row for row in ds.gateway if row["txn_type"] == "REFUND"]
    assert refunds
    for refund in refunds:
        sale = by_id[refund["original_txn_id"]]
        assert sale["txn_type"] == "SALE"
        assert sale["original_txn_id"] == ""
        for column in ("merchant_id", "currency", "order_id", "settlement_batch_id"):
            assert refund[column] == sale[column]
        assert (sale["txn_time_utc"], sale["gateway_txn_id"]) < (
            refund["txn_time_utc"],
            refund["gateway_txn_id"],
        )
        assert 0 < -Decimal(refund["gross_amount"]) <= Decimal(sale["gross_amount"])
        assert sale["gateway_txn_id"] not in refunded
        refunded.add(sale["gateway_txn_id"])


def test_batches_have_50_to_2000_rows_and_shared_attributes(ds: Dataset) -> None:
    batches = ds.batches()
    assert "" not in batches  # clean data has no unbatched rows
    assert len(batches) == ds.summary.batches
    shared = (
        "merchant_id",
        "merchant_name",
        "currency",
        "payment_method",
        "business_date",
        "expected_settlement_date",
    )
    for rows in batches.values():
        assert 50 <= len(rows) <= 2000
        for column in shared:
            assert len({row[column] for row in rows}) == 1, column


def test_expected_settlement_is_business_day_plus_cycle(ds: Dataset, ref: Reference) -> None:
    for row in ds.gateway:
        cycle = int(ref.merchants[row["merchant_id"]]["settlement_cycle_bd"])
        expected = ref.add_business_days(d(row["business_date"]), cycle)
        assert row["expected_settlement_date"] == expected.isoformat()
        assert ref.business[expected]


# ---------------------------------------------------------------- bank


def test_mt940_balance_continuity(ds: Dataset, ref: Reference) -> None:
    account = next(a for a in ds.ref["bank_accounts"] if a["bank"] == "A_MT940")
    first, last = statement_window(ds.cfg)
    business_days = [day for day, ok in sorted(ref.business.items()) if ok and first <= day <= last]
    assert [st.day for st in ds.bank_a] == business_days
    assert [st.number for st in ds.bank_a] == list(range(1, len(business_days) + 1))
    previous = Decimal(account["opening_balance"])
    for st in ds.bank_a:
        assert st.account == account["account_id"]
        assert st.opening == previous
        assert st.closing == st.opening + sum((Decimal(x["amount"]) for x in st.lines), ZERO)
        for line in st.lines:
            assert line["value_date"] == st.day.isoformat()
        previous = st.closing


def test_mt940_files_are_per_month_with_crlf(ds: Dataset) -> None:
    first, last = statement_window(ds.cfg)
    months = sorted(
        {(first + timedelta(days=i)).strftime("%Y-%m") for i in range((last - first).days + 1)}
    )
    files = sorted((ds.root / "ledgers" / "bank").glob("bank_a_*.mt940"))
    assert [p.name for p in files] == [f"bank_a_BNKA0001_{m}.mt940" for m in months]
    for path in files:
        data = path.read_bytes()
        assert data.count(b"\n") == data.count(b"\r\n") > 0


def test_bank_csv_running_balance(ds: Dataset, ref: Reference) -> None:
    account = next(a for a in ds.ref["bank_accounts"] if a["bank"] == "B_CSV")
    balance = Decimal(account["opening_balance"])
    keys = [(row["booking_date"], row["bank_ref"]) for row in ds.bank_b]
    assert keys == sorted(keys)
    assert ds.bank_b
    for row in ds.bank_b:
        assert row["account_id"] == account["account_id"]
        assert (row["direction"], row["currency"]) == ("CR", "INR")
        assert row["booking_date"] == row["value_date"]
        assert ref.business[d(row["value_date"])]
        assert row["narrative"] == f"SETTLEMENT {row['settlement_ref']} {row['merchant_id']}"
        assert re.fullmatch(r"BRB\d{11}", row["bank_ref"])
        balance += Decimal(row["amount"])
        assert Decimal(row["running_balance"]) == balance


def test_bank_csv_files_cover_every_month_of_the_window(ds: Dataset) -> None:
    first, last = statement_window(ds.cfg)
    months = sorted(
        {(first + timedelta(days=i)).strftime("%Y-%m") for i in range((last - first).days + 1)}
    )
    files = sorted((ds.root / "ledgers" / "bank").glob("bank_b_*.csv"))
    assert [p.name for p in files] == [f"bank_b_BNKB0001_{m}.csv" for m in months]
    for path in files:
        month = path.stem.rsplit("_", 1)[1]
        assert all(row["booking_date"].startswith(month) for row in read_csv(path))


def test_every_batch_has_exactly_one_bank_line_on_its_expected_date(
    ds: Dataset, ref: Reference
) -> None:
    lines = ds.bank_lines()
    by_batch = defaultdict(list)
    for line in lines:
        by_batch[line["settlement_ref"]].append(line)
    batches = ds.batches()
    assert set(by_batch) == set(batches)
    for batch_id, rows in batches.items():
        (line,) = by_batch[batch_id]
        assert line["value_date"] == rows[0]["expected_settlement_date"]
        assert line["merchant_id"] == rows[0]["merchant_id"]
        bank = ref.merchants[rows[0]["merchant_id"]]["bank"]
        assert line["bank_ref"].startswith("BRA" if bank == "A_MT940" else "BRB")
    refs = [line["bank_ref"] for line in lines]
    assert len(set(refs)) == len(refs)


def test_inr_bank_equals_batch_net(ds: Dataset) -> None:
    lines = {line["settlement_ref"]: line for line in ds.bank_lines()}
    checked = 0
    for batch_id, rows in ds.batches().items():
        if rows[0]["currency"] != "INR":
            continue
        line = lines[batch_id]
        net = sum((Decimal(r["net_amount"]) for r in rows), ZERO)
        assert Decimal(line["amount"]) == net > 0
        assert (line["orig_currency"], line["orig_amount"], line["fx_rate_applied"]) == ("", "", "")
        checked += 1
    assert checked


def test_fx_bank_within_clean_spread(ds: Dataset, ref: Reference) -> None:
    lo, hi = ds.cfg.fx_clean_spread_bps
    lines = {line["settlement_ref"]: line for line in ds.bank_lines()}
    currencies = set()
    for batch_id, rows in ds.batches().items():
        currency = rows[0]["currency"]
        if currency == "INR":
            continue
        currencies.add(currency)
        line = lines[batch_id]
        net = sum((Decimal(r["net_amount"]) for r in rows), ZERO)
        assert line["orig_currency"] == currency
        assert Decimal(line["orig_amount"]) == net > 0
        assert re.fullmatch(r"\d+\.\d{10}", line["fx_rate_applied"])
        rate = Decimal(line["fx_rate_applied"])
        _, mid = ref.snapshot(currency, d(line["value_date"]))
        spreads = [s for s in range(lo, hi + 1) if rate * 10_000 == mid * (10_000 - s)]
        assert len(spreads) == 1, (batch_id, rate, mid)
        assert Decimal(line["amount"]) == half_even(net * rate)
    assert currencies


def test_the_even_mix_dataset_covers_every_currency(ds: Dataset) -> None:
    currencies = {row["currency"] for row in ds.gateway}
    expected = {c for c, weight in ds.cfg.currency_mix_bps.weights().items() if weight >= 2500}
    assert currencies >= expected
    assert currencies <= {"INR", "USD", "EUR", "AED"}


# ---------------------------------------------------------------- general ledger


def test_gl_files_are_per_month_and_ordered(ds: Dataset) -> None:
    first, last = statement_window(ds.cfg)
    months = sorted(
        {(first + timedelta(days=i)).strftime("%Y-%m") for i in range((last - first).days + 1)}
    )
    files = sorted((ds.root / "ledgers" / "erp").glob("*.csv"))
    assert [p.name for p in files] == [f"gl_journal_lines_{m}.csv" for m in months]
    keys = [(r["posting_date"], r["journal_id"], int(r["line_no"])) for r in ds.gl]
    assert keys == sorted(keys)
    for path in files:
        month = path.stem.removeprefix("gl_journal_lines_")
        assert all(row["posting_date"].startswith(month) for row in read_csv(path))


def test_every_gl_journal_balances_functional(ds: Dataset) -> None:
    journals = ds.journals()
    assert len(journals) == ds.summary.gl_journals
    for journal_id, lines in journals.items():
        assert re.fullmatch(r"JE\d{10}", journal_id)
        assert [int(line["line_no"]) for line in lines] == list(range(1, len(lines) + 1))
        assert sum((Decimal(line["functional_amount"]) for line in lines), ZERO) == 0
        assert {line["functional_currency"] for line in lines} == {"INR"}
        assert (
            len({(line["journal_type"], line["posting_date"], line["reference"]) for line in lines})
            == 1
        )


def test_every_gateway_row_has_one_txn_journal_at_the_business_date_snapshot(
    ds: Dataset, ref: Reference
) -> None:
    txn_journals = {
        lines[0]["reference"]: lines
        for lines in ds.journals().values()
        if lines[0]["journal_type"] == "GATEWAY_TXN"
    }
    assert len(txn_journals) == ds.rows
    for row in ds.gateway:
        line1, line2 = txn_journals[row["gateway_txn_id"]]
        gross = Decimal(row["gross_amount"])
        currency = row["currency"]
        if currency == "INR":
            snapshot_id, rate = "", Decimal(1)
        else:
            snapshot_id, rate = ref.snapshot(currency, d(row["business_date"]))
        functional = half_even(gross * rate)
        assert (line1["account_code"], line2["account_code"]) == ("1200", "4000")
        for line, sign in ((line1, 1), (line2, -1)):
            assert line["posting_date"] == row["business_date"]
            assert line["currency"] == currency
            assert Decimal(line["amount"]) == sign * gross
            assert Decimal(line["functional_amount"]) == sign * functional
            assert Decimal(line["fx_rate"]) == rate
            assert re.fullmatch(r"\d+\.\d{6}", line["fx_rate"])
            assert line["fx_snapshot_id"] == snapshot_id


def test_settlement_journal_per_batch(ds: Dataset, ref: Reference) -> None:
    accounts = {a["bank"]: a["gl_account_code"] for a in ds.ref["bank_accounts"]}
    lines_by_batch = {line["settlement_ref"]: line for line in ds.bank_lines()}
    txn_functional = {
        lines[0]["reference"]: Decimal(lines[0]["functional_amount"])
        for lines in ds.journals().values()
        if lines[0]["journal_type"] == "GATEWAY_TXN"
    }
    settlements = {
        lines[0]["reference"]: lines
        for lines in ds.journals().values()
        if lines[0]["journal_type"] == "SETTLEMENT"
    }
    batches = ds.batches()
    assert set(settlements) == set(batches)
    residual_lines = 0
    for batch_id, rows in batches.items():
        journal = settlements[batch_id]
        bank_line = lines_by_batch[batch_id]
        currency = rows[0]["currency"]
        bank = ref.merchants[rows[0]["merchant_id"]]["bank"]
        assert {line["posting_date"] for line in journal} == {bank_line["value_date"]}
        codes = [line["account_code"] for line in journal]
        assert codes[:4] == [accounts[bank], "5100", "1300", "1200"]
        bank_gl, mdr, gst, clearing = journal[:4]
        assert (bank_gl["currency"], Decimal(bank_gl["amount"])) == (
            "INR",
            Decimal(bank_line["amount"]),
        )
        assert Decimal(bank_gl["functional_amount"]) == Decimal(bank_line["amount"])
        if currency == "INR":
            snapshot_id, rate = "", Decimal(1)
        else:
            snapshot_id, rate = ref.snapshot(currency, d(bank_line["value_date"]))
        for line, column in ((mdr, "mdr_fee"), (gst, "gst_on_mdr")):
            total = sum((Decimal(r[column]) for r in rows), ZERO)
            assert (line["currency"], Decimal(line["amount"])) == (currency, total)
            assert Decimal(line["functional_amount"]) == half_even(total * rate)
            assert (Decimal(line["fx_rate"]), line["fx_snapshot_id"]) == (rate, snapshot_id)
        gross = sum((Decimal(r["gross_amount"]) for r in rows), ZERO)
        functional = sum((txn_functional[r["gateway_txn_id"]] for r in rows), ZERO)
        assert (clearing["currency"], Decimal(clearing["amount"])) == (currency, -gross)
        assert Decimal(clearing["functional_amount"]) == -functional
        assert (clearing["fx_rate"], clearing["fx_snapshot_id"]) == ("", "")
        if currency == "INR":
            assert len(journal) == 4  # clean INR batches leave no residual for 1999 Suspense
        elif len(journal) == 5:
            residual_lines += 1
            assert journal[4]["account_code"] == "7100"
            assert journal[4]["currency"] == "INR"
            assert Decimal(journal[4]["amount"]) != 0
    assert residual_lines


# ---------------------------------------------------------------- reference, run, formats


def test_reference_files(ds: Dataset, ref: Reference) -> None:
    assert [m["merchant_id"] for m in ds.ref["merchants"]] == [f"MID{n:04d}" for n in range(1, 41)]
    days = sorted(ref.business)
    assert days == [days[0] + timedelta(days=i) for i in range(len(days))]
    # Calendar window (contract section 1): 14 days before the period to one day after
    # the statement window.
    assert days[0] == ds.cfg.start_date - timedelta(days=14)
    assert days[-1] == statement_window(ds.cfg)[1] + timedelta(days=1)
    for row in ds.ref["business_calendar"]:
        day = d(row["date"])
        expected = (
            "WEEKEND" if day.weekday() >= 5 else "HOLIDAY" if day in ds.cfg.holidays else "BUSINESS"
        )
        assert row["day_type"] == expected
        assert row["is_business_day"] == ("true" if expected == "BUSINESS" else "false")
    for row in ds.ref["fx_snapshots"]:
        assert row["snapshot_id"] == f"FXS-{row['valid_date'].replace('-', '')}-{row['currency']}"
        assert ref.business[d(row["valid_date"])]
        assert re.fullmatch(r"\d+\.\d{6}", row["mid_rate"])
    assert {a["account_code"] for a in ds.ref["chart_of_accounts"]} >= {
        "1101",
        "1102",
        "1200",
        "4000",
    }


def _contract_columns(section: str) -> list[str]:
    text = CONTRACT.read_text(encoding="utf-8")
    body = text.split(f"\n## {section}")[1].split("\n## ")[0]
    rows = body.split("| Column | Meaning |\n|---|---|\n")[1].split("\n\n")[0].splitlines()
    return [name for row in rows for name in re.findall(r"`([a-z_]+)`", row.split("|")[1])]


def _contract_reference_columns() -> dict[str, list[str]]:
    text = CONTRACT.read_text(encoding="utf-8")
    body = text.split("\n## 3.")[1].split("\n## ")[0]
    found: dict[str, list[str]] = {}
    for row in body.splitlines():
        match = re.match(r"\| `(\w+)\.csv` \| `([^`]+)` \|", row)
        if match:
            found[match.group(1)] = [c.strip() for c in match.group(2).split(",")]
    return found


def test_file_headers_match_the_contract(ds: Dataset) -> None:
    ledgers = ds.root / "ledgers"
    gateway = sorted((ledgers / "gateway").glob("*.csv"))[0]
    assert header(gateway) == _contract_columns("2.")
    bank_b = sorted((ledgers / "bank").glob("bank_b_*.csv"))[0]
    assert header(bank_b) == _contract_columns("5.")
    gl = sorted((ledgers / "erp").glob("*.csv"))[0]
    assert header(gl) == _contract_columns("6.")
    expected = _contract_reference_columns()
    assert sorted(expected) == sorted(ds.ref)
    for name, columns in expected.items():
        assert header(ds.root / "reference" / f"{name}.csv") == columns


def test_csv_files_use_lf_and_utf8_without_bom(ds: Dataset) -> None:
    for path in ds.root.rglob("*.csv"):
        data = path.read_bytes()
        assert b"\r" not in data, path
        assert not data.startswith(b"\xef\xbb\xbf")
        data.decode("utf-8")


def test_run_dir_holds_the_effective_configs(ds: Dataset) -> None:
    run = ds.root / "run"
    assert sorted(p.name for p in run.iterdir()) == [
        "generator.config.yaml",
        "tolerances.config.yaml",
    ]
    assert load_generator_config(run / "generator.config.yaml") == ds.cfg
    assert (run / "tolerances.config.yaml").read_bytes() == TOL_PATH.read_bytes()


def test_summary_counts_and_file_hashes(ds: Dataset) -> None:
    summary = ds.summary
    assert (summary.seed, summary.rows) == (ds.seed, ds.rows)
    assert summary.bank_lines == len(ds.bank_lines())
    files = sorted(p.relative_to(ds.root).as_posix() for p in ds.root.rglob("*") if p.is_file())
    assert "run.json" in files  # written last; it hashes every other file
    assert sorted(summary.files) == [name for name in files if name != "run.json"]
    for relpath, digest in summary.files.items():
        assert hashlib.sha256((ds.root / relpath).read_bytes()).hexdigest() == digest


# ---------------------------------------------------------------- determinism, tree hash


def test_chaos_determinism_same_seed(ds: Dataset, tmp_path: Path) -> None:
    again = tmp_path / "again"
    generate(ds.seed, ds.rows, again, ds.cfg)
    everything = tree_sha256(ds.root, lambda _: True)
    assert tree_sha256(again, lambda _: True) == everything
    other = tmp_path / "seed43"
    generate(ds.seed + 1, ds.rows, other, ds.cfg)
    assert tree_sha256(other, lambda _: True) != everything


def test_generate_refuses_a_non_empty_out_dir(tmp_path: Path) -> None:
    (tmp_path / "keep.txt").write_bytes(b"x")
    with pytest.raises(FileExistsError, match="not empty"):
        generate(42, 50, tmp_path, CFG)


def test_generate_accepts_an_existing_empty_out_dir(tmp_path: Path) -> None:
    summary = generate(42, 50, tmp_path, CFG)
    assert (summary.rows, summary.batches) == (50, 1)


def test_tree_sha256_is_order_independent_and_filters(tmp_path: Path) -> None:
    (tmp_path / "b").mkdir()
    (tmp_path / "b" / "x.csv").write_bytes(b"1\n")
    (tmp_path / "a.csv").write_bytes(b"2\n")
    (tmp_path / "skip.pdf").write_bytes(b"3")
    only_csv = tree_sha256(tmp_path, lambda rel: rel.endswith(".csv"))
    (tmp_path / "skip.pdf").write_bytes(b"changed")
    assert tree_sha256(tmp_path, lambda rel: rel.endswith(".csv")) == only_csv
    (tmp_path / "b" / "x.csv").write_bytes(b"1 \n")
    assert tree_sha256(tmp_path, lambda rel: rel.endswith(".csv")) != only_csv


def test_tree_sha256_recipe(tmp_path: Path) -> None:
    (tmp_path / "d").mkdir()
    (tmp_path / "d" / "f.txt").write_bytes(b"abc")
    digest = hashlib.sha256(b"abc").hexdigest()
    expected = hashlib.sha256(f'[["d/f.txt","{digest}"]]'.encode()).hexdigest()
    assert tree_sha256(tmp_path, lambda _: True) == expected
