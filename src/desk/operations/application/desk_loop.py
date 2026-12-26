"""The desk loop: one account, one strategy, one pair, bar after bar.

At each strategy-bar close the loop refreshes the risk book (and engages the kill switch if
the drawdown limit is hit, with or without a signal), asks
the StrategySession for a decision (the same code the backtest runs), manages the open
position through the Executor, and sends any entry through the risk manager, the journal
and the Executor, in that order. The risk manager enforces the kill switch on entries;
open positions are managed while it is engaged. It is wired from ports only.

Re-running a bar changes nothing: the loop remembers the last bar it finished, and below
that the journal, the order intents and the broker are idempotent by id (a decision's id is
its order's client id). A bar that crashed half-way resumes: a journaled decision that was
approved but never sent is re-evaluated by the risk manager against the current state and
sent only if it is still approved (otherwise a `resume_blocked` event says why).
"""

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

import pandas as pd

from desk.assessment.application.ports import Assessor, PassThroughAssessor
from desk.assessment.domain.assessment import Assessment
from desk.assessment.domain.context import AssessmentContext
from desk.journal.application.ports import Journal
from desk.journal.domain.decision import Decision
from desk.market_data.domain.instrument import Instrument
from desk.operations.application.ports import EquityMarks, LoopStateRepository
from desk.operations.domain.equity_mark import EquityMark
from desk.operations.domain.loop_state import EntryMeta, LoopState
from desk.operations.domain.pricing import stop_on_grid, target_on_grid
from desk.risk.application.market_events import read_market_events
from desk.risk.application.ports import KillSwitch, MarketEvents, RiskBookRepository
from desk.risk.domain.book import RiskBook
from desk.risk.domain.manager import Evaluation, RiskSettings, TradeProposal, evaluate
from desk.risk.domain.policy import RiskPolicy
from desk.risk.domain.verdict import RiskVerdict
from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks.base import FloatArray, TradeState
from desk.strategies.domain.session import BarDecision, EntryIntent, StrategySession
from desk.strategies.domain.signal import Signal
from desk.trading.application.executor import Executor, StopRule
from desk.trading.application.ports import (
    Broker,
    EventRecorder,
    OrderIntentRepository,
    OrderRejected,
)
from desk.trading.domain.account import AccountState
from desk.trading.domain.fill import Fill
from desk.trading.domain.instruction import PositionInstruction
from desk.trading.domain.intent import OrderIntent, client_id_for
from desk.trading.domain.position import Position

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

ContextBuilder = Callable[[Signal, pd.DataFrame, tuple[Position, ...], datetime], AssessmentContext]


@dataclass(frozen=True)
class BarReport:
    """What one on_bar_close did, for callers that summarise (the replay)."""

    bar_close: datetime
    processed: bool  # False: the bar was already done, nothing changed
    warming_up: bool = False
    decisions: tuple[Decision, ...] = ()  # decisions journaled by this call
    fills: tuple[Fill, ...] = ()  # fills journaled by this call


@dataclass(frozen=True)
class DeskPorts:
    """The ports the desk loop works through: the broker and what records its work."""

    broker: Broker
    executor: Executor
    intents: OrderIntentRepository
    journal: Journal
    books: RiskBookRepository
    kill_switch: KillSwitch
    market_events: MarketEvents
    events: EventRecorder
    loop_states: LoopStateRepository
    equity_marks: EquityMarks


