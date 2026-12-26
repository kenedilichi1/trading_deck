"""Replay: stored history through the whole desk pipeline, on the paper broker.

M1 bars become quotes (four per minute, in the order the minute plausibly moved), and at each
strategy-timeframe close the DeskLoop runs, exactly as live: strategy session, risk manager,
journal, executor. The clock is data time.

The decision of a bar that closes at T is made right after the first quote at or after T (the
open of the next minute) and orders fill there, which is how the backtest fills at the next
open. After a weekend that quote is the Sunday open, so a Friday-close signal enters at the
Sunday open, as in the backtest.

The last strategy bar of the history is not acted on (nothing follows it), and a position
still open at the end stays open: the summary counts it but does not close it.
"""

from collections import Counter
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final

import pandas as pd

from desk.assessment.application.ports import Assessor
from desk.journal.application.ports import Journal
from desk.market_data.application.ports import BarStore
from desk.market_data.domain.instrument import Instrument
from desk.market_data.domain.quote import Quote
from desk.operations.application.desk_loop import ContextBuilder, DeskLoop, DeskPorts
from desk.operations.application.ports import (
    EquityMarks,
    EventLog,
    LoopStateRepository,
    SimulatedBroker,
)
from desk.research.application.backtest import NoBars
from desk.research.domain.config import CostModel
from desk.risk.application.ports import KillSwitch, MarketEvents, RiskBookRepository
from desk.risk.domain.manager import RiskSettings
from desk.risk.domain.policy import RiskPolicy
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime
from desk.strategies.domain.blocks.base import FloatArray
from desk.strategies.domain.session import StrategySession
from desk.trading.application.executor import Executor
from desk.trading.application.ports import OrderIntentRepository
from desk.trading.domain.fill import Fill

# Seconds into the minute of the quotes: open, then the two extremes, then close.
QUOTE_OFFSETS: Final = (0, 15, 30, 45)
PROGRESS_EVERY: Final = 500  # minutes between progress calls
_PHASES: Final = ("open", "high", "low", "close")
# A minute that closed up is taken to have dipped first, one that closed down to have risen.
_PHASES_UP: Final = ("open", "low", "high", "close")
_PHASES_DOWN: Final = ("open", "high", "low", "close")


@dataclass(frozen=True)
class ReplayEnvironment:
    """Everything one replay runs on: a fresh simulated broker and its own storage."""

    broker: SimulatedBroker
    executor: Executor
    intents: OrderIntentRepository
    journal: Journal
    books: RiskBookRepository
    kill_switch: KillSwitch
    market_events: MarketEvents
    events: EventLog
    loop_states: LoopStateRepository
    equity_marks: EquityMarks

    @property
    def ports(self) -> DeskPorts:
        return DeskPorts(
            broker=self.broker,
            executor=self.executor,
            intents=self.intents,
            journal=self.journal,
            books=self.books,
            kill_switch=self.kill_switch,
            market_events=self.market_events,
            events=self.events,
            loop_states=self.loop_states,
            equity_marks=self.equity_marks,
        )


# (account_id, starting balance, slippage pips, commission per lot per side) -> environment
EnvironmentFactory = Callable[
    [str, Money, Decimal, Decimal], AbstractContextManager[ReplayEnvironment]
]


class ReplayTrade(Record):
    side: Side
    entry_time: UtcDatetime
    entry_price: Decimal
    exit_time: UtcDatetime
    exit_price: Decimal
    units: int
    exit_reason: str  # stop_loss, take_profit, or the reason the desk closed it
    pnl: Money  # after both commissions


class ReplaySummary(Record):
    account_id: str
    strategy: str
    pair: str
    bars: int  # strategy bars the loop ran on
    trades: tuple[ReplayTrade, ...]
    net_pnl: Money  # of the closed trades, after commissions
    final_balance: Money
    open_positions: int  # still open when the history ended
    decisions: dict[str, int]  # by outcome: taken, blocked_by_risk, skipped_by_desk
    events: dict[str, int]  # by kind


