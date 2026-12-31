"""Exit rules: at the close of bar i of an open trade, propose an ExitInstruction.

Exits only propose; the engine applies them from bar i+1 (close at the next open, only
ever tighten the stop, nearest target wins). Each reads bars[0..i] only, through arrays
computed once in `prepare`. During warm-up an exit proposes nothing (NO_CHANGE).
"""

from dataclasses import dataclass
from typing import Self

import numpy as np
import pandas as pd
from pydantic import model_validator

from desk.strategies.domain.blocks._structure import causal_zones_per_bar
from desk.strategies.domain.blocks.base import (
    NO_CHANGE,
    BlockParams,
    BoolArray,
    ExitInstruction,
    FloatArray,
    MarketContext,
    PreparedExit,
    TradeState,
)
from desk.strategies.domain.blocks.common import (
    EPSILON,
    Period,
    PositiveFloat,
    TimeOfDay,
    bid,
    minutes,
    minutes_of_day,
)
from desk.strategies.domain.indicators import atr, donchian_high, donchian_low, sma

# --- fixed_rr_target ----------------------------------------------------------------


class FixedRrTargetParams(BlockParams):
    r_multiple: PositiveFloat = 2.0


@dataclass(frozen=True)
class FixedRrTarget:
    """Target at entry +/- r_multiple x the initial risk."""

    params: FixedRrTargetParams

    def prepare(self, ctx: MarketContext) -> PreparedExit:
        return self

    def on_close(self, i: int, trade: TradeState) -> ExitInstruction:
        distance = self.params.r_multiple * trade.initial_risk
        return ExitInstruction(
            target=trade.entry_price + trade.side.sign * distance, reason="fixed_rr_target"
        )


# --- atr_trailing -------------------------------------------------------------------


class AtrTrailingParams(BlockParams):
    period: Period = 14
    multiple: PositiveFloat = 3.0


@dataclass(frozen=True)
class PreparedAtrTrailing:
    distance: FloatArray

    def on_close(self, i: int, trade: TradeState) -> ExitInstruction:
        distance = self.distance[i]
        if np.isnan(distance):
            return NO_CHANGE
        stop = trade.best_price - trade.side.sign * float(distance)
        return ExitInstruction(stop=stop, reason="atr_trailing")


@dataclass(frozen=True)
class AtrTrailing:
    """Proposes a stop `multiple` x ATR(bar i) behind the best price since entry."""

    params: AtrTrailingParams

    def prepare(self, ctx: MarketContext) -> PreparedExit:
        value = atr(bid(ctx, "high"), bid(ctx, "low"), bid(ctx, "close"), self.params.period)
        return PreparedAtrTrailing(self.params.multiple * value)


# --- channel_trailing ---------------------------------------------------------------


class ChannelTrailingParams(BlockParams):
    lookback: Period = 10


@dataclass(frozen=True)
class PreparedSideClose:
    """Closes a long on the bars where `long_exit` is True, a short where `short_exit` is."""

    long_exit: BoolArray
    short_exit: BoolArray
    reason: str

    def on_close(self, i: int, trade: TradeState) -> ExitInstruction:
        hit = self.long_exit[i] if trade.side.sign > 0 else self.short_exit[i]
        return ExitInstruction(close=True, reason=self.reason) if hit else NO_CHANGE


@dataclass(frozen=True)
class ChannelTrailing:
    """Closes a long when the close is below the lowest low of the previous N bars, and a
    short when it is above the highest high (Donchian, current bar excluded).
    """

    params: ChannelTrailingParams

    def prepare(self, ctx: MarketContext) -> PreparedExit:
        close = bid(ctx, "close")
        return PreparedSideClose(
            long_exit=close < donchian_low(bid(ctx, "low"), self.params.lookback),
            short_exit=close > donchian_high(bid(ctx, "high"), self.params.lookback),
            reason="channel_trailing",
        )


# --- opposite_signal ----------------------------------------------------------------


class OppositeSignalParams(BlockParams):
    pass


@dataclass(frozen=True)
class OppositeSignal:
    """Closes a long when the strategy's entry trigger fires short, and vice versa."""

    params: OppositeSignalParams

    def prepare(self, ctx: MarketContext) -> PreparedExit:
        if ctx.entries is None:
            raise ValueError("opposite_signal needs the strategy's entry signals")
        # A long closes on a short signal and a short on a long one.
        return PreparedSideClose(
            long_exit=ctx.entries.short, short_exit=ctx.entries.long, reason="opposite_signal"
        )


# --- time_stop ----------------------------------------------------------------------


class TimeStopParams(BlockParams):
    bars: Period = 20


@dataclass(frozen=True)
class TimeStop:
    """Closes once the trade has been open `bars` bars (the entry bar counts as one)."""

    params: TimeStopParams

    def prepare(self, ctx: MarketContext) -> PreparedExit:
        return self

    def on_close(self, i: int, trade: TradeState) -> ExitInstruction:
        if i - trade.entry_index + 1 >= self.params.bars:
            return ExitInstruction(close=True, reason="time_stop")
        return NO_CHANGE


# --- session_end --------------------------------------------------------------------


class SessionEndParams(BlockParams):
    time: TimeOfDay = "16:00"


@dataclass(frozen=True)
class PreparedSessionEnd:
    due: BoolArray

    def on_close(self, i: int, trade: TradeState) -> ExitInstruction:
        return ExitInstruction(close=True, reason="session_end") if self.due[i] else NO_CHANGE


