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
    CryptoMicroMode,
    CryptoOpenPosition,
    CryptoPerTrade,
    CryptoRiskBook,
    CryptoRiskPolicy,
    EffectiveCryptoLimits,
    FeeGateEvaluation,
    effective_crypto_limits,
    evaluate_crypto_risk,
    passes_fee_and_rr_gate,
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
    raw["exposure"]["correlated_groups"] = {"all": sorted(CRYPTO_INSTRUMENTS)}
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
        ("exposure", "max_open_positions", 9),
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


@pytest.mark.parametrize("bad_symbol", ["EURUSD", "DOGEUSDT", "PEPEUSDT"])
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


# --- Micro-Mode Policy, Anti-Martingale, Fee/R:R Gate, Cash Cap & Min Quote ---


def _micro_policy(**micro_overrides: Any) -> CryptoRiskPolicy:
    raw = valid_raw_policy()
    raw["allowed_pairs"] = [
        "BTCUSDT",
        "ETHUSDT",
        "SOLUSDT",
        "BTCUSDT_SPOT",
        "ETHUSDT_SPOT",
        "SOLUSDT_SPOT",
    ]
    raw["exposure"]["correlated_groups"] = {
        "btc_eth_sol": [
            "BTCUSDT",
            "ETHUSDT",
            "SOLUSDT",
            "BTCUSDT_SPOT",
            "ETHUSDT_SPOT",
            "SOLUSDT_SPOT",
        ]
    }
    micro: dict[str, Any] = {
        "enabled": True,
        "equity_threshold_usdt": "100",
        "capital_cap_usdt": "20",
        "base_risk_pct": "1.5",
        "max_risk_pct": "3.0",
        "daily_loss_pct": "6.0",
        "weekly_loss_pct": "12.0",
        "max_drawdown_pct": "30.0",
        "max_group_risk_pct": "4.0",
        "anti_martingale_dd_pct": "10.0",
        "min_fee_multiple": "8",
        "min_reward_risk": "1.5",
    }
    micro.update(micro_overrides)
    raw["micro_mode"] = micro
    return CryptoRiskPolicy.model_validate(raw)


def test_micro_mode_validation_rejects_inverted_bounds() -> None:
    with pytest.raises(ValidationError):
        CryptoMicroMode(base_risk_pct=Decimal("3.0"), max_risk_pct=Decimal("2.0"))
    with pytest.raises(ValidationError):
        CryptoMicroMode(
            daily_loss_pct=Decimal("6.0"),
            weekly_loss_pct=Decimal("5.0"),
            max_drawdown_pct=Decimal("30.0"),
        )
    with pytest.raises(ValidationError):
        CryptoMicroMode(max_risk_pct=Decimal("3.5"))


def test_effective_crypto_limits_micro_active_below_threshold_and_tightens_above() -> None:
    pol = _micro_policy()

    # At $20 (<= $100): micro mode active
    lim_20 = effective_crypto_limits(pol, make_book(equity="20", peak="20"))
    assert lim_20 == EffectiveCryptoLimits(
        is_micro_active=True,
        anti_martingale_halved=False,
        risk_pct=Decimal("1.5"),
        max_risk_pct=Decimal("3.0"),
        daily_loss_pct=Decimal("6.0"),
        weekly_loss_pct=Decimal("12.0"),
        max_drawdown_pct=Decimal("30.0"),
        max_group_risk_pct=Decimal("4.0"),
    )

    # At exact threshold $100: still active
    lim_100 = effective_crypto_limits(pol, make_book(equity="100", peak="100"))
    assert lim_100.is_micro_active is True

    # Above $100 ($100.01): auto-tightens back to normal bounds
    lim_above = effective_crypto_limits(pol, make_book(equity="100.01", peak="100.01"))
    assert lim_above == EffectiveCryptoLimits(
        is_micro_active=False,
        anti_martingale_halved=False,
        risk_pct=Decimal("0.5"),
        max_risk_pct=Decimal("1.0"),
        daily_loss_pct=Decimal("3.0"),
        weekly_loss_pct=Decimal("6.0"),
        max_drawdown_pct=Decimal("15.0"),
        max_group_risk_pct=Decimal("1.5"),
    )

    # Disabled micro mode always returns normal bounds even at $20
    lim_off = effective_crypto_limits(
        _micro_policy(enabled=False), make_book(equity="20", peak="20")
    )
    assert lim_off.is_micro_active is False
    assert lim_off.risk_pct == Decimal("0.5")


