"""DeskLoop on the real paper broker and in-memory SQLite adapters, with a scripted session
standing in for the strategy so each test states the decision it needs."""

import math
import sqlite3
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from desk.journal.infrastructure.sqlite_journal import SqliteJournal
from desk.market_data.domain.quote import Quote
from desk.operations.application.desk_loop import DeskLoop, DeskPorts
from desk.operations.domain.loop_state import LoopState
from desk.operations.infrastructure.sqlite_equity_marks import SqliteEquityMarks
from desk.operations.infrastructure.sqlite_loop_states import SqliteLoopStates
from desk.risk.domain.book import RiskBook
from desk.risk.domain.manager import RiskSettings
from desk.risk.infrastructure.kill_switch import FlagFileKillSwitch
from desk.risk.infrastructure.no_market_events import NoMarketEvents
from desk.risk.infrastructure.sqlite_risk_books import SqliteRiskBooks
from desk.shared.domain.primitives import Side
from desk.shared.infrastructure.database import connect, migrate
from desk.strategies.domain.session import (
    BarDecision,
    EntryIntent,
    EntrySkip,
    SessionState,
    StrategySession,
)
from desk.trading.application.executor import Executor
from desk.trading.domain.account import AccountState
from desk.trading.infrastructure.paper_broker import PaperBroker
from desk.trading.infrastructure.sqlite_intents import SqliteEventRecorder, SqliteIntentRepository
from tests.bar_fixtures import bars_from_closes
from tests.factories import T0, usd
from tests.operations.session_fixtures import FixedStop, ScriptedSession, entry_on
from tests.risk.risk_fixtures import account, policy
from tests.risk.risk_fixtures import usd as risk_usd

D = Decimal
ACCOUNT = "acct"
HOUR = timedelta(hours=1)
# Windows of hourly bars from 2026-12-01 00:00 UTC; with 8 bars the last opens at 07:00 and
# the bar closes at T0 = 08:00.
FIRST_BAR = datetime(2026, 12, 1, tzinfo=T0.tzinfo)


def window(n: int = 8, start: datetime = FIRST_BAR) -> pd.DataFrame:
    return bars_from_closes([1.1000] * n, start=start.strftime("%Y-%m-%d %H:%M"), freq="1h")


def close_of(bars: pd.DataFrame) -> datetime:
    last: datetime = pd.Timestamp(bars.index[-1]).to_pydatetime()
    return last + HOUR


def entry(
    side: Side = Side.BUY,
    *,
    bars: pd.DataFrame | None = None,
    stop: FixedStop | None = None,
) -> EntryIntent:
    return entry_on(bars if bars is not None else window(), side, stop)


@dataclass
class World:
    conn: sqlite3.Connection
    broker: PaperBroker
    session: ScriptedSession
    loop: DeskLoop
    kill: FlagFileKillSwitch
    journal: SqliteJournal
    intents: SqliteIntentRepository
    books: SqliteRiskBooks
    states: SqliteLoopStates
    marks: SqliteEquityMarks
    executor: Executor
    make_loop: Callable[..., DeskLoop] = field(repr=False)

    def quote(self, bid: str = "1.10000", ask: str = "1.10010", at: datetime = T0) -> None:
        self.broker.on_quote(Quote(symbol="EURUSD", time=at, bid=D(bid), ask=D(ask)))

    def bar(
        self, n: int = 8, *, script: BarDecision | None = None, bid: str = "1.10000"
    ) -> tuple[datetime, pd.DataFrame]:
        """Move the market to the close of the n-bar window and queue the decision."""
        frame = window(n)
        close = close_of(frame)
        self.quote(bid, str(D(bid) + D("0.00010")), close)
        if script is not None:
            self.session.script.append(script)
        return close, frame

    def run(
        self, n: int = 8, *, script: BarDecision | None = None, bid: str = "1.10000"
    ) -> tuple[datetime, pd.DataFrame]:
        close, frame = self.bar(n, script=script, bid=bid)
        self.loop.on_bar_close(close, frame)
        return close, frame

    def kinds(self) -> list[str]:
        return [r[0] for r in self.conn.execute("SELECT kind FROM events ORDER BY seq")]

    def count(self, table: str) -> int:
        n: int = self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        return n


