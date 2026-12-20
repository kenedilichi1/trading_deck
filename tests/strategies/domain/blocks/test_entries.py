"""Entry triggers on hand-crafted bars. Each long case is mirrored to prove the short side."""

import numpy as np
import pytest
from pydantic import ValidationError

from desk.strategies.domain.blocks.entries import (
    BandReversion,
    BandReversionParams,
    ChannelBreakout,
    ChannelBreakoutParams,
    MaCross,
    MaCrossParams,
    PullbackToMa,
    PullbackToMaParams,
    RangeBreakout,
    RangeBreakoutParams,
    RsiExtreme,
    RsiExtremeParams,
    TrendDirection,
    TrendDirectionParams,
    TurtleSoup,
    TurtleSoupParams,
)
from tests.bar_fixtures import bars_from_closes, bars_from_ohlc
from tests.strategies.domain.blocks.block_fixtures import (
    Row,
    context,
    mirror_closes,
    mirror_rows,
    where,
)

# --- ma_cross ---------------------------------------------------------------------

CROSS_CLOSES = [1.0, 1.0, 1.0, 1.0, 1.1, 1.2, 1.3, 1.0, 0.8, 0.7]


def test_ma_cross_fires_on_the_bar_of_the_cross() -> None:
    block = MaCross(MaCrossParams(fast=2, slow=3, ma_type="sma"))
    out = block.entries(context(bars_from_closes(CROSS_CLOSES)))
    assert where(out.long) == [4]
    assert where(out.short) == [7]


def test_ma_cross_short_side_mirrors_the_long_side() -> None:
    block = MaCross(MaCrossParams(fast=2, slow=3, ma_type="sma"))
    out = block.entries(context(bars_from_closes(mirror_closes(CROSS_CLOSES))))
    assert where(out.short) == [4]
    assert where(out.long) == [7]


def test_ma_cross_supports_ema() -> None:
    block = MaCross(MaCrossParams(fast=2, slow=3, ma_type="ema"))
    out = block.entries(context(bars_from_closes(CROSS_CLOSES)))
    assert where(out.long) == [4]
    assert where(out.short) == [7]


def test_ma_cross_needs_fast_shorter_than_slow() -> None:
    with pytest.raises(ValidationError, match="fast"):
        MaCrossParams(fast=50, slow=50)


# --- channel_breakout ---------------------------------------------------------------

CHANNEL_ROWS: list[Row] = [
    (1.00, 1.01, 0.99, 1.00),
    (1.00, 1.02, 0.99, 1.01),
    (1.01, 1.02, 1.00, 1.02),  # closes AT the previous high: not a breakout
    (1.01, 1.03, 1.00, 1.025),  # closes above the previous 3 highs (1.02)
    (1.02, 1.03, 0.98, 0.985),  # closes below the previous 3 lows (0.99)
]


def test_channel_breakout_uses_the_previous_n_bars() -> None:
    out = ChannelBreakout(ChannelBreakoutParams(lookback=3)).entries(
        context(bars_from_ohlc(CHANNEL_ROWS))
    )
    assert where(out.long) == [3]
    assert where(out.short) == [4]
    assert out.range_high is not None and out.range_low is not None
    assert np.isnan(out.range_high[:3]).all()
    assert out.range_high[3] == pytest.approx(1.02)
    assert out.range_low[4] == pytest.approx(0.99)


def test_channel_breakout_short_side_mirrors_the_long_side() -> None:
    out = ChannelBreakout(ChannelBreakoutParams(lookback=3)).entries(
        context(bars_from_ohlc(mirror_rows(CHANNEL_ROWS)))
    )
    assert where(out.short) == [3]
    assert where(out.long) == [4]


# --- range_breakout -----------------------------------------------------------------

FLAT: Row = (1.0, 1.0005, 0.9995, 1.0)


def closing_at(close: float) -> Row:
    return (1.0, max(1.0005, close), min(0.9995, close), close)


