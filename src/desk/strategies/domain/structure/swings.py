"""Market structure: confirmed fractal swings, HH/HL/LH/LL labels, trend, BOS and CHoCH."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

import numpy as np

from desk.strategies.domain.indicators import FloatArray
from desk.strategies.domain.structure.series import PriceSeries, to_price_decimal


class SwingKind(StrEnum):
    HIGH = "high"
    LOW = "low"


class SwingLabel(StrEnum):
    HH = "HH"
    HL = "HL"
    LH = "LH"
    LL = "LL"


class Trend(StrEnum):
    UP = "up"
    DOWN = "down"
    RANGE = "range"


class Direction(StrEnum):
    UP = "up"
    DOWN = "down"


class BreakKind(StrEnum):
    BOS = "bos"
    CHOCH = "choch"


@dataclass(frozen=True)
class SwingPoint:
    """A confirmed fractal swing point, known only at `confirmed_at_index`."""

    kind: SwingKind
    index: int
    confirmed_at_index: int
    time: datetime
    price: Decimal
    label: SwingLabel | None


@dataclass(frozen=True)
class StructureBreak:
    """Break of structure (BOS) or change of character (CHoCH) on a bar close."""

    kind: BreakKind
    direction: Direction
    index: int
    time: datetime
    level: Decimal
    close: Decimal
    swing_index: int


def _is_fractal_high(high: FloatArray, i: int, n: int) -> bool:
    pivot = high[i]
    left_max = float(np.max(high[i - n : i]))
    right_max = float(np.max(high[i + 1 : i + n + 1]))
    return bool(pivot >= left_max and pivot > right_max)


def _is_fractal_low(low: FloatArray, i: int, n: int) -> bool:
    pivot = low[i]
    left_min = float(np.min(low[i - n : i]))
    right_min = float(np.min(low[i + 1 : i + n + 1]))
    return bool(pivot <= left_min and pivot < right_min)


def _label_swing(
    kind: SwingKind,
    price: Decimal,
    prev_same: SwingPoint | None,
) -> SwingLabel | None:
    if prev_same is None:
        return None
    if kind is SwingKind.HIGH:
        if price > prev_same.price:
            return SwingLabel.HH
        if price < prev_same.price:
            return SwingLabel.LH
        return None
    if price > prev_same.price:
        return SwingLabel.HL
    if price < prev_same.price:
        return SwingLabel.LL
    return None


def detect_swings(
    series: PriceSeries,
    atr_values: FloatArray,
    *,
    fractal_bars: int = 2,
    atr_multiple: float = 0.5,
) -> tuple[SwingPoint, ...]:
    """Detect ATR-filtered fractal swings; swing at `i` is confirmed at `i + fractal_bars`."""
    if fractal_bars < 1:
        raise ValueError(f"fractal_bars must be >= 1, got {fractal_bars}")
    if atr_multiple < 0:
        raise ValueError(f"atr_multiple must be >= 0, got {atr_multiple}")

    n = len(series)
    if n < 2 * fractal_bars + 1:
        return ()

    swings: list[SwingPoint] = []
    last_high: SwingPoint | None = None
    last_low: SwingPoint | None = None

    for i in range(fractal_bars, n - fractal_bars):
        candidates: list[tuple[SwingKind, float]] = []
        if _is_fractal_high(series.high, i, fractal_bars):
            candidates.append((SwingKind.HIGH, float(series.high[i])))
        if _is_fractal_low(series.low, i, fractal_bars):
            candidates.append((SwingKind.LOW, float(series.low[i])))

        if not candidates:
            continue

        atr_i = float(atr_values[i])
        if atr_multiple > 0.0 and not np.isfinite(atr_i):
            continue

        for kind, raw_price in candidates:
            opposite = last_low if kind is SwingKind.HIGH else last_high
            if atr_multiple > 0.0 and opposite is not None:
                min_move = atr_multiple * atr_i
                if abs(raw_price - float(opposite.price)) < min_move:
                    continue

            price = to_price_decimal(raw_price)
            prev_same = last_high if kind is SwingKind.HIGH else last_low
            label = _label_swing(kind, price, prev_same)
            point = SwingPoint(
                kind=kind,
                index=i,
                confirmed_at_index=i + fractal_bars,
                time=series.times[i],
                price=price,
                label=label,
            )
            swings.append(point)
            if kind is SwingKind.HIGH:
                last_high = point
            else:
                last_low = point

    return tuple(swings)


def trend_of(swings: Sequence[SwingPoint]) -> Trend:
    """Classify trend from the most recent confirmed swing high and swing low labels."""
    last_high = next((s for s in reversed(swings) if s.kind is SwingKind.HIGH), None)
    last_low = next((s for s in reversed(swings) if s.kind is SwingKind.LOW), None)
    if last_high is None or last_low is None:
        return Trend.RANGE
    if last_high.label is SwingLabel.HH and last_low.label is SwingLabel.HL:
        return Trend.UP
    if last_high.label is SwingLabel.LH and last_low.label is SwingLabel.LL:
        return Trend.DOWN
    return Trend.RANGE


def structure_breaks(
    series: PriceSeries,
    swings: Sequence[SwingPoint],
) -> tuple[StructureBreak, ...]:
    """Detect causal BOS (with-trend) and CHoCH (against-trend) closes beyond confirmed swings."""
    if len(series) == 0 or not swings:
        return ()

    by_confirm: dict[int, list[SwingPoint]] = {}
    for swing in swings:
        by_confirm.setdefault(swing.confirmed_at_index, []).append(swing)

    confirmed: list[SwingPoint] = []
    last_high: SwingPoint | None = None
    last_low: SwingPoint | None = None
    broken_highs: set[int] = set()
    broken_lows: set[int] = set()
    breaks: list[StructureBreak] = []

    for i in range(len(series)):
        if i in by_confirm:
            for swing in by_confirm[i]:
                confirmed.append(swing)
                if swing.kind is SwingKind.HIGH:
                    last_high = swing
                else:
                    last_low = swing

        current_trend = trend_of(confirmed)
        if current_trend is Trend.RANGE:
            continue

        close_val = float(series.close[i])
        if (
            last_high is not None
            and last_high.index not in broken_highs
            and close_val > float(last_high.price)
        ):
            kind = BreakKind.BOS if current_trend is Trend.UP else BreakKind.CHOCH
            breaks.append(
                StructureBreak(
                    kind=kind,
                    direction=Direction.UP,
                    index=i,
                    time=series.times[i],
                    level=last_high.price,
                    close=to_price_decimal(close_val),
                    swing_index=last_high.index,
                )
            )
            broken_highs.add(last_high.index)

        if (
            last_low is not None
            and last_low.index not in broken_lows
            and close_val < float(last_low.price)
        ):
            kind = BreakKind.BOS if current_trend is Trend.DOWN else BreakKind.CHOCH
            breaks.append(
                StructureBreak(
                    kind=kind,
                    direction=Direction.DOWN,
                    index=i,
                    time=series.times[i],
                    level=last_low.price,
                    close=to_price_decimal(close_val),
                    swing_index=last_low.index,
                )
            )
            broken_lows.add(last_low.index)

    return tuple(breaks)
