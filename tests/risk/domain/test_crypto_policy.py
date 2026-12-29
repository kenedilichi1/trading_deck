from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS
from desk.risk.domain.crypto_policy import (
    CryptoExposure,
    CryptoKillSwitch,
    CryptoLeverage,
    CryptoLossLimits,
    CryptoOpenPosition,
    CryptoPerTrade,
    CryptoRiskBook,
    CryptoRiskPolicy,
    evaluate_crypto_risk,
)
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side


def valid_raw_policy() -> dict[str, Any]:
    return {
        "account_mode": "testnet",
        "allowed_pairs": ["BTCUSDT", "ETHUSDT"],
        "per_trade": {
            "risk_pct": "0.5",
            "max_risk_pct": "1.0",
            "min_stop_pct": "0.1",
        },
        "leverage": {
            "default_leverage": "1",
            "max_leverage": "2",
        },
        "loss_limits": {
            "daily_loss_pct": "3.0",
            "weekly_loss_pct": "6.0",
            "max_drawdown_pct": "15.0",
        },
        "exposure": {
            "max_open_positions": 2,
            "max_group_risk_pct": "1.5",
            "correlated_groups": {"btc_eth": ["BTCUSDT", "ETHUSDT"]},
        },
        "kill_switch": {
            "flag_file": "runtime/KILL_CRYPTO",
            "global_flag_file": "runtime/KILL",
        },
    }


def make_policy() -> CryptoRiskPolicy:
    return CryptoRiskPolicy.model_validate(valid_raw_policy())


def make_book(
    *,
    equity: str = "10000",
    day_start: str | None = None,
    week_start: str | None = None,
    peak: str | None = None,
    utc_day: date = date(2026, 4, 15),
    utc_week_start: date = date(2026, 4, 13),
    open_positions: tuple[CryptoOpenPosition, ...] = (),
) -> CryptoRiskBook:
    eq = Decimal(equity)
    return CryptoRiskBook(
        equity=Money(amount=eq, currency="USDT"),
        day_start_equity=Decimal(day_start) if day_start is not None else eq,
        week_start_equity=Decimal(week_start) if week_start is not None else eq,
        peak_equity=Decimal(peak) if peak is not None else eq,
        utc_day=utc_day,
        utc_week_start=utc_week_start,
        open_positions=open_positions,
    )


# --- CryptoRiskPolicy validation ---


def test_valid_policy_parses_exact_decimals_and_defaults() -> None:
    raw = valid_raw_policy()
    raw.pop("account_mode")
    policy = CryptoRiskPolicy.model_validate(raw)
    assert policy.account_mode == "testnet"
    assert isinstance(policy.per_trade.risk_pct, Decimal)
    assert policy.per_trade.risk_pct == Decimal("0.5")
    assert policy.leverage.max_leverage == Decimal("2")
    assert policy.loss_limits.max_drawdown_pct == Decimal("15.0")
    assert policy.kill_switch.flag_file == Path("runtime/KILL_CRYPTO")
    assert policy.kill_switch.global_flag_file == Path("runtime/KILL")


@pytest.mark.parametrize("mode", ["paper", "testnet", "live"])
def test_valid_account_modes(mode: str) -> None:
    raw = valid_raw_policy()
    raw["account_mode"] = mode
    assert CryptoRiskPolicy.model_validate(raw).account_mode == mode


@pytest.mark.parametrize("mode", ["demo", "prod", ""])
def test_invalid_account_modes_rejected(mode: str) -> None:
    raw = valid_raw_policy()
    raw["account_mode"] = mode
    with pytest.raises(ValidationError):
        CryptoRiskPolicy.model_validate(raw)


@pytest.mark.parametrize(
    "pairs",
    [
        [],
        ["EURUSD"],
        ["GBPUSD"],
        ["BTCUSDT", "EURUSD"],
        ["DOGEUSDT"],
        ["PEPEUSDT"],
        ["btcusdt"],
    ],
)
def test_allowed_pairs_rejects_fx_unknown_and_empty(pairs: list[str]) -> None:
    raw = valid_raw_policy()
    raw["allowed_pairs"] = pairs
    with pytest.raises(ValidationError):
        CryptoRiskPolicy.model_validate(raw)


