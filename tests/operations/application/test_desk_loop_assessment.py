"""Tests wiring Assessor & AssessmentContext into DeskLoop (M4b Task C)."""

from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pandas as pd

from desk.assessment.application.ports import Assessor, PassThroughAssessor
from desk.assessment.domain.assessment import Assessment, Reason
from desk.assessment.domain.context import AssessmentContext
from desk.journal.infrastructure.sqlite_journal import SqliteJournal
from desk.market_data.domain.quote import Quote
from desk.operations.application.desk_loop import DeskLoop, DeskPorts
from desk.operations.infrastructure.sqlite_equity_marks import SqliteEquityMarks
from desk.operations.infrastructure.sqlite_loop_states import SqliteLoopStates
from desk.risk.domain.manager import RiskSettings
from desk.risk.infrastructure.kill_switch import FlagFileKillSwitch
from desk.risk.infrastructure.no_market_events import NoMarketEvents
from desk.risk.infrastructure.sqlite_risk_books import SqliteRiskBooks
from desk.shared.domain.primitives import Side
from desk.shared.infrastructure.database import connect, migrate
from desk.strategies.domain.session import BarDecision, SessionState
from desk.strategies.domain.signal import Signal
from desk.trading.application.executor import Executor
from desk.trading.domain.position import Position
from desk.trading.infrastructure.paper_broker import PaperBroker
from desk.trading.infrastructure.sqlite_intents import SqliteEventRecorder, SqliteIntentRepository
from tests.bar_fixtures import bars_from_closes
from tests.factories import T0, usd
from tests.operations.session_fixtures import ScriptedSession, entry_on
from tests.risk.risk_fixtures import policy

D = Decimal
ACCOUNT = "acct"
HOUR = timedelta(hours=1)
FIRST_BAR = datetime(2026, 12, 1, tzinfo=T0.tzinfo)


class _StubAssessor:
    def __init__(self, result: Assessment) -> None:
        self._result = result
        self.calls: list[tuple[Signal, AssessmentContext]] = []

    def assess(self, signal: Signal, ctx: AssessmentContext) -> Assessment:
        self.calls.append((signal, ctx))
        return self._result


def _make_harness(
    tmp_path: Path,
    *,
    assessor: Assessor | None = None,
    context_builder: Callable[
        [Signal, pd.DataFrame, tuple[Position, ...], datetime], AssessmentContext
    ]
    | None = None,
) -> tuple[DeskLoop, PaperBroker, ScriptedSession, SqliteJournal, FlagFileKillSwitch]:
    conn = connect(":memory:")
    migrate(conn)
    broker = PaperBroker(account_id=ACCOUNT, balance=usd(10_000))
    session = ScriptedSession()
    intents = SqliteIntentRepository(conn)
    events = SqliteEventRecorder(conn)
    journal = SqliteJournal(conn)
    kill = FlagFileKillSwitch(tmp_path / "KILL", conn, account_id=ACCOUNT)
    loop = DeskLoop(
        account_id=ACCOUNT,
        session=session,
        policy=policy(),
        settings=RiskSettings(),
        ports=DeskPorts(
            broker=broker,
            executor=Executor(broker=broker, intents=intents, events=events, now=lambda: T0),
            intents=intents,
            journal=journal,
            books=SqliteRiskBooks(conn),
            kill_switch=kill,
            market_events=NoMarketEvents(),
            events=events,
            loop_states=SqliteLoopStates(conn),
            equity_marks=SqliteEquityMarks(conn),
        ),
        assessor=assessor,
        context_builder=context_builder,
    )
    return loop, broker, session, journal, kill


def _bar_and_quote(broker: PaperBroker) -> tuple[datetime, pd.DataFrame]:
    frame = bars_from_closes([1.1000] * 8, start=FIRST_BAR.strftime("%Y-%m-%d %H:%M"), freq="1h")
    close: datetime = pd.Timestamp(frame.index[-1]).to_pydatetime() + HOUR
    broker.on_quote(Quote(symbol="EURUSD", time=close, bid=D("1.10000"), ask=D("1.10010")))
    return close, frame