class DeskLoop:
    def __init__(
        self,
        *,
        account_id: str,
        session: StrategySession,
        policy: RiskPolicy,
        settings: RiskSettings,
        ports: DeskPorts,
        assessor: Assessor | None = None,
        context_builder: ContextBuilder | None = None,
    ) -> None:
        self._account_id = account_id
        self._session = session
        self._policy = policy
        self._settings = settings
        self._broker = ports.broker
        self._executor = ports.executor
        self._intents = ports.intents
        self._journal = ports.journal
        self._books = ports.books
        self._kill = ports.kill_switch
        self._market_events = ports.market_events
        self._events = ports.events
        self._states = ports.loop_states
        self._marks = ports.equity_marks
        self._assessor: Assessor = assessor if assessor is not None else PassThroughAssessor()
        self._context_builder = context_builder
        self._strategy = session.strategy.spec.name
        self._instrument: Instrument = session.instrument
        self._symbol = session.instrument.symbol
        self._prefix = f"{account_id}:{self._strategy}:"

    def on_bar_close(
        self,
        close_time: datetime,
        window: pd.DataFrame,
        *,
        rate_differential: FloatArray | None = None,
    ) -> BarReport:
        """Process the bar that just closed. `window` is the bar frame ending at that bar
        (at least the session's warm-up bars once it is warm); `close_time` is when the
        decision is made, the clock of the quotes the broker holds."""
        times = pd.DatetimeIndex(window.index)
        bar_close = times[-1].to_pydatetime() + self._session.timeframe.duration
        state = self._states.load(self._account_id, self._strategy, self._symbol) or LoopState(
            account_id=self._account_id,
            strategy=self._strategy,
            symbol=self._symbol,
            updated_at=close_time,
        )
        if state.last_bar_close is not None and bar_close <= state.last_bar_close:
            return BarReport(bar_close=bar_close, processed=False)

        # 1. The kill switch is enforced inside `evaluate`, for entries only: one engaged at
        #    any point before the entry is evaluated blocks it. Managing the open position
        #    (stops, targets, exits) continues while it is engaged.
        self._executor.reconcile(self._account_id)
        # 2. The equity mark of this close, then the risk book.
        account = self._broker.account()
        self._marks.record(
            EquityMark(
                account_id=self._account_id,
                time=bar_close,
                balance=account.balance,
                equity=account.equity,
            )
        )
        book = self._refresh_book(account, close_time)
        # 3. This strategy's open position, as the session sees it.
        position = self._open_position()
        metas = {m.client_id: m for m in state.entries}
        trade = None if position is None else self._trade_state(position, metas, times)
        # 4. The decision.
        decision = self._session.on_bar_close(
            window, trade, state.session, rate_differential=rate_differential
        )
        decisions: list[Decision] = []
        if not decision.warming_up:
            # 5. Manage the open position.
            if position is not None:
                self._manage(position, decision, metas)
            for skip in decision.skips:
                self._events.record(
                    "signal_skipped",
                    self._account_id,
                    close_time,
                    f"{self._strategy} {skip.time.isoformat()} {skip.side}: {skip.reason}",
                )
            # 6. Entry (a reversal after a close included).
            if decision.entry is not None:
                made = self._enter(decision.entry, window, bar_close, close_time, book, metas)
                decisions.extend(made)
        # 7. Fills.
        fills, cursor = self._journal_fills(state.fills_cursor)
        # 8. Save what must outlive the process.
        open_ids = {p.client_id for p in self._strategy_positions()}
        self._states.save(
            state.model_copy(
                update={
                    "long_day": decision.state.long_day,
                    "short_day": decision.state.short_day,
                    "last_bar_close": bar_close,
                    "fills_cursor": cursor,
                    "entries": tuple(m for cid, m in metas.items() if cid in open_ids),
                    "updated_at": close_time,
                }
            )
        )
        return BarReport(
            bar_close=bar_close,
            processed=True,
            warming_up=decision.warming_up,
            decisions=tuple(decisions),
            fills=fills,
        )

    # --- the book ------------------------------------------------------------------------

    def _refresh_book(self, account: AccountState, now: datetime) -> RiskBook:
        stored = self._books.load(self._account_id)
        if stored is None:
            book = RiskBook.start(account, now)
            self._events.record(
                "book_started",
                self._account_id,
                now,
                f"no risk book stored: started from equity {account.equity}",
            )
        else:
            book = stored.update(account, now)
        self._books.save(book)
        self._check_drawdown(book, account, now)
        return book

    def _check_drawdown(self, book: RiskBook, account: AccountState, now: datetime) -> None:
        """At every bar close, signal or not: a drawdown past the limit engages the kill
        switch, which only the owner clears. Recorded once, when this engages it."""
        if not book.drawdown_hit(self._policy, account.equity) or self._kill.is_engaged():
            return
        limit = self._policy.loss_limits.max_drawdown_pct
        reason = (
            f"drawdown limit hit: equity {account.equity} is at or below {limit}%"
            f" under the peak {book.peak_equity}"
        )
        self._kill.engage(reason, now)
        self._events.record("loss_limit_hit", self._account_id, now, f"drawdown: {reason}")

    # --- the open position ---------------------------------------------------------------

    def _strategy_positions(self) -> list[Position]:
        found = []
        for intent in self._intents.open_intents(self._account_id):
            if intent.status != "filled" or not intent.client_id.startswith(self._prefix):
                continue
            if intent.symbol != self._symbol:
                continue
            position = self._broker.position_for_client(intent.client_id)
            if position is not None:
                found.append(position)
        return found

    def _open_position(self) -> Position | None:
        positions = self._strategy_positions()
        return positions[0] if positions else None

    def _trade_state(
        self, position: Position, metas: dict[str, EntryMeta], times: pd.DatetimeIndex
    ) -> TradeState:
        meta = metas.get(position.client_id)
        entry_time = position.opened_at if meta is None else meta.entry_time
        entry_index = self._index_of(times, entry_time)
        signal_index = entry_index - 1 if meta is None else self._index_of(times, meta.signal_time)
        return TradeState(
            side=position.side,
            signal_index=signal_index,
            entry_index=entry_index,
            entry_price=float(position.entry_price),
            initial_stop=float(position.stop_price) if meta is None else meta.initial_stop,
            stop=float(position.stop_price),
            target=None
            if position.take_profit_price is None
            else float(position.take_profit_price),
            best_price=float(position.entry_price) if meta is None else meta.best_price,
        )

    def _index_of(self, times: pd.DatetimeIndex, moment: datetime) -> int:
        """The window position of the bar `moment` falls in; negative before the window
        (counted in bars of the timeframe)."""
        at = int(times.searchsorted(pd.Timestamp(moment), side="right")) - 1
        if at >= 0:
            return at
        ahead = times[0].to_pydatetime() - moment
        return -math.ceil(ahead / self._session.timeframe.duration)

    def _manage(
        self, position: Position, decision: BarDecision, metas: dict[str, EntryMeta]
    ) -> None:
        meta = metas.get(position.client_id)
        if meta is not None and decision.best_price is not None:
            metas[position.client_id] = meta.model_copy(update={"best_price": decision.best_price})
        side = position.side
        if decision.close_reason is not None:
            instruction = PositionInstruction(close=True, close_reason=decision.close_reason)
        else:
            stop = (
                None
                if decision.stop is None
                else stop_on_grid(decision.stop, side, self._instrument)
            )
            target = (
                None
                if decision.target is None
                else target_on_grid(decision.target, self._instrument)
            )
            if stop is None and target is None:
                return
            instruction = PositionInstruction(stop=stop, target=target)
        self._executor.manage(position, instruction)

    # --- entries -------------------------------------------------------------------------

    def _enter(
        self,
        entry: EntryIntent,
        window: pd.DataFrame,
        bar_close: datetime,
        now: datetime,
        book: RiskBook,
        metas: dict[str, EntryMeta],
    ) -> list[Decision]:
        side = entry.side
        cid = client_id_for(self._account_id, self._strategy, entry.signal_time, side)
        existing = self._journal.get_decision(cid)
        if existing is not None:
            self._resume(existing, entry, window, bar_close, now, book, metas)
            return []
        assessed = self._assess(entry, window, bar_close, cid, now, book)
        if isinstance(assessed, str):
            self._skip(now, entry, assessed)
            return []
        signal, assessment, evaluation = assessed
        verdict = evaluation.verdict
        self._apply(evaluation, now)
        decision = Decision(
            id=cid,
            time=bar_close,
            signal=signal,
            assessment=assessment,
            risk=verdict,
            order_client_id=cid if verdict.approved else None,
        )
        self._journal.record_decision(decision)
        if verdict.approved:
            self._send(cid, signal, verdict.units, entry, metas, now)
        return [decision]

    def _assess(
        self,
        entry: EntryIntent,
        window: pd.DataFrame,
        bar_close: datetime,
        cid: str,
        now: datetime,
        book: RiskBook,
    ) -> tuple[Signal, Assessment, Evaluation] | str:
        """The signal, desk-head assessment, and risk manager's evaluation against the current
        state (kill switch, quote, book, positions, limits, sizing), or why it can't be assessed."""
        side = entry.side
        if any(
            i.client_id.startswith(self._prefix)
            and i.client_id != cid
            and i.status in ("pending", "unknown")
            for i in self._intents.open_intents(self._account_id)
        ):
            return "an earlier order is unresolved"
        try:
            quote = self._broker.quote(self._symbol)
        except OrderRejected:
            return f"no quote for {self._symbol}"
        expected = quote.ask if side is Side.BUY else quote.bid
        raw_stop = entry.stop_for(float(expected))
        if not math.isfinite(raw_stop):
            return "invalid_stop: the stop rule has no value yet"
        stop = stop_on_grid(raw_stop, side, self._instrument)
        exit_side_price = quote.bid if side is Side.BUY else quote.ask
        if stop <= 0 or side.sign * (exit_side_price - stop) <= 0:
            return f"invalid_stop: {stop} is not beyond {exit_side_price}"

        signal = self._signal(entry, window, bar_close, cid, expected, stop)
        positions = tuple(self._broker.positions())
        ctx = (
            AssessmentContext(now=now, open_positions=positions)
            if self._context_builder is None
            else self._context_builder(signal, window, positions, now)
        )
        assessment = self._assessor.assess(signal, ctx)
        if assessment.size_multiplier == 0:
            reasons = tuple(v.text or v.source for v in assessment.vetoes) or (
                "skipped by desk head",
            )
            return (
                signal,
                assessment,
                Evaluation(verdict=RiskVerdict(approved=False, units=0, reasons=reasons)),
            )

        proposal = TradeProposal(
            symbol=self._symbol,
            side=side,
            entry_price=expected,
            stop_price=stop,
            size_multiplier=assessment.size_multiplier,
            strategy=self._strategy,
            signal_time=bar_close,
        )
        evaluation = evaluate(
            proposal,
            self._policy,
            book,
            self._broker.account(),
            positions,
            {self._symbol: quote},
            now,
            read_market_events(self._market_events, self._symbol, now),
            self._settings,
            kill_switch_engaged=self._kill.is_engaged(),
        )
        return signal, assessment, evaluation

    def _apply(self, evaluation: Evaluation, now: datetime) -> None:
        """Engage the kill switch if the evaluation asks, and record the loss limit hit."""
        already = self._kill.is_engaged()
        reasons = "; ".join(evaluation.verdict.reasons)
        if evaluation.engage_kill_switch and not already:
            self._kill.engage(reasons, now)
        if evaluation.loss_limit is not None and not (
            evaluation.loss_limit == "drawdown" and already
        ):
            self._events.record(
                "loss_limit_hit",
                self._account_id,
                now,
                f"{evaluation.loss_limit}: {reasons}",
            )

    def _resume(
        self,
        decision: Decision,
        entry: EntryIntent,
        window: pd.DataFrame,
        bar_close: datetime,
        now: datetime,
        book: RiskBook,
        metas: dict[str, EntryMeta],
    ) -> None:
        """A decision from an earlier run of this bar: if its order was never sent, send it
        only if the risk manager still approves it against the current state, sized from the
        current quote. The journaled decision stays as it was; a block is an event."""
        if not decision.risk.approved or self._intents.get(decision.id) is not None:
            return
        assessed = self._assess(entry, window, bar_close, decision.id, now, book)
        if isinstance(assessed, str):
            self._resume_blocked(now, decision, assessed)
            return
        signal, _assessment, evaluation = assessed
        self._apply(evaluation, now)
        if not evaluation.verdict.approved:
            self._resume_blocked(now, decision, "; ".join(evaluation.verdict.reasons))
            return
        units = evaluation.verdict.units
        self._events.record(
            "order_resumed",
            self._account_id,
            now,
            f"{decision.id}: re-approved after a crash; sending {units} units, stop "
            f"{signal.stop_price} (journaled decision had {decision.risk.units} units, stop "
            f"{decision.signal.stop_price})",
        )
        self._send(decision.id, signal, units, entry, metas, now)

    def _resume_blocked(self, now: datetime, decision: Decision, why: str) -> None:
        self._events.record(
            "resume_blocked",
            self._account_id,
            now,
            f"{decision.id}: approved before a crash, not sent now: {why}",
        )

    def _send(
        self,
        cid: str,
        signal: Signal,
        units: int,
        entry: EntryIntent,
        metas: dict[str, EntryMeta],
        now: datetime,
    ) -> None:
        intent = OrderIntent(
            client_id=cid,
            account_id=self._account_id,
            decision_id=cid,
            symbol=self._symbol,
            side=signal.side,
            units=units,
            stop_price=signal.stop_price,
            take_profit_price=None,
            status="pending",
            position_id=None,
            reason="",
            created_at=now,
            updated_at=now,
        )
        self._executor.execute(intent, self._stop_rule(entry, signal.side, signal.stop_price))
        position = self._broker.position_for_client(intent.client_id)
        if position is not None and intent.client_id not in metas:
            metas[intent.client_id] = self._meta(entry, position)

    def _stop_rule(self, entry: EntryIntent, side: Side, fallback: Decimal) -> StopRule:
        """stop_for(fill) on the grid, tighter-rounded; the initial stop when the rule has
        no value (the executor only ever tightens, so that changes nothing)."""

        def stop_for(fill: Decimal) -> Decimal:
            raw = entry.stop_for(float(fill))
            return stop_on_grid(raw, side, self._instrument) if math.isfinite(raw) else fallback

        return stop_for

    def _meta(self, entry: EntryIntent, position: Position) -> EntryMeta:
        raw = entry.stop_for(float(position.entry_price))
        quote = self._broker.quote(self._symbol)
        best = quote.bid if position.side is Side.BUY else quote.ask
        return EntryMeta(
            client_id=position.client_id,
            side=position.side,
            signal_time=entry.signal_time,
            entry_time=position.opened_at,
            initial_stop=raw if math.isfinite(raw) else float(position.stop_price),
            best_price=float(best),
        )

    def _signal(
        self,
        entry: EntryIntent,
        window: pd.DataFrame,
        bar_close: datetime,
        cid: str,
        expected: Decimal,
        stop: Decimal,
    ) -> Signal:
        column = "ask_close" if entry.side is Side.BUY else "bid_close"
        reference = Decimal(repr(float(window[column].iloc[-1]))).quantize(self._instrument.tick)
        if reference <= 0 or entry.side.sign * (reference - stop) <= 0:
            reference = expected  # the bar closed beyond the stop; the live price is the fallback
        return Signal(
            id=cid,
            strategy=self._strategy,
            strategy_version=self._session.strategy.spec.version,
            symbol=self._symbol,
            timeframe=self._session.timeframe,
            side=entry.side,
            time=bar_close,
            reference_price=reference,
            stop_price=stop,
        )

    def _skip(self, now: datetime, entry: EntryIntent, why: str) -> None:
        self._events.record(
            "signal_skipped",
            self._account_id,
            now,
            f"{self._strategy} {entry.signal_time.isoformat()} {entry.side}: {why}",
        )

    # --- fills ---------------------------------------------------------------------------

    def _journal_fills(self, cursor: datetime | None) -> tuple[tuple[Fill, ...], datetime | None]:
        new: list[Fill] = []
        latest = cursor
        for fill in self._broker.fills_since(cursor or _EPOCH):
            if self._journal.record_fill(fill):
                new.append(fill)
            if latest is None or fill.time > latest:
                latest = fill.time
        return tuple(new), latest