def test_allowed_pairs_accepts_all_known_crypto_instruments() -> None:
    raw = valid_raw_policy()
    raw["allowed_pairs"] = sorted(CRYPTO_INSTRUMENTS)
    policy = CryptoRiskPolicy.model_validate(raw)
    assert set(policy.allowed_pairs) == set(CRYPTO_INSTRUMENTS)


@pytest.mark.parametrize(
    ("section", "key", "value"),
    [
        ("per_trade", "risk_pct", "0"),
        ("per_trade", "risk_pct", "-0.5"),
        ("per_trade", "risk_pct", "1.1"),
        ("per_trade", "max_risk_pct", "1.5"),
        ("per_trade", "min_stop_pct", "-0.1"),
        ("per_trade", "risk_pct", "NaN"),
        ("leverage", "default_leverage", "0"),
        ("leverage", "default_leverage", "3"),
        ("leverage", "max_leverage", "2.5"),
        ("leverage", "max_leverage", "NaN"),
        ("loss_limits", "daily_loss_pct", "0"),
        ("loss_limits", "daily_loss_pct", "3.5"),
        ("loss_limits", "weekly_loss_pct", "6.5"),
        ("loss_limits", "max_drawdown_pct", "15.5"),
        ("loss_limits", "daily_loss_pct", "NaN"),
        ("exposure", "max_open_positions", 0),
        ("exposure", "max_open_positions", 3),
        ("exposure", "max_group_risk_pct", "0"),
        ("exposure", "max_group_risk_pct", "-1"),
    ],
)
def test_out_of_bounds_values_rejected(section: str, key: str, value: object) -> None:
    raw = valid_raw_policy()
    raw[section][key] = value
    with pytest.raises(ValidationError):
        CryptoRiskPolicy.model_validate(raw)


def test_per_trade_risk_pct_exceeding_max_risk_pct_rejected() -> None:
    with pytest.raises(ValidationError):
        CryptoPerTrade(
            risk_pct=Decimal("0.8"),
            max_risk_pct=Decimal("0.5"),
            min_stop_pct=Decimal("0.1"),
        )


def test_leverage_default_exceeding_max_rejected() -> None:
    with pytest.raises(ValidationError):
        CryptoLeverage(default_leverage=Decimal("2"), max_leverage=Decimal("1"))


@pytest.mark.parametrize(
    ("daily", "weekly", "dd"),
    [
        ("3.0", "2.5", "15.0"),
        ("3.0", "6.0", "5.0"),
    ],
)
def test_loss_limits_ordering_enforced(daily: str, weekly: str, dd: str) -> None:
    with pytest.raises(ValidationError):
        CryptoLossLimits(
            daily_loss_pct=Decimal(daily),
            weekly_loss_pct=Decimal(weekly),
            max_drawdown_pct=Decimal(dd),
        )


@pytest.mark.parametrize("bad_symbol", ["EURUSD", "DOGEUSDT", "SOLUSDT"])
def test_correlated_groups_rejects_non_crypto_or_unknown_symbols(bad_symbol: str) -> None:
    with pytest.raises(ValidationError):
        CryptoExposure(
            max_open_positions=2,
            max_group_risk_pct=Decimal("1.5"),
            correlated_groups={"grp": ("BTCUSDT", bad_symbol)},
        )


def test_kill_switch_requires_distinct_flag_files() -> None:
    with pytest.raises(ValidationError):
        CryptoKillSwitch(
            flag_file=Path("runtime/KILL"),
            global_flag_file=Path("runtime/KILL"),
        )


def test_unknown_key_is_rejected() -> None:
    raw = valid_raw_policy()
    raw["per_trade"]["unknown_field"] = "1"
    with pytest.raises(ValidationError):
        CryptoRiskPolicy.model_validate(raw)


# --- CryptoRiskBook.roll_utc ---


