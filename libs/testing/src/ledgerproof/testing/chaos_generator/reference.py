"""Reference data shared by all ledgers: merchants, rate card, FX snapshots, accounts.

Each part draws from its own named RNG stream, so changing one (e.g. the merchant count)
never shifts another. The FX walk uses integer basis-point steps and exact half-even
rounding to 6 dp; AED is derived every day from USD through the configured peg.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, localcontext
from importlib import resources
from typing import Final

import yaml

from ledgerproof.core.currency import Currency, get_currency
from ledgerproof.core.money import MONEY_CONTEXT, Money
from ledgerproof.testing.chaos_generator import ids
from ledgerproof.testing.chaos_generator.calendar import BusinessCalendar, calendar_from_config
from ledgerproof.testing.chaos_generator.config import GeneratorConfig
from ledgerproof.testing.chaos_generator.fees import divide_round_half_even
from ledgerproof.testing.chaos_generator.rng import derive_rng, weighted_index

PAYMENT_METHODS: Final = ("CARD", "NETBANKING", "WALLET")
BANKS: Final = ("A_MT940", "B_CSV")
FOREIGN_CURRENCIES: Final = ("USD", "EUR", "AED")
FX_PLACES: Final = 6
#: Share of (merchant, method) rate-card lines that get an announced mid-period change.
RATE_CHANGE_ONE_IN: Final = 4
#: An announced change takes effect at least this many days inside the period.
RATE_CHANGE_MARGIN_DAYS: Final = 15


class RateCardLookupError(LookupError):
    """No rate-card entry is effective for the merchant, method and date."""


class FxLookupError(LookupError):
    """No FX snapshot is valid for the currency and date."""


@dataclass(frozen=True, slots=True)
class Merchant:
    merchant_id: str
    merchant_name: str
    bank: str
    settlement_cycle_bd: int


@dataclass(frozen=True, slots=True)
class RateCardEntry:
    merchant_id: str
    payment_method: str
    effective_from: date
    mdr_bps: int


@dataclass(frozen=True)
class RateCard:
    """Contracted MDR per (merchant, method), including announced changes."""

    entries: tuple[RateCardEntry, ...]
    _index: dict[tuple[str, str], tuple[list[date], list[int]]] = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        index: dict[tuple[str, str], tuple[list[date], list[int]]] = {}
        for entry in sorted(self.entries, key=lambda e: e.effective_from):
            dates, values = index.setdefault((entry.merchant_id, entry.payment_method), ([], []))
            dates.append(entry.effective_from)
            values.append(entry.mdr_bps)
        object.__setattr__(self, "_index", index)

    def mdr_bps(self, merchant_id: str, payment_method: str, d: date) -> int:
        """The contracted rate effective on ``d`` (latest ``effective_from <= d``)."""
        dates, values = self._index.get((merchant_id, payment_method), ([], []))
        position = bisect.bisect_right(dates, d)
        if position == 0:
            msg = f"no rate-card entry for {merchant_id}/{payment_method} effective on {d}"
            raise RateCardLookupError(msg)
        return values[position - 1]


@dataclass(frozen=True, slots=True)
class FxSnapshot:
    snapshot_id: str
    currency: str
    valid_date: date
    mid_rate: Decimal  # INR per 1 unit of ``currency``, 6 dp


@dataclass(frozen=True)
class FxTable:
    """Business-day INR mid rates per foreign currency."""

    snapshots: tuple[FxSnapshot, ...]
    _index: dict[str, tuple[list[date], list[FxSnapshot]]] = field(
        init=False, repr=False, compare=False
    )

    def __post_init__(self) -> None:
        index: dict[str, tuple[list[date], list[FxSnapshot]]] = {}
        for snap in sorted(self.snapshots, key=lambda s: s.valid_date):
            dates, snaps = index.setdefault(snap.currency, ([], []))
            dates.append(snap.valid_date)
            snaps.append(snap)
        object.__setattr__(self, "_index", index)

    def valid_at(self, currency: str, d: date) -> FxSnapshot:
        """The snapshot with the latest ``valid_date <= d`` (C-8)."""
        dates, snaps = self._index.get(currency, ([], []))
        position = bisect.bisect_right(dates, d)
        if position == 0:
            msg = f"no {currency} FX snapshot valid on {d}"
            raise FxLookupError(msg)
        return snaps[position - 1]

    def rate_to_inr(self, currency: str, d: date) -> tuple[Decimal, str | None]:
        """``(rate, snapshot_id)``; INR converts at exactly 1 with no snapshot."""
        if currency == "INR":
            return Decimal(1), None
        snap = self.valid_at(currency, d)
        return snap.mid_rate, snap.snapshot_id


@dataclass(frozen=True, slots=True)
class BankAccount:
    account_id: str
    bank: str
    bank_name: str
    currency: Currency
    gl_account_code: str
    opening_balance: Money


@dataclass(frozen=True, slots=True)
class GlAccount:
    account_code: str
    account_name: str
    account_type: str


CHART_OF_ACCOUNTS: Final = (
    GlAccount("1101", "Bank A settlement account", "ASSET"),
    GlAccount("1102", "Bank B settlement account", "ASSET"),
    GlAccount("1200", "Gateway clearing", "ASSET"),
    GlAccount("1300", "GST input credit", "ASSET"),
    GlAccount("1999", "Suspense", "ASSET"),
    GlAccount("4000", "Sales revenue", "INCOME"),
    GlAccount("5100", "Payment processing fees (MDR)", "EXPENSE"),
    GlAccount("7100", "Realised FX gain/loss", "EXPENSE"),
)

_OPENING_BALANCE: Final = "1000000.00"
BANK_ACCOUNTS: Final = (
    BankAccount(
        "BNKA0001",
        "A_MT940",
        "Sandbox Bank A",
        get_currency("INR"),
        "1101",
        Money.of(_OPENING_BALANCE, "INR"),
    ),
    BankAccount(
        "BNKB0001",
        "B_CSV",
        "Sandbox Bank B",
        get_currency("INR"),
        "1102",
        Money.of(_OPENING_BALANCE, "INR"),
    ),
)


@dataclass(frozen=True, slots=True)
class ReferenceData:
    calendar: BusinessCalendar
    merchants: tuple[Merchant, ...]
    rate_card: RateCard
    fx: FxTable
    bank_accounts: tuple[BankAccount, ...]
    chart_of_accounts: tuple[GlAccount, ...]

    def bank_account(self, bank: str) -> BankAccount:
        return next(a for a in self.bank_accounts if a.bank == bank)


def _name_parts() -> dict[str, list[str]]:
    text = (
        resources.files("ledgerproof.testing.chaos_generator")
        .joinpath("data", "name_parts.v1.yaml")
        .read_text(encoding="utf-8")
    )
    data = yaml.safe_load(text)
    return {
        key: [str(part) for part in data[key]] for key in ("prefixes", "cores", "kinds", "suffixes")
    }


def merchant_names(seed: int, count: int) -> list[str]:
    """``count`` distinct synthetic names, drawn without replacement."""
    parts = _name_parts()
    sizes = [len(parts[k]) for k in ("prefixes", "cores", "kinds", "suffixes")]
    total = sizes[0] * sizes[1] * sizes[2] * sizes[3]
    names: list[str] = []
    for code in derive_rng(seed, "reference", "merchant-names").sample(range(total), count):
        rest, s = divmod(code, sizes[3])
        rest, k = divmod(rest, sizes[2])
        p, c = divmod(rest, sizes[1])
        names.append(
            f"{parts['prefixes'][p]} {parts['cores'][c]} {parts['kinds'][k]} {parts['suffixes'][s]}"
        )
    return names


def _merchants(cfg: GeneratorConfig, seed: int) -> tuple[Merchant, ...]:
    bank_weights = [cfg.bank_split_bps.weights()[b] for b in BANKS]
    merchants: list[Merchant] = []
    for n, name in enumerate(merchant_names(seed, cfg.merchants), start=1):
        merchant_id = ids.merchant_id(n)
        rng = derive_rng(seed, "reference", "merchant", merchant_id)
        bank = BANKS[weighted_index(rng, bank_weights)]
        merchants.append(Merchant(merchant_id, name, bank, rng.choice(cfg.settlement_cycle_bd)))
    return tuple(merchants)


def _rate_card(cfg: GeneratorConfig, seed: int, merchants: tuple[Merchant, ...]) -> RateCard:
    lo, hi = cfg.mdr_bps_range
    latest_change = cfg.days - RATE_CHANGE_MARGIN_DAYS
    entries: list[RateCardEntry] = []
    for merchant in merchants:
        for method in PAYMENT_METHODS:
            rng = derive_rng(seed, "reference", "rate-card", merchant.merchant_id, method)
            initial = rng.randint(lo, hi)
            entries.append(RateCardEntry(merchant.merchant_id, method, cfg.start_date, initial))
            announced = rng.randrange(RATE_CHANGE_ONE_IN) == 0
            if announced and lo < hi and latest_change > RATE_CHANGE_MARGIN_DAYS:
                offset = rng.randint(RATE_CHANGE_MARGIN_DAYS, latest_change)
                changed = rng.choice([bps for bps in range(lo, hi + 1) if bps != initial])
                entries.append(
                    RateCardEntry(
                        merchant.merchant_id,
                        method,
                        cfg.start_date + timedelta(days=offset),
                        changed,
                    )
                )
    return RateCard(tuple(entries))


def _walk(
    start: Decimal, days: list[date], step_max: int, seed: int, currency: str
) -> list[Decimal]:
    """Daily mid rates: each business day moves by an integer step in +/- step_max bps."""
    rng = derive_rng(seed, "reference", "fx", currency)
    mid = divide_round_half_even(start, Decimal(1), FX_PLACES)
    mids: list[Decimal] = []
    for i, _ in enumerate(days):
        if i:
            step = rng.randint(-step_max, step_max)
            with localcontext(MONEY_CONTEXT):  # exact product, or it raises
                scaled = mid * (10_000 + step)
            mid = divide_round_half_even(scaled, Decimal(10_000), FX_PLACES)
        mids.append(mid)
    return mids


def _fx_table(cfg: GeneratorConfig, seed: int, calendar: BusinessCalendar) -> FxTable:
    days = calendar.business_days(calendar.first, calendar.last)
    step = cfg.fx_daily_step_bps_max
    usd = _walk(cfg.fx_start_mid.USD, days, step, seed, "USD")
    eur = _walk(cfg.fx_start_mid.EUR, days, step, seed, "EUR")
    aed = [divide_round_half_even(mid, cfg.aed_usd_peg, FX_PLACES) for mid in usd]
    snapshots = [
        FxSnapshot(ids.snapshot_id(currency, day), currency, day, mid)
        for currency, mids in (("USD", usd), ("EUR", eur), ("AED", aed))
        for day, mid in zip(days, mids, strict=True)
    ]
    return FxTable(tuple(snapshots))


def build_reference(cfg: GeneratorConfig, seed: int) -> ReferenceData:
    calendar = calendar_from_config(cfg)
    merchants = _merchants(cfg, seed)
    return ReferenceData(
        calendar=calendar,
        merchants=merchants,
        rate_card=_rate_card(cfg, seed, merchants),
        fx=_fx_table(cfg, seed, calendar),
        bank_accounts=BANK_ACCOUNTS,
        chart_of_accounts=CHART_OF_ACCOUNTS,
    )
