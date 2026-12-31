"""Fast, strictly causal MarketMap helpers for strategy building blocks.

Every function guarantees that output at bar `i` depends ONLY on `bars[0..i]`.
Confirmed fractal swings at index `j` become visible at `confirmed_at_index = j + swing_window`.
"""

from bisect import insort
from collections import deque

import numpy as np

from desk.strategies.domain.blocks.base import BoolArray, FloatArray, MarketContext
from desk.strategies.domain.indicators import atr
from desk.strategies.domain.structure.series import PriceSeries
from desk.strategies.domain.structure.swings import (
    BreakKind,
    Direction,
    SwingKind,
    SwingLabel,
    SwingPoint,
    Trend,
    detect_swings,
    structure_breaks,
)

# Cap the rolling confirmed-swing buffer for O(1) per-bar clustering;
# because only swings with confirmed_at_index <= i are ever added, keeping
# the most recent N confirmed swings is 100% causal.
_MAX_SWING_HISTORY = 60


def causal_trends(
    ctx: MarketContext,
    *,
    swing_window: int,
    atr_period: int,
    atr_filter_multiple: float,
) -> list[Trend]:
    """Per-bar causal market structure Trend (UP, DOWN, or RANGE)."""
    series = PriceSeries.from_frame(ctx.bars, timeframe=ctx.timeframe)
    n = len(series)
    if n == 0:
        return []

    atr_arr = atr(series.high, series.low, series.close, atr_period)
    swings = detect_swings(
        series,
        atr_arr,
        fractal_bars=swing_window,
        atr_multiple=atr_filter_multiple,
    )
    by_confirm: dict[int, list[SwingPoint]] = {}
    for s in swings:
        by_confirm.setdefault(s.confirmed_at_index, []).append(s)

    last_high: SwingPoint | None = None
    last_low: SwingPoint | None = None
    trends: list[Trend] = []
    for i in range(n):
        if i in by_confirm:
            for s in by_confirm[i]:
                if s.kind is SwingKind.HIGH:
                    last_high = s
                else:
                    last_low = s
        if last_high is None or last_low is None:
            trends.append(Trend.RANGE)
        elif last_high.label is SwingLabel.HH and last_low.label is SwingLabel.HL:
            trends.append(Trend.UP)
        elif last_high.label is SwingLabel.LH and last_low.label is SwingLabel.LL:
            trends.append(Trend.DOWN)
        else:
            trends.append(Trend.RANGE)
    return trends


def causal_bos_signals(
    ctx: MarketContext,
    *,
    swing_window: int,
    atr_period: int,
    atr_filter_multiple: float,
) -> tuple[BoolArray, BoolArray]:
    """Per-bar causal bullish and bearish Break of Structure boolean arrays."""
    series = PriceSeries.from_frame(ctx.bars, timeframe=ctx.timeframe)
    n = len(series)
    long_sig = np.zeros(n, dtype=np.bool_)
    short_sig = np.zeros(n, dtype=np.bool_)
    if n == 0:
        return long_sig, short_sig

    atr_arr = atr(series.high, series.low, series.close, atr_period)
    swings = detect_swings(
        series,
        atr_arr,
        fractal_bars=swing_window,
        atr_multiple=atr_filter_multiple,
    )
    breaks = structure_breaks(series, swings)
    for brk in breaks:
        if brk.kind is BreakKind.BOS:
            if brk.direction is Direction.UP:
                long_sig[brk.index] = True
            else:
                short_sig[brk.index] = True
    return long_sig, short_sig


def _cluster_sorted_prices(
    sorted_prices: list[float],
    tolerance: float,
    min_touches: int,
) -> list[tuple[float, float]]:
    if len(sorted_prices) < min_touches or tolerance < 0.0:
        return []
    zones: list[tuple[float, float]] = []
    anchor = sorted_prices[0]
    hi = anchor
    count = 1
    for p in sorted_prices[1:]:
        if p - anchor <= tolerance:
            hi = p
            count += 1
        else:
            if count >= min_touches:
                zones.append((anchor, hi))
            anchor = p
            hi = p
            count = 1
    if count >= min_touches:
        zones.append((anchor, hi))
    return zones


def causal_zones_per_bar(
    ctx: MarketContext,
    *,
    swing_window: int,
    atr_period: int,
    cluster_atr_multiple: float,
    min_touches: int = 2,
) -> tuple[list[tuple[tuple[float, float], ...]], FloatArray]:
    """Compute causal (low, high) price zones at every bar `i` in O(N) time.

    Combines confirmed swing clusters (within `cluster_atr_multiple * ATR[i]`) and
    prior completed UTC calendar day high/low levels.
    """
    series = PriceSeries.from_frame(ctx.bars, timeframe=ctx.timeframe)
    n = len(series)
    if n == 0:
        return [], np.empty(0, dtype=np.float64)

    atr_arr = atr(series.high, series.low, series.close, atr_period)
    swings = detect_swings(
        series,
        atr_arr,
        fractal_bars=swing_window,
        atr_multiple=0.5,
    )
    by_confirm: dict[int, list[SwingPoint]] = {}
    for s in swings:
        by_confirm.setdefault(s.confirmed_at_index, []).append(s)

    recent_queue: deque[float] = deque()
    sorted_prices: list[float] = []

    current_day = series.times[0].date()
    cur_day_high = float(series.high[0])
    cur_day_low = float(series.low[0])
    prior_day_high: float | None = None
    prior_day_low: float | None = None

    zones_per_bar: list[tuple[tuple[float, float], ...]] = []
    for i in range(n):
        d = series.times[i].date()
        h_i = float(series.high[i])
        l_i = float(series.low[i])
        if d > current_day:
            prior_day_high = cur_day_high
            prior_day_low = cur_day_low
            current_day = d
            cur_day_high = h_i
            cur_day_low = l_i
        else:
            if h_i > cur_day_high:
                cur_day_high = h_i
            if l_i < cur_day_low:
                cur_day_low = l_i

        if i in by_confirm:
            for s in by_confirm[i]:
                price_f = float(s.price)
                recent_queue.append(price_f)
                insort(sorted_prices, price_f)
                if len(recent_queue) > _MAX_SWING_HISTORY:
                    evicted = recent_queue.popleft()
                    sorted_prices.remove(evicted)

        atr_i = float(atr_arr[i])
        bar_zones: list[tuple[float, float]] = []
        if np.isfinite(atr_i) and atr_i > 0.0:
            bar_zones.extend(
                _cluster_sorted_prices(
                    sorted_prices,
                    tolerance=cluster_atr_multiple * atr_i,
                    min_touches=min_touches,
                )
            )
        if prior_day_low is not None and prior_day_high is not None:
            bar_zones.append((prior_day_low, prior_day_low))
            bar_zones.append((prior_day_high, prior_day_high))

        zones_per_bar.append(tuple(bar_zones))

    return zones_per_bar, atr_arr