def test_vetoed_signal_is_skipped_by_desk_and_places_no_order(tmp_path: Path) -> None:
    veto = Reason(source="counter.trend_against", score=0.0, text="HTF opposes signal")
    assessor = _StubAssessor(Assessment(size_multiplier=D("0"), vetoes=(veto,)))
    loop, broker, session, journal, _ = _make_harness(tmp_path, assessor=assessor)

    close, frame = _bar_and_quote(broker)
    session.script.append(BarDecision(state=SessionState(), entry=entry_on(frame, Side.BUY)))
    report = loop.on_bar_close(close, frame)

    assert len(report.decisions) == 1
    decision = report.decisions[0]
    assert decision.outcome == "skipped_by_desk"
    assert decision.assessment.size_multiplier == D("0")
    assert decision.assessment.vetoes == (veto,)
    assert decision.order_client_id is None
    assert not decision.risk.approved
    assert broker.positions() == ()
    assert journal.get_decision(decision.id) == decision


def test_half_size_assessment_halves_order_size_and_journals_cases(tmp_path: Path) -> None:
    # 1. Baseline full-size run with PassThroughAssessor
    loop_full, broker_full, session_full, _, _ = _make_harness(
        tmp_path / "full", assessor=PassThroughAssessor()
    )
    close, frame = _bar_and_quote(broker_full)
    session_full.script.append(BarDecision(state=SessionState(), entry=entry_on(frame, Side.BUY)))
    full_report = loop_full.on_bar_close(close, frame)
    full_units = full_report.decisions[0].risk.units
    assert full_units > 0

    # 2. Half-size assessment with bull & bear cases
    bull = Reason(source="confluence.rate_diff", score=0.4, text="positive carry")
    bear = Reason(source="counter.overextended", score=-0.2, text="stretched from MA")
    assessor = _StubAssessor(
        Assessment(size_multiplier=D("0.5"), bull_case=(bull,), bear_case=(bear,))
    )
    loop_half, broker_half, session_half, journal_half, _ = _make_harness(
        tmp_path / "half", assessor=assessor
    )
    close, frame = _bar_and_quote(broker_half)
    session_half.script.append(BarDecision(state=SessionState(), entry=entry_on(frame, Side.BUY)))
    half_report = loop_half.on_bar_close(close, frame)

    decision = half_report.decisions[0]
    assert decision.outcome == "taken"
    assert decision.assessment.size_multiplier == D("0.5")
    assert decision.assessment.bull_case == (bull,)
    assert decision.assessment.bear_case == (bear,)
    assert 0 < decision.risk.units <= full_units // 2
    assert decision.risk.units >= (full_units // 2) - 1000
    assert len(broker_half.positions()) == 1
    assert broker_half.positions()[0].units == decision.risk.units
    assert journal_half.get_decision(decision.id) == decision


def test_risk_manager_runs_last_and_blocks_even_when_desk_head_approves(tmp_path: Path) -> None:
    bull = Reason(source="confluence.htf_trend", score=0.8, text="strong HTF alignment")
    assessor = _StubAssessor(Assessment(size_multiplier=D("1"), bull_case=(bull,)))
    loop, broker, session, _, kill = _make_harness(tmp_path, assessor=assessor)
    kill.engage("manual test stop", T0)

    close, frame = _bar_and_quote(broker)
    session.script.append(BarDecision(state=SessionState(), entry=entry_on(frame, Side.BUY)))
    report = loop.on_bar_close(close, frame)

    assert len(report.decisions) == 1
    decision = report.decisions[0]
    assert decision.outcome == "blocked_by_risk"
    assert decision.assessment.size_multiplier == D("1")
    assert decision.assessment.bull_case == (bull,)
    assert decision.order_client_id is None
    assert broker.positions() == ()


def test_context_builder_receives_signal_window_positions_and_time(tmp_path: Path) -> None:
    captured: list[tuple[Signal, int, tuple[Position, ...], datetime]] = []

    def build_ctx(
        signal: Signal,
        window: pd.DataFrame,
        positions: tuple[Position, ...],
        now: datetime,
    ) -> AssessmentContext:
        captured.append((signal, len(window), positions, now))
        return AssessmentContext(now=now, open_positions=positions, htf_trend_direction=1)

    assessor = _StubAssessor(Assessment(size_multiplier=D("1")))
    loop, broker, session, _, _ = _make_harness(
        tmp_path, assessor=assessor, context_builder=build_ctx
    )
    close, frame = _bar_and_quote(broker)
    session.script.append(BarDecision(state=SessionState(), entry=entry_on(frame, Side.BUY)))
    loop.on_bar_close(close, frame)

    assert len(captured) == 1
    sig, win_len, positions, now = captured[0]
    assert sig.symbol == "EURUSD"
    assert win_len == len(frame)
    assert positions == ()
    assert now == close
    assert len(assessor.calls) == 1
    assert assessor.calls[0][1].htf_trend_direction == 1
