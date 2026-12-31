"""Filters: which sides may be entered at each bar's close. All filters must permit.

A filter for bar i uses bars[0..i] only. During warm-up (indicator NaN) nothing is
permitted.
"""

from dataclasses import dataclass
from typing import Annotated, Final, Literal, Self

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view
from pydantic import Field, field_validator, model_validator

from desk.market_data.domain.calendar import trade_dates
from desk.strategies.domain.blocks._structure import causal_trends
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
from desk.strategies.domain.structure.swings import Trend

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


def trade_weekday(index: pd.DatetimeIndex) -> list[Weekday]:
    """The weekday of each bar's FX trade date (17:00 New York roll), taken at its open:
    Sunday 17:00 NY (Sunday 21:00/22:00 UTC) is the start of Monday."""
    return [WEEKDAYS[d] for d in trade_dates(index).day_of_week]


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


# --- structure_trend ----------------------------------------------------------------


class StructureTrendParams(BlockParams):
    swing_window: Period = 2
    atr_period: Period = 14
    atr_filter_multiple: NonNegativeFloat = 0.5
    allow_range: bool = False


@dataclass(frozen=True)
class StructureTrend:
    """Longs when causal market structure trend is UP (or not DOWN if allow_range=True);
    shorts when DOWN (or not UP if allow_range=True).
    """

    params: StructureTrendParams

    def permits(self, ctx: MarketContext) -> Permission:
        p = self.params
        trends = causal_trends(
            ctx,
            swing_window=p.swing_window,
            atr_period=p.atr_period,
            atr_filter_multiple=p.atr_filter_multiple,
        )
        if p.allow_range:
            long_ok = np.array([t is not Trend.DOWN for t in trends], dtype=np.bool_)
            short_ok = np.array([t is not Trend.UP for t in trends], dtype=np.bool_)
        else:
            long_ok = np.array([t is Trend.UP for t in trends], dtype=np.bool_)
            short_ok = np.array([t is Trend.DOWN for t in trends], dtype=np.bool_)
        return Permission(long=long_ok, short=short_ok)


# --- crowding_filter ----------------------------------------------------------------


NegativeFloat = Annotated[float, Field(lt=0)]


class CrowdingFilterParams(BlockParams):
    crowded_long_funding_rate: PositiveFloat = 0.0005
    crowded_short_funding_rate: NegativeFloat = -0.0005
    squeeze_oi_change_pct: PositiveFloat = 5.0
    squeeze_price_change_pct: PositiveFloat = 2.0
    lookback_bars: Period = 24


@dataclass(frozen=True)
class CrowdingFilter:
    """Blocks longs on crowded_longs or leveraged_squeeze_risk and shorts on crowded_shorts,
    reading optional funding_rate / open_interest columns causally. Passes through True when
    neither column is present.
    """

    params: CrowdingFilterParams

    def permits(self, ctx: MarketContext) -> Permission:
        n = len(ctx.bars)
        long_ok = np.ones(n, dtype=np.bool_)
        short_ok = np.ones(n, dtype=np.bool_)
        if n == 0:
            return Permission(long=long_ok, short=short_ok)

        has_funding = "funding_rate" in ctx.bars.columns
        has_oi = "open_interest" in ctx.bars.columns
        if not has_funding and not has_oi:
            return Permission(long=long_ok, short=short_ok)

        p = self.params
        crowded_longs = np.zeros(n, dtype=np.bool_)
        crowded_shorts = np.zeros(n, dtype=np.bool_)

        fr = np.full(n, np.nan, dtype=np.float64)
        if has_funding:
            raw_fr = ctx.bars["funding_rate"].to_numpy(np.float64)
            # Causal forward-fill of the latest observed funding rate
            last_val = np.nan
            for i in range(n):
                if np.isfinite(raw_fr[i]):
                    last_val = raw_fr[i]
                fr[i] = last_val
            crowded_longs = np.isfinite(fr) & (fr >= p.crowded_long_funding_rate)
            crowded_shorts = np.isfinite(fr) & (fr <= p.crowded_short_funding_rate)

        squeeze_risk = np.zeros(n, dtype=np.bool_)
        if has_oi and n > p.lookback_bars:
            oi = ctx.bars["open_interest"].to_numpy(np.float64)
            close = bid(ctx, "close")
            lb = p.lookback_bars
            for i in range(lb, n):
                if has_funding and not (np.isfinite(fr[i]) and fr[i] > 0.0):
                    continue
                oi_base, oi_curr = oi[i - lb], oi[i]
                p_base, p_curr = close[i - lb], close[i]
                if (
                    np.isfinite(oi_base)
                    and np.isfinite(oi_curr)
                    and oi_base > 0.0
                    and np.isfinite(p_base)
                    and np.isfinite(p_curr)
                    and p_base > 0.0
                ):
                    oi_chg = (oi_curr - oi_base) / oi_base * 100.0
                    p_chg = (p_curr - p_base) / p_base * 100.0
                    if oi_chg >= p.squeeze_oi_change_pct and p_chg >= p.squeeze_price_change_pct:
                        squeeze_risk[i] = True

        long_ok = ~(crowded_longs | squeeze_risk)
        short_ok = ~crowded_shorts
        return Permission(long=long_ok, short=short_ok)
