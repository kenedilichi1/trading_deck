"""The 35 building blocks by name. Must match the catalogue in strategies/PROMPT.md
exactly (names, kinds, params, defaults); tests/strategies/domain/blocks/test_registry.py
checks this.
"""

from collections.abc import Callable
from datetime import timedelta
from typing import Final

from desk.market_data.domain.bar import Timeframe
from desk.strategies.domain.blocks import entries, exits, filters, stops
from desk.strategies.domain.blocks.base import (
    Block,
    BlockDefinition,
    BlockKind,
    BlockParams,
    Requirement,
)

# Bars for a recursive indicator's seed to wash out below 1e-9: Wilder smoothing forgets
# (1 - 1/n) per bar, an EMA (1 - 2/(n+1)) per bar. StrategySession multiplies by 3 again.
_WILDER_BARS: Final = 9
_EMA_BARS: Final = 5


def _ma_bars(period: int, ma_type: str) -> int:
    return period * _EMA_BARS if ma_type == "ema" else period


def _bars_per_day(timeframe: Timeframe) -> int:
    return timedelta(days=1) // timeframe.duration


_SIGNALS: Final[frozenset[Requirement]] = frozenset({"entry_signals"})
_SIGNALS_AND_RANGE: Final[frozenset[Requirement]] = frozenset({"entry_signals", "range_levels"})


def _define[P: BlockParams](
    name: str,
    kind: BlockKind,
    params: type[P],
    block: Callable[[P], Block],
    description: str,
    *,
    requires: frozenset[Requirement] = frozenset(),
    provides: frozenset[Requirement] = frozenset(),
    intraday_only: bool = False,
    lookback: Callable[[P, Timeframe], int],
) -> BlockDefinition:
    def build(given: BlockParams) -> Block:
        if not isinstance(given, params):
            raise TypeError(f"{name} needs {params.__name__}, got {type(given).__name__}")
        return block(given)

    def bars_needed(given: BlockParams, timeframe: Timeframe) -> int:
        if not isinstance(given, params):
            raise TypeError(f"{name} needs {params.__name__}, got {type(given).__name__}")
        return lookback(given, timeframe)

    return BlockDefinition(
        name=name,
        kind=kind,
        params=params,
        build=build,
        description=description,
        requires=requires,
        provides=provides,
        intraday_only=intraday_only,
        lookback=bars_needed,
    )