class Replay:
    def __init__(
        self,
        *,
        session: StrategySession,
        policy: RiskPolicy,
        store: BarStore,
        open_environment: EnvironmentFactory,
        settings: RiskSettings | None = None,
        costs: CostModel | None = None,
        rate_differential: Callable[[pd.DatetimeIndex], FloatArray] | None = None,
        assessor: Assessor | None = None,
        context_builder: ContextBuilder | None = None,
    ) -> None:
        self._session = session
        self._policy = policy
        self._store = store
        self._open = open_environment
        self._settings = settings or RiskSettings()
        costs = costs or CostModel()  # the research defaults, so replay and backtest cost alike
        self._slippage = Decimal(str(costs.slippage_pips))
        self._commission = Decimal(str(costs.commission_per_lot))
        self._rate_differential = rate_differential
        self._assessor = assessor
        self._context_builder = context_builder

    def run(
        self,
        start: datetime,
        end: datetime,
        *,
        account_id: str,
        balance: Money,
        progress: Callable[[float], None] | None = None,
    ) -> ReplaySummary:
        """Replay [start, end). Raises NoBars if the store has nothing in the range.

        `progress`, if given, is called with the fraction of the minutes processed (rising,
        ending at 1.0). It may raise to abort the run."""
        session = self._session
        spec, instrument = session.strategy.spec, session.instrument
        symbol = instrument.symbol
        minutes = _slice(self._store.read(symbol, "M1", start, end), start, end)
        bars = _slice(self._store.read(symbol, spec.timeframe, start, end), start, end)
        if minutes.empty or bars.empty:
            raise NoBars(f"no {symbol} M1 and {spec.timeframe} bars in the range asked for")

        rates = (
            None
            if self._rate_differential is None
            else self._rate_differential(pd.DatetimeIndex(bars.index))
        )
        with self._open(account_id, balance, self._slippage, self._commission) as env:
            loop = DeskLoop(
                account_id=account_id,
                session=session,
                policy=self._policy,
                settings=self._settings,
                ports=env.ports,
                assessor=self._assessor,
                context_builder=self._context_builder,
            )
            ran, outcomes = self._feed(env, loop, minutes, bars, instrument, progress, rates)
            trades = _trades(env, account_id, balance.currency)
            account = env.broker.account()
            return ReplaySummary(
                account_id=account_id,
                strategy=spec.name,
                pair=symbol,
                bars=ran,
                trades=trades,
                net_pnl=sum((t.pnl for t in trades), Money.zero(balance.currency)),
                final_balance=account.balance,
                open_positions=len(env.broker.positions()),
                decisions=dict(outcomes),
                events=dict(env.events.counts(account_id)),
            )

    def _feed(
        self,
        env: ReplayEnvironment,
        loop: DeskLoop,
        minutes: pd.DataFrame,
        bars: pd.DataFrame,
        instrument: Instrument,
        progress: Callable[[float], None] | None,
        rates: FloatArray | None = None,
    ) -> tuple[int, Counter[str]]:
        warmup = self._session.warmup_bars
        closes = [t + self._session.timeframe.duration for t in pd.DatetimeIndex(bars.index)]
        next_bar, ran = 0, 0
        outcomes: Counter[str] = Counter()
        opens = pd.DatetimeIndex(minutes.index)
        bid = {p: minutes[f"bid_{p}"].to_numpy() for p in _PHASES}
        ask = {p: minutes[f"ask_{p}"].to_numpy() for p in _PHASES}
        for row, opened in enumerate(opens):
            if progress is not None and row % PROGRESS_EVERY == 0:
                progress(row / len(opens))
            rising = bid["close"][row] >= bid["open"][row]
            phases = _PHASES_UP if rising else _PHASES_DOWN
            quotes = [
                Quote(
                    symbol=instrument.symbol,
                    time=opened.to_pydatetime() + timedelta(seconds=offset),
                    bid=_price(bid[phase][row], instrument),
                    ask=_price(ask[phase][row], instrument),
                )
                for offset, phase in zip(QUOTE_OFFSETS, phases, strict=True)
            ]
            env.broker.on_quote(quotes[0])
            while next_bar < len(closes) and closes[next_bar] <= opened:
                start_idx = max(0, next_bar + 1 - warmup)
                window = bars.iloc[start_idx : next_bar + 1]
                window_rates = None if rates is None else rates[start_idx : next_bar + 1]
                report = loop.on_bar_close(
                    opened.to_pydatetime(), window, rate_differential=window_rates
                )
                ran += 1
                outcomes.update(d.outcome for d in report.decisions)
                next_bar += 1
            for quote in quotes[1:]:
                env.broker.on_quote(quote)
        if progress is not None:
            progress(1.0)
        return ran, outcomes


def _price(value: float, instrument: Instrument) -> Decimal:
    return Decimal(repr(float(value))).quantize(instrument.tick)


def _slice(bars: pd.DataFrame, start: datetime, end: datetime) -> pd.DataFrame:
    """Bars with open time in [start, end), whatever range the store honoured."""
    index = pd.DatetimeIndex(bars.index)
    return bars.loc[(index >= pd.Timestamp(start)) & (index < pd.Timestamp(end))]


def _trades(env: ReplayEnvironment, account_id: str, currency: str) -> tuple[ReplayTrade, ...]:
    """Pair each position's opening and closing fills into a trade."""
    opened: dict[str, Fill] = {}
    trades: list[ReplayTrade] = []
    for fill in env.journal.fills_for(account_id):
        if fill.reason == "open":
            opened[fill.position_id] = fill
            continue
        entry = opened.pop(fill.position_id)
        reason: str = fill.reason
        if fill.reason == "close":
            intent = env.intents.get(fill.client_id)
            reason = intent.reason if intent is not None and intent.reason else "close"
        trades.append(
            ReplayTrade(
                side=entry.side,
                entry_time=entry.time,
                entry_price=entry.price,
                exit_time=fill.time,
                exit_price=fill.price,
                units=fill.units,
                exit_reason=reason,
                pnl=fill.realized_pnl - entry.commission - fill.commission,
            )
        )
    return tuple(trades)
