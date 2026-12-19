"""Filters on hand-crafted bars. Warm-up never permits."""

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.bars import validate_bars
from desk.strategies.domain.blocks.filters import (
    AdxRegime,
    AdxRegimeParams,
    CarryFilter,
    CarryFilterParams,
    DayOfWeek,
    DayOfWeekParams,
    SessionWindow,
    SessionWindowParams,
    SpreadMax,
    SpreadMaxParams,
    TrendFilter,
    TrendFilterParams,
    VolatilityBand,
    VolatilityBandParams,
)
from tests.bar_fixtures import bars_from_closes, bars_from_ohlc
from tests.strategies.domain.blocks.block_fixtures import context, mirror_closes, where

# --- trend_filter -------------------------------------------------------------------

TREND_CLOSES = [1.0, 1.0, 1.0, 1.1, 1.2, 0.9, 0.8]


def test_trend_filter_permits_longs_above_and_shorts_below_the_ma() -> None:
    block = TrendFilter(TrendFilterParams(period=3, ma_type="sma"))
    out = block.permits(context(bars_from_closes(TREND_CLOSES)))
    assert where(out.long) == [3, 4]
    assert where(out.short) == [5, 6]


def test_trend_filter_short_side_mirrors_the_long_side() -> None:
    block = TrendFilter(TrendFilterParams(period=3, ma_type="sma"))
    out = block.permits(context(bars_from_closes(mirror_closes(TREND_CLOSES))))
    assert where(out.short) == [3, 4]
    assert where(out.long) == [5, 6]


def test_trend_filter_on_a_higher_timeframe_is_a_known_m1_gap() -> None:
    assert TrendFilterParams().timeframe == "same"
    with pytest.raises(ValidationError, match="not supported in M1"):
        TrendFilterParams(timeframe="H4")


# --- adx_regime ---------------------------------------------------------------------


def trending_bars(n: int = 20) -> pd.DataFrame:
    mid = 1.0 + 0.01 * np.arange(n)
    return bars_from_ohlc([(m - 0.004, m + 0.005, m - 0.005, m) for m in mid])


def choppy_bars(n: int = 20) -> pd.DataFrame:
    """Bars that alternately widen and narrow symmetrically: no directional movement."""
    wide, narrow = (1.0, 1.006, 0.994, 1.0), (1.0, 1.004, 0.996, 1.0)
    return bars_from_ohlc([wide if i % 2 else narrow for i in range(n)])


def test_adx_regime_trending_permits_both_sides_in_a_trend() -> None:
    out = AdxRegime(AdxRegimeParams(period=3, regime="trending")).permits(context(trending_bars()))
    assert where(out.long) == list(range(5, 20))  # ADX(3) warms up over 2*3-1 bars
    assert where(out.short) == list(range(5, 20))


def test_adx_regime_ranging_permits_in_a_choppy_market_only() -> None:
    ranging = AdxRegime(AdxRegimeParams(period=3, regime="ranging"))
    chop = ranging.permits(context(choppy_bars()))
    assert where(chop.long) == list(range(5, 20))
    assert where(chop.short) == list(range(5, 20))
    trend = ranging.permits(context(trending_bars()))
    assert not trend.long.any() and not trend.short.any()


# --- volatility_band ----------------------------------------------------------------


def bars_with_ranges(ranges: list[float]) -> pd.DataFrame:
    """Flat closes at 1.0, so each bar's true range is its high-low range."""
    return bars_from_ohlc([(1.0, 1.0 + r / 2, 1.0 - r / 2, 1.0) for r in ranges])


def test_volatility_band_permits_when_the_atr_percentile_is_inside_the_band() -> None:
    # ATR(1) is the true range. Percentile = share of the last 4 ATRs at or below the
    # current one: bar 4 -> 100%, bar 5 -> 25%, bar 6 -> 50%.
    bars = bars_with_ranges([0.001, 0.001, 0.002, 0.003, 0.004, 0.0005, 0.0025])
    params = VolatilityBandParams(atr_period=1, lookback=4, min_pct=30, max_pct=80)
    out = VolatilityBand(params).permits(context(bars))
    assert where(out.long) == [6]
    assert where(out.short) == [6]


def test_volatility_band_needs_min_below_max_within_0_to_100() -> None:
    with pytest.raises(ValidationError):
        VolatilityBandParams(min_pct=90, max_pct=20)
    with pytest.raises(ValidationError):
        VolatilityBandParams(max_pct=101)