@pytest.fixture
def world(tmp_path: Path) -> Iterator[World]:
    conn = connect(":memory:")
    migrate(conn)
    broker = PaperBroker(account_id=ACCOUNT, balance=usd(10_000))
    intents = SqliteIntentRepository(conn)
    events = SqliteEventRecorder(conn)
    kill = FlagFileKillSwitch(tmp_path / "KILL", conn, account_id=ACCOUNT)
    journal = SqliteJournal(conn)
    books = SqliteRiskBooks(conn)
    states = SqliteLoopStates(conn)
    marks = SqliteEquityMarks(conn)
    executor = Executor(
        broker=broker,
        intents=intents,
        events=events,
        now=lambda: broker.account().time or T0,
    )
    session = ScriptedSession()

    def make_loop(
        session: StrategySession = session,
        states: SqliteLoopStates = states,
        risk_policy: object | None = None,
    ) -> DeskLoop:
        return DeskLoop(
            account_id=ACCOUNT,
            session=session,
            policy=risk_policy or policy(),  # type: ignore[arg-type]
            settings=RiskSettings(),
            ports=DeskPorts(
                broker=broker,
                executor=executor,
                intents=intents,
                journal=journal,
                books=books,
                kill_switch=kill,
                market_events=NoMarketEvents(),
                events=events,
                loop_states=states,
                equity_marks=marks,
            ),
        )

    w = World(
        conn=conn,
        broker=broker,
        session=session,
        loop=make_loop(),
        kill=kill,
        journal=journal,
        intents=intents,
        books=books,
        states=states,
        marks=marks,
        executor=executor,
        make_loop=make_loop,
    )
    yield w
    conn.close()


def client_id(side: Side = Side.BUY, bars: pd.DataFrame | None = None) -> str:
    return f"{ACCOUNT}:scripted:{entry(side, bars=bars).signal_time.isoformat()}:{side.value}"


def decide(**fields: object) -> BarDecision:
    return BarDecision(state=fields.pop("state", SessionState()), **fields)  # type: ignore[arg-type]


def open_position(w: World, side: Side = Side.BUY) -> None:
    w.run(script=decide(entry=entry(side)))
    assert len(w.broker.positions()) == 1


# --- entries -------------------------------------------------------------------------------


def test_an_approved_entry_is_journaled_sent_and_filled(world: World) -> None:
    close, _frame = world.run(script=decide(entry=entry()))
    cid = client_id()
    decision = world.journal.get_decision(cid)
    assert decision is not None
    assert (decision.id, decision.outcome, decision.order_client_id) == (cid, "taken", cid)
    assert decision.assessment.size_multiplier == 1
    assert decision.signal.time == close
    intent = world.intents.get(cid)
    assert intent is not None and intent.status == "filled"
    assert intent.units == decision.risk.units > 0
    assert intent.decision_id == cid
    (position,) = world.broker.positions()
    assert position.units == intent.units
    assert position.entry_price == D("1.10010")  # the ask: the expected price
    assert position.stop_price == D("1.09810")
    assert [f.reason for f in world.journal.fills_for(ACCOUNT)] == ["open"]


def test_a_sell_entry_uses_the_bid_and_a_stop_above(world: World) -> None:
    world.run(script=decide(entry=entry(Side.SELL)))
    (position,) = world.broker.positions()
    assert (position.side, position.entry_price, position.stop_price) == (
        Side.SELL,
        D("1.10000"),
        D("1.10200"),
    )


@pytest.mark.parametrize(("side", "expected_stop"), [(Side.BUY, "1.09810"), (Side.SELL, "1.10200")])
def test_the_initial_stop_is_rounded_toward_the_entry(
    world: World, side: Side, expected_stop: str
) -> None:
    world.run(script=decide(entry=entry(side, stop=FixedStop(distance=0.0020004))))
    assert world.broker.positions()[0].stop_price == D(expected_stop)


def test_a_non_finite_stop_skips_the_entry_and_says_so(world: World) -> None:
    world.run(script=decide(entry=entry(stop=FixedStop(override=math.nan))))
    assert world.broker.positions() == ()
    assert world.count("decisions") == 0
    assert world.intents.get(client_id()) is None
    assert "signal_skipped" in world.kinds()