def test_anti_martingale_halves_risk_at_10pct_dd_and_recovers_at_new_peak() -> None:
    pol = _micro_policy()

    # 9.5% drawdown from $20 -> $18.10: not halved yet
    lim_below = effective_crypto_limits(pol, make_book(equity="18.10", peak="20"))
    assert lim_below.is_micro_active is True
    assert lim_below.anti_martingale_halved is False
    assert lim_below.risk_pct == Decimal("1.5")

    # 10% drawdown from $20 -> $18.00: halved to 0.75%
    lim_halved = effective_crypto_limits(pol, make_book(equity="18.00", peak="20"))
    assert lim_halved.is_micro_active is True
    assert lim_halved.anti_martingale_halved is True
    assert lim_halved.risk_pct == Decimal("0.75")

    # New peak at $21.00: recovers full 1.5%
    lim_recovered = effective_crypto_limits(pol, make_book(equity="21.00", peak="21.00"))
    assert lim_recovered.is_micro_active is True
    assert lim_recovered.anti_martingale_halved is False
    assert lim_recovered.risk_pct == Decimal("1.5")


def test_passes_fee_and_rr_gate_enforces_8x_fee_and_1_5_rr() -> None:
    # Spot round-trip fee = 0.004 (0.4%); 8x fee = 3.2% expected target move.
    # Entry 100, stop 98 (2% risk), target 103.5 (3.5% move >= 3.2%, R:R = 1.75 >= 1.5) -> PASS
    ok, reasons = passes_fee_and_rr_gate(
        side=Side.BUY,
        entry=Decimal("100"),
        stop=Decimal("98"),
        target=Decimal("103.5"),
        round_trip_fee_rate=Decimal("0.004"),
    )
    assert ok is True
    assert reasons == ()

    # Target move 2.5% < 3.2% (8x 0.4% fee), even though R:R = 2.5 -> FAIL fee gate
    ok_fee, reasons_fee = passes_fee_and_rr_gate(
        side=Side.BUY,
        entry=Decimal("100"),
        stop=Decimal("99"),
        target=Decimal("102.5"),
        round_trip_fee_rate=Decimal("0.004"),
    )
    assert ok_fee is False
    assert any("fee" in r for r in reasons_fee)

    # Target move 4.0% >= 3.2%, but stop 97 (3% risk) -> R:R = 1.33 < 1.5 -> FAIL R:R gate
    ok_rr, reasons_rr = passes_fee_and_rr_gate(
        side=Side.BUY,
        entry=Decimal("100"),
        stop=Decimal("97"),
        target=Decimal("104"),
        round_trip_fee_rate=Decimal("0.004"),
    )
    assert ok_rr is False
    assert any("reward_risk" in r for r in reasons_rr)

    # Short trade passes when target < entry < stop
    ok_short, reasons_short = passes_fee_and_rr_gate(
        side=Side.SELL,
        entry=Decimal("100"),
        stop=Decimal("102"),
        target=Decimal("96"),
        round_trip_fee_rate=Decimal("0.004"),
    )
    assert ok_short is True
    assert reasons_short == ()


