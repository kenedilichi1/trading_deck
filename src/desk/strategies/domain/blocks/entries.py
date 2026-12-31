"""Entry triggers: long/short signals evaluated at each bar's close, on bid prices.

A signal on bar i uses bars[0..i] only; the engine enters at the open of bar i+1.
During indicator warm-up every comparison involves NaN and is False, so no signal.
"""

from dataclasses import dataclass
from typing import Annotated, Literal, Self

import numpy as np
import pandas as pd
from pydantic import Field, model_validator

from desk.strategies.domain.blocks._structure import causal_bos_signals, causal_zones_per_bar
from desk.strategies.domain.blocks.base import (
    BlockParams,
    BoolArray,
    Entries,
    FloatArray,
    MarketContext,
)
from desk.strategies.domain.blocks.common import (
    NonNegativeFloat,
    Period,
    PositiveFloat,
    StatPeriod,
    TimeOfDay,
    bid,
    minutes,
    minutes_of_day,
    pip,
    previous,
)
from desk.strategies.domain.indicators import (
    MaType,
    bollinger_bands,
    donchian_high,
    donchian_low,
    moving_average,
    rsi,
    sma,
)


def _crosses_above(a: FloatArray, b: FloatArray) -> BoolArray:
    return (a > b) & (previous(a) <= previous(b))


def _crosses_below(a: FloatArray, b: FloatArray) -> BoolArray:
    return (a < b) & (previous(a) >= previous(b))


# --- ma_cross -----------------------------------------------------------------------


class MaCrossParams(BlockParams):
    fast: Period = 20
    slow: Period = 50
    ma_type: MaType = "ema"

    @model_validator(mode="after")
    def _fast_below_slow(self) -> Self:
        if self.fast >= self.slow:
            raise ValueError(f"fast ({self.fast}) must be shorter than slow ({self.slow})")
        return self


@dataclass(frozen=True)
class MaCross:
    """Long when the fast MA crosses above the slow MA; short on the cross below."""

    params: MaCrossParams

    def entries(self, ctx: MarketContext) -> Entries:
        close = bid(ctx, "close")
        fast = moving_average(close, self.params.fast, self.params.ma_type)
        slow = moving_average(close, self.params.slow, self.params.ma_type)
        return Entries(long=_crosses_above(fast, slow), short=_crosses_below(fast, slow))


# --- channel_breakout ---------------------------------------------------------------


class ChannelBreakoutParams(BlockParams):
    lookback: Period = 20


@dataclass(frozen=True)
class ChannelBreakout:
    """Long when the close is above the highest high of the previous N bars (Donchian,
    current bar excluded); short below the lowest low. Exposes the channel as the range.
    """

    params: ChannelBreakoutParams

    def entries(self, ctx: MarketContext) -> Entries:
        close = bid(ctx, "close")
        upper = donchian_high(bid(ctx, "high"), self.params.lookback)
        lower = donchian_low(bid(ctx, "low"), self.params.lookback)
        return Entries(long=close > upper, short=close < lower, range_high=upper, range_low=lower)


# --- range_breakout -----------------------------------------------------------------


class RangeBreakoutParams(BlockParams):
    range_start: TimeOfDay = "00:00"
    range_end: TimeOfDay = "07:00"
    entry_until: TimeOfDay = "12:00"
    buffer_pips: NonNegativeFloat = 2.0

    @model_validator(mode="after")
    def _ordered_within_one_utc_day(self) -> Self:
        times = (self.range_start, self.range_end, self.entry_until)
        start, end, until = (minutes(t) for t in times)
        if not start < end < until:
            raise ValueError(
                "need range_start < range_end < entry_until within one UTC day "
                "(windows crossing midnight UTC are not supported)"
            )
        return self


