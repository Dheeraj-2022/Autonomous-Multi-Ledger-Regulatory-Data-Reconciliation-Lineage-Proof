"""Reference data: merchants, rate card (with announced changes), FX snapshots, accounts."""

from __future__ import annotations

import itertools
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext
from pathlib import Path

import pytest

from ledgerproof.testing.chaos_generator.config import load_generator_config
from ledgerproof.testing.chaos_generator.reference import (
    BANKS,
    PAYMENT_METHODS,
    FxLookupError,
    RateCardLookupError,
    ReferenceData,
    build_reference,
)

ROOT = Path(__file__).resolve().parents[3]
CFG = load_generator_config(ROOT / "config" / "generator" / "default.v1.yaml")


@pytest.fixture(scope="module")
def ref() -> ReferenceData:
    return build_reference(CFG, seed=42)


def d(text: str) -> date:
    return date.fromisoformat(text)


def test_reference_is_deterministic_per_seed(ref: ReferenceData) -> None:
    assert build_reference(CFG, seed=42) == ref
    assert build_reference(CFG, seed=43) != ref


def test_merchants(ref: ReferenceData) -> None:
    ids = [m.merchant_id for m in ref.merchants]
    assert ids == [f"MID{n:04d}" for n in range(1, 41)]
    assert len({m.merchant_name for m in ref.merchants}) == 40  # names are unique
    assert {m.bank for m in ref.merchants} == set(BANKS)
    assert {m.settlement_cycle_bd for m in ref.merchants} <= set(CFG.settlement_cycle_bd)
    for merchant in ref.merchants:
        assert merchant.merchant_name.strip() == merchant.merchant_name
        assert merchant.merchant_name


def test_bank_accounts_and_chart_of_accounts(ref: ReferenceData) -> None:
    assert [(a.bank, a.currency.code) for a in ref.bank_accounts] == [
        ("A_MT940", "INR"),
        ("B_CSV", "INR"),
    ]
    codes = {a.account_code: a.account_name for a in ref.chart_of_accounts}
    for code in ("1200", "4000", "5100", "1300", "7100", "1999"):
        assert code in codes
    for account in ref.bank_accounts:
        assert account.gl_account_code in codes
        assert account.opening_balance.currency.code == "INR"
    assert ref.bank_account("B_CSV").bank == "B_CSV"


def test_rate_card_values_are_in_range_and_cover_every_method(ref: ReferenceData) -> None:
    lo, hi = CFG.mdr_bps_range
    pairs = {(e.merchant_id, e.payment_method) for e in ref.rate_card.entries}
    assert pairs == {(m.merchant_id, p) for m in ref.merchants for p in PAYMENT_METHODS}
    for entry in ref.rate_card.entries:
        assert lo <= entry.mdr_bps <= hi


def test_rate_card_has_announced_mid_period_changes(ref: ReferenceData) -> None:
    starts = [e for e in ref.rate_card.entries if e.effective_from == CFG.start_date]
    changes = [e for e in ref.rate_card.entries if e.effective_from > CFG.start_date]
    assert len(starts) == 40 * 3
    assert changes, "some merchants must have an announced rate change"
    period_end = CFG.start_date + timedelta(days=CFG.days)
    for change in changes:
        assert CFG.start_date < change.effective_from < period_end
        before = ref.rate_card.mdr_bps(
            change.merchant_id, change.payment_method, change.effective_from - timedelta(days=1)
        )
        after = ref.rate_card.mdr_bps(
            change.merchant_id, change.payment_method, change.effective_from
        )
        assert after == change.mdr_bps
        assert before != after


def test_rate_card_lookup_before_the_first_entry_raises(ref: ReferenceData) -> None:
    with pytest.raises(RateCardLookupError, match="MID0001"):
        ref.rate_card.mdr_bps("MID0001", "CARD", CFG.start_date - timedelta(days=1))
    with pytest.raises(RateCardLookupError, match="MID9999"):
        ref.rate_card.mdr_bps("MID9999", "CARD", CFG.start_date)


def test_fx_snapshots_exist_on_business_days_only(ref: ReferenceData) -> None:
    cal = ref.calendar
    for snap in ref.fx.snapshots:
        assert cal.is_business_day(snap.valid_date)
        assert snap.snapshot_id == f"FXS-{snap.valid_date:%Y%m%d}-{snap.currency}"
        assert snap.mid_rate.as_tuple().exponent == -6
    business_days = cal.business_days(cal.first, cal.last)
    for ccy in ("USD", "EUR", "AED"):
        assert [s.valid_date for s in ref.fx.snapshots if s.currency == ccy] == business_days


def test_fx_opens_at_the_configured_mid(ref: ReferenceData) -> None:
    first = ref.calendar.roll_forward(ref.calendar.first)
    assert ref.fx.valid_at("USD", first).mid_rate == Decimal("83.250000")
    assert ref.fx.valid_at("EUR", first).mid_rate == Decimal("90.100000")


def test_fx_daily_steps_stay_within_the_configured_bound(ref: ReferenceData) -> None:
    bound = Decimal(CFG.fx_daily_step_bps_max) / 10000
    for ccy in ("USD", "EUR"):
        mids = [s.mid_rate for s in ref.fx.snapshots if s.currency == ccy]
        assert len(set(mids)) > 10  # it actually moves
        for prev, cur in itertools.pairwise(mids):
            # 6-dp rounding can add at most half a micro-unit to the step.
            assert abs(cur - prev) <= prev * bound + Decimal("0.0000005")


def test_aed_is_derived_from_usd_through_the_peg(ref: ReferenceData) -> None:
    usd = {s.valid_date: s.mid_rate for s in ref.fx.snapshots if s.currency == "USD"}
    for snap in (s for s in ref.fx.snapshots if s.currency == "AED"):
        with localcontext(Context(prec=60)):
            expected = (usd[snap.valid_date] / Decimal("3.6725")).quantize(
                Decimal("0.000001"), rounding=ROUND_HALF_EVEN
            )
        assert snap.mid_rate == expected


def test_a_saturday_lookup_returns_fridays_snapshot(ref: ReferenceData) -> None:
    assert ref.fx.valid_at("USD", d("2026-01-03")).snapshot_id == "FXS-20260102-USD"


def test_a_lookup_across_a_holiday_weekend_returns_the_last_business_day(
    ref: ReferenceData,
) -> None:
    # 2026-04-03 (Friday) is a holiday: Sunday 04-05 resolves to Thursday 04-02.
    assert ref.fx.valid_at("EUR", d("2026-04-05")).snapshot_id == "FXS-20260402-EUR"


def test_fx_lookup_outside_the_table_raises(ref: ReferenceData) -> None:
    with pytest.raises(FxLookupError, match="USD"):
        ref.fx.valid_at("USD", ref.calendar.first - timedelta(days=1))
    with pytest.raises(FxLookupError, match="INR"):
        ref.fx.valid_at("INR", CFG.start_date)


def test_rate_to_inr_is_one_for_inr_and_the_snapshot_otherwise(ref: ReferenceData) -> None:
    assert ref.fx.rate_to_inr("INR", CFG.start_date) == (Decimal(1), None)
    rate, snapshot_id = ref.fx.rate_to_inr("USD", d("2026-01-03"))
    assert snapshot_id == "FXS-20260102-USD"
    assert rate == ref.fx.valid_at("USD", d("2026-01-02")).mid_rate