def test_a_stop_inside_the_spread_skips_the_entry(world: World) -> None:
    world.run(script=decide(entry=entry(stop=FixedStop(override=1.10005))))  # above the bid
    assert world.count("decisions") == 0 and world.broker.positions() == ()
    assert "signal_skipped" in world.kinds()


def test_a_session_skip_is_recorded_as_an_event(world: World) -> None:
    skip = EntrySkip(time=FIRST_BAR, side=Side.BUY, reason="in_position")
    world.run(script=decide(skips=(skip,)))
    assert world.kinds().count("signal_skipped") == 1


def test_a_rejection_by_risk_is_journaled_and_nothing_is_sent(world: World) -> None:
    world.loop = world.make_loop(risk_policy=policy(leverage=None))  # owner set no cap
    report = world.loop.on_bar_close(*world.bar(script=decide(entry=entry())))
    cid = client_id()
    decision = world.journal.get_decision(cid)
    assert decision is not None
    assert decision.outcome == "blocked_by_risk" and decision.order_client_id is None
    assert any("leverage cap" in r for r in decision.risk.reasons)
    assert world.intents.get(cid) is None
    assert world.broker.positions() == ()
    assert [d.id for d in report.decisions] == [cid]


def test_the_kill_switch_blocks_entries_but_still_manages_the_position(world: World) -> None:
    open_position(world)
    world.kill.engage("test", T0)
    reversal = decide(close_reason="exit_signal", entry=entry(Side.SELL, bars=window(9)))
    world.run(9, script=reversal)
    assert world.broker.positions() == ()  # the exit still happened
    closed = world.intents.get(client_id())
    assert closed is not None and (closed.status, closed.reason) == ("closed", "exit_signal")
    blocked = world.journal.get_decision(client_id(Side.SELL, window(9)))
    assert blocked is not None and blocked.outcome == "blocked_by_risk"
    assert any("kill switch" in r for r in blocked.risk.reasons)
    assert world.intents.get(client_id(Side.SELL, window(9))) is None


def test_a_hit_drawdown_engages_the_kill_switch_and_is_recorded(world: World) -> None:
    peak = RiskBook.start(risk_usd_account(20_000), T0 - HOUR).model_copy(
        update={"day_start_equity": risk_usd(10_000), "week_start_equity": risk_usd(10_000)}
    )
    world.books.save(peak)
    world.run(script=decide(entry=entry()))
    assert world.kill.is_engaged()
    assert "loss_limit_hit" in world.kinds()
    decision = world.journal.get_decision(client_id())
    assert decision is not None and decision.outcome == "blocked_by_risk"
    assert any("drawdown" in r for r in decision.risk.reasons)
    assert world.broker.positions() == ()


def test_a_drawdown_hit_at_a_close_with_no_signal_engages_the_switch_for_good(
    world: World,
) -> None:
    tight = policy(loss_limits={"daily_pct": "0.3", "weekly_pct": "0.3", "max_drawdown_pct": "0.3"})
    world.loop = world.make_loop(risk_policy=tight)
    open_position(world)
    assert not world.kill.is_engaged()
    # The held position loses about $40 (0.4% > 0.3%) with the stop (1.0981) still unhit, and
    # no signal arrives at this close.
    world.run(9, bid="1.09850")
    assert len(world.broker.positions()) == 1
    assert world.kill.is_engaged()
    assert world.kinds().count("loss_limit_hit") == 1
    # Equity recovers before the next signal; the switch stays engaged and blocks the entry.
    frame10 = window(10)
    world.run(10, script=decide(entry=entry(Side.SELL, bars=frame10)), bid="1.10000")
    assert world.kill.is_engaged()
    blocked = world.journal.get_decision(client_id(Side.SELL, frame10))
    assert blocked is not None and blocked.outcome == "blocked_by_risk"
    assert any("kill switch" in r for r in blocked.risk.reasons)
    assert len(world.broker.positions()) == 1
    assert world.kinds().count("loss_limit_hit") == 1  # recorded once, not at every bar
    assert world.kinds().count("kill_switch_engaged") == 1


