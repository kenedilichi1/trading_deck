"""StrategySession: the single per-bar decision path of a strategy.

The backtest engine and the live/replay desk both turn closed bars into decisions here, so
neither keeps its own copy of entry, exit or stop logic (docs/M2-DESIGN.md, "Parity").

At the close of bar i a session answers, from bars[0..i] and the open position (if any):
- does an exit close the position at the next open, and why;
- the tightened stop and the nearest target to apply from bar i+1;
- whether to enter at the next open (a reversal on the exit bar included), or why the
  signal is skipped.

Two entry points share the same code:
- `on_bar_close(bars, position, state)` takes a window of recent bars (at least
  `warmup_bars`) and decides at its last bar. This is what the live desk calls.
- `prepare(bars)` computes every block's arrays once over a whole frame, and
  `PreparedBars.decide(i, position, state)` decides at bar i. The engine uses this to avoid
  recomputing indicators at every bar; `on_bar_close` is `prepare` plus `decide` on the
  window's last bar.

Position indices (`TradeState.signal_index`, `entry_index`) are positions in the frame given
(the window, for `on_bar_close`); a trade that began before the window has negative ones.

The once-per-UTC-day rule (`Entries.max_one_per_day`) needs memory across bars. It lives in
`SessionState`, which the caller passes in and gets back. The window is also searched for an
earlier permitted signal on the same UTC day, so a restart with a fresh state is safe as
long as the window reaches back to the start of the day (`warmup_bars` is always longer).
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from functools import cached_property

import numpy as np
import pandas as pd

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import Instrument
from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks.base import (
    BlockDefinition,
    BoolArray,
    ExitInstruction,
    FloatArray,
    MarketContext,
    PreparedExit,
    PreparedStop,
    TradeState,
)
from desk.strategies.domain.blocks.registry import BLOCKS
from desk.strategies.domain.entry_signals import entry_permissions
from desk.strategies.domain.spec import Strategy

# The longest lookback is multiplied by this for the warm-up: indicators that smooth
# recursively (EMA, Wilder) forget their seed only gradually.
WARMUP_FACTOR = 3
_EPOCH_ORDINAL = date(1970, 1, 1).toordinal()


@dataclass(frozen=True)
class SessionState:
    """What the session remembers between bars: the UTC day of the last permitted signal
    per side, for the once-per-day rule."""

    long_day: date | None = None
    short_day: date | None = None


@dataclass(frozen=True)
class EntrySkip:
    """A signal that was not acted on. `time` is the signal bar's open time."""

    time: datetime
    side: Side | None  # None when both directions fired at once
    reason: str


@dataclass(frozen=True)
class EntryIntent:
    """Enter at the next open. The stop depends on the fill price, so it is a method."""

    side: Side
    signal_time: datetime  # the signal bar's open time, UTC
    signal_index: int  # its position in the frame the decision was made on
    # Targets are set by the exits from the bar after the fill, so this is None for now.
    take_profit: float | None = None
    stop_rule: PreparedStop = field(repr=False, compare=False, kw_only=True)

    def stop_for(self, fill: float) -> float:
        """The initial stop for a fill at `fill`. NaN while the stop rule is warming up:
        a non-finite stop means "no trade"."""
        return float(self.stop_rule.initial_stop(self.signal_index, self.side, fill))


@dataclass(frozen=True)
class BarDecision:
    state: SessionState  # pass this to the next call
    warming_up: bool = False  # less history than warmup_bars: nothing was decided
    close_reason: str | None = None  # exit at the next open, at market
    stop: float | None = None  # a tighter stop from the next bar; None = keep the current one
    target: float | None = None  # the nearest proposed target; None = keep the current one
    best_price: float | None = None  # the position's best price including this bar
    entry: EntryIntent | None = None
    skips: tuple[EntrySkip, ...] = ()

    @property
    def close(self) -> bool:
        return self.close_reason is not None


class StrategySession:
    def __init__(
        self,
        strategy: Strategy,
        instrument: Instrument,
        timeframe: Timeframe,
        *,
        registry: Mapping[str, BlockDefinition] = BLOCKS,
    ) -> None:
        self.strategy = strategy
        self.instrument = instrument
        self.timeframe = timeframe
        self._registry = registry

    @cached_property
    def warmup_bars(self) -> int:
        """Bars of history needed before decisions are trusted: the blocks' longest
        lookback times 3."""
        spec = self.strategy.spec
        longest = 0
        for slot, ref in spec.slots():
            definition = self._registry[ref.block]
            if definition.lookback is None:
                raise ValueError(f"building block {ref.block!r} does not report a lookback")
            params = spec.block_params(slot, self._registry)
            longest = max(longest, definition.lookback(params, self.timeframe))
        return max(1, WARMUP_FACTOR * longest)

    def prepare(
        self, bars: pd.DataFrame, rate_differential: FloatArray | None = None
    ) -> "PreparedBars":
        """Compute every block's arrays over `bars` once."""
        strategy = self.strategy
        ctx = MarketContext(
            bars=bars,
            instrument=self.instrument,
            timeframe=self.timeframe,
            rate_differential=rate_differential,
        )
        entries = strategy.entry.entries(ctx)
        permitted = entry_permissions(strategy, ctx, entries)
        prepared = replace(ctx, entries=entries)
        index = pd.DatetimeIndex(bars.index)
        days = index.tz_localize(None).to_numpy().astype("datetime64[D]").astype(np.int64)
        col = {name: bars[name].to_numpy(np.float64) for name in bars.columns}
        return PreparedBars(
            times=[t.to_pydatetime() for t in index],
            days=days,
            long=permitted.long,
            short=permitted.short,
            max_one_per_day=entries.max_one_per_day,
            stop_rule=strategy.stop.prepare(prepared),
            exits=[e.prepare(prepared) for e in strategy.exits],
            exit_names=strategy.exit_names,
            bid_high=col["bid_high"],
            ask_low=col["ask_low"],
            bid_close=col["bid_close"],
            ask_close=col["ask_close"],
        )

    def on_bar_close(
        self,
        bars: pd.DataFrame,
        position: TradeState | None,
        state: SessionState,
        rate_differential: FloatArray | None = None,
    ) -> BarDecision:
        """Decide at the close of the last bar of `bars`, a validated bar frame with at
        least `warmup_bars` bars. `position` is the open trade, if any, with its indices
        relative to `bars`; `rate_differential` has one value per bar of `bars`. With less
        history the decision is empty and `warming_up`."""
        if len(bars) < self.warmup_bars:
            return BarDecision(state=state, warming_up=True)
        prepared = self.prepare(bars, rate_differential)
        i = len(bars) - 1
        return prepared.decide(i, position, prepared.seed_state(i, state))