@dataclass(frozen=True)
class SessionEnd:
    """Closes when the next bar would open at or after `time` (UTC) on the clock. The
    next open is bar i's open plus the timeframe, so it never peeks at bar i+1. A bar
    followed by midnight compares 00:00, so overnight trades wait for the next day.
    """

    params: SessionEndParams

    def prepare(self, ctx: MarketContext) -> PreparedExit:
        next_open = pd.DatetimeIndex(ctx.bars.index) + ctx.timeframe.duration
        return PreparedSessionEnd(minutes_of_day(next_open) >= minutes(self.params.time))


# --- band_mid_target ----------------------------------------------------------------


class BandMidTargetParams(BlockParams):
    period: Period = 20


@dataclass(frozen=True)
class PreparedBandMidTarget:
    close: FloatArray
    middle: FloatArray

    def on_close(self, i: int, trade: TradeState) -> ExitInstruction:
        middle = float(self.middle[i])
        if np.isnan(middle):
            return NO_CHANGE
        if trade.side.sign * (self.close[i] - middle) >= -EPSILON:
            return ExitInstruction(close=True, reason="band_mid_target")
        return ExitInstruction(target=middle, reason="band_mid_target")


@dataclass(frozen=True)
class BandMidTarget:
    """Targets the Bollinger middle band (SMA) as of bar i. If the close has already
    reached it, closes at the next open instead of placing a target through the market.
    """

    params: BandMidTargetParams

    def prepare(self, ctx: MarketContext) -> PreparedExit:
        close = bid(ctx, "close")
        return PreparedBandMidTarget(close=close, middle=sma(close, self.params.period))


# --- breakeven_after_r --------------------------------------------------------------


class BreakevenAfterRParams(BlockParams):
    r_multiple: PositiveFloat = 1.0


@dataclass(frozen=True)
class BreakevenAfterR:
    """Proposes a stop at the entry price once the best price since entry has moved
    r_multiple x the initial risk in the trade's favour. Never closes on its own.
    """

    params: BreakevenAfterRParams

    def prepare(self, ctx: MarketContext) -> PreparedExit:
        return self

    def on_close(self, i: int, trade: TradeState) -> ExitInstruction:
        progress = trade.side.sign * (trade.best_price - trade.entry_price)
        if progress >= self.params.r_multiple * trade.initial_risk - EPSILON:
            return ExitInstruction(stop=trade.entry_price, reason="breakeven_after_r")
        return NO_CHANGE


# --- zone_target --------------------------------------------------------------------


class ZoneTargetParams(BlockParams):
    swing_window: Period = 2
    atr_period: Period = 14
    cluster_atr_multiple: PositiveFloat = 0.5
    min_rr: PositiveFloat = 1.5
    fallback_rr: PositiveFloat = 2.0

    @model_validator(mode="after")
    def _fallback_at_least_min_rr(self) -> Self:
        if self.fallback_rr < self.min_rr:
            raise ValueError(f"fallback_rr ({self.fallback_rr}) must be >= min_rr ({self.min_rr})")
        return self


@dataclass(frozen=True)
class PreparedZoneTarget:
    zones_per_bar: list[tuple[tuple[float, float], ...]]
    bid_close: FloatArray
    ask_close: FloatArray
    min_rr: float
    fallback_rr: float

    def on_close(self, i: int, trade: TradeState) -> ExitInstruction:
        risk = trade.initial_risk
        if risk <= 0.0:
            return NO_CHANGE
        ref_idx = trade.signal_index if 0 <= trade.signal_index <= i else i
        zones = self.zones_per_bar[ref_idx]
        min_dist = self.min_rr * risk
        fallback_dist = self.fallback_rr * risk

        if trade.side.sign > 0:
            min_level = trade.entry_price + min_dist
            candidates = [z_lo for z_lo, _z_hi in zones if z_lo >= min_level - EPSILON]
            target = min(candidates) if candidates else trade.entry_price + fallback_dist
            if float(self.bid_close[i]) >= target - EPSILON:
                return ExitInstruction(close=True, reason="zone_target")
            return ExitInstruction(target=target, reason="zone_target")

        max_level = trade.entry_price - min_dist
        candidates = [z_hi for _z_lo, z_hi in zones if z_hi <= max_level + EPSILON]
        target = max(candidates) if candidates else trade.entry_price - fallback_dist
        if float(self.ask_close[i]) <= target + EPSILON:
            return ExitInstruction(close=True, reason="zone_target")
        return ExitInstruction(target=target, reason="zone_target")


@dataclass(frozen=True)
class ZoneTarget:
    """Targets the nearest opposing causal resistance (long) or support (short) zone
    beyond min_rr x risk, falling back to fallback_rr x risk when none qualifies.
    """

    params: ZoneTargetParams

    def prepare(self, ctx: MarketContext) -> PreparedExit:
        p = self.params
        zones_per_bar, _atr = causal_zones_per_bar(
            ctx,
            swing_window=p.swing_window,
            atr_period=p.atr_period,
            cluster_atr_multiple=p.cluster_atr_multiple,
        )
        return PreparedZoneTarget(
            zones_per_bar=zones_per_bar,
            bid_close=bid(ctx, "close"),
            ask_close=ctx.bars["ask_close"].to_numpy(np.float64),
            min_rr=p.min_rr,
            fallback_rr=p.fallback_rr,
        )
