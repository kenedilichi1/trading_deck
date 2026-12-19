"""Filters: which sides may be entered at each bar's close. All filters must permit.

A filter for bar i uses bars[0..i] only. During warm-up (indicator NaN) nothing is
permitted.
"""

from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Final, Literal, Self

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view
from pydantic import Field, field_validator, model_validator

from desk.strategies.domain.blocks.base import BlockParams, FloatArray, MarketContext, Permission
from desk.strategies.domain.blocks.common import (
    EPSILON,
    NonNegativeFloat,
    Period,
    PositiveFloat,
    StatPeriod,
    TimeOfDay,
    bid,
    minutes,
    minutes_of_day,
    nothing,
    pip,
)
from desk.strategies.domain.indicators import MaType, adx, atr, moving_average

Weekday = Literal["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
WEEKDAYS: Final[tuple[Weekday, ...]] = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
Percent = Annotated[float, Field(ge=0, le=100)]


def _both(allowed: np.ndarray[tuple[int], np.dtype[np.bool_]]) -> Permission:
    return Permission(long=allowed, short=allowed.copy())


# --- trend_filter -------------------------------------------------------------------


class TrendFilterParams(BlockParams):
    period: Period = 200
    ma_type: MaType = "sma"
    timeframe: str = "same"

    @field_validator("timeframe")
    @classmethod
    def _same_timeframe_only(cls, value: str) -> str:
        if value != "same":
            raise ValueError(
                f"timeframe {value!r} is not supported in M1 (known gap: the higher-timeframe "
                "trend filter is not built yet); use 'same'"
            )
        return value


@dataclass(frozen=True)
class TrendFilter:
    """Longs only while the close is above the MA, shorts only while it is below."""

    params: TrendFilterParams

    def permits(self, ctx: MarketContext) -> Permission:
        close = bid(ctx, "close")
        ma = moving_average(close, self.params.period, self.params.ma_type)
        return Permission(long=close > ma, short=close < ma)


# --- adx_regime ---------------------------------------------------------------------


class AdxRegimeParams(BlockParams):
    period: StatPeriod = 14
    threshold: Percent = 25.0
    regime: Literal["trending", "ranging"] = "trending"


@dataclass(frozen=True)
class AdxRegime:
    """Both sides while ADX >= threshold (trending) or ADX < threshold (ranging)."""

    params: AdxRegimeParams

    def permits(self, ctx: MarketContext) -> Permission:
        p = self.params
        value = adx(bid(ctx, "high"), bid(ctx, "low"), bid(ctx, "close"), p.period)
        in_regime = value >= p.threshold if p.regime == "trending" else value < p.threshold
        return _both(in_regime)  # NaN compares False either way


# --- volatility_band ----------------------------------------------------------------


class VolatilityBandParams(BlockParams):
    atr_period: Period = 14
    lookback: Period = 100
    min_pct: Percent = 20.0
    max_pct: Percent = 90.0

    @model_validator(mode="after")
    def _min_below_max(self) -> Self:
        if self.min_pct >= self.max_pct:
            raise ValueError("min_pct must be below max_pct")
        return self


def percentile_rank(values: FloatArray, lookback: int) -> FloatArray:
    """Share (in %) of the last `lookback` values, the current one included, that are at
    or below the current value. NaN until `lookback` valid values exist.
    """
    out = np.full(len(values), np.nan)
    if len(values) < lookback:
        return out
    windows = sliding_window_view(values, lookback)
    at_or_below = (windows <= windows[:, -1:]).sum(axis=1)
    complete = ~np.isnan(windows).any(axis=1)
    out[lookback - 1 :] = np.where(complete, 100.0 * at_or_below / lookback, np.nan)
    return out


@dataclass(frozen=True)
class VolatilityBand:
    """Both sides while ATR's percentile rank over the last N bars is in [min, max]."""

    params: VolatilityBandParams

    def permits(self, ctx: MarketContext) -> Permission:
        p = self.params
        value = atr(bid(ctx, "high"), bid(ctx, "low"), bid(ctx, "close"), p.atr_period)
        pct = percentile_rank(value, p.lookback)
        return _both((pct >= p.min_pct) & (pct <= p.max_pct))


# --- session_window -----------------------------------------------------------------


class SessionWindowParams(BlockParams):
    start: TimeOfDay = "07:00"
    end: TimeOfDay = "16:00"

    @model_validator(mode="after")
    def _not_empty(self) -> Self:
        if self.start == self.end:
            raise ValueError("start and end must differ")
        return self


@dataclass(frozen=True)
class SessionWindow:
    """Both sides on bars whose UTC open time is in [start, end). A window with
    start > end wraps past midnight, e.g. 22:00-02:00.
    """

    params: SessionWindowParams

    def permits(self, ctx: MarketContext) -> Permission:
        tod = minutes_of_day(pd.DatetimeIndex(ctx.bars.index))
        start, end = minutes(self.params.start), minutes(self.params.end)
        after_start, before_end = tod >= start, tod < end
        wraps = start > end
        return _both(after_start | before_end if wraps else after_start & before_end)


# --- spread_max ---------------------------------------------------------------------


class SpreadMaxParams(BlockParams):
    max_pips: PositiveFloat = 1.5


@dataclass(frozen=True)
class SpreadMax:
    """Both sides while the spread at the bar's close is at most max_pips."""

    params: SpreadMaxParams

    def permits(self, ctx: MarketContext) -> Permission:
        spread = ctx.bars["ask_close"].to_numpy(np.float64) - bid(ctx, "close")
        return _both(spread / pip(ctx) <= self.params.max_pips + EPSILON)


# --- carry_filter -------------------------------------------------------------------


class CarryFilterParams(BlockParams):
    min_diff_pct: NonNegativeFloat = 0.0


@dataclass(frozen=True)
class CarryFilter:
    """Longs while base-minus-quote policy rate > min_diff_pct, shorts while
    quote-minus-base > min_diff_pct. Without rate data (ctx.rate_differential is None)
    nothing is permitted; that data arrives in M4.
    """

    params: CarryFilterParams

    def permits(self, ctx: MarketContext) -> Permission:
        diff = ctx.rate_differential
        if diff is None:
            return Permission(long=nothing(ctx), short=nothing(ctx))
        if len(diff) != len(ctx.bars):
            raise ValueError("rate_differential must have one value per bar")
        minimum = self.params.min_diff_pct
        return Permission(long=diff > minimum, short=-diff > minimum)


# --- day_of_week --------------------------------------------------------------------


class DayOfWeekParams(BlockParams):
    days: tuple[Weekday, ...] = Field(default=("Mon", "Tue", "Wed", "Thu", "Fri"), min_length=1)

    @field_validator("days")
    @classmethod
    def _no_repeats(cls, value: tuple[Weekday, ...]) -> tuple[Weekday, ...]:
        if len(set(value)) != len(value):
            raise ValueError("days must not repeat")
        return value


# The FX trade date rolls at 17:00 New York: shifting New York time by 7 hours puts the
# roll at midnight. Sunday 17:00 NY (Sunday 21:00/22:00 UTC) is the start of Monday.
_TRADE_DATE_SHIFT: Final = timedelta(hours=7)


def trade_weekday(index: pd.DatetimeIndex) -> list[Weekday]:
    shifted = index.tz_convert("America/New_York") + _TRADE_DATE_SHIFT
    return [WEEKDAYS[d] for d in shifted.day_of_week]


@dataclass(frozen=True)
class DayOfWeek:
    """Both sides on bars whose FX trade date (rolling at 17:00 New York, DST-aware,
    taken at the bar's open) is one of `days`. This keeps NY-close D1 and H4 bars that
    open on Sunday evening UTC on Monday.
    """

    params: DayOfWeekParams

    def permits(self, ctx: MarketContext) -> Permission:
        weekdays = trade_weekday(pd.DatetimeIndex(ctx.bars.index))
        allowed = set(self.params.days)
        return _both(np.array([d in allowed for d in weekdays], dtype=np.bool_))