@dataclass(frozen=True)
class RangeBreakout:
    """Each UTC day, the range is the bid high/low of bars opening in
    [range_start, range_end). Every bar opening in [range_end, entry_until) whose close
    breaks the range by more than the buffer signals; the strategy then acts on at most
    one PERMITTED signal per side per day (max_one_per_day, applied after the filters).
    range_high/range_low are the day's range from range_end on (NaN while it forms).
    """

    params: RangeBreakoutParams

    def entries(self, ctx: MarketContext) -> Entries:
        p = self.params
        index = pd.DatetimeIndex(ctx.bars.index)
        day = index.normalize().to_numpy()
        tod = minutes_of_day(index)
        start, end, until = minutes(p.range_start), minutes(p.range_end), minutes(p.entry_until)
        in_range = (tod >= start) & (tod < end)
        in_entry = (tod >= end) & (tod < until)

        def day_extreme(values: FloatArray, how: Literal["max", "min"]) -> FloatArray:
            masked = pd.Series(np.where(in_range, values, np.nan))
            per_day = masked.groupby(day).transform(how).to_numpy(np.float64)
            return np.where(tod >= end, per_day, np.nan)

        range_high = day_extreme(bid(ctx, "high"), "max")
        range_low = day_extreme(bid(ctx, "low"), "min")
        close, buffer = bid(ctx, "close"), p.buffer_pips * pip(ctx)
        return Entries(
            long=in_entry & (close > range_high + buffer),
            short=in_entry & (close < range_low - buffer),
            range_high=range_high,
            range_low=range_low,
            max_one_per_day=True,
        )


# --- range_sweep --------------------------------------------------------------------


class RangeSweepParams(BlockParams):
    range_start: TimeOfDay = "00:00"
    range_end: TimeOfDay = "07:00"
    entry_until: TimeOfDay = "10:00"
    min_sweep_pips: NonNegativeFloat = 1.0

    @model_validator(mode="after")
    def _ordered_within_one_utc_day(self) -> Self:
        times = (self.range_start, self.range_end, self.entry_until)
        start, end, until = (minutes(t) for t in times)
        if not start < end < until:
            raise ValueError(
                "need range_start < range_end < entry_until within one UTC day "
                "(windows crossing midnight UTC are not supported)"
            )
        return self


@dataclass(frozen=True)
class RangeSweep:
    """Asian-session range liquidity sweep (failed breakout reversal).

    Each UTC day, records the bid high/low of bars opening in [range_start, range_end).
    In [range_end, entry_until):
      - Long when a bar's low sweeps below range_low by at least min_sweep_pips and its
        close finishes back inside (> range_low).
      - Short when a bar's high sweeps above range_high by at least min_sweep_pips and its
        close finishes back inside (< range_high).
    At most one permitted signal per side per day.
    """

    params: RangeSweepParams

    def entries(self, ctx: MarketContext) -> Entries:
        p = self.params
        index = pd.DatetimeIndex(ctx.bars.index)
        day = index.normalize().to_numpy()
        tod = minutes_of_day(index)
        start, end, until = minutes(p.range_start), minutes(p.range_end), minutes(p.entry_until)
        in_range = (tod >= start) & (tod < end)
        in_entry = (tod >= end) & (tod < until)

        def day_extreme(values: FloatArray, how: Literal["max", "min"]) -> FloatArray:
            masked = pd.Series(np.where(in_range, values, np.nan))
            per_day = masked.groupby(day).transform(how).to_numpy(np.float64)
            return np.where(tod >= end, per_day, np.nan)

        range_high = day_extreme(bid(ctx, "high"), "max")
        range_low = day_extreme(bid(ctx, "low"), "min")
        high, low, close = bid(ctx, "high"), bid(ctx, "low"), bid(ctx, "close")
        sweep = p.min_sweep_pips * pip(ctx)
        swept_low = (low < range_low - sweep) & (close > range_low)
        swept_high = (high > range_high + sweep) & (close < range_high)
        return Entries(
            long=in_entry & swept_low,
            short=in_entry & swept_high,
            range_high=range_high,
            range_low=range_low,
            max_one_per_day=True,
        )


# --- band_reversion -----------------------------------------------------------------


class BandReversionParams(BlockParams):
    period: StatPeriod = 20
    std: PositiveFloat = 2.0


@dataclass(frozen=True)
class BandReversion:
    """Long when the previous close was below the lower Bollinger band and this close
    is back at or above it; short mirrors on the upper band.
    """

    params: BandReversionParams

    def entries(self, ctx: MarketContext) -> Entries:
        close = bid(ctx, "close")
        bands = bollinger_bands(close, self.params.period, self.params.std)
        prev_close = previous(close)
        long = (prev_close < previous(bands.lower)) & (close >= bands.lower)
        short = (prev_close > previous(bands.upper)) & (close <= bands.upper)
        return Entries(long=long, short=short)


# --- rsi_extreme --------------------------------------------------------------------