def test_a_hit_daily_limit_is_recorded_without_the_kill_switch(world: World) -> None:
    book = RiskBook.start(risk_usd_account(10_000), T0 - HOUR).model_copy(
        update={"day_start_equity": risk_usd(20_000), "week_start_equity": risk_usd(10_000)}
    )
    world.books.save(book)
    world.run(script=decide(entry=entry()))
    assert not world.kill.is_engaged()
    assert "loss_limit_hit" in world.kinds()
    assert world.broker.positions() == ()


def risk_usd_account(equity: int) -> AccountState:
    return account(equity, account_id=ACCOUNT)


# --- the risk book -------------------------------------------------------------------------


def test_the_first_bar_starts_and_saves_the_risk_book(world: World) -> None:
    assert world.books.load(ACCOUNT) is None
    world.run()
    book = world.books.load(ACCOUNT)
    assert book is not None and book.peak_equity == usd(10_000)
    assert "book_started" in world.kinds()
    world.run(9)
    assert world.kinds().count("book_started") == 1


# --- managing a position -------------------------------------------------------------------


def test_a_close_decision_closes_at_market_and_the_intent(world: World) -> None:
    open_position(world)
    world.run(9, script=decide(close_reason="opposite_signal"))
    assert world.broker.positions() == ()
    intent = world.intents.get(client_id())
    assert intent is not None and (intent.status, intent.reason) == ("closed", "opposite_signal")
    assert [f.reason for f in world.journal.fills_for(ACCOUNT)] == ["open", "close"]


def test_a_tightened_stop_reaches_the_broker_and_the_best_price_is_kept(world: World) -> None:
    open_position(world)
    world.run(9, script=decide(stop=1.0990, best_price=1.1050))
    assert world.broker.positions()[0].stop_price == D("1.09900")
    assert "stop_tightened" in world.kinds()
    loaded = world.states.load(ACCOUNT, "scripted", "EURUSD")
    assert loaded is not None and loaded.entries[0].best_price == 1.1050


@pytest.mark.parametrize(
    ("side", "wanted", "expected"),
    [(Side.BUY, 1.0990004, "1.09901"), (Side.SELL, 1.1009996, "1.10099")],
)
def test_a_tightened_stop_is_rounded_toward_the_market(
    world: World, side: Side, wanted: float, expected: str
) -> None:
    open_position(world, side)
    world.run(9, script=decide(stop=wanted))
    assert world.broker.positions()[0].stop_price == D(expected)


def test_a_target_is_set_on_the_grid_and_the_position_stays_open(world: World) -> None:
    open_position(world)
    world.run(9, script=decide(target=1.1050004))
    (position,) = world.broker.positions()
    assert position.take_profit_price == D("1.10500")
    assert "target_set" in world.kinds()


def test_a_target_already_reached_closes_at_market(world: World) -> None:
    open_position(world)
    world.run(9, script=decide(target=1.1050), bid="1.10600")
    assert world.broker.positions() == ()
    intent = world.intents.get(client_id())
    assert intent is not None and intent.reason == "target_through_market"


def test_a_reversal_closes_then_enters_the_other_side(world: World) -> None:
    open_position(world)
    frame9 = window(9)
    world.run(9, script=decide(close_reason="opposite_signal", entry=entry(Side.SELL, bars=frame9)))
    (position,) = world.broker.positions()
    assert position.side is Side.SELL and position.client_id == client_id(Side.SELL, frame9)
    first = world.intents.get(client_id())
    assert first is not None and first.status == "closed"
    assert world.count("decisions") == 2


def test_a_position_stopped_out_between_bars_is_settled_and_its_fill_journaled(
    world: World,
) -> None:
    open_position(world)
    world.broker.on_quote(
        Quote(symbol="EURUSD", time=T0 + timedelta(minutes=30), bid=D("1.09700"), ask=D("1.09710"))
    )
    world.run(9, bid="1.09700")
    assert world.session.calls[-1][1] is None  # the session saw no open position
    intent = world.intents.get(client_id())
    assert intent is not None and intent.status == "closed"
    assert [f.reason for f in world.journal.fills_for(ACCOUNT)] == ["open", "stop_loss"]


# --- what the session is given -------------------------------------------------------------


