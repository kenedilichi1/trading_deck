"""Stop rules: the initial stop for a signal on bar i, from data up to bar i's close.

`prepare` computes per-bar arrays once; `initial_stop(i, side, entry_price)` reads them.
During warm-up the stop is NaN: the engine must treat a non-finite stop as "no trade".
"""

from dataclasses import dataclass

import numpy as np

from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks._structure import causal_zones_per_bar
from desk.strategies.domain.blocks.base import (
    BlockParams,
    FloatArray,
    MarketContext,
    PreparedStop,
)
from desk.strategies.domain.blocks.common import (
    NonNegativeFloat,
    Period,
    PositiveFloat,
    bid,
    pip,
)
from desk.strategies.domain.indicators import atr, swing_high, swing_low


@dataclass(frozen=True)
class DistanceStop:
    """A stop `distance[i]` away from the entry price, on the losing side."""

    distance: FloatArray

    def initial_stop(self, signal_index: int, side: Side, entry_price: float) -> float:
        return entry_price - side.sign * float(self.distance[signal_index])


@dataclass(frozen=True)
class LevelStop:
    """A stop at a fixed level per bar: `long_level` for longs, `short_level` for shorts."""

    long_level: FloatArray
    short_level: FloatArray

    def initial_stop(self, signal_index: int, side: Side, entry_price: float) -> float:
        level = self.long_level if side is Side.BUY else self.short_level
        return float(level[signal_index])


# --- atr_stop -----------------------------------------------------------------------


class AtrStopParams(BlockParams):
    period: Period = 14
    multiple: PositiveFloat = 2.0


@dataclass(frozen=True)
class AtrStop:
    """`multiple` x ATR (at the signal bar) from the entry price."""

    params: AtrStopParams

    def prepare(self, ctx: MarketContext) -> PreparedStop:
        value = atr(bid(ctx, "high"), bid(ctx, "low"), bid(ctx, "close"), self.params.period)
        return DistanceStop(self.params.multiple * value)


# --- fixed_pips ---------------------------------------------------------------------


class FixedPipsParams(BlockParams):
    pips: PositiveFloat = 30.0


@dataclass(frozen=True)
class FixedPips:
    """A fixed number of pips from the entry price."""

    params: FixedPipsParams

    def prepare(self, ctx: MarketContext) -> PreparedStop:
        distance = self.params.pips * pip(ctx)
        return DistanceStop(np.full(len(ctx.bars), distance))


# --- swing_point --------------------------------------------------------------------


class SwingPointParams(BlockParams):
    lookback: Period = 10
    buffer_pips: NonNegativeFloat = 2.0


@dataclass(frozen=True)
class SwingPoint:
    """Longs: buffer below the lowest bid low of the last N bars (signal bar included).
    Shorts: buffer above the highest bid high.
    """

    params: SwingPointParams

    def prepare(self, ctx: MarketContext) -> PreparedStop:
        p = self.params
        buffer = p.buffer_pips * pip(ctx)
        return LevelStop(
            long_level=swing_low(bid(ctx, "low"), p.lookback) - buffer,
            short_level=swing_high(bid(ctx, "high"), p.lookback) + buffer,
        )


# --- channel_opposite ---------------------------------------------------------------


class ChannelOppositeParams(BlockParams):
    buffer_pips: NonNegativeFloat = 2.0


@dataclass(frozen=True)
class ChannelOpposite:
    """Longs: buffer below the breakout's range low at the signal bar; shorts: buffer
    above its range high. Needs an entry that exposes range levels (channel_breakout,
    range_breakout).
    """

    params: ChannelOppositeParams

    def prepare(self, ctx: MarketContext) -> PreparedStop:
        entries = ctx.entries
        if entries is None or entries.range_high is None or entries.range_low is None:
            raise ValueError(
                "channel_opposite needs range levels from a breakout entry "
                "(channel_breakout or range_breakout)"
            )
        buffer = self.params.buffer_pips * pip(ctx)
        return LevelStop(
            long_level=entries.range_low - buffer,
            short_level=entries.range_high + buffer,
        )


# --- zone_stop ----------------------------------------------------------------------


class ZoneStopParams(BlockParams):
    swing_window: Period = 2
    atr_period: Period = 14
    cluster_atr_multiple: PositiveFloat = 0.5
    buffer_atr: NonNegativeFloat = 0.25
    fallback_atr_multiple: PositiveFloat = 2.0


@dataclass(frozen=True)
class PreparedZoneStop:
    zones_per_bar: list[tuple[tuple[float, float], ...]]
    atr_values: FloatArray
    bar_ranges: FloatArray
    buffer_atr: float
    fallback_atr_multiple: float

    def initial_stop(self, signal_index: int, side: Side, entry_price: float) -> float:
        atr_i = float(self.atr_values[signal_index])
        if not np.isfinite(atr_i) or atr_i <= 0.0:
            # Warm-up causal fallback: use bar range or 1% of entry so stop is always finite & valid
            r_i = float(self.bar_ranges[signal_index])
            atr_i = r_i if (np.isfinite(r_i) and r_i > 0.0) else abs(entry_price) * 0.01

        buf = self.buffer_atr * atr_i
        fallback_dist = self.fallback_atr_multiple * atr_i
        zones = self.zones_per_bar[signal_index]

        if side is Side.BUY:
            candidates = [z_lo - buf for z_lo, _z_hi in zones if z_lo < entry_price]
            if candidates:
                nearest = max(candidates)
                if nearest < entry_price:
                    return nearest
            return entry_price - fallback_dist

        candidates = [z_hi + buf for _z_lo, z_hi in zones if z_hi > entry_price]
        if candidates:
            nearest = min(candidates)
            if nearest > entry_price:
                return nearest
        return entry_price + fallback_dist


@dataclass(frozen=True)
class ZoneStop:
    """Places stop beyond the nearest causal support zone (long) or resistance zone (short)
    with an ATR buffer, falling back to fallback_atr_multiple x ATR when no protective zone
    exists.
    """

    params: ZoneStopParams

    def prepare(self, ctx: MarketContext) -> PreparedStop:
        p = self.params
        zones_per_bar, atr_arr = causal_zones_per_bar(
            ctx,
            swing_window=p.swing_window,
            atr_period=p.atr_period,
            cluster_atr_multiple=p.cluster_atr_multiple,
        )
        bar_ranges = bid(ctx, "high") - bid(ctx, "low")
        return PreparedZoneStop(
            zones_per_bar=zones_per_bar,
            atr_values=atr_arr,
            bar_ranges=bar_ranges,
            buffer_atr=p.buffer_atr,
            fallback_atr_multiple=p.fallback_atr_multiple,
        )