def test_roll_utc_same_day_does_not_reset_baselines_even_after_ny_1700() -> None:
    # 2026-04-15 is Wednesday; 22:30 UTC is 18:30 NY (past FX 17:00 NY roll)
    book = make_book(
        equity="10000",
        day_start="10000",
        week_start="10000",
        peak="10200",
        utc_day=date(2026, 4, 15),
        utc_week_start=date(2026, 4, 13),
    )
    rolled = book.roll_utc(datetime(2026, 4, 15, 22, 30, tzinfo=UTC), Decimal("10500"))
    assert rolled.utc_day == date(2026, 4, 15)
    assert rolled.utc_week_start == date(2026, 4, 13)
    assert rolled.day_start_equity == Decimal("10000")
    assert rolled.week_start_equity == Decimal("10000")
    assert rolled.peak_equity == Decimal("10500")
    assert rolled.equity == Money(amount=Decimal("10500"), currency="USDT")


def test_roll_utc_resets_day_at_midnight_utc_without_resetting_week() -> None:
    # Wednesday -> Thursday 00:00 UTC
    book = make_book(
        equity="9800",
        day_start="10000",
        week_start="10200",
        peak="10500",
        utc_day=date(2026, 4, 15),
        utc_week_start=date(2026, 4, 13),
    )
    rolled = book.roll_utc(datetime(2026, 4, 16, 0, 0, tzinfo=UTC), Decimal("9900"))
    assert rolled.utc_day == date(2026, 4, 16)
    assert rolled.day_start_equity == Decimal("9900")
    assert rolled.utc_week_start == date(2026, 4, 13)
    assert rolled.week_start_equity == Decimal("10200")
    assert rolled.peak_equity == Decimal("10500")


def test_roll_utc_resets_day_and_week_on_monday_midnight_utc() -> None:
    # Sunday 2026-04-19 -> Monday 2026-04-20 00:00 UTC
    book = make_book(
        equity="9800",
        day_start="9900",
        week_start="10200",
        peak="10500",
        utc_day=date(2026, 4, 19),
        utc_week_start=date(2026, 4, 13),
    )
    rolled = book.roll_utc(datetime(2026, 4, 20, 0, 0, tzinfo=UTC), Decimal("9850"))
    assert rolled.utc_day == date(2026, 4, 20)
    assert rolled.utc_week_start == date(2026, 4, 20)
    assert rolled.day_start_equity == Decimal("9850")
    assert rolled.week_start_equity == Decimal("9850")
    assert rolled.peak_equity == Decimal("10500")


def test_roll_utc_converts_non_utc_aware_datetime_to_utc() -> None:
    # 2026-04-15 20:00 UTC-5 == 2026-04-16 01:00 UTC
    book = make_book(
        equity="10000",
        utc_day=date(2026, 4, 15),
        utc_week_start=date(2026, 4, 13),
    )
    est = timezone(timedelta(hours=-5))
    rolled = book.roll_utc(datetime(2026, 4, 15, 20, 0, tzinfo=est), Decimal("10100"))
    assert rolled.utc_day == date(2026, 4, 16)
    assert rolled.day_start_equity == Decimal("10100")


def test_roll_utc_rejects_naive_datetime() -> None:
    book = make_book()
    with pytest.raises(ValueError, match="timezone"):
        book.roll_utc(datetime(2026, 4, 15, 12, 0), Decimal("10000"))  # noqa: DTZ001


# --- evaluate_crypto_risk ---


def _eval(
    policy: CryptoRiskPolicy | None = None,
    book: CryptoRiskBook | None = None,
    **overrides: Any,
) -> Any:
    kwargs: dict[str, Any] = {
        "symbol": "BTCUSDT",
        "side": Side.BUY,
        "entry": Decimal("50000"),
        "stop": Decimal("49000"),
        "multiplier": Decimal("1"),
        "crypto_killed": False,
        "global_killed": False,
        "slippage_bps": Decimal("5"),
        "entry_fee_rate": Decimal("0.00055"),
        "exit_fee_rate": Decimal("0.00055"),
    }
    kwargs.update(overrides)
    return evaluate_crypto_risk(policy or make_policy(), book or make_book(), **kwargs)


def test_happy_path_approves_and_sizes_btc_trade() -> None:
    verdict = _eval()
    assert verdict.approved is True
    assert verdict.qty > Decimal(0)
    assert verdict.triggers_kill_switch is False
    # 0.5% of 10,000 = 50 USDT budget; stop distance ~1000 + fees/slippage -> qty ~0.046 BTC
    assert verdict.qty <= Decimal("0.050")