def test_the_session_gets_the_position_with_indices_relative_to_the_window(world: World) -> None:
    open_position(world)  # entered at 08:00 on the signal of the bar opening at 07:00
    world.run(9)
    frame, trade, _state = world.session.calls[-1]
    assert len(frame) == 9
    assert trade is not None
    assert (trade.side, trade.signal_index, trade.entry_index) == (Side.BUY, 7, 8)
    assert trade.entry_price == pytest.approx(1.1001)
    assert trade.initial_stop == pytest.approx(1.0981)
    assert trade.stop == pytest.approx(1.0981) and trade.target is None


def test_a_trade_that_began_before_the_window_has_negative_indices(world: World) -> None:
    open_position(world)  # entry 08:00, signal bar 07:00
    late = window(3, start=FIRST_BAR + 10 * HOUR)  # opens 10:00, 11:00, 12:00
    world.quote("1.10000", "1.10010", close_of(late))
    world.loop.on_bar_close(close_of(late), late)
    trade = world.session.calls[-1][1]
    assert trade is not None and (trade.signal_index, trade.entry_index) == (-3, -2)


# --- idempotence and restarts --------------------------------------------------------------


def snapshot(w: World) -> tuple[int, int, int, int, list[str]]:
    return (
        w.count("decisions"),
        w.count("order_intents"),
        w.count("fills"),
        len(w.broker.positions()),
        w.kinds(),
    )


def test_running_the_same_bar_again_changes_nothing(world: World) -> None:
    close, frame = world.bar(script=decide(entry=entry()))
    first = world.loop.on_bar_close(close, frame)
    before = snapshot(world)
    world.session.script.append(decide(entry=entry()))
    again = world.loop.on_bar_close(close, frame)
    assert first.processed and not again.processed
    assert snapshot(world) == before


def test_rerunning_a_bar_whose_state_was_lost_still_changes_nothing(world: World) -> None:
    close, frame = world.bar(script=decide(entry=entry()))
    world.loop.on_bar_close(close, frame)
    before = snapshot(world)[:4]
    # A crash before the loop state was saved: a loop with no memory sees the bar again.
    lost = SqliteLoopStates(connect(":memory:"))
    migrate(lost._conn)
    again = world.make_loop(states=lost)
    world.session.script.append(decide(entry=entry()))
    again.on_bar_close(close, frame)
    assert snapshot(world)[:4] == before