_DEFINITIONS: Final = (
    # Entry triggers
    _define(
        "ma_cross",
        "entry",
        entries.MaCrossParams,
        entries.MaCross,
        "fast MA crosses slow MA (long on cross up, short on cross down)",
        provides=_SIGNALS,
        lookback=lambda p, tf: _ma_bars(p.slow, p.ma_type) + 1,
    ),
    _define(
        "channel_breakout",
        "entry",
        entries.ChannelBreakoutParams,
        entries.ChannelBreakout,
        "close breaks the highest high / lowest low of the previous N bars",
        provides=_SIGNALS_AND_RANGE,
        lookback=lambda p, tf: p.lookback + 1,
    ),
    _define(
        "range_breakout",
        "entry",
        entries.RangeBreakoutParams,
        entries.RangeBreakout,
        "price breaks the high/low of a fixed daily time window",
        provides=_SIGNALS_AND_RANGE,
        intraday_only=True,
        lookback=lambda p, tf: _bars_per_day(tf),
    ),
    _define(
        "range_sweep",
        "entry",
        entries.RangeSweepParams,
        entries.RangeSweep,
        "price sweeps past the high/low of a fixed daily time window and closes back inside",
        provides=_SIGNALS_AND_RANGE,
        intraday_only=True,
        lookback=lambda p, tf: _bars_per_day(tf),
    ),
    _define(
        "band_reversion",
        "entry",
        entries.BandReversionParams,
        entries.BandReversion,
        "close goes outside a Bollinger band, then closes back inside "
        "(long at lower band, short at upper)",
        provides=_SIGNALS,
        lookback=lambda p, tf: p.period + 1,
    ),
    _define(
        "rsi_extreme",
        "entry",
        entries.RsiExtremeParams,
        entries.RsiExtreme,
        "RSI crosses back up through oversold (long) or down through overbought (short)",
        provides=_SIGNALS,
        lookback=lambda p, tf: _WILDER_BARS * p.period + 1,
    ),
    _define(
        "pullback_to_ma",
        "entry",
        entries.PullbackToMaParams,
        entries.PullbackToMa,
        "in an uptrend (close > MA), price touches the MA and closes back above it; "
        "mirror for shorts",
        provides=_SIGNALS,
        lookback=lambda p, tf: _ma_bars(p.period, p.ma_type) + 1,
    ),
    _define(
        "trend_direction",
        "entry",
        entries.TrendDirectionParams,
        entries.TrendDirection,
        "close crosses above/below a long MA; holds the direction while it stays there",
        provides=_SIGNALS,
        lookback=lambda p, tf: _ma_bars(p.period, p.ma_type) + 1,
    ),
    _define(
        "turtle_soup",
        "entry",
        entries.TurtleSoupParams,
        entries.TurtleSoup,
        "price breaks the N-bar low/high (made at least min_gap bars ago), then closes "
        "back inside: same bar, or the next bar for plus_one",
        provides=_SIGNALS,
        lookback=lambda p, tf: p.lookback + 2,
    ),
    _define(
        "bos_entry",
        "entry",
        entries.BosEntryParams,
        entries.BosEntry,
        "causal break of structure beyond the last confirmed fractal swing high/low",
        provides=_SIGNALS,
        lookback=lambda p, tf: max(_WILDER_BARS * p.atr_period, 6 * p.swing_window + 1),
    ),
    _define(
        "zone_bounce",
        "entry",
        entries.ZoneBounceParams,
        entries.ZoneBounce,
        "price touches a causal support/resistance zone and prints a rejection candle",
        provides=_SIGNALS,
        lookback=lambda p, tf: max(_WILDER_BARS * p.atr_period, 6 * p.swing_window + 1),
    ),
    _define(
        "volume_breakout",
        "entry",
        entries.VolumeBreakoutParams,
        entries.VolumeBreakout,
        "close breaks the previous N-bar high/low with volume expansion above rolling average",
        provides=_SIGNALS_AND_RANGE,
        lookback=lambda p, tf: p.period + 1,
    ),
    # Filters
    _define(
        "trend_filter",
        "filter",
        filters.TrendFilterParams,
        filters.TrendFilter,
        "longs only above the MA, shorts only below; optional higher timeframe",
        lookback=lambda p, tf: _ma_bars(p.period, p.ma_type),
    ),
    _define(
        "adx_regime",
        "filter",
        filters.AdxRegimeParams,
        filters.AdxRegime,
        "ADX is in the chosen regime: `trending` (ADX ≥ threshold) or `ranging` (ADX < threshold)",
        lookback=lambda p, tf: 2 * _WILDER_BARS * p.period,
    ),
    _define(
        "volatility_band",
        "filter",
        filters.VolatilityBandParams,
        filters.VolatilityBand,
        "ATR's percentile over the last N bars is between min and max",
        lookback=lambda p, tf: _WILDER_BARS * p.atr_period + p.lookback,
    ),
    _define(
        "session_window",
        "filter",
        filters.SessionWindowParams,
        filters.SessionWindow,
        "bar time is within the UTC window",
        intraday_only=True,
        lookback=lambda p, tf: 0,
    ),
    _define(
        "spread_max",
        "filter",
        filters.SpreadMaxParams,
        filters.SpreadMax,
        "current spread is at most the limit",
        lookback=lambda p, tf: 0,
    ),
    _define(
        "carry_filter",
        "filter",
        filters.CarryFilterParams,
        filters.CarryFilter,
        "the interest-rate differential favours the trade direction",
        requires=frozenset({"rate_differential"}),
        lookback=lambda p, tf: 0,
    ),
    _define(
        "day_of_week",
        "filter",
        filters.DayOfWeekParams,
        filters.DayOfWeek,
        "bar's weekday is in the allowed list",
        lookback=lambda p, tf: 0,
    ),
    _define(
        "structure_trend",
        "filter",
        filters.StructureTrendParams,
        filters.StructureTrend,
        "causal market structure trend from confirmed fractals allows the trade direction",
        lookback=lambda p, tf: max(_WILDER_BARS * p.atr_period, 6 * p.swing_window + 1),
    ),
    _define(
        "crowding_filter",
        "filter",
        filters.CrowdingFilterParams,
        filters.CrowdingFilter,
        "blocks crowded longs/shorts or leveraged squeeze risk when funding/OI columns are present",
        lookback=lambda p, tf: p.lookback_bars,
    ),
    # Stop-loss
    _define(
        "atr_stop",
        "stop",
        stops.AtrStopParams,
        stops.AtrStop,
        "N \u00d7 ATR from the entry",
        lookback=lambda p, tf: _WILDER_BARS * p.period + 1,
    ),
    _define(
        "fixed_pips",
        "stop",
        stops.FixedPipsParams,
        stops.FixedPips,
        "fixed distance from the entry",
        lookback=lambda p, tf: 0,
    ),
    _define(
        "swing_point",
        "stop",
        stops.SwingPointParams,
        stops.SwingPoint,
        "beyond the most recent swing low (long) / high (short)",
        lookback=lambda p, tf: p.lookback,
    ),
    _define(
        "channel_opposite",
        "stop",
        stops.ChannelOppositeParams,
        stops.ChannelOpposite,
        "at the opposite side of the breakout range or channel",
        requires=frozenset({"range_levels"}),
        lookback=lambda p, tf: 0,
    ),
    _define(
        "zone_stop",
        "stop",
        stops.ZoneStopParams,
        stops.ZoneStop,
        "beyond the nearest causal support/resistance zone with an ATR buffer and fallback",
        lookback=lambda p, tf: max(_WILDER_BARS * p.atr_period, 6 * p.swing_window + 1),
    ),
    # Exits
    _define(
        "fixed_rr_target",
        "exit",
        exits.FixedRrTargetParams,
        exits.FixedRrTarget,
        "price reaches N \u00d7 the initial risk",
        lookback=lambda p, tf: 0,
    ),
    _define(
        "atr_trailing",
        "exit",
        exits.AtrTrailingParams,
        exits.AtrTrailing,
        "price retraces N \u00d7 ATR from its best level since entry",
        lookback=lambda p, tf: _WILDER_BARS * p.period + 1,
    ),
    _define(
        "channel_trailing",
        "exit",
        exits.ChannelTrailingParams,
        exits.ChannelTrailing,
        "close breaks the N-bar low (long) / high (short)",
        lookback=lambda p, tf: p.lookback + 1,
    ),
    _define(
        "opposite_signal",
        "exit",
        exits.OppositeSignalParams,
        exits.OppositeSignal,
        "the entry trigger fires in the other direction",
        requires=frozenset({"entry_signals"}),
        lookback=lambda p, tf: 0,
    ),
    _define(
        "time_stop",
        "exit",
        exits.TimeStopParams,
        exits.TimeStop,
        "the trade has been open N bars",
        lookback=lambda p, tf: 0,
    ),
    _define(
        "session_end",
        "exit",
        exits.SessionEndParams,
        exits.SessionEnd,
        "the UTC time is reached",
        intraday_only=True,
        lookback=lambda p, tf: 0,
    ),
    _define(
        "band_mid_target",
        "exit",
        exits.BandMidTargetParams,
        exits.BandMidTarget,
        "price reaches the Bollinger middle band",
        lookback=lambda p, tf: p.period,
    ),
    _define(
        "breakeven_after_r",
        "exit",
        exits.BreakevenAfterRParams,
        exits.BreakevenAfterR,
        "moves the stop to entry once price reaches N \u00d7 risk (never closes on its own)",
        lookback=lambda p, tf: 0,
    ),
    _define(
        "zone_target",
        "exit",
        exits.ZoneTargetParams,
        exits.ZoneTarget,
        "price reaches the nearest opposing causal support/resistance zone (with min/fallback R)",
        lookback=lambda p, tf: max(_WILDER_BARS * p.atr_period, 6 * p.swing_window + 1),
    ),
)

BLOCKS: Final[dict[str, BlockDefinition]] = {d.name: d for d in _DEFINITIONS}


def get_block(name: str) -> BlockDefinition:
    try:
        return BLOCKS[name]
    except KeyError:
        raise KeyError(f"unknown building block {name!r}") from None
