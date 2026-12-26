"""The bar-by-bar backtest engine (docs/M1-DESIGN.md, "Backtest engine").

One position per strategy at a time. For each bar i:
1. At the open: a pending market exit (an exit's `close` at bar i-1's close) fills, then a
   pending entry (a signal at bar i-1's close) fills at ask/bid open plus slippage.
   A trade is valid only if its stop lies beyond the exit side's open at entry (long: below
   the bid open; short: above the ask open), so the entry bar can never gap through its own
   stop; otherwise, or when the stop is not finite (a block's warm-up NaN), the signal is
   skipped as invalid_stop. A stop closer than min_stop_pips is skipped as stop_too_close.
   Units come from risk.domain.sizing.size_position (the risk manager's Decimal formula):
   a full stop-out (no gap) costs at most risk_pct of equity after slippage and both
   commissions, and the notional is at most max_leverage x equity.
2. Intrabar, while open: gap through the stop, then the stop, then the target. A stop and a
   target in one bar: the stop is assumed first. A bar that opens beyond the target fills
   at the target, not the better open (conservative), or at the bar's worst traded price
   (bid low for a long, ask high for a short) if the whole bar is beyond the target, so
   every fill is a price the bar traded.
3. At the close: an open trade on the last bar ends with `end_of_data`, at the close less
   slippage like any other market exit. Otherwise StrategySession decides, the same code the
   live desk runs (strategies/domain/session.py): the exits run in spec order (stops only
   tighten, the nearest target wins, any `close` exits at the next open). If the position
   will be flat at the next open (flat now, or a `close` just issued), a signal queues an
   entry for that open, after the exit: a reversal enters at the same open. A signal while
   the position stays open is skipped as in_position. The engine keeps fills, intrabar
   handling, sizing, costs and metrics.
4. Equity is marked to market at the close. With a policy, the loss-limit guard takes that
   equity first and may block the entry the close decided (loss_limits.py).

Longs exit on bid prices, shorts on ask prices. Signals and blocks see bars[0..i] only through
their own causal code; the engine reads bar i's prices only once bar i is under way.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd

from desk.market_data.domain.instrument import Instrument
from desk.research.domain.config import BacktestConfig
from desk.research.domain.loss_limits import LossLimitGuard
from desk.research.domain.metrics import compute_metrics
from desk.research.domain.position import OpenPosition
from desk.research.domain.result import BacktestResult, SkippedSignal, Trade
from desk.research.domain.sizing import quote_to_account
from desk.risk.domain.policy import RiskPolicy
from desk.risk.domain.sizing import size_position
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks.base import FloatArray, TradeState
from desk.strategies.domain.session import (
    BarDecision,
    EntryIntent,
    PreparedBars,
    SessionState,
    StrategySession,
)
from desk.strategies.domain.spec import Strategy

UNITS_PER_LOT = 100_000
# Price comparisons allow this much float slack, far below a pipette.
EPSILON = 1e-9


@dataclass(frozen=True)
class CloseDecision:
    """One close decision the engine took from the session, for parity tests and audits."""

    index: int
    position: TradeState | None  # the open trade the session saw (None on the last bar)
    state: SessionState  # the session state going in
    decision: BarDecision


def run_backtest(
    strategy: Strategy,
    bars: pd.DataFrame,
    instrument: Instrument,
    config: BacktestConfig,
    trace: list[CloseDecision] | None = None,
    policy: RiskPolicy | None = None,
    rate_differential: FloatArray | None = None,
    entry_multiplier: Callable[[EntryIntent], Decimal] | None = None,
) -> BacktestResult:
    """Simulate `strategy` on a validated bar frame. Results are net of all costs. Every
    close decision is appended to `trace`, if given. With a `policy`, its loss limits block
    new entries as the live loop does (loss_limits.py); without one there are no limits."""
    if bars.empty:
        raise ValueError("no bars to backtest")
    rate = quote_to_account(instrument, config.account_currency)
    session = StrategySession(strategy, instrument, strategy.spec.timeframe)
    sim = _Simulation(
        bars=bars,
        instrument=instrument,
        config=config,
        rate=rate,
        prepared=session.prepare(bars, rate_differential),
        trace=trace,
        guard=_guard(policy, config, bars),
        duration=strategy.spec.timeframe.duration,
        entry_multiplier=entry_multiplier,
    )
    for i in range(len(bars)):
        sim.step(i)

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
        breaches=tuple(sim.guard.breaches) if sim.guard is not None else (),
    )


def _guard(
    policy: RiskPolicy | None, config: BacktestConfig, bars: pd.DataFrame
) -> LossLimitGuard | None:
    if policy is None:
        return None
    index = bars.index
    assert isinstance(index, pd.DatetimeIndex)
    return LossLimitGuard(
        policy, config.account_currency, config.start_equity, index[0].to_pydatetime()
    )


def _decimal(value: float) -> Decimal:
    """A float price or amount as a Decimal, rounded to 1e-10 so float noise doesn't leak."""
    return Decimal(repr(round(value, 10)))