def range_day_rows() -> list[Row]:
    """Two days of H1 bars from Monday 00:00. Range 00:00-03:00 is [0.9995, 1.0005]."""
    rows = [FLAT] * 48
    rows[3] = closing_at(1.0006)  # above the range but inside the 2-pip buffer
    rows[4] = closing_at(1.0010)  # day 1 long breakout
    rows[5] = closing_at(0.9990)  # day 1 short breakout
    rows[6] = closing_at(1.0020)  # 06:00 is at entry_until: outside the window
    rows[24 + 3] = closing_at(1.0010)  # day 2 long
    rows[24 + 4] = closing_at(1.0012)  # second long break on day 2: also a signal
    rows[24 + 5] = closing_at(0.9980)  # day 2 short
    return rows


RANGE_PARAMS = RangeBreakoutParams(range_start="00:00", range_end="03:00", entry_until="06:00")


def test_range_breakout_signals_every_break_inside_the_entry_window() -> None:
    # Every qualifying break is a signal; "once per side per day" is applied after the
    # filters (desk.strategies.domain.entry_signals), so a filtered first break can't use
    # up the day.
    out = RangeBreakout(RANGE_PARAMS).entries(context(bars_from_ohlc(range_day_rows())))
    assert where(out.long) == [4, 27, 28]
    assert where(out.short) == [5, 29]
    assert out.max_one_per_day is True


def test_range_breakout_short_side_mirrors_the_long_side() -> None:
    bars = bars_from_ohlc(mirror_rows(range_day_rows()))
    out = RangeBreakout(RANGE_PARAMS).entries(context(bars))
    assert where(out.short) == [4, 27, 28]
    assert where(out.long) == [5, 29]


def test_range_breakout_exposes_the_range_once_it_is_complete() -> None:
    out = RangeBreakout(RANGE_PARAMS).entries(context(bars_from_ohlc(range_day_rows())))
    assert out.range_high is not None and out.range_low is not None
    assert np.isnan(out.range_high[:3]).all()  # range still forming: unknown
    assert out.range_high[4] == pytest.approx(1.0005)
    assert out.range_low[4] == pytest.approx(0.9995)
    assert np.isnan(out.range_low[24:27]).all()  # day 2's range is forming


def test_range_breakout_without_range_bars_never_fires() -> None:
    rows = [closing_at(1.01)] * 6
    bars = bars_from_ohlc(rows, start="2024-01-01 03:00")
    out = RangeBreakout(RANGE_PARAMS).entries(context(bars))
    assert not out.long.any() and not out.short.any()