def test_evaluate_crypto_risk_uses_micro_limits_cash_cap_and_min_quote_amount() -> None:
    pol = _micro_policy()

    # In micro mode ($20 equity), 4% daily loss ($19.20 vs $20) is allowed (< 6% micro limit),
    # whereas normal mode (3%) would reject!
    book_micro = make_book(equity="19.20", day_start="20", week_start="20", peak="20")
    verdict = evaluate_crypto_risk(
        pol,
        book_micro,
        symbol="SOLUSDT_SPOT",
        side=Side.BUY,
        entry=Decimal("100"),
        stop=Decimal("97"),
        multiplier=Decimal("1"),
        crypto_killed=False,
        global_killed=False,
        slippage_bps=Decimal("5"),
        entry_fee_rate=Decimal("0.002"),
        exit_fee_rate=Decimal("0.002"),
        cash_cap_usdt=Decimal("8"),
        min_quote_amount=Decimal("3"),
    )
    assert verdict.approved is True
    assert verdict.qty > Decimal(0)
    assert verdict.qty * Decimal("100") <= Decimal("8")
    assert verdict.qty * Decimal("100") >= Decimal("3")

    # Rejects with exact "below_min_quote_amount" when cash_cap_usdt < min_quote_amount
    verdict_tiny = evaluate_crypto_risk(
        pol,
        book_micro,
        symbol="SOLUSDT_SPOT",
        side=Side.BUY,
        entry=Decimal("100"),
        stop=Decimal("97"),
        multiplier=Decimal("1"),
        crypto_killed=False,
        global_killed=False,
        slippage_bps=Decimal("5"),
        entry_fee_rate=Decimal("0.002"),
        exit_fee_rate=Decimal("0.002"),
        cash_cap_usdt=Decimal("2.50"),
        min_quote_amount=Decimal("3"),
    )
    assert verdict_tiny.approved is False
    assert verdict_tiny.qty == Decimal(0)
    assert verdict_tiny.reasons == ("below_min_quote_amount",)

    # Rule 4 still enforced in micro mode: multiplier > 1 raises ValueError
    with pytest.raises(ValueError, match="multiplier"):
        evaluate_crypto_risk(
            pol,
            book_micro,
            symbol="SOLUSDT_SPOT",
            side=Side.BUY,
            entry=Decimal("100"),
            stop=Decimal("97"),
            multiplier=Decimal("1.5"),
            crypto_killed=False,
            global_killed=False,
            slippage_bps=Decimal("5"),
            entry_fee_rate=Decimal("0.002"),
            exit_fee_rate=Decimal("0.002"),
        )


def test_graduated_account_never_reenters_micro_mode_on_drawdown_below_threshold() -> None:
    pol = _micro_policy()

    # Case 1: Account graduated to $105, then drew down 5.71% in a day to $99.
    # MUST stay in Normal Mode: daily_loss_pct=3% breaches, risk_pct stays 0.5% (NOT 1.5%)!
    book_105_to_99 = make_book(equity="99", day_start="105", week_start="105", peak="105")
    limits_105 = effective_crypto_limits(pol, book_105_to_99)
    assert limits_105.is_micro_active is False
    assert limits_105.risk_pct == Decimal("0.5")
    assert limits_105.daily_loss_pct == Decimal("3.0")

    verdict_daily = evaluate_crypto_risk(
        pol,
        book_105_to_99,
        symbol="SOLUSDT_SPOT",
        side=Side.BUY,
        entry=Decimal("100"),
        stop=Decimal("97"),
        multiplier=Decimal("1"),
        crypto_killed=False,
        global_killed=False,
        slippage_bps=Decimal("5"),
        entry_fee_rate=Decimal("0.002"),
        exit_fee_rate=Decimal("0.002"),
    )
    assert verdict_daily.approved is False
    assert any("daily_loss" in r for r in verdict_daily.reasons)

    # Case 2: Account graduated to $120, then drew down 17.5% to $99 across days.
    # MUST stay in Normal Mode: max_drawdown_pct=15% breaches and triggers kill switch!
    book_120_to_99 = make_book(equity="99", day_start="100", week_start="100", peak="120")
    limits_120 = effective_crypto_limits(pol, book_120_to_99)
    assert limits_120.is_micro_active is False
    assert limits_120.max_drawdown_pct == Decimal("15.0")

    verdict_dd = evaluate_crypto_risk(
        pol,
        book_120_to_99,
        symbol="SOLUSDT_SPOT",
        side=Side.BUY,
        entry=Decimal("100"),
        stop=Decimal("97"),
        multiplier=Decimal("1"),
        crypto_killed=False,
        global_killed=False,
        slippage_bps=Decimal("5"),
        entry_fee_rate=Decimal("0.002"),
        exit_fee_rate=Decimal("0.002"),
    )
    assert verdict_dd.approved is False
    assert verdict_dd.triggers_kill_switch is True
    assert any("max_drawdown" in r for r in verdict_dd.reasons)


