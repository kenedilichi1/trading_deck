"""The bar-by-bar backtest engine (docs/M1-DESIGN.md, "Backtest engine").

One position per strategy at a time. For each bar i:
1. At the open: a pending market exit (an exit's `close` at bar i-1's close) fills, then a
   pending entry (a signal at bar i-1's close) fills at ask/bid open plus slippage.
   A trade is valid only if its stop lies beyond the exit side's open at entry (long: below
   the bid open; short: above the ask open), so the entry bar can never gap through its own
   stop; otherwise, or when the stop is not finite (a block's warm-up NaN), the signal is
   skipped as invalid_stop. A stop closer than min_stop_pips is skipped as stop_too_close.
   Units are sized so a full stop-out (no gap) costs at most risk_pct of equity after
   slippage and both commissions, and the notional is at most max_leverage x equity.
2. Intrabar, while open: gap through the stop, then the stop, then the target. A stop and a
   target in one bar: the stop is assumed first. A bar that opens beyond the target fills
   at the target, not the better open (conservative), or at the bar's worst traded price
   (bid low for a long, ask high for a short) if the whole bar is beyond the target, so
   every fill is a price the bar traded.
3. At the close: an open trade on the last bar ends with `end_of_data`; otherwise the exits
   run in spec order (stops only tighten, the nearest target wins, any `close` exits at the
   next open). If the position will be flat at the next open (flat now, or a `close` just
   issued), a signal queues an entry for that open, after the exit: a reversal enters at
   the same open. A signal while the position stays open is skipped as in_position.
4. Equity is marked to market at the close.

Longs exit on bid prices, shorts on ask prices. Signals and blocks see bars[0..i] only through
their own causal code; the engine reads bar i's prices only once bar i is under way.
"""

import math
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime

import numpy as np
import pandas as pd

from desk.market_data.domain.instrument import Instrument
from desk.research.domain.config import BacktestConfig
from desk.research.domain.metrics import compute_metrics
from desk.research.domain.position import OpenPosition
from desk.research.domain.result import BacktestResult, SkippedSignal, Trade
from desk.research.domain.sizing import position_units, quote_to_account, stop_out_loss_per_unit
from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks.base import (
    ExitInstruction,
    MarketContext,
    PreparedExit,
    PreparedStop,
)
from desk.strategies.domain.entry_signals import permitted_entries
from desk.strategies.domain.spec import Strategy

UNITS_PER_LOT = 100_000
# Price comparisons allow this much float slack, far below a pipette.
EPSILON = 1e-9


def run_backtest(
    strategy: Strategy, bars: pd.DataFrame, instrument: Instrument, config: BacktestConfig
) -> BacktestResult:
    """Simulate `strategy` on a validated bar frame. Results are net of all costs."""
    if bars.empty:
        raise ValueError("no bars to backtest")
    rate = quote_to_account(instrument, config.account_currency)
    ctx = MarketContext(bars=bars, instrument=instrument, timeframe=strategy.spec.timeframe)
    entries = strategy.entry.entries(ctx)
    permitted = permitted_entries(strategy, ctx, entries)
    prepared = replace(ctx, entries=entries)
    sim = _Simulation(
        bars=bars,
        instrument=instrument,
        config=config,
        rate=rate,
        stop_rule=strategy.stop.prepare(prepared),
        exits=[e.prepare(prepared) for e in strategy.exits],
        exit_names=strategy.exit_names,
    )
    for i in range(len(bars)):
        sim.step(i, bool(permitted.long[i]), bool(permitted.short[i]))

    index = bars.index
    assert isinstance(index, pd.DatetimeIndex)
    times = pd.DatetimeIndex([index[0], *(index + strategy.spec.timeframe.duration)], name="time")
    equity = pd.Series(
        [config.start_equity, *sim.equity], index=times, name="equity", dtype=np.float64
    )
    return BacktestResult(
        trades=tuple(sim.trades),
        skipped=tuple(sim.skipped),
        equity=equity,
        in_market=sim.in_market,
        metrics=compute_metrics(sim.trades, equity, sim.in_market),
    )


def _signal_side(go_long: bool, go_short: bool) -> Side | None:
    if go_long and go_short:
        return None
    return Side.BUY if go_long else Side.SELL