def test_a_crash_between_the_journal_and_the_order_resumes_the_order(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    close, frame = world.bar(script=decide(entry=entry()))
    real = world.executor.execute

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("power cut")

    monkeypatch.setattr(world.executor, "execute", boom)
    with pytest.raises(RuntimeError):
        world.loop.on_bar_close(close, frame)
    assert world.count("decisions") == 1 and world.broker.positions() == ()
    monkeypatch.setattr(world.executor, "execute", real)
    world.session.script.append(decide(entry=entry()))
    world.loop.on_bar_close(close, frame)
    assert world.count("decisions") == 1
    assert len(world.broker.positions()) == 1
    assert world.count("order_intents") == 1


def crash_after_journal(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> tuple[datetime, pd.DataFrame]:
    """Run the entry bar until the order is about to be sent, then lose the process."""
    close, frame = world.bar(script=decide(entry=entry()))
    real = world.executor.execute

    def boom(*args: object, **kwargs: object) -> None:
        raise RuntimeError("power cut")

    monkeypatch.setattr(world.executor, "execute", boom)
    with pytest.raises(RuntimeError):
        world.loop.on_bar_close(close, frame)
    monkeypatch.setattr(world.executor, "execute", real)
    assert world.count("decisions") == 1 and world.intents.get(client_id()) is None
    return close, frame


def rerun(world: World, close: datetime, frame: pd.DataFrame) -> None:
    world.session.script.append(decide(entry=entry()))
    world.loop.on_bar_close(close, frame)


def assert_resume_blocked(world: World, original: object) -> None:
    assert world.broker.positions() == ()
    assert world.intents.get(client_id()) is None
    assert world.journal.get_decision(client_id()) == original  # the decision stays as it was
    assert world.count("decisions") == 1
    assert "resume_blocked" in world.kinds()


def test_a_resumed_order_is_not_sent_when_the_kill_switch_was_engaged_meanwhile(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    close, frame = crash_after_journal(world, monkeypatch)
    original = world.journal.get_decision(client_id())
    world.kill.engage("owner pulled the plug", close)
    rerun(world, close, frame)
    assert_resume_blocked(world, original)
    detail = world.conn.execute(
        "SELECT detail FROM events WHERE kind = 'resume_blocked'"
    ).fetchone()[0]
    assert "kill switch" in detail


def test_a_resumed_order_is_not_sent_when_the_daily_limit_is_hit_meanwhile(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    close, frame = crash_after_journal(world, monkeypatch)
    original = world.journal.get_decision(client_id())
    book = world.books.load(ACCOUNT)
    assert book is not None
    world.books.save(book.model_copy(update={"day_start_equity": risk_usd(20_000)}))
    rerun(world, close, frame)
    assert_resume_blocked(world, original)
    assert not world.kill.is_engaged()


def test_a_resumed_order_is_sized_from_the_current_quote(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    close, frame = crash_after_journal(world, monkeypatch)
    world.quote("1.10500", "1.10510", close)  # the market moved while the desk was down
    rerun(world, close, frame)
    (position,) = world.broker.positions()
    assert position.entry_price == D("1.10510")
    assert position.stop_price == D("1.10310")  # 20 pips under the current ask
    intent = world.intents.get(client_id())
    assert intent is not None and intent.stop_price == D("1.10310")
    # the journal records what was actually sent, next to the original decision
    assert "order_resumed" in world.kinds()


def test_a_resumed_order_with_nothing_changed_is_sent_exactly_once(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    close, frame = crash_after_journal(world, monkeypatch)
    rerun(world, close, frame)
    assert world.count("order_intents") == 1 and len(world.broker.positions()) == 1
    assert "resume_blocked" not in world.kinds()
    world.loop.on_bar_close(close, frame)  # and a third run changes nothing
    assert world.count("order_intents") == 1 and len(world.broker.positions()) == 1


def test_a_restarted_loop_continues_from_the_saved_state(world: World) -> None:
    day = date(2026, 12, 1)
    open_position_decision = decide(state=SessionState(long_day=day), entry=entry())
    world.run(script=open_position_decision)
    saved = world.states.load(ACCOUNT, "scripted", "EURUSD")
    assert saved is not None
    assert (saved.long_day, saved.last_bar_close) == (day, T0)
    assert len(saved.entries) == 1 and saved.entries[0].initial_stop == pytest.approx(1.0981)

    restarted_session = ScriptedSession()
    restarted = world.make_loop(session=restarted_session)
    close, frame = world.bar(9)
    restarted.on_bar_close(close, frame)
    _, trade, state = restarted_session.calls[0]
    assert state == SessionState(long_day=day)
    assert trade is not None and trade.initial_stop == pytest.approx(1.0981)
    assert trade.entry_index == 8


def test_a_position_without_saved_metadata_still_gets_a_trade_state(world: World) -> None:
    open_position(world)
    fresh = SqliteLoopStates(connect(":memory:"))
    migrate(fresh._conn)
    other = ScriptedSession()
    world.make_loop(session=other, states=fresh).on_bar_close(*world.bar(9))
    trade = other.calls[0][1]
    assert trade is not None
    assert trade.initial_stop == pytest.approx(1.0981)  # falls back to the position's stop
    assert trade.entry_index == 8


def test_a_warming_up_session_records_the_bar_and_does_nothing_else(world: World) -> None:
    report = world.loop.on_bar_close(
        *world.bar(script=BarDecision(state=SessionState(), warming_up=True))
    )
    assert report.warming_up and report.decisions == ()
    saved = world.states.load(ACCOUNT, "scripted", "EURUSD")
    assert saved is not None and saved.last_bar_close == T0


def test_loop_state_is_saved_as_a_loop_state(world: World) -> None:
    world.run()
    assert isinstance(world.states.load(ACCOUNT, "scripted", "EURUSD"), LoopState)


# --- equity marks --------------------------------------------------------------------------


def test_each_processed_bar_close_records_one_equity_mark(world: World) -> None:
    close, frame = world.run()
    (mark,) = world.marks.for_account(ACCOUNT)
    assert (mark.time, mark.balance, mark.equity) == (close, usd(10_000), usd(10_000))
    world.loop.on_bar_close(close, frame)  # the same bar again: nothing changes
    assert len(world.marks.for_account(ACCOUNT)) == 1
    world.run(n=9)
    assert len(world.marks.for_account(ACCOUNT)) == 2