def test_global_kill_switch_rejects() -> None:
    verdict = _eval(global_killed=True)
    assert verdict.approved is False
    assert verdict.qty == Decimal(0)
    assert "global_kill_switch" in verdict.reasons
    assert verdict.triggers_kill_switch is False


def test_crypto_kill_switch_rejects() -> None:
    verdict = _eval(crypto_killed=True)
    assert verdict.approved is False
    assert verdict.qty == Decimal(0)
    assert "crypto_kill_switch" in verdict.reasons
    assert verdict.triggers_kill_switch is False


def test_disallowed_symbol_rejected() -> None:
    verdict = _eval(symbol="EURUSD")
    assert verdict.approved is False
    assert verdict.qty == Decimal(0)
    assert verdict.reasons


@pytest.mark.parametrize(
    "bad_mult",
    [Decimal("-0.1"), Decimal("1.01"), Decimal("NaN"), Decimal("Infinity")],
)
def test_invalid_multiplier_raises_value_error(bad_mult: Decimal) -> None:
    with pytest.raises(ValueError, match="multiplier"):
        _eval(multiplier=bad_mult)


def test_zero_multiplier_rejects_cleanly() -> None:
    verdict = _eval(multiplier=Decimal("0"))
    assert verdict.approved is False
    assert verdict.qty == Decimal(0)


def test_max_drawdown_rejects_and_triggers_kill_switch() -> None:
    # 15% drawdown from peak 10000 -> equity 8500
    book = make_book(equity="8500", day_start="8600", week_start="8600", peak="10000")
    verdict = _eval(book=book)
    assert verdict.approved is False
    assert verdict.qty == Decimal(0)
    assert verdict.triggers_kill_switch is True


def test_weekly_loss_rejects_without_triggering_kill_switch() -> None:
    # 6% weekly loss from 10000 -> 9400 (drawdown is only 6% < 15%)
    book = make_book(equity="9400", day_start="9500", week_start="10000", peak="10000")
    verdict = _eval(book=book)
    assert verdict.approved is False
    assert verdict.qty == Decimal(0)
    assert verdict.triggers_kill_switch is False


def test_daily_loss_rejects_without_triggering_kill_switch() -> None:
    # 3% daily loss from 10000 -> 9700
    book = make_book(equity="9700", day_start="10000", week_start="10000", peak="10000")
    verdict = _eval(book=book)
    assert verdict.approved is False
    assert verdict.qty == Decimal(0)
    assert verdict.triggers_kill_switch is False


def test_just_inside_daily_loss_limit_approves() -> None:
    # 2.99% daily loss from 10000 -> 9701
    book = make_book(equity="9701", day_start="10000", week_start="10000", peak="10000")
    verdict = _eval(book=book)
    assert verdict.approved is True
    assert verdict.qty > Decimal(0)


def test_max_open_positions_rejects() -> None:
    positions = (
        CryptoOpenPosition(
            symbol="BTCUSDT", side=Side.BUY, qty=Decimal("0.01"), risk_amount=Decimal("20")
        ),
        CryptoOpenPosition(
            symbol="ETHUSDT", side=Side.BUY, qty=Decimal("0.10"), risk_amount=Decimal("20")
        ),
    )
    book = make_book(open_positions=positions)
    verdict = _eval(book=book)
    assert verdict.approved is False
    assert verdict.qty == Decimal(0)


def test_correlated_group_caps_new_trade_budget() -> None:
    # Equity 10,000, max_group_risk_pct = 1.5% -> 150 USDT cap.
    # Existing BTCUSDT position uses 130 USDT -> only 20 USDT left for ETHUSDT (normal budget = 50).
    uncapped = _eval(
        symbol="ETHUSDT",
        entry=Decimal("3000"),
        stop=Decimal("2900"),
    )
    assert uncapped.approved is True

    positions = (
        CryptoOpenPosition(
            symbol="BTCUSDT", side=Side.BUY, qty=Decimal("0.1"), risk_amount=Decimal("130")
        ),
    )
    capped = _eval(
        book=make_book(open_positions=positions),
        symbol="ETHUSDT",
        entry=Decimal("3000"),
        stop=Decimal("2900"),
    )
    assert capped.approved is True
    assert Decimal(0) < capped.qty < uncapped.qty
    # Loss per ETH unit is ~104.8 USDT, so with 20 USDT remaining -> qty <= 0.19 ETH
    assert capped.qty * Decimal("100") <= Decimal("20")


