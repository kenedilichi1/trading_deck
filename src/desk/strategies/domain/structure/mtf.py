"""Causal multiple-timeframe alignment: D1 direction, H4 setup, H1 timing."""

from dataclasses import dataclass
from datetime import datetime

from desk.market_data.domain.bar import Timeframe
from desk.strategies.domain.structure.market_map import MarketMapParams, build_market_map
from desk.strategies.domain.structure.series import BarInput, coerce_series
from desk.strategies.domain.structure.swings import Trend


@dataclass(frozen=True)
class TimeframeAlignment:
    """Causal D1 / H4 / H1 trend alignment as of an H1 bar's close time."""

    as_of_time: datetime | None
    d1_trend: Trend
    h4_trend: Trend
    h1_trend: Trend
    d1_bar_time: datetime | None
    h4_bar_time: datetime | None
    h1_bar_time: datetime | None
    aligned_long: bool
    aligned_short: bool
    pullback_long_setup: bool
    reason: str


def align_timeframes(
    d1_bars: BarInput,
    h4_bars: BarInput,
    h1_bars: BarInput,
    *,
    as_of_index: int | None = None,
    params: MarketMapParams | None = None,
) -> TimeframeAlignment:
    """Align D1 (direction), H4 (setup), and H1 (timing) without look-ahead.

    Higher-timeframe bars are included only if their close time (`open_time + duration`)
    is at or before the H1 bar's close time.
    """
    h1_full = coerce_series(h1_bars, timeframe=Timeframe.H1)
    if len(h1_full) == 0:
        return TimeframeAlignment(
            as_of_time=None,
            d1_trend=Trend.RANGE,
            h4_trend=Trend.RANGE,
            h1_trend=Trend.RANGE,
            d1_bar_time=None,
            h4_bar_time=None,
            h1_bar_time=None,
            aligned_long=False,
            aligned_short=False,
            pullback_long_setup=False,
            reason="no_h1_bars",
        )

    resolved_index = len(h1_full) - 1 if as_of_index is None else as_of_index
    if resolved_index < 0 or resolved_index >= len(h1_full):
        raise IndexError(f"as_of_index {resolved_index} out of range for {len(h1_full)} H1 bars")

    h1_causal = h1_full.head(resolved_index + 1)
    as_of_time = h1_causal.times[-1] + Timeframe.H1.duration

    h4_causal = coerce_series(h4_bars, timeframe=Timeframe.H4).closed_by(as_of_time, Timeframe.H4)
    d1_causal = coerce_series(d1_bars, timeframe=Timeframe.D1).closed_by(as_of_time, Timeframe.D1)

    h1_map = build_market_map(h1_causal, params=params, timeframe=Timeframe.H1)
    h4_map = build_market_map(h4_causal, params=params, timeframe=Timeframe.H4)
    d1_map = build_market_map(d1_causal, params=params, timeframe=Timeframe.D1)

    aligned_long = (
        d1_map.trend is Trend.UP and h4_map.trend is Trend.UP and h1_map.trend is Trend.UP
    )
    aligned_short = (
        d1_map.trend is Trend.DOWN and h4_map.trend is Trend.DOWN and h1_map.trend is Trend.DOWN
    )
    pullback_long_setup = (
        d1_map.trend is Trend.UP
        and h4_map.trend in (Trend.UP, Trend.RANGE)
        and h1_map.trend is Trend.UP
    )

    reason = f"D1={d1_map.trend.value}, H4={h4_map.trend.value}, H1={h1_map.trend.value}"

    return TimeframeAlignment(
        as_of_time=as_of_time,
        d1_trend=d1_map.trend,
        h4_trend=h4_map.trend,
        h1_trend=h1_map.trend,
        d1_bar_time=d1_map.as_of_time,
        h4_bar_time=h4_map.as_of_time,
        h1_bar_time=h1_map.as_of_time,
        aligned_long=aligned_long,
        aligned_short=aligned_short,
        pullback_long_setup=pullback_long_setup,
        reason=reason,
    )
