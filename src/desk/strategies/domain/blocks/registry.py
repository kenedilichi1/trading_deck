"""The 26 building blocks by name. Must match the catalogue in strategies/PROMPT.md
exactly (names, kinds, params, defaults); tests/strategies/domain/blocks/test_registry.py
checks this.
"""

from collections.abc import Callable
from typing import Final

from desk.strategies.domain.blocks import entries, exits, filters, stops
from desk.strategies.domain.blocks.base import (
    Block,
    BlockDefinition,
    BlockKind,
    BlockParams,
    Requirement,
)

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
) -> BlockDefinition:
    def build(given: BlockParams) -> Block:
        if not isinstance(given, params):
            raise TypeError(f"{name} needs {params.__name__}, got {type(given).__name__}")
        return block(given)

    return BlockDefinition(
        name=name,
        kind=kind,
        params=params,
        build=build,
        description=description,
        requires=requires,
        provides=provides,
        intraday_only=intraday_only,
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
    ),
    _define(
        "channel_breakout",
        "entry",
        entries.ChannelBreakoutParams,
        entries.ChannelBreakout,
        "close breaks the highest high / lowest low of the previous N bars",
        provides=_SIGNALS_AND_RANGE,
    ),
    _define(
        "range_breakout",
        "entry",
        entries.RangeBreakoutParams,
        entries.RangeBreakout,
        "price breaks the high/low of a fixed daily time window",
        provides=_SIGNALS_AND_RANGE,
        intraday_only=True,
    ),
    _define(
        "band_reversion",
        "entry",
        entries.BandReversionParams,
        entries.BandReversion,
        "close goes outside a Bollinger band, then closes back inside "
        "(long at lower band, short at upper)",
        provides=_SIGNALS,
    ),
    _define(
        "rsi_extreme",
        "entry",
        entries.RsiExtremeParams,
        entries.RsiExtreme,
        "RSI crosses back up through oversold (long) or down through overbought (short)",
        provides=_SIGNALS,
    ),
    _define(
        "pullback_to_ma",
        "entry",
        entries.PullbackToMaParams,
        entries.PullbackToMa,
        "in an uptrend (close > MA), price touches the MA and closes back above it; "
        "mirror for shorts",
        provides=_SIGNALS,
    ),
    _define(
        "trend_direction",
        "entry",
        entries.TrendDirectionParams,
        entries.TrendDirection,
        "close crosses above/below a long MA; holds the direction while it stays there",
        provides=_SIGNALS,
    ),
    # Filters
    _define(
        "trend_filter",
        "filter",
        filters.TrendFilterParams,
        filters.TrendFilter,
        "longs only above the MA, shorts only below; optional higher timeframe",
    ),
    _define(
        "adx_regime",
        "filter",
        filters.AdxRegimeParams,
        filters.AdxRegime,
        "ADX is in the chosen regime: `trending` (ADX ≥ threshold) or `ranging` (ADX < threshold)",
    ),
    _define(
        "volatility_band",
        "filter",
        filters.VolatilityBandParams,
        filters.VolatilityBand,
        "ATR's percentile over the last N bars is between min and max",
    ),
    _define(
        "session_window",
        "filter",
        filters.SessionWindowParams,
        filters.SessionWindow,
        "bar time is within the UTC window",
        intraday_only=True,
    ),
    _define(
        "spread_max",
        "filter",
        filters.SpreadMaxParams,
        filters.SpreadMax,
        "current spread is at most the limit",
    ),
    _define(
        "carry_filter",
        "filter",
        filters.CarryFilterParams,
        filters.CarryFilter,
        "the interest-rate differential favours the trade direction",
        requires=frozenset({"rate_differential"}),
    ),
    _define(
        "day_of_week",
        "filter",
        filters.DayOfWeekParams,
        filters.DayOfWeek,
        "bar's weekday is in the allowed list",
    ),
    # Stop-loss
    _define(
        "atr_stop",
        "stop",
        stops.AtrStopParams,
        stops.AtrStop,
        "N \u00d7 ATR from the entry",
    ),
    _define(
        "fixed_pips",
        "stop",
        stops.FixedPipsParams,
        stops.FixedPips,
        "fixed distance from the entry",
    ),
    _define(
        "swing_point",
        "stop",
        stops.SwingPointParams,
        stops.SwingPoint,
        "beyond the most recent swing low (long) / high (short)",
    ),
    _define(
        "channel_opposite",
        "stop",
        stops.ChannelOppositeParams,
        stops.ChannelOpposite,
        "at the opposite side of the breakout range or channel",
        requires=frozenset({"range_levels"}),
    ),
    # Exits
    _define(
        "fixed_rr_target",
        "exit",
        exits.FixedRrTargetParams,
        exits.FixedRrTarget,
        "price reaches N \u00d7 the initial risk",
    ),
    _define(
        "atr_trailing",
        "exit",
        exits.AtrTrailingParams,
        exits.AtrTrailing,
        "price retraces N \u00d7 ATR from its best level since entry",
    ),
    _define(
        "channel_trailing",
        "exit",
        exits.ChannelTrailingParams,
        exits.ChannelTrailing,
        "close breaks the N-bar low (long) / high (short)",
    ),
    _define(
        "opposite_signal",
        "exit",
        exits.OppositeSignalParams,
        exits.OppositeSignal,
        "the entry trigger fires in the other direction",
        requires=frozenset({"entry_signals"}),
    ),
    _define(
        "time_stop",
        "exit",
        exits.TimeStopParams,
        exits.TimeStop,
        "the trade has been open N bars",
    ),
    _define(
        "session_end",
        "exit",
        exits.SessionEndParams,
        exits.SessionEnd,
        "the UTC time is reached",
        intraday_only=True,
    ),
    _define(
        "band_mid_target",
        "exit",
        exits.BandMidTargetParams,
        exits.BandMidTarget,
        "price reaches the Bollinger middle band",
    ),
    _define(
        "breakeven_after_r",
        "exit",
        exits.BreakevenAfterRParams,
        exits.BreakevenAfterR,
        "moves the stop to entry once price reaches N \u00d7 risk (never closes on its own)",
    ),
)

BLOCKS: Final[dict[str, BlockDefinition]] = {d.name: d for d in _DEFINITIONS}


def get_block(name: str) -> BlockDefinition:
    try:
        return BLOCKS[name]
    except KeyError:
        raise KeyError(f"unknown building block {name!r}") from None