def test_spot_enforces_1x_leverage_ceiling_and_fee_slippage_aware_cash_cap() -> None:
    pol = _micro_policy()  # policy.leverage.max_leverage == 2

    # 1. Spot 1x ceiling even when cash_cap_usdt is omitted:
    # Tight stop (0.5%) on $20 equity with 1.5% risk ($0.30 budget) wants ~0.50 SOL ($50 = 2.5x).
    # Spot MUST cap at <= 1x equity ($20 -> qty <= 0.200 SOL), NEVER 2x ($40 -> 0.400 SOL).
    book_20 = make_book(equity="20", peak="20")
    verdict_no_cap = evaluate_crypto_risk(
        pol,
        book_20,
        symbol="SOLUSDT_SPOT",
        side=Side.BUY,
        entry=Decimal("100"),
        stop=Decimal("99.5"),
        multiplier=Decimal("1"),
        crypto_killed=False,
        global_killed=False,
        slippage_bps=Decimal("0"),
        entry_fee_rate=Decimal("0"),
        exit_fee_rate=Decimal("0"),
        cash_cap_usdt=None,
    )
    assert verdict_no_cap.approved is True
    assert verdict_no_cap.capped_by_leverage is True
    assert verdict_no_cap.qty * Decimal("100") <= Decimal("20")

    # 2. When cash_cap_usdt binds ($20, entry=$100, 0.2% fee, 5 bps slippage):
    # Gross fill cost qty * fill_price * (1 + entry_fee_rate) MUST be <= $20.
    fee_rate = Decimal("0.002")
    slippage_bps = Decimal("5")
    verdict_capped = evaluate_crypto_risk(
        pol,
        book_20,
        symbol="SOLUSDT_SPOT",
        side=Side.BUY,
        entry=Decimal("100"),
        stop=Decimal("99.5"),
        multiplier=Decimal("1"),
        crypto_killed=False,
        global_killed=False,
        slippage_bps=slippage_bps,
        entry_fee_rate=fee_rate,
        exit_fee_rate=fee_rate,
        cash_cap_usdt=Decimal("20"),
    )
    assert verdict_capped.approved is True
    fill_price = Decimal("100") * (Decimal(1) + slippage_bps / Decimal(10_000))
    gross_cost = verdict_capped.qty * fill_price * (Decimal(1) + fee_rate)
    assert gross_cost <= Decimal("20")
    assert verdict_capped.qty == Decimal("0.199")


def test_reality_view_capital_defaults_to_20_and_can_be_set() -> None:
    assert make_policy().reality_view.capital_usdt == Decimal("20")
    raw = valid_raw_policy()
    raw["reality_view"] = {"capital_usdt": "50"}
    assert CryptoRiskPolicy.model_validate(raw).reality_view.capital_usdt == Decimal("50")


@pytest.mark.parametrize("capital", ["0", "-5"])
def test_reality_view_capital_must_be_positive(capital: str) -> None:
    raw = valid_raw_policy()
    raw["reality_view"] = {"capital_usdt": capital}
    with pytest.raises(ValidationError):
        CryptoRiskPolicy.model_validate(raw)


# --- research-only fee gate ----------------------------------------------------------------