class _Simulation:
    def __init__(
        self,
        bars: pd.DataFrame,
        instrument: Instrument,
        config: BacktestConfig,
        rate: Callable[[float], float],
        prepared: PreparedBars,
        trace: list[CloseDecision] | None,
        guard: LossLimitGuard | None,
        duration: timedelta,
        entry_multiplier: Callable[[EntryIntent], Decimal] | None = None,
    ) -> None:
        self.times = prepared.times
        self.col = {name: bars[name].to_numpy(dtype=np.float64) for name in bars.columns}
        self.n = len(bars)
        self.instrument = instrument
        self.config = config
        self.slippage = config.costs.slippage_pips * float(instrument.pip_size)
        self.min_stop = config.min_stop_pips * float(instrument.pip_size)
        self.rate = rate  # account currency per unit of quote currency, at a price
        self.prepared = prepared
        self.session_state = SessionState()
        self.trace = trace
        self.guard = guard
        self.duration = duration
        self.entry_multiplier = entry_multiplier

        self.balance = float(config.start_equity)
        self.position: OpenPosition | None = None
        self.pending_entry: EntryIntent | None = None
        self.pending_multiplier: Decimal = Decimal(1)
        self.pending_close: str | None = None
        self.trades: list[Trade] = []
        self.skipped: list[SkippedSignal] = []
        self.equity: list[float] = []
        self.in_market = np.zeros(self.n, dtype=np.bool_)

    def step(self, i: int) -> None:
        self._at_open(i)
        self.in_market[i] = self.position is not None
        if self.position is not None:
            self._intrabar(i, self.position)
        trade = None
        if self.position is not None:
            if i == self.n - 1:
                self._exit(
                    i, self._market_exit_price(i, self.position.is_long, "close"), "end_of_data"
                )
            else:
                trade = self.position.state()
        decision = self.prepared.decide(i, trade, self.session_state)
        if self.trace is not None:
            self.trace.append(CloseDecision(i, trade, self.session_state, decision))
        self.session_state = decision.state
        equity = self._mark(i)
        if self.guard is not None:
            # As the live loop: the book takes the close's equity before the entry is judged.
            self.guard.mark(equity, self.times[i] + self.duration)
        self._apply(decision)
        self.equity.append(equity)

    # --- the open -------------------------------------------------------------------------

    def _at_open(self, i: int) -> None:
        if self.position is not None and self.pending_close is not None:
            reason, self.pending_close = self.pending_close, None
            self._exit(i, self._market_exit_price(i, self.position.is_long), reason)
        if self.pending_entry is not None:
            intent, multiplier = self.pending_entry, self.pending_multiplier
            self.pending_entry = None
            self.pending_multiplier = Decimal(1)
            self._enter(i, intent, multiplier)

    def _market_exit_price(self, i: int, long: bool, at: str = "open") -> float:
        """A market exit at the bar's `at` price ("open" or "close"), slippage against us."""
        if long:
            return float(self.col[f"bid_{at}"][i]) - self.slippage
        return float(self.col[f"ask_{at}"][i]) + self.slippage

    def _enter(self, i: int, intent: EntryIntent, multiplier: Decimal = Decimal(1)) -> None:
        side, signal_index = intent.side, intent.signal_index
        long = side is Side.BUY
        if long:
            fill = float(self.col["ask_open"][i]) + self.slippage
        else:
            fill = float(self.col["bid_open"][i]) - self.slippage
        stop = intent.stop_for(fill)
        # The stop must lie beyond the price the position would exit at right now (bid
        # open for a long, ask open for a short); a stop inside the spread is refused.
        exit_side_open = float(self.col["bid_open" if long else "ask_open"][i])
        if not math.isfinite(stop) or side.sign * (exit_side_open - stop) <= 0:
            self._skip(signal_index, side, "invalid_stop")
            return
        if abs(fill - stop) < self.min_stop - EPSILON:
            self._skip(signal_index, side, "stop_too_close")
            return
        costs = self.config.costs
        sizing = size_position(
            self.instrument,
            side=side,
            entry=_decimal(fill),
            stop=_decimal(stop),
            equity=Money(amount=_decimal(self.balance), currency=self.config.account_currency),
            risk_pct=Decimal(str(self.config.risk_pct)),
            multiplier=multiplier,
            max_leverage=Decimal(str(self.config.max_leverage)),
            slippage_pips=Decimal(str(costs.slippage_pips)),
            commission_per_lot=Decimal(str(costs.commission_per_lot)),
            min_stop_pips=Decimal(0),  # the min-stop check above is the engine's
        )
        units = sizing.units
        if sizing.rejection is not None:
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

    def _apply(self, decision: BarDecision) -> None:
        """Apply the session's decision at this close: it takes effect from the next bar."""
        if self.position is not None:
            self._update_position(self.position, decision)
        self.skipped.extend(SkippedSignal(s.time, s.side, s.reason) for s in decision.skips)
        if decision.entry is not None:
            self._queue_entry(decision.entry)

    def _update_position(self, pos: OpenPosition, decision: BarDecision) -> None:
        if decision.best_price is not None:
            pos.best_price = decision.best_price
        if decision.stop is not None:
            pos.stop = decision.stop
        if decision.target is not None:
            pos.target = decision.target
        if decision.close_reason is not None:
            self.pending_close = decision.close_reason

    def _queue_entry(self, entry: EntryIntent) -> None:
        """Take the entry at the next open, unless a loss limit or the assessment stops it."""
        blocked = self.guard.block_reason() if self.guard is not None else None
        if blocked is not None:
            self._skip(entry.signal_index, entry.side, blocked)
            return
        multiplier = self._assess(entry)
        if multiplier == Decimal(0):
            self._skip(entry.signal_index, entry.side, "assessment_skip")
            return
        self.pending_entry = entry
        self.pending_multiplier = multiplier

    def _assess(self, entry: EntryIntent) -> Decimal:
        """The assessment's size multiplier for the entry (1 without one); it can only reduce."""
        if self.entry_multiplier is None:
            return Decimal(1)
        multiplier = self.entry_multiplier(entry)
        if not Decimal(0) <= multiplier <= Decimal(1):
            raise ValueError(f"entry_multiplier must be in [0, 1], got {multiplier}")
        return multiplier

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