def test_correlated_group_exhausted_rejects() -> None:
    positions = (
        CryptoOpenPosition(
            symbol="BTCUSDT", side=Side.BUY, qty=Decimal("0.1"), risk_amount=Decimal("150")
        ),
    )
    verdict = _eval(
        book=make_book(open_positions=positions),
        symbol="ETHUSDT",
        entry=Decimal("3000"),
        stop=Decimal("2900"),
    )
    assert verdict.approved is False
    assert verdict.qty == Decimal(0)


def test_tight_stop_caps_by_leverage() -> None:
    # 0.12% stop on 50,000 = 49,940 (60 USDT distance + 20 USDT maker fees = 80 USDT/unit):
    # 50 USDT risk budget would want 0.625 BTC (~31,250 notional),
    # but 2x leverage on 10,000 equity caps notional at 20,000 -> max 0.400 BTC.
    verdict = _eval(
        entry=Decimal("50000"),
        stop=Decimal("49940"),
        slippage_bps=Decimal("0"),
        entry_fee_rate=Decimal("0.0002"),
        exit_fee_rate=Decimal("0.0002"),
    )
    assert verdict.approved is True
    assert verdict.capped_by_leverage is True
    assert verdict.qty == Decimal("0.400")
    assert verdict.qty * Decimal("50000") <= Decimal("20000")


def test_stop_closer_than_min_stop_pct_rejected() -> None:
    # 0.05% stop < 0.1% min_stop_pct
    verdict = _eval(entry=Decimal("50000"), stop=Decimal("49975"))
    assert verdict.approved is False
    assert verdict.qty == Decimal(0)


# --- Adversarial edge-case tests ---


def test_roll_utc_sunday_to_monday_midnight_boundary_and_second_before() -> None:
    book = make_book(
        equity="9800",
        day_start="9900",
        week_start="10200",
        peak="10500",
        utc_day=date(2026, 4, 19),  # Sunday
        utc_week_start=date(2026, 4, 13),  # Monday
    )
    # 1 second before Monday 00:00 UTC -> neither day nor week rolls
    before = book.roll_utc(datetime(2026, 4, 19, 23, 59, 59, tzinfo=UTC), Decimal("9750"))
    assert before.utc_day == date(2026, 4, 19)
    assert before.utc_week_start == date(2026, 4, 13)
    assert before.day_start_equity == Decimal("9900")
    assert before.week_start_equity == Decimal("10200")

    # Exactly Monday 00:00:00 UTC -> both day and week roll
    at_midnight = before.roll_utc(datetime(2026, 4, 20, 0, 0, 0, tzinfo=UTC), Decimal("9700"))
    assert at_midnight.utc_day == date(2026, 4, 20)
    assert at_midnight.utc_week_start == date(2026, 4, 20)
    assert at_midnight.day_start_equity == Decimal("9700")
    assert at_midnight.week_start_equity == Decimal("9700")
    assert at_midnight.peak_equity == Decimal("10500")


def test_roll_utc_non_utc_aware_timestamps_across_sunday_monday_boundary() -> None:
    book = make_book(
        equity="10000",
        day_start="10000",
        week_start="10200",
        peak="10500",
        utc_day=date(2026, 4, 19),  # Sunday
        utc_week_start=date(2026, 4, 13),
    )

    # Positive offset: Monday 02:00 UTC+4 == Sunday 22:00 UTC -> must NOT roll week or day
    utc_plus_4 = timezone(timedelta(hours=4))
    still_sunday = book.roll_utc(datetime(2026, 4, 20, 2, 0, tzinfo=utc_plus_4), Decimal("9950"))
    assert still_sunday.utc_day == date(2026, 4, 19)
    assert still_sunday.utc_week_start == date(2026, 4, 13)
    assert still_sunday.day_start_equity == Decimal("10000")
    assert still_sunday.week_start_equity == Decimal("10200")

    # Negative offset: Sunday 20:00 UTC-5 == Monday 01:00 UTC -> rolls BOTH day and week
    utc_minus_5 = timezone(timedelta(hours=-5))
    now_monday = still_sunday.roll_utc(
        datetime(2026, 4, 19, 20, 0, tzinfo=utc_minus_5), Decimal("9900")
    )
    assert now_monday.utc_day == date(2026, 4, 20)
    assert now_monday.utc_week_start == date(2026, 4, 20)
    assert now_monday.day_start_equity == Decimal("9900")
    assert now_monday.week_start_equity == Decimal("9900")