def _policy_with_gate(mode: str, gate: str | None) -> CryptoRiskPolicy:
    raw = valid_raw_policy()
    raw["account_mode"] = mode
    if gate is not None:
        raw["research_gate"] = {"min_fee_multiple": gate}
    return CryptoRiskPolicy.model_validate(raw)


def test_without_a_research_gate_the_micro_multiple_applies() -> None:
    from desk.risk.domain.crypto_policy import fee_gate_choice

    choice = fee_gate_choice(_policy_with_gate("testnet", None))
    assert choice.min_fee_multiple == Decimal("8")
    assert choice.research_active is False


@pytest.mark.parametrize("mode", ["testnet", "paper"])
def test_the_research_gate_applies_in_testnet_and_paper(mode: str) -> None:
    from desk.risk.domain.crypto_policy import fee_gate_choice

    choice = fee_gate_choice(_policy_with_gate(mode, "3"))
    assert choice.min_fee_multiple == Decimal("3")
    assert choice.research_active is True


def test_live_mode_always_uses_the_micro_multiple() -> None:
    from desk.risk.domain.crypto_policy import fee_gate_choice

    choice = fee_gate_choice(_policy_with_gate("live", "1"))
    assert choice.min_fee_multiple == Decimal("8")
    assert choice.research_active is False


def _evaluate(mode: str, gate: str | None, move_pct: str) -> "FeeGateEvaluation":
    """A long with R = 1 on a price of 100, so a target `move_pct`% away; round trip fee 0.4%."""
    from desk.risk.domain.crypto_policy import evaluate_fee_gate

    entry = Decimal("100")
    return evaluate_fee_gate(
        _policy_with_gate(mode, gate),
        side=Side.BUY,
        entry=entry,
        stop=entry - Decimal("1"),
        target=entry + Decimal(move_pct),
        round_trip_fee_rate=Decimal("0.004"),
    )


def test_a_setup_that_only_the_research_gate_lets_through_is_marked() -> None:
    result = _evaluate("testnet", "3", "2")  # 2% >= 3 x 0.4% but < 8 x 0.4%
    assert result.approved is True
    assert result.research_gate_multiple == Decimal("3")


def test_a_setup_passing_both_gates_is_not_marked() -> None:
    result = _evaluate("testnet", "3", "4")  # 4% >= 3.2%
    assert result.approved is True
    assert result.research_gate_multiple is None


def test_a_research_rejection_names_the_multiple_in_the_fee_reason() -> None:
    result = _evaluate("testnet", "3", "1")  # 1% < 1.2%
    assert result.approved is False
    assert result.research_gate_multiple == Decimal("3")
    assert result.reasons[0].startswith("fee_gate_failed:")
    assert result.reasons[0].endswith("(research gate 3x)")


def test_without_a_research_gate_nothing_is_marked() -> None:
    passed = _evaluate("testnet", None, "4")
    assert passed.approved is True and passed.research_gate_multiple is None
    rejected = _evaluate("testnet", None, "2")
    assert rejected.approved is False and rejected.research_gate_multiple is None
    assert "research" not in " ".join(rejected.reasons)


def test_in_live_mode_the_micro_gate_decides_and_nothing_is_marked() -> None:
    result = _evaluate("live", "1", "2")
    assert result.approved is False and result.research_gate_multiple is None


def test_a_reward_risk_failure_is_not_a_research_gate_result() -> None:
    result = _evaluate("testnet", "3", "1.2")  # 1.2% passes 3x, but R:R 1.2 < 1.5
    assert result.approved is False
    assert result.research_gate_multiple is None
    assert result.reasons[0].startswith("reward_risk_below_minimum")


def test_a_research_multiple_below_one_is_refused() -> None:
    with pytest.raises(ValidationError):
        _policy_with_gate("testnet", "0.5")


# ---- per-strategy sleeve and auto-pause config (Phase 3, slice 2) ----


def _policy_with(**extra: Any) -> CryptoRiskPolicy:
    return CryptoRiskPolicy.model_validate({**valid_raw_policy(), **extra})