class _Simulation:
    def __init__(
        self,
        bars: pd.DataFrame,
        instrument: Instrument,
        config: BacktestConfig,
        rate: Callable[[float], float],
        stop_rule: PreparedStop,
        exits: list[PreparedExit],
        exit_names: tuple[str, ...],
    ) -> None:
        index = bars.index
        assert isinstance(index, pd.DatetimeIndex)
        self.times = [t.to_pydatetime() for t in index]
        self.col = {name: bars[name].to_numpy(dtype=np.float64) for name in bars.columns}
        self.n = len(bars)
        self.instrument = instrument
        self.config = config
        self.slippage = config.costs.slippage_pips * float(instrument.pip_size)
        self.min_stop = config.min_stop_pips * float(instrument.pip_size)
        self.rate = rate  # account currency per unit of quote currency, at a price
        self.stop_rule = stop_rule
        self.exits = exits
        self.exit_names = exit_names

        self.balance = float(config.start_equity)
        self.position: OpenPosition | None = None
        self.pending_entry: tuple[int, Side] | None = None
        self.pending_close: str | None = None
        self.trades: list[Trade] = []
        self.skipped: list[SkippedSignal] = []
        self.equity: list[float] = []
        self.in_market = np.zeros(self.n, dtype=np.bool_)

    def step(self, i: int, go_long: bool, go_short: bool) -> None:
        self._at_open(i)
        self.in_market[i] = self.position is not None
        if self.position is not None:
            self._intrabar(i, self.position)
        if self.position is not None:
            if i == self.n - 1:
                close = self.col["bid_close" if self.position.is_long else "ask_close"][i]
                self._exit(i, float(close), "end_of_data")
            else:
                self._at_close(i, self.position)
        if self.position is None or self.pending_close is not None:
            # Flat at the next open (an exit at this close fills first), so a signal at
            # this close can enter there: a reversal enters at the same open.
            self._queue_entry(i, go_long, go_short)
        elif go_long or go_short:
            self._skip(i, _signal_side(go_long, go_short), "in_position")
        self.equity.append(self._mark(i))

    # --- the open -------------------------------------------------------------------------

    def _at_open(self, i: int) -> None:
        if self.position is not None and self.pending_close is not None:
            reason, self.pending_close = self.pending_close, None
            self._exit(i, self._market_exit_price(i, self.position.is_long), reason)
        if self.pending_entry is not None:
            (signal_index, side), self.pending_entry = self.pending_entry, None
            self._enter(i, signal_index, side)

    def _market_exit_price(self, i: int, long: bool) -> float:
        if long:
            return float(self.col["bid_open"][i]) - self.slippage
        return float(self.col["ask_open"][i]) + self.slippage

    def _enter(self, i: int, signal_index: int, side: Side) -> None:
        long = side is Side.BUY
        if long:
            fill = float(self.col["ask_open"][i]) + self.slippage
        else:
            fill = float(self.col["bid_open"][i]) - self.slippage
        stop = float(self.stop_rule.initial_stop(signal_index, side, fill))
        # The stop must lie beyond the price the position would exit at right now (bid
        # open for a long, ask open for a short); a stop inside the spread is refused.
        exit_side_open = float(self.col["bid_open" if long else "ask_open"][i])
        if not math.isfinite(stop) or side.sign * (exit_side_open - stop) <= 0:
            self._skip(signal_index, side, "invalid_stop")
            return
        if abs(fill - stop) < self.min_stop - EPSILON:
            self._skip(signal_index, side, "stop_too_close")
            return
        loss_per_unit = stop_out_loss_per_unit(
            fill,
            stop,
            slippage=self.slippage,
            commission_per_unit=self._commission(1),
            rate=self.rate,
        )
        units = position_units(
            self.balance,
            self.config.risk_pct,
            loss_per_unit,
            notional_per_unit=fill * self.rate(fill),
            max_leverage=self.config.max_leverage,
            unit_step=self.instrument.unit_step,
        )
        if units < self.instrument.min_units:
            self._skip(signal_index, side, "size_below_minimum")
            return
        commission = self._commission(units)
        self.balance -= commission
        best = float(self.col["bid_open" if long else "ask_open"][i])
        self.position = OpenPosition(
            side=side,
            signal_index=signal_index,
            entry_index=i,
            entry_price=fill,
            initial_stop=stop,
            stop=stop,
            target=None,
            best_price=best,
            units=units,
            entry_commission=commission,
        )

    # --- intrabar -------------------------------------------------------------------------

    def _intrabar(self, i: int, pos: OpenPosition) -> None:
        c = self.col
        if pos.is_long:
            if c["bid_open"][i] <= pos.stop:
                self._exit(i, float(c["bid_open"][i]) - self.slippage, "stop_gap")
            elif c["bid_low"][i] <= pos.stop:
                self._exit(i, pos.stop - self.slippage, "stop")
            elif pos.target is not None and c["bid_high"][i] >= pos.target:
                # A bar wholly above the target fills at its low: a price that traded.
                self._exit(i, max(pos.target, float(c["bid_low"][i])), "target")
        else:
            if c["ask_open"][i] >= pos.stop:
                self._exit(i, float(c["ask_open"][i]) + self.slippage, "stop_gap")
            elif c["ask_high"][i] >= pos.stop:
                self._exit(i, pos.stop + self.slippage, "stop")
            elif pos.target is not None and c["ask_low"][i] <= pos.target:
                self._exit(i, min(pos.target, float(c["ask_high"][i])), "target")

    # --- the close ------------------------------------------------------------------------

    def _at_close(self, i: int, pos: OpenPosition) -> None:
        if pos.is_long:
            pos.best_price = max(pos.best_price, float(self.col["bid_high"][i]))
            price = float(self.col["bid_close"][i])
        else:
            pos.best_price = min(pos.best_price, float(self.col["ask_low"][i]))
            price = float(self.col["ask_close"][i])
        state = pos.state()
        instructions = [e.on_close(i, state) for e in self.exits]
        self._apply(pos, instructions, price)

    def _apply(self, pos: OpenPosition, instructions: list[ExitInstruction], price: float) -> None:
        stops = [s for x in instructions if x.stop is not None and math.isfinite(s := x.stop)]
        if stops:
            pos.stop = max(pos.stop, *stops) if pos.is_long else min(pos.stop, *stops)
        targets = [t for x in instructions if x.target is not None and math.isfinite(t := x.target)]
        if targets:
            pos.target = min(targets, key=lambda t: abs(t - price))
        for name, x in zip(self.exit_names, instructions, strict=True):
            if x.close:
                self.pending_close = x.reason or name
                break

    def _queue_entry(self, i: int, go_long: bool, go_short: bool) -> None:
        if go_long and go_short:
            self._skip(i, None, "both_directions")
        elif go_long:
            self.pending_entry = (i, Side.BUY)
        elif go_short:
            self.pending_entry = (i, Side.SELL)

    # --- bookkeeping ----------------------------------------------------------------------

    def _commission(self, units: int) -> float:
        return self.config.costs.commission_per_lot * units / UNITS_PER_LOT

    def _exit(self, i: int, price: float, reason: str) -> None:
        pos = self.position
        assert pos is not None
        gross = pos.side.sign * (price - pos.entry_price) * pos.units * self.rate(price)
        exit_commission = self._commission(pos.units)
        self.balance += gross - exit_commission
        pnl = gross - pos.entry_commission - exit_commission
        risk = abs(pos.entry_price - pos.initial_stop) * pos.units * self.rate(pos.entry_price)
        self.trades.append(
            Trade(
                side=pos.side,
                signal_time=self._time(pos.signal_index),
                entry_time=self._time(pos.entry_index),
                entry_price=pos.entry_price,
                exit_time=self._time(i),
                exit_price=price,
                units=pos.units,
                initial_stop=pos.initial_stop,
                exit_reason=reason,
                commission=pos.entry_commission + exit_commission,
                pnl=pnl,
                r_multiple=pnl / risk,
            )
        )
        self.position = None
        self.pending_close = None

    def _skip(self, signal_index: int, side: Side | None, reason: str) -> None:
        self.skipped.append(SkippedSignal(self._time(signal_index), side, reason))

    def _mark(self, i: int) -> float:
        pos = self.position
        if pos is None:
            return self.balance
        price = float(self.col["bid_close" if pos.is_long else "ask_close"][i])
        unrealised = pos.side.sign * (price - pos.entry_price) * pos.units * self.rate(price)
        return self.balance + unrealised

    def _time(self, i: int) -> datetime:
        return self.times[i]
