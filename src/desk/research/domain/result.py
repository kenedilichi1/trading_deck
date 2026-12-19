"""What a backtest returns. Every amount is in the account currency and net of costs."""

from dataclasses import dataclass
from datetime import datetime

import pandas as pd

from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record
from desk.strategies.domain.blocks.base import BoolArray


@dataclass(frozen=True)
class Trade:
    side: Side
    signal_time: datetime  # open time of the bar whose close produced the signal
    entry_time: datetime  # open time of the next bar, where the entry filled
    entry_price: float
    exit_time: datetime  # open time of the bar in which the trade exited
    exit_price: float
    units: int
    initial_stop: float
    exit_reason: str  # stop, stop_gap, target, end_of_data, or the closing exit's reason
    commission: float  # both sides
    pnl: float  # net: after spread, slippage and commission
    r_multiple: float  # pnl / initial risk in the account currency


@dataclass(frozen=True)
class SkippedSignal:
    signal_time: datetime
    side: Side | None  # None when both directions fired at once
    # invalid_stop, stop_too_close, size_below_minimum, both_directions, in_position,
    # and, from the policy's loss limits: daily_limit, weekly_limit, kill_switch
    reason: str


@dataclass(frozen=True)
class LimitBreach:
    """A policy loss limit hit at a bar close: the limit (daily, weekly or drawdown), the
    close time and the marked equity then. Entries are blocked after it (docs/M2-DESIGN.md)."""

    limit: str
    time: datetime
    equity: float


class Metrics(Record):
    net_pnl: float
    return_pct: float
    cagr_pct: float
    max_drawdown_pct: float  # positive number: the largest fall from a running peak
    # Daily returns (last equity of each FX trade date, 17:00 New York roll), x sqrt(252).
    sharpe: float
    profit_factor: float | None  # None when undefined: no losing trades
    win_rate_pct: float
    trades: int
    average_r: float
    exposure_pct: float  # share of bars with a position open during the bar


@dataclass(frozen=True)
class BacktestResult:
    trades: tuple[Trade, ...]
    skipped: tuple[SkippedSignal, ...]
    # The starting equity at the first bar's open, then equity at each bar's close
    # (indexed by close time), marked to market.
    equity: pd.Series
    in_market: BoolArray  # per bar: a position was open during the bar
    metrics: Metrics
    breaches: tuple[LimitBreach, ...] = ()  # policy loss limits hit, in time order