class RsiExtremeParams(BlockParams):
    period: StatPeriod = 14
    oversold: float = 30.0
    overbought: float = 70.0

    @model_validator(mode="after")
    def _levels_ordered(self) -> Self:
        if not 0 < self.oversold < self.overbought < 100:
            raise ValueError("need 0 < oversold < overbought < 100")
        return self


@dataclass(frozen=True)
class RsiExtreme:
    """Long when RSI crosses back up through oversold; short when it crosses back down
    through overbought.
    """

    params: RsiExtremeParams

    def entries(self, ctx: MarketContext) -> Entries:
        p = self.params
        r = rsi(bid(ctx, "close"), p.period)
        prev = previous(r)
        return Entries(
            long=(prev < p.oversold) & (r >= p.oversold),
            short=(prev > p.overbought) & (r <= p.overbought),
        )


# --- pullback_to_ma -----------------------------------------------------------------


class PullbackToMaParams(BlockParams):
    period: Period = 20
    ma_type: MaType = "ema"


@dataclass(frozen=True)
class PullbackToMa:
    """Long when the previous close was above the MA (uptrend), this bar's low touches
    the MA and it closes back above it. Short mirrors with the high, below the MA.
    """

    params: PullbackToMaParams

    def entries(self, ctx: MarketContext) -> Entries:
        close = bid(ctx, "close")
        ma = moving_average(close, self.params.period, self.params.ma_type)
        prev_close, prev_ma = previous(close), previous(ma)
        long = (prev_close > prev_ma) & (bid(ctx, "low") <= ma) & (close > ma)
        short = (prev_close < prev_ma) & (bid(ctx, "high") >= ma) & (close < ma)
        return Entries(long=long, short=short)


# --- trend_direction ----------------------------------------------------------------


class TrendDirectionParams(BlockParams):
    period: Period = 200
    ma_type: MaType = "sma"


@dataclass(frozen=True)
class TrendDirection:
    """Long on every bar that closes above the MA, short on every bar below it: the
    signal starts at the cross and holds while price stays on that side.
    """

    params: TrendDirectionParams

    def entries(self, ctx: MarketContext) -> Entries:
        close = bid(ctx, "close")
        ma = moving_average(close, self.params.period, self.params.ma_type)
        return Entries(long=close > ma, short=close < ma)


# --- turtle_soup --------------------------------------------------------------------


class TurtleSoupParams(BlockParams):
    lookback: Period = 20
    min_gap: StatPeriod = 4
    variant: Literal["same_bar", "plus_one"] = "same_bar"

    @model_validator(mode="after")
    def _gap_within_lookback(self) -> Self:
        if self.min_gap > self.lookback:
            raise ValueError(f"min_gap ({self.min_gap}) must not exceed lookback ({self.lookback})")
        return self


@dataclass(frozen=True)
class TurtleSoup:
    """Fades a failed breakout (Raschke & Connors). Long when price trades below the
    lowest low of the previous N bars, that low being at least `min_gap` bars old, and
    a close comes back above it: on the same bar (same_bar), or on the bar after one
    that closed below it (plus_one). Shorts mirror on the highs.
    """

    params: TurtleSoupParams

    def entries(self, ctx: MarketContext) -> Entries:
        p = self.params
        low, high, close = bid(ctx, "low"), bid(ctx, "high"), bid(ctx, "close")
        old_low = donchian_low(low, p.lookback)
        old_high = donchian_high(high, p.lookback)
        broke_low = (low < old_low) & (donchian_low(low, p.min_gap - 1) > old_low)
        broke_high = (high > old_high) & (donchian_high(high, p.min_gap - 1) < old_high)
        if p.variant == "same_bar":
            return Entries(
                long=broke_low & (close > old_low), short=broke_high & (close < old_high)
            )
        closed_below = previous((broke_low & (close < old_low)).astype(np.float64)) == 1.0
        closed_above = previous((broke_high & (close > old_high)).astype(np.float64)) == 1.0
        return Entries(
            long=closed_below & (close > previous(old_low)),
            short=closed_above & (close < previous(old_high)),
        )


# --- bos_entry ----------------------------------------------------------------------


class BosEntryParams(BlockParams):
    swing_window: Period = 2
    atr_period: Period = 14
    atr_filter_multiple: NonNegativeFloat = 0.5