@dataclass(eq=False)
class PreparedBars:
    """A frame with its blocks' arrays computed: decisions at any bar, with no lookahead."""

    times: list[datetime]
    days: np.ndarray[tuple[int], np.dtype[np.int64]]  # UTC day of each bar's open
    long: BoolArray  # permitted signals, before the once-per-day rule
    short: BoolArray
    max_one_per_day: bool
    stop_rule: PreparedStop
    exits: list[PreparedExit]
    exit_names: tuple[str, ...]
    bid_high: FloatArray
    ask_low: FloatArray
    bid_close: FloatArray
    ask_close: FloatArray
    _long: list[bool] = field(init=False, repr=False)
    _short: list[bool] = field(init=False, repr=False)
    _idle: BarDecision | None = field(default=None, init=False, repr=False)

    def __post_init__(self) -> None:
        self._long = self.long.tolist()
        self._short = self.short.tolist()

    def seed_state(self, i: int, state: SessionState) -> SessionState:
        """`state` plus the days of permitted signals earlier on bar i's UTC day that
        are in this frame."""
        if not self.max_one_per_day:
            return state
        today = self.days[:i] == self.days[i]
        day = _day(self.days[i])
        if state.long_day != day and (self.long[:i] & today).any():
            state = replace(state, long_day=day)
        if state.short_day != day and (self.short[:i] & today).any():
            state = replace(state, short_day=day)
        return state

    def decide(self, i: int, position: TradeState | None, state: SessionState) -> BarDecision:
        """The decision at the close of bar i, using bars[0..i] only."""
        go_long, go_short = self._long[i], self._short[i]
        if position is None and not (go_long or go_short):
            # Nothing to do (most bars): one shared decision per state, as bars are many.
            idle = self._idle
            if idle is None or idle.state is not state:
                idle = self._idle = BarDecision(state=state)
            return idle
        if self.max_one_per_day and (go_long or go_short):
            day = _day(self.days[i])
            if go_long:
                if state.long_day == day:
                    go_long = False
                else:
                    state = replace(state, long_day=day)
            if go_short:
                if state.short_day == day:
                    go_short = False
                else:
                    state = replace(state, short_day=day)

        close_reason = stop = target = best_price = None
        if position is not None:
            best_price, close_reason, stop, target = self._manage(i, position)

        entry = None
        skips: tuple[EntrySkip, ...] = ()
        if go_long or go_short:
            both = go_long and go_short
            side = None if both else (Side.BUY if go_long else Side.SELL)
            if position is not None and close_reason is None:
                skips = (EntrySkip(self.times[i], side, "in_position"),)
            elif side is None:
                skips = (EntrySkip(self.times[i], None, "both_directions"),)
            else:
                entry = EntryIntent(
                    side=side,
                    signal_time=self.times[i],
                    signal_index=i,
                    stop_rule=self.stop_rule,
                )
        return BarDecision(
            state=state,
            close_reason=close_reason,
            stop=stop,
            target=target,
            best_price=best_price,
            entry=entry,
            skips=skips,
        )

    def _manage(
        self, i: int, position: TradeState
    ) -> tuple[float, str | None, float | None, float | None]:
        """Best price, close reason, tightened stop and nearest target for an open trade."""
        long = position.side is Side.BUY
        if long:
            best = max(position.best_price, float(self.bid_high[i]))
            price = float(self.bid_close[i])
        else:
            best = min(position.best_price, float(self.ask_low[i]))
            price = float(self.ask_close[i])
        trade = TradeState(
            side=position.side,
            signal_index=position.signal_index,
            entry_index=position.entry_index,
            entry_price=position.entry_price,
            initial_stop=position.initial_stop,
            stop=position.stop,
            target=position.target,
            best_price=best,
        )
        instructions: list[ExitInstruction] = [e.on_close(i, trade) for e in self.exits]

        stops = [s for x in instructions if x.stop is not None and math.isfinite(s := x.stop)]
        stop = None
        if stops:
            tightest = max(stops) if long else min(stops)
            if (tightest > position.stop) if long else (tightest < position.stop):
                stop = tightest
        targets = [t for x in instructions if x.target is not None and math.isfinite(t := x.target)]
        target = min(targets, key=lambda t: abs(t - price)) if targets else None
        close_reason = None
        for name, x in zip(self.exit_names, instructions, strict=True):
            if x.close:
                close_reason = x.reason or name
                break
        return best, close_reason, stop, target


def _day(day_number: np.int64) -> date:
    return date.fromordinal(_EPOCH_ORDINAL + int(day_number))


__all__ = [
    "WARMUP_FACTOR",
    "BarDecision",
    "EntryIntent",
    "EntrySkip",
    "PreparedBars",
    "SessionState",
    "StrategySession",
]