# --- session_window -----------------------------------------------------------------


def test_session_window_permits_bars_opening_inside_start_to_end() -> None:
    bars = bars_from_closes([1.0] * 30)  # H1 bars from Monday 00:00 UTC
    out = SessionWindow(SessionWindowParams(start="02:00", end="04:00")).permits(context(bars))
    assert where(out.long) == [2, 3, 26, 27]
    assert where(out.short) == [2, 3, 26, 27]


def test_session_window_can_wrap_midnight() -> None:
    bars = bars_from_closes([1.0] * 25)
    out = SessionWindow(SessionWindowParams(start="22:00", end="02:00")).permits(context(bars))
    assert where(out.long) == [0, 1, 22, 23, 24]


def test_session_window_rejects_an_empty_window() -> None:
    with pytest.raises(ValidationError):
        SessionWindowParams(start="07:00", end="07:00")


# --- spread_max ---------------------------------------------------------------------


def bars_with_close_spreads(spreads: list[float]) -> pd.DataFrame:
    bars = bars_from_closes([1.0] * len(spreads), spread=0.0)
    bars["ask_close"] = bars["bid_close"] + np.asarray(spreads)
    bars["ask_high"] = np.maximum(bars["ask_high"], bars["ask_close"])
    return validate_bars(bars)


def test_spread_max_compares_the_closing_spread_in_pips() -> None:
    bars = bars_with_close_spreads([0.0001, 0.00015, 0.00016, 0.0003])
    out = SpreadMax(SpreadMaxParams(max_pips=1.5)).permits(context(bars))
    assert where(out.long) == [0, 1]
    assert where(out.short) == [0, 1]


def test_spread_max_uses_the_instruments_pip_size() -> None:
    bars = bars_from_closes([150.0] * 2, spread=0.01, wick=0.05)
    out = SpreadMax(SpreadMaxParams(max_pips=1.5)).permits(context(bars, symbol="USDJPY"))
    assert out.long.all()  # 0.01 = 1 pip on USDJPY
    tight = SpreadMax(SpreadMaxParams(max_pips=0.5)).permits(context(bars, symbol="USDJPY"))
    assert not tight.long.any()


# --- carry_filter -------------------------------------------------------------------


def test_carry_filter_permits_the_side_the_rate_differential_favours() -> None:
    bars = bars_from_closes([1.0] * 5)
    diff = np.array([1.0, -1.0, 0.0, 0.3, np.nan])
    out = CarryFilter(CarryFilterParams(min_diff_pct=0.25)).permits(
        context(bars, rate_differential=diff)
    )
    assert where(out.long) == [0, 3]
    assert where(out.short) == [1]


def test_carry_filter_without_rate_data_permits_nothing() -> None:
    out = CarryFilter(CarryFilterParams()).permits(context(bars_from_closes([1.0] * 3)))
    assert not out.long.any() and not out.short.any()


# --- day_of_week --------------------------------------------------------------------


def test_day_of_week_uses_the_fx_trade_date_that_rolls_at_17_00_new_york() -> None:
    # Sunday 2024-01-07 21:00 UTC is 16:00 in New York (still Sunday); 22:00 UTC is 17:00
    # New York, the start of Monday's trade date.
    bars = bars_from_closes([1.0] * 3, start="2024-01-07 21:00")
    out = DayOfWeek(DayOfWeekParams(days=("Mon",))).permits(context(bars))
    assert where(out.long) == [1, 2]
    assert where(out.short) == [1, 2]


def test_day_of_week_follows_new_york_daylight_saving() -> None:
    # In July New York is UTC-4, so Monday's trade date starts Sunday 21:00 UTC.
    bars = bars_from_closes([1.0] * 2, start="2024-07-07 20:00")
    out = DayOfWeek(DayOfWeekParams(days=("Mon",))).permits(context(bars))
    assert where(out.long) == [1]


def test_day_of_week_default_permits_all_five_d1_bars_of_a_week() -> None:
    bars = bars_from_closes([1.0] * 5, start="2024-01-07 22:00", freq="1D")
    out = DayOfWeek(DayOfWeekParams()).permits(context(bars, timeframe=Timeframe.D1))
    assert out.long.all() and out.short.all()


def test_day_of_week_rejects_unknown_empty_or_repeated_days() -> None:
    for days in (("Funday",), (), ("Mon", "Mon")):
        with pytest.raises(ValidationError):
            DayOfWeekParams.model_validate({"days": days})