def test_sleeves_are_absent_by_default() -> None:
    assert make_policy().strategy_sleeves is None


def test_auto_pause_defaults_are_the_owner_approved_numbers() -> None:
    pause = make_policy().auto_pause
    assert pause.max_drawdown_r == Decimal(10)
    assert pause.min_trades_for_expectancy == 40


def test_sleeve_and_auto_pause_blocks_load() -> None:
    policy = _policy_with(
        strategy_sleeves={"max_open_risk_pct": "1.0"},
        auto_pause={"max_drawdown_r": "6", "min_trades_for_expectancy": 25},
    )
    assert policy.strategy_sleeves is not None
    assert policy.strategy_sleeves.max_open_risk_pct == Decimal("1.0")
    assert policy.auto_pause.max_drawdown_r == Decimal(6)
    assert policy.auto_pause.min_trades_for_expectancy == 25


@pytest.mark.parametrize("value", ["0", "-1", "NaN", "Infinity", "100.01"])
def test_a_bad_sleeve_size_fails_closed(value: str) -> None:
    with pytest.raises(ValidationError):
        _policy_with(strategy_sleeves={"max_open_risk_pct": value})


def test_an_unknown_sleeve_key_fails_closed() -> None:
    with pytest.raises(ValidationError):
        _policy_with(strategy_sleeves={"max_open_risk_pct": "1", "per_strategy": "2"})


@pytest.mark.parametrize(
    "block",
    [
        {"max_drawdown_r": "0"},
        {"max_drawdown_r": "-3"},
        {"max_drawdown_r": "NaN"},
        {"max_drawdown_r": "Infinity"},
        {"max_drawdown_r": "100000"},
        {"min_trades_for_expectancy": 0},
        {"min_trades_for_expectancy": -5},
        {"min_trades_for_expectancy": 1.5},
    ],
)
def test_a_bad_auto_pause_block_fails_closed(block: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        _policy_with(auto_pause=block)


def test_auto_pause_cannot_be_switched_off_with_null() -> None:
    with pytest.raises(ValidationError):
        _policy_with(auto_pause=None)


def test_no_sleeve_means_no_cap_and_the_argument_is_ignored() -> None:
    plain = _eval()
    with_open_risk = _eval(strategy_open_risk_usdt=Decimal("999999"))
    assert plain.approved is True and with_open_risk.approved is True
    assert with_open_risk.qty == plain.qty


def test_a_sleeve_refuses_a_trade_that_would_exceed_it() -> None:
    policy = _policy_with(strategy_sleeves={"max_open_risk_pct": "0.6"})
    # equity 10000, risk 0.5% = 50 USDT for the new trade; 20 USDT already open = 0.2%
    verdict = _eval(policy, strategy_open_risk_usdt=Decimal("20"))
    assert verdict.approved is False
    assert verdict.qty == Decimal(0)
    assert verdict.reasons[0].startswith("strategy_sleeve: open risk 0.20% + new ")
    assert verdict.reasons[0].endswith("> 0.6%")
    assert verdict.triggers_kill_switch is False


def test_a_sleeve_approves_a_trade_that_fits_and_never_changes_the_size() -> None:
    plain = _eval()
    policy = _policy_with(strategy_sleeves={"max_open_risk_pct": "1.0"})
    verdict = _eval(policy, strategy_open_risk_usdt=Decimal("20"))
    assert verdict.approved is True
    assert verdict.qty == plain.qty  # a sleeve only refuses; it never resizes


def test_a_sleeve_with_no_open_risk_figure_fails_closed() -> None:
    policy = _policy_with(strategy_sleeves={"max_open_risk_pct": "1.0"})
    verdict = _eval(policy)
    assert verdict.approved is False
    assert verdict.reasons[0].startswith("strategy_sleeve:")


def test_a_sleeve_is_judged_after_the_other_risk_rules() -> None:
    policy = _policy_with(strategy_sleeves={"max_open_risk_pct": "0.1"})
    verdict = _eval(policy, strategy_open_risk_usdt=Decimal(0), crypto_killed=True)
    assert verdict.reasons == ("crypto_kill_switch",)


# ---- max_open_positions ceiling 8, and the group cap still bounds total risk ----

_SIX = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "BTCUSDT_SPOT", "ETHUSDT_SPOT", "SOLUSDT_SPOT")