@pytest.mark.parametrize("bad_eq", [Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")])
def test_roll_utc_rejects_non_finite_equity(bad_eq: Decimal) -> None:
    book = make_book()
    with pytest.raises(ValueError, match="finite"):
        book.roll_utc(datetime(2026, 4, 15, 12, 0, tzinfo=UTC), bad_eq)


@pytest.mark.parametrize("existing_risk", ["150", "150.01", "250", "1000"])
def test_correlated_group_cap_when_existing_risk_meets_or_exceeds_budget_never_negative_qty(
    existing_risk: str,
) -> None:
    # Equity 10,000, max_group_risk_pct = 1.5% -> 150 USDT budget.
    # Existing risk >= 150 must reject cleanly with qty == 0, NEVER negative qty.
    positions = (
        CryptoOpenPosition(
            symbol="BTCUSDT",
            side=Side.BUY,
            qty=Decimal("0.1"),
            risk_amount=Decimal(existing_risk),
        ),
    )
    verdict = _eval(
        book=make_book(open_positions=positions),
        symbol="ETHUSDT",
        entry=Decimal("3000"),
        stop=Decimal("2900"),
    )
    assert verdict.approved is False
    assert verdict.qty == Decimal(0)
    assert verdict.qty >= Decimal(0)
    assert any("correlated group" in r for r in verdict.reasons)


def test_correlated_group_multiple_overlapping_groups_enforces_tightest_cap() -> None:
    raw = valid_raw_policy()
    raw["exposure"]["correlated_groups"] = {
        "group_loose": ["ETHUSDT"],
        "group_tight": ["BTCUSDT", "ETHUSDT"],
    }
    policy = CryptoRiskPolicy.model_validate(raw)
    positions = (
        CryptoOpenPosition(
            symbol="BTCUSDT",
            side=Side.BUY,
            qty=Decimal("0.1"),
            risk_amount=Decimal("200"),  # exceeds 150 USDT cap in group_tight
        ),
    )
    verdict = _eval(
        policy=policy,
        book=make_book(open_positions=positions),
        symbol="ETHUSDT",
        entry=Decimal("3000"),
        stop=Decimal("2900"),
    )
    assert verdict.approved is False
    assert verdict.qty == Decimal(0)


def test_max_drawdown_breach_precedes_daily_weekly_and_triggers_kill_switch() -> None:
    # 20% drawdown simultaneously breaches daily (3%), weekly (6%), and max_drawdown (15%).
    # Drawdown must win and set triggers_kill_switch=True.
    book = make_book(equity="8000", day_start="10000", week_start="10000", peak="10000")
    verdict = _eval(book=book)
    assert verdict.approved is False
    assert verdict.qty == Decimal(0)
    assert verdict.triggers_kill_switch is True
    assert any("max_drawdown" in r for r in verdict.reasons)


def test_zero_or_negative_equity_triggers_kill_switch() -> None:
    for eq in ("0", "-100"):
        book = make_book(equity=eq, day_start="10000", week_start="10000", peak="10000")
        verdict = _eval(book=book)
        assert verdict.approved is False
        assert verdict.qty == Decimal(0)
        assert verdict.triggers_kill_switch is True


def test_both_kill_switches_engaged_reports_both_reasons() -> None:
    verdict = _eval(global_killed=True, crypto_killed=True)
    assert verdict.approved is False
    assert verdict.qty == Decimal(0)
    assert verdict.reasons == ("global_kill_switch", "crypto_kill_switch")
    assert verdict.triggers_kill_switch is False