@dataclass(frozen=True)
class BosEntry:
    """Long on a causal bullish Break of Structure (close above last confirmed swing high
    in an uptrend); short on a bearish Break of Structure.
    """

    params: BosEntryParams

    def entries(self, ctx: MarketContext) -> Entries:
        p = self.params
        long_sig, short_sig = causal_bos_signals(
            ctx,
            swing_window=p.swing_window,
            atr_period=p.atr_period,
            atr_filter_multiple=p.atr_filter_multiple,
        )
        return Entries(long=long_sig, short=short_sig)


# --- zone_bounce --------------------------------------------------------------------


WickRatio = Annotated[float, Field(gt=0, lt=1)]


class ZoneBounceParams(BlockParams):
    swing_window: Period = 2
    atr_period: Period = 14
    cluster_atr_multiple: PositiveFloat = 0.5
    zone_tolerance_atr: NonNegativeFloat = 0.25
    min_wick_ratio: WickRatio = 0.35


@dataclass(frozen=True)
class ZoneBounce:
    """Long when price touches a causal support zone (within zone_tolerance_atr x ATR)
    and prints a bullish rejection candle (lower wick >= min_wick_ratio x range and close
    in upper half); symmetric for shorts at resistance.
    """

    params: ZoneBounceParams

    def entries(self, ctx: MarketContext) -> Entries:
        p = self.params
        n = len(ctx.bars)
        long_sig = np.zeros(n, dtype=np.bool_)
        short_sig = np.zeros(n, dtype=np.bool_)
        if n == 0:
            return Entries(long=long_sig, short=short_sig)

        zones_per_bar, atr_arr = causal_zones_per_bar(
            ctx,
            swing_window=p.swing_window,
            atr_period=p.atr_period,
            cluster_atr_multiple=p.cluster_atr_multiple,
        )
        opn = bid(ctx, "open")
        high = bid(ctx, "high")
        low = bid(ctx, "low")
        close = bid(ctx, "close")

        for i in range(n):
            atr_i = float(atr_arr[i])
            if not np.isfinite(atr_i) or atr_i <= 0.0:
                continue
            bar_range = float(high[i] - low[i])
            if bar_range <= 0.0:
                continue
            zones = zones_per_bar[i]
            if not zones:
                continue

            o_i, h_i, l_i, c_i = float(opn[i]), float(high[i]), float(low[i]), float(close[i])
            mid = l_i + 0.5 * bar_range
            lower_wick = min(o_i, c_i) - l_i
            upper_wick = h_i - max(o_i, c_i)
            tol = p.zone_tolerance_atr * atr_i

            bullish_rejection = lower_wick >= p.min_wick_ratio * bar_range and c_i >= mid
            bearish_rejection = upper_wick >= p.min_wick_ratio * bar_range and c_i <= mid

            if bullish_rejection:
                for z_lo, z_hi in zones:
                    z_mid = 0.5 * (z_lo + z_hi)
                    if z_mid <= c_i and l_i <= z_hi + tol and c_i >= z_lo - tol:
                        long_sig[i] = True
                        break
            if bearish_rejection:
                for z_lo, z_hi in zones:
                    z_mid = 0.5 * (z_lo + z_hi)
                    if z_mid >= c_i and h_i >= z_lo - tol and c_i <= z_hi + tol:
                        short_sig[i] = True
                        break

        return Entries(long=long_sig, short=short_sig)


# --- volume_breakout ----------------------------------------------------------------


class VolumeBreakoutParams(BlockParams):
    period: Period = 20
    volume_multiple: PositiveFloat = 1.5


@dataclass(frozen=True)
class VolumeBreakout:
    """Long when close > N-bar rolling high (excluding current bar) and volume >=
    volume_multiple x prior N-bar average volume; symmetric for short.
    """

    params: VolumeBreakoutParams

    def entries(self, ctx: MarketContext) -> Entries:
        p = self.params
        close = bid(ctx, "close")
        upper = donchian_high(bid(ctx, "high"), p.period)
        lower = donchian_low(bid(ctx, "low"), p.period)
        vol = ctx.bars["volume"].to_numpy(np.float64)
        avg_vol = previous(sma(vol, p.period))
        vol_ok = (avg_vol > 0.0) & (vol >= p.volume_multiple * avg_vol)
        return Entries(
            long=(close > upper) & vol_ok,
            short=(close < lower) & vol_ok,
            range_high=upper,
            range_low=lower,
        )