def _wide_policy(max_open: int, group_pct: str = "3.0") -> CryptoRiskPolicy:
    raw = valid_raw_policy()
    raw["allowed_pairs"] = list(_SIX)
    raw["exposure"] = {
        "max_open_positions": max_open,
        "max_group_risk_pct": group_pct,
        "correlated_groups": {"all": list(_SIX)},
    }
    return CryptoRiskPolicy.model_validate(raw)


def _held(symbols: tuple[str, ...], risk: str) -> tuple[CryptoOpenPosition, ...]:
    return tuple(
        CryptoOpenPosition(
            symbol=sym, side=Side.BUY, qty=Decimal("0.01"), risk_amount=Decimal(risk)
        )
        for sym in symbols
    )


def test_max_open_positions_accepts_up_to_eight_and_rejects_nine() -> None:
    assert _wide_policy(8).exposure.max_open_positions == 8
    with pytest.raises(ValidationError):
        _wide_policy(9)


def test_a_seventh_position_is_refused_when_six_is_the_limit() -> None:
    policy = _wide_policy(6)
    book = make_book(open_positions=_held(_SIX, "10"))  # 6 held, small risk: only the count binds
    verdict = _eval(policy=policy, book=book, symbol="BTCUSDT")
    assert verdict.approved is False
    assert any("max_open_positions (6)" in r for r in verdict.reasons)


def test_a_sixth_position_is_approved_when_it_fits_the_count_and_the_group_cap() -> None:
    policy = _wide_policy(6)
    book = make_book(open_positions=_held(_SIX[:5], "50"))  # 250 of the 300 cap
    verdict = _eval(policy=policy, book=book, symbol="ETHUSDT_SPOT")
    assert verdict.approved is True


def test_the_group_cap_refuses_below_the_position_limit() -> None:
    policy = _wide_policy(6)
    book = make_book(open_positions=_held(_SIX[:3], "100"))  # 300 = the 3% cap, only 3 held
    verdict = _eval(policy=policy, book=book, symbol="SOLUSDT_SPOT")
    assert verdict.approved is False
    assert any("correlated group risk cap" in r for r in verdict.reasons)


def test_total_open_risk_never_exceeds_the_group_cap_when_filling_six_slots() -> None:
    policy = _wide_policy(6)
    held: tuple[CryptoOpenPosition, ...] = ()
    for sym in _SIX:
        verdict = _eval(policy=policy, book=make_book(open_positions=held), symbol=sym)
        if not verdict.approved:
            break
        held += _held((sym,), "50")
    total = sum((p.risk_amount for p in held), Decimal(0))
    assert total <= Decimal("300")


# ---- every allowed pair is in a correlated group (the group cap bounds total open risk) ----


def test_an_allowed_pair_outside_every_correlated_group_is_rejected() -> None:
    raw = valid_raw_policy()
    raw["allowed_pairs"] = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]  # SOLUSDT is in no group
    with pytest.raises(ValidationError, match="SOLUSDT"):
        CryptoRiskPolicy.model_validate(raw)


def test_a_policy_with_no_groups_at_all_is_rejected() -> None:
    raw = valid_raw_policy()
    raw["exposure"]["correlated_groups"] = {}
    with pytest.raises(ValidationError, match="correlated"):
        CryptoRiskPolicy.model_validate(raw)


def test_the_committed_config_still_loads() -> None:
    from desk.risk.infrastructure.crypto_policy_file import load_crypto_risk_policy

    policy = load_crypto_risk_policy()
    grouped = {s for g in policy.exposure.correlated_groups.values() for s in g}
    assert set(policy.allowed_pairs) <= grouped
