"""Building-block interfaces. Every block is pure and never reads the future.

Timing (the full rules are in docs/M1-DESIGN.md):
- Anything a block computes for bar i uses only bars[0..i], i.e. bars closed by then.
- Entries and filters are evaluated at the close of bar i; the engine enters at the
  open of bar i+1.
- Stops and targets set at the close of bar i apply from bar i+1 onward.

Blocks are configured by a frozen pydantic params model and registered by name in
blocks/registry.py. The same block code runs in backtests, replays and live trading.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

import numpy as np
import numpy.typing as npt
import pandas as pd
from pydantic import BaseModel, ConfigDict

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import Instrument
from desk.shared.domain.primitives import Side

BoolArray = npt.NDArray[np.bool_]
FloatArray = npt.NDArray[np.float64]

BlockKind = Literal["entry", "filter", "stop", "exit"]
Requirement = Literal["range_levels", "entry_signals", "rate_differential"]


class BlockParams(BaseModel):
    """Base for each block's parameters: typed fields with the catalogue's defaults."""

    model_config = ConfigDict(extra="forbid", frozen=True)


@dataclass(frozen=True)
class Entries:
    """An entry trigger's output, one value per bar (evaluated at that bar's close)."""

    long: BoolArray
    short: BoolArray
    # For breakout entries: the range/channel being broken, for the channel_opposite stop.
    range_high: FloatArray | None = None
    range_low: FloatArray | None = None
    # Keep only the first PERMITTED signal per side per UTC day, counted after the filters
    # and the direction (strategies.domain.entry_signals.permitted_entries).
    max_one_per_day: bool = False


@dataclass(frozen=True)
class Permission:
    long: BoolArray
    short: BoolArray


@dataclass(frozen=True)
class MarketContext:
    bars: pd.DataFrame  # a validated bar frame (market_data.domain.bars) for `timeframe`
    instrument: Instrument
    timeframe: Timeframe
    entries: Entries | None = None  # set when stops and exits are prepared
    rate_differential: FloatArray | None = None  # base minus quote policy rate (%), per bar


@dataclass(frozen=True)
class TradeState:
    """What an exit rule sees at the close of bar i while a trade is open."""

    side: Side
    signal_index: int
    entry_index: int
    entry_price: float
    initial_stop: float
    stop: float
    target: float | None
    # Most favourable price since entry, including bar i: highest bid (long), lowest ask (short).
    best_price: float

    @property
    def initial_risk(self) -> float:
        return abs(self.entry_price - self.initial_stop)


@dataclass(frozen=True)
class ExitInstruction:
    close: bool = False  # exit at the open of bar i+1
    stop: float | None = None  # proposed stop from bar i+1 on; the engine only ever tightens
    target: float | None = None  # limit exit level from bar i+1 on
    reason: str = ""


NO_CHANGE = ExitInstruction()


class EntryTrigger(Protocol):
    def entries(self, ctx: MarketContext) -> Entries: ...


class Filter(Protocol):
    def permits(self, ctx: MarketContext) -> Permission: ...


class PreparedStop(Protocol):
    def initial_stop(self, signal_index: int, side: Side, entry_price: float) -> float: ...


class StopRule(Protocol):
    def prepare(self, ctx: MarketContext) -> PreparedStop: ...


class PreparedExit(Protocol):
    def on_close(self, i: int, trade: TradeState) -> ExitInstruction: ...


class ExitRule(Protocol):
    def prepare(self, ctx: MarketContext) -> PreparedExit: ...


Block = EntryTrigger | Filter | StopRule | ExitRule


@dataclass(frozen=True)
class BlockDefinition:
    name: str
    kind: BlockKind
    params: type[BlockParams]
    build: Callable[[BlockParams], Block]
    description: str
    requires: frozenset[Requirement] = frozenset()
    # What an entry trigger makes available to the stop and exits: every entry provides
    # "entry_signals"; breakout entries also provide "range_levels". "rate_differential"
    # comes from market data, never from a block.
    provides: frozenset[Requirement] = frozenset()
    # Works with times of day (UTC HH:MM), so it only makes sense on intraday timeframes
    # (M15, H1); the validator reports it on H4 or D1 as an error.
    intraday_only: bool = False
    # Bars of history the block needs before its output at bar i equals what it would be
    # with the whole history behind it (to 1e-9): the window of its longest indicator, and
    # for recursive ones (EMA, Wilder smoothing) enough bars for the seed to wash out.
    # None only for test fakes; every registered block sets it. StrategySession multiplies
    # the longest lookback by 3 for its warm-up.
    lookback: Callable[[BlockParams, Timeframe], int] | None = None