@pytest.mark.parametrize(
    "times",
    [
        {"range_start": "07:00", "range_end": "03:00"},
        {"range_end": "12:00", "entry_until": "12:00"},
        {"range_start": "24:00"},
        {"range_end": "7:00"},
    ],
)
def test_range_breakout_rejects_bad_or_overnight_windows(times: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        RangeBreakoutParams.model_validate(times)


# --- band_reversion -----------------------------------------------------------------

REVERSION_CLOSES = [1.0, 1.0, 1.0, 0.9, 0.95, 1.0, 0.98]


def test_band_reversion_fires_when_the_close_comes_back_inside() -> None:
    block = BandReversion(BandReversionParams(period=3, std=1.0))
    out = block.entries(context(bars_from_closes(REVERSION_CLOSES)))
    assert where(out.long) == [4]  # bar 3 closed below the lower band, bar 4 back inside
    assert where(out.short) == [6]  # bar 5 closed above the upper band, bar 6 back inside


def test_band_reversion_short_side_mirrors_the_long_side() -> None:
    block = BandReversion(BandReversionParams(period=3, std=1.0))
    out = block.entries(context(bars_from_closes(mirror_closes(REVERSION_CLOSES))))
    assert where(out.short) == [4]
    assert where(out.long) == [6]


# --- rsi_extreme --------------------------------------------------------------------

RSI_CLOSES = [1.00, 1.01, 1.00, 0.99, 0.98, 0.99, 1.00, 0.99]  # RSI(2): 50 25 12.5 56 78 39


def test_rsi_extreme_fires_on_the_cross_back_through_the_level() -> None:
    block = RsiExtreme(RsiExtremeParams(period=2, oversold=30, overbought=70))
    out = block.entries(context(bars_from_closes(RSI_CLOSES)))
    assert where(out.long) == [5]
    assert where(out.short) == [7]


def test_rsi_extreme_short_side_mirrors_the_long_side() -> None:
    block = RsiExtreme(RsiExtremeParams(period=2, oversold=30, overbought=70))
    out = block.entries(context(bars_from_closes(mirror_closes(RSI_CLOSES))))
    assert where(out.short) == [5]
    assert where(out.long) == [7]


def test_rsi_extreme_needs_oversold_below_overbought() -> None:
    with pytest.raises(ValidationError, match="oversold"):
        RsiExtremeParams(oversold=70, overbought=30)


# --- pullback_to_ma -----------------------------------------------------------------

PULLBACK_ROWS: list[Row] = [
    (0.995, 1.001, 0.995, 1.00),
    (1.015, 1.021, 1.015, 1.02),
    (1.035, 1.041, 1.035, 1.04),
    (1.055, 1.061, 1.055, 1.06),  # uptrend, low stays well above SMA(3) = 1.04
    (1.060, 1.065, 1.040, 1.06),  # dips to SMA(3) = 1.0533 and closes back above
    (1.060, 1.061, 1.000, 1.01),  # dips through and closes below: no signal
]


def test_pullback_to_ma_fires_when_an_uptrend_touches_and_holds_the_ma() -> None:
    block = PullbackToMa(PullbackToMaParams(period=3, ma_type="sma"))
    out = block.entries(context(bars_from_ohlc(PULLBACK_ROWS)))
    assert where(out.long) == [4]
    assert where(out.short) == []


def test_pullback_to_ma_short_side_mirrors_the_long_side() -> None:
    block = PullbackToMa(PullbackToMaParams(period=3, ma_type="sma"))
    out = block.entries(context(bars_from_ohlc(mirror_rows(PULLBACK_ROWS))))
    assert where(out.short) == [4]
    assert where(out.long) == []


# --- trend_direction ----------------------------------------------------------------

TREND_CLOSES = [1.0, 1.0, 1.0, 1.1, 1.2, 0.9, 0.8]


def test_trend_direction_holds_while_the_close_stays_on_one_side() -> None:
    block = TrendDirection(TrendDirectionParams(period=3, ma_type="sma"))
    out = block.entries(context(bars_from_closes(TREND_CLOSES)))
    assert where(out.long) == [3, 4]
    assert where(out.short) == [5, 6]


def test_trend_direction_short_side_mirrors_the_long_side() -> None:
    block = TrendDirection(TrendDirectionParams(period=3, ma_type="sma"))
    out = block.entries(context(bars_from_closes(mirror_closes(TREND_CLOSES))))
    assert where(out.short) == [3, 4]
    assert where(out.long) == [5, 6]


# --- turtle_soup --------------------------------------------------------------------

QUIET: Row = (1.01, 1.02, 1.00, 1.01)
SOUP_ROWS: list[Row] = [
    (1.00, 1.01, 0.99, 1.00),  # the 5-bar low (0.99), 4+ bars before the signal
    QUIET,
    QUIET,
    QUIET,
    QUIET,
    (1.01, 1.02, 0.98, 1.00),  # trades below 0.99, closes back above it
]
PLUS_ONE_ROWS: list[Row] = [
    *SOUP_ROWS[:5],
    (1.01, 1.02, 0.98, 0.985),  # closes below 0.99
    (0.985, 1.00, 0.98, 0.995),  # next bar closes back above 0.99
]


def soup(variant: str, rows: list[Row]) -> tuple[list[int], list[int]]:
    params = TurtleSoupParams.model_validate({"lookback": 5, "min_gap": 3, "variant": variant})
    out = TurtleSoup(params).entries(context(bars_from_ohlc(rows)))
    return where(out.long), where(out.short)


def test_turtle_soup_buys_a_failed_break_of_the_old_low() -> None:
    assert soup("same_bar", SOUP_ROWS) == ([5], [])
    assert soup("same_bar", mirror_rows(SOUP_ROWS)) == ([], [5])


def test_turtle_soup_ignores_a_low_made_too_recently() -> None:
    rows = [*SOUP_ROWS[:4], (1.01, 1.02, 0.985, 1.01), SOUP_ROWS[5]]
    assert soup("same_bar", rows) == ([], [])


def test_turtle_soup_plus_one_buys_the_bar_after_a_close_below() -> None:
    assert soup("plus_one", PLUS_ONE_ROWS) == ([6], [])
    assert soup("same_bar", PLUS_ONE_ROWS) == ([], [])
