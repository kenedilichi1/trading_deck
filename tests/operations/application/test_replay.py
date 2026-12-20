"""Replay: M1 history to quotes, strategy-bar closes to the loop, and the summary."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pandas as pd
import pytest

from desk.entrypoints.runners.replay import SqliteReplayEnvironments
from desk.market_data.domain.bar import Timeframe
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.operations.application.replay import QUOTE_OFFSETS, Replay, ReplayEnvironment
from desk.research.application.backtest import NoBars
from desk.risk.domain.manager import RiskSettings
from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks.base import TradeState
from desk.strategies.domain.session import BarDecision, SessionState
from tests.operations.replay_fixtures import (
    RecordingBroker,
    ingested_store,
    m1_history,
    memory_environments,
)
from tests.operations.session_fixtures import ScriptedSession, entry_on
from tests.risk.risk_fixtures import policy, usd

START = datetime(2024, 1, 7, tzinfo=UTC)
END = datetime(2024, 1, 13, tzinfo=UTC)
M1 = m1_history(2)  # Sunday 17:00 NY to Tuesday 17:00 NY


@pytest.fixture(scope="module")
def history(tmp_path_factory: pytest.TempPathFactory) -> ParquetBarStore:
    return ingested_store(tmp_path_factory.mktemp("bars"), M1)


def replay_of(
    store: ParquetBarStore, session: ScriptedSession, tmp_path: Path
) -> tuple[Replay, list[ReplayEnvironment]]:
    made: list[ReplayEnvironment] = []
    replay = Replay(
        session=session,
        policy=policy(),
        store=store,
        open_environment=memory_environments(tmp_path, made),
        settings=RiskSettings(),
    )
    return replay, made


def run(replay: Replay, account_id: str = "replay-test") -> object:
    return replay.run(START, END, account_id=account_id, balance=usd(10_000))


def test_each_minute_becomes_four_quotes_in_the_order_it_moved(
    history: ParquetBarStore, tmp_path: Path
) -> None:
    replay, made = replay_of(history, ScriptedSession(), tmp_path)
    run(replay)
    quotes = made[0].broker.quotes  # type: ignore[attr-defined]
    assert len(quotes) == 4 * len(M1)
    for row in (0, 1, 2, 500, 1000):
        minute = M1.iloc[row]
        got = quotes[4 * row : 4 * row + 4]
        opened = M1.index[row].to_pydatetime()
        assert [q.time for q in got] == [opened + timedelta(seconds=s) for s in QUOTE_OFFSETS]
        up = minute["bid_close"] >= minute["bid_open"]
        order = ("open", "low", "high", "close") if up else ("open", "high", "low", "close")
        assert [float(q.bid) for q in got] == pytest.approx(
            [minute[f"bid_{p}"] for p in order],
            abs=6e-6,  # rounded to the 5-digit grid
        )
        assert [float(q.ask) for q in got] == pytest.approx(
            [minute[f"ask_{p}"] for p in order], abs=6e-6
        )


def test_the_loop_runs_at_each_bar_close_on_the_first_quote_of_the_next_minute(
    history: ParquetBarStore, tmp_path: Path
) -> None:
    session = ScriptedSession(lookback=2)  # warm-up 6 bars
    replay, made = replay_of(history, session, tmp_path)
    seen: list[datetime] = []
    session.hook = lambda: seen.append(made[0].broker.quotes[-1].time)  # type: ignore[attr-defined]
    summary = run(replay)
    h1 = history.read("EURUSD", Timeframe.H1)
    h1 = h1[(h1.index >= START) & (h1.index < END)]
    assert summary.bars == len(h1) - 1 == len(session.calls)  # type: ignore[attr-defined]
    for k, (window, _, _) in enumerate(session.calls):
        assert len(window) == min(k + 1, 6)
        assert window.index[-1] == h1.index[k]
        close = window.index[-1] + pd.Timedelta(hours=1)
        assert seen[k] == close  # the open quote of the minute that follows the bar


def test_a_trade_through_the_pipeline_is_in_the_summary(
    history: ParquetBarStore, tmp_path: Path
) -> None:
    session = ScriptedSession()

    def rule(
        number: int, bars: pd.DataFrame, position: TradeState | None, state: SessionState
    ) -> BarDecision:
        if number == 5 and position is None:
            return BarDecision(state=state, entry=entry_on(bars, Side.BUY))
        if number == 9 and position is not None:
            return BarDecision(state=state, close_reason="exit_signal")
        return BarDecision(state=state)

    session.rule = rule
    replay, _ = replay_of(history, session, tmp_path)
    summary = run(replay)
    assert len(summary.trades) == 1  # type: ignore[attr-defined]
    trade = summary.trades[0]  # type: ignore[attr-defined]
    assert (trade.side, trade.exit_reason) == (Side.BUY, "exit_signal")
    assert trade.exit_time - trade.entry_time == timedelta(hours=4)
    assert summary.net_pnl == trade.pnl  # type: ignore[attr-defined]
    assert summary.final_balance == usd(10_000) + trade.pnl  # type: ignore[attr-defined]
    assert summary.decisions == {"taken": 1}  # type: ignore[attr-defined]
    assert summary.events["book_started"] == 1  # type: ignore[attr-defined]
    assert summary.open_positions == 0  # type: ignore[attr-defined]


def test_a_position_still_open_at_the_end_is_counted_not_closed(
    history: ParquetBarStore, tmp_path: Path
) -> None:
    session = ScriptedSession()

    def rule(
        number: int, bars: pd.DataFrame, position: TradeState | None, state: SessionState
    ) -> BarDecision:
        if position is None and number == 40:
            return BarDecision(state=state, entry=entry_on(bars, Side.SELL))
        return BarDecision(state=state)

    session.rule = rule
    replay, made = replay_of(history, session, tmp_path)
    summary = run(replay)
    assert (len(summary.trades), summary.open_positions) == (0, 1)  # type: ignore[attr-defined]
    assert len(made[0].broker.positions()) == 1


def test_a_range_without_data_is_refused(history: ParquetBarStore, tmp_path: Path) -> None:
    replay, _ = replay_of(history, ScriptedSession(), tmp_path)
    with pytest.raises(NoBars):
        replay.run(
            datetime(2030, 1, 1, tzinfo=UTC),
            datetime(2030, 1, 5, tzinfo=UTC),
            account_id="x",
            balance=usd(10_000),
        )


def test_replay_costs_are_the_research_defaults(history: ParquetBarStore, tmp_path: Path) -> None:
    replay, made = replay_of(history, ScriptedSession(), tmp_path)
    run(replay)
    broker = made[0].broker
    assert isinstance(broker, RecordingBroker)
    assert (broker._slippage_pips, broker._commission_per_lot) == (Decimal("0.2"), Decimal("3.5"))


def test_a_replay_database_has_one_equity_mark_per_processed_close(
    history: ParquetBarStore, tmp_path: Path
) -> None:
    environments = SqliteReplayEnvironments(tmp_path / "replays")
    replay = Replay(
        session=ScriptedSession(),
        policy=policy(),
        store=history,
        open_environment=environments,
        settings=RiskSettings(),
    )
    summary = run(replay, "marked")
    with closing(sqlite3.connect(environments.db_path("marked"))) as db:
        times = [r[0] for r in db.execute("SELECT time FROM equity_marks ORDER BY time")]
        accounts = {r[0] for r in db.execute("SELECT account_id FROM equity_marks")}
    assert len(times) == len(set(times)) == summary.bars > 0  # type: ignore[attr-defined]
    assert accounts == {"marked"}


def test_progress_is_reported_as_a_rising_fraction_and_can_abort_the_run(
    history: ParquetBarStore, tmp_path: Path
) -> None:
    replay, _ = replay_of(history, ScriptedSession(), tmp_path)
    seen: list[float] = []
    replay.run(START, END, account_id="p1", balance=usd(10_000), progress=seen.append)
    assert len(seen) > 2 and seen == sorted(seen)
    assert 0 <= seen[0] < 1 and seen[-1] == 1.0

    class Stop(Exception):
        pass

    def stop(fraction: float) -> None:
        raise Stop

    with pytest.raises(Stop):
        replay.run(START, END, account_id="p2", balance=usd(10_000), progress=stop)
