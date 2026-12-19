"""Stop rules: the initial stop for a signal on bar i, from data up to bar i's close.

`prepare` computes per-bar arrays once; `initial_stop(i, side, entry_price)` reads them.
During warm-up the stop is NaN: the engine must treat a non-finite stop as "no trade".
"""

from dataclasses import dataclass

import numpy as np

from desk.shared.domain.primitives import Side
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
