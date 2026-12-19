"""Small fake building blocks for tests of the spec validator, engine and CLI.

The real blocks live in strategies/domain/blocks (built separately). These fakes use the
catalogue's names and parameters so the baselines validate against FAKE_REGISTRY, but their
behaviour is deliberately trivial and causal.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import numpy as np

from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks.base import (
    NO_CHANGE,
    Block,
    BlockDefinition,
    BlockKind,
    BlockParams,
    Entries,
    ExitInstruction,
    MarketContext,
    Permission,
    PreparedExit,
    PreparedStop,
    Requirement,
    TradeState,
)

# --- generic scripted blocks, used directly by engine tests -------------------------------


@dataclass(frozen=True)
class ScriptedEntry:
    """Fires long/short at the given bar indices (signal at that bar's close)."""

    long_at: frozenset[int] = frozenset()
    short_at: frozenset[int] = frozenset()
    max_one_per_day: bool = False

    def entries(self, ctx: MarketContext) -> Entries:
        n = len(ctx.bars)
        long = np.zeros(n, dtype=np.bool_)
        short = np.zeros(n, dtype=np.bool_)
        long[[i for i in self.long_at if i < n]] = True
        short[[i for i in self.short_at if i < n]] = True
        return Entries(long=long, short=short, max_one_per_day=self.max_one_per_day)


@dataclass(frozen=True)
class SmaCrossEntry:
    """Long when the bid close crosses above its SMA, short on the cross below. Causal."""

    period: int

    def entries(self, ctx: MarketContext) -> Entries:
        close = ctx.bars["bid_close"]
        sma = close.rolling(self.period).mean()
        above = (close > sma).to_numpy()
        was_above = np.concatenate([[False], above[:-1]])
        valid = sma.notna().to_numpy() & np.concatenate([[False], sma.notna().to_numpy()[:-1]])
        long = above & ~was_above & valid
        short = ~above & was_above & valid
        return Entries(long=long, short=short)


@dataclass(frozen=True)
class ScriptedFilter:
    long: tuple[bool, ...] | None = None  # None: permit every bar
    short: tuple[bool, ...] | None = None

    def permits(self, ctx: MarketContext) -> Permission:
        n = len(ctx.bars)
        long = np.ones(n, np.bool_) if self.long is None else np.asarray(self.long[:n])
        short = np.ones(n, np.bool_) if self.short is None else np.asarray(self.short[:n])
        return Permission(long=long, short=short)


@dataclass(frozen=True)
class _DistanceStop:
    distance: float

    def initial_stop(self, signal_index: int, side: Side, entry_price: float) -> float:
        return entry_price - side.sign * self.distance


@dataclass(frozen=True)
class DistanceStop:
    """Initial stop a fixed price distance from the fill."""

    distance: float

    def prepare(self, ctx: MarketContext) -> PreparedStop:
        return _DistanceStop(self.distance)


@dataclass(frozen=True)
class _LevelStop:
    level: float

    def initial_stop(self, signal_index: int, side: Side, entry_price: float) -> float:
        return self.level


@dataclass(frozen=True)
class LevelStop:
    """Initial stop at a fixed price, whatever the side (to test invalid stops)."""

    level: float

    def prepare(self, ctx: MarketContext) -> PreparedStop:
        return _LevelStop(self.level)


OnClose = Callable[[int, TradeState], ExitInstruction]


@dataclass(frozen=True)
class _ScriptedPrepared:
    fn: OnClose

    def on_close(self, i: int, trade: TradeState) -> ExitInstruction:
        return self.fn(i, trade)


@dataclass(frozen=True)
class ScriptedExit:
    """An exit whose on_close is the given function."""

    fn: OnClose

    def prepare(self, ctx: MarketContext) -> PreparedExit:
        return _ScriptedPrepared(self.fn)


def no_change(i: int, trade: TradeState) -> ExitInstruction:
    return NO_CHANGE


# --- a fake registry with the catalogue's names -------------------------------------------

MaType = Literal["ema", "sma"]


class MaCrossParams(BlockParams):
    fast: int = 20
    slow: int = 50
    ma_type: MaType = "ema"


class ChannelBreakoutParams(BlockParams):
    lookback: int = 20


class RangeBreakoutParams(BlockParams):
    range_start: str = "00:00"
    range_end: str = "07:00"
    entry_until: str = "12:00"
    buffer_pips: float = 2


class BandReversionParams(BlockParams):
    period: int = 20
    std: float = 2.0


class TrendDirectionParams(BlockParams):
    period: int = 200
    ma_type: MaType = "sma"


class TrendFilterParams(BlockParams):
    period: int = 200
    ma_type: MaType = "sma"
    timeframe: str = "same"


class AdxRegimeParams(BlockParams):
    period: int = 14
    threshold: float = 25
    regime: Literal["trending", "ranging"] = "trending"


class SpreadMaxParams(BlockParams):
    max_pips: float = 1.5


class CarryFilterParams(BlockParams):
    min_diff_pct: float = 0.0


class DayOfWeekParams(BlockParams):
    days: tuple[str, ...] = ("Mon", "Tue", "Wed", "Thu", "Fri")


class AtrStopParams(BlockParams):
    period: int = 14
    multiple: float = 2.0


class FixedPipsParams(BlockParams):
    pips: float = 30


class ChannelOppositeParams(BlockParams):
    buffer_pips: float = 2


class FixedRrTargetParams(BlockParams):
    r_multiple: float = 2.0


class OppositeSignalParams(BlockParams):
    pass


class TimeStopParams(BlockParams):
    bars: int = 20


class ChannelTrailingParams(BlockParams):
    lookback: int = 10


class AtrTrailingParams(BlockParams):
    period: int = 14
    multiple: float = 3.0


class BandMidTargetParams(BlockParams):
    period: int = 20


class SessionEndParams(BlockParams):
    time: str = "16:00"


@dataclass(frozen=True)
class _NeverEntry:
    def entries(self, ctx: MarketContext) -> Entries:
        n = len(ctx.bars)
        return Entries(long=np.zeros(n, np.bool_), short=np.zeros(n, np.bool_))


@dataclass(frozen=True)
class _RangeEntry:
    """Never fires, but provides range levels like a breakout entry."""

    def entries(self, ctx: MarketContext) -> Entries:
        n = len(ctx.bars)
        nan = np.full(n, np.nan)
        return Entries(
            long=np.zeros(n, np.bool_), short=np.zeros(n, np.bool_), range_high=nan, range_low=nan
        )


@dataclass(frozen=True)
class _DenyAll:
    def permits(self, ctx: MarketContext) -> Permission:
        n = len(ctx.bars)
        return Permission(long=np.zeros(n, np.bool_), short=np.zeros(n, np.bool_))


def _time_stop(bars: int) -> ScriptedExit:
    def fn(i: int, trade: TradeState) -> ExitInstruction:
        if i - trade.entry_index + 1 >= bars:
            return ExitInstruction(close=True, reason="time_stop")
        return NO_CHANGE

    return ScriptedExit(fn)


def _rr_target(r_multiple: float) -> ScriptedExit:
    def fn(i: int, trade: TradeState) -> ExitInstruction:
        target = trade.entry_price + trade.side.sign * r_multiple * trade.initial_risk
        return ExitInstruction(target=target)

    return ScriptedExit(fn)


def _definition(
    name: str,
    kind: BlockKind,
    params: type[BlockParams],
    build: Callable[[BlockParams], Block],
    requires: frozenset[Requirement] = frozenset(),
    provides: frozenset[Requirement] = frozenset(),
) -> tuple[str, BlockDefinition]:
    """Like the real catalogue, every entry provides its entry signals."""
    if kind == "entry":
        provides |= {"entry_signals"}
    return name, BlockDefinition(
        name=name,
        kind=kind,
        params=params,
        build=build,
        description=f"fake {name}",
        requires=requires,
        provides=provides,
    )


def _ma_cross(p: BlockParams) -> Block:
    assert isinstance(p, MaCrossParams)
    return SmaCrossEntry(p.fast)


def _channel_breakout(p: BlockParams) -> Block:
    assert isinstance(p, ChannelBreakoutParams)
    return SmaCrossEntry(p.lookback)


def _atr_stop(p: BlockParams) -> Block:
    assert isinstance(p, AtrStopParams)
    return DistanceStop(p.multiple * 0.0010)


def _fixed_pips(p: BlockParams) -> Block:
    assert isinstance(p, FixedPipsParams)
    return DistanceStop(p.pips * 0.0001)


def _fixed_rr(p: BlockParams) -> Block:
    assert isinstance(p, FixedRrTargetParams)
    return _rr_target(p.r_multiple)


def _time(p: BlockParams) -> Block:
    assert isinstance(p, TimeStopParams)
    return _time_stop(p.bars)


def _channel_opposite(p: BlockParams) -> Block:
    return DistanceStop(0.0020)


def _never(p: BlockParams) -> Block:
    return _NeverEntry()


def _range(p: BlockParams) -> Block:
    return _RangeEntry()


def _permit_all(p: BlockParams) -> Block:
    return ScriptedFilter()


def _deny_all(p: BlockParams) -> Block:
    return _DenyAll()


def _no_change_exit(p: BlockParams) -> Block:
    return ScriptedExit(no_change)


FAKE_REGISTRY: dict[str, BlockDefinition] = dict(
    [
        _definition("ma_cross", "entry", MaCrossParams, _ma_cross),
        _definition(
            "channel_breakout",
            "entry",
            ChannelBreakoutParams,
            _channel_breakout,
            provides=frozenset({"range_levels"}),
        ),
        _definition(
            "range_breakout",
            "entry",
            RangeBreakoutParams,
            _range,
            provides=frozenset({"range_levels"}),
        ),
        _definition("band_reversion", "entry", BandReversionParams, _never),
        _definition("trend_direction", "entry", TrendDirectionParams, _never),
        _definition("trend_filter", "filter", TrendFilterParams, _permit_all),
        _definition("adx_regime", "filter", AdxRegimeParams, _permit_all),
        _definition("spread_max", "filter", SpreadMaxParams, _permit_all),
        _definition("day_of_week", "filter", DayOfWeekParams, _permit_all),
        _definition(
            "carry_filter",
            "filter",
            CarryFilterParams,
            _deny_all,
            frozenset({"rate_differential"}),
        ),
        _definition("atr_stop", "stop", AtrStopParams, _atr_stop),
        _definition("fixed_pips", "stop", FixedPipsParams, _fixed_pips),
        _definition(
            "channel_opposite",
            "stop",
            ChannelOppositeParams,
            _channel_opposite,
            frozenset({"range_levels"}),
        ),
        _definition("fixed_rr_target", "exit", FixedRrTargetParams, _fixed_rr),
        _definition(
            "opposite_signal",
            "exit",
            OppositeSignalParams,
            _no_change_exit,
            frozenset({"entry_signals"}),
        ),
        _definition("time_stop", "exit", TimeStopParams, _time),
        _definition("channel_trailing", "exit", ChannelTrailingParams, _no_change_exit),
        _definition("atr_trailing", "exit", AtrTrailingParams, _no_change_exit),
        _definition("band_mid_target", "exit", BandMidTargetParams, _no_change_exit),
        _definition("session_end", "exit", SessionEndParams, _no_change_exit),
    ]
)
