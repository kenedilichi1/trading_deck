"""Builders for replay tests: synthetic M1 history, a store holding it, and an in-memory
replay environment on the real paper broker and SQLite adapters."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

from desk.journal.infrastructure.sqlite_journal import SqliteJournal
from desk.market_data.application.ingest import ingest
from desk.market_data.domain.bars import empty_bars, validate_bars
from desk.market_data.domain.calendar import session_open
from desk.market_data.domain.quote import Quote
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.operations.application.replay import EnvironmentFactory, ReplayEnvironment
from desk.operations.infrastructure.sqlite_equity_marks import SqliteEquityMarks
from desk.operations.infrastructure.sqlite_loop_states import SqliteLoopStates
from desk.risk.infrastructure.kill_switch import FlagFileKillSwitch
from desk.risk.infrastructure.no_market_events import NoMarketEvents
from desk.risk.infrastructure.sqlite_risk_books import SqliteRiskBooks
from desk.shared.domain.money import Money
from desk.shared.infrastructure.database import connect, migrate
from desk.trading.application.executor import Executor
from desk.trading.domain.fill import Fill
from desk.trading.infrastructure.paper_broker import PaperBroker
from desk.trading.infrastructure.sqlite_intents import SqliteEventRecorder, SqliteIntentRepository

MONDAY = date(2024, 1, 8)  # the session opens Sunday 17:00 New York


def m1_history(
    days: int,
    *,
    first: date = MONDAY,
    seed: int = 0,
    volatility: float = 0.00008,
    spread: float = 0.0001,
    start_price: float = 1.10,
) -> pd.DataFrame:
    """M1 bars of a random walk over `days` weekday sessions (Sunday 17:00 to Friday 17:00
    New York), with a fixed spread. The weekend is absent."""
    times: list[pd.DatetimeIndex] = []
    day, done = first, 0
    while done < days:
        if day.weekday() < 5:
            times.append(
                pd.date_range(
                    session_open(day),
                    session_open(day + timedelta(1)),
                    freq="1min",
                    inclusive="left",
                )
            )
            done += 1
        day += timedelta(days=1)
    index = pd.DatetimeIndex(np.concatenate([t.to_numpy() for t in times]), tz="UTC", name="time")
    n = len(index)
    rng = np.random.default_rng(seed)
    closes = np.maximum(start_price + np.cumsum(rng.normal(0.0, volatility, n)), 0.5)
    opens = np.concatenate([[start_price], closes[:-1]])
    up = np.abs(rng.normal(0.0, volatility / 2, n))
    down = np.abs(rng.normal(0.0, volatility / 2, n))
    highs, lows = np.maximum(opens, closes) + up, np.minimum(opens, closes) - down
    frame = pd.DataFrame(
        {
            "bid_open": opens,
            "bid_high": highs,
            "bid_low": lows,
            "bid_close": closes,
            "ask_open": opens + spread,
            "ask_high": highs + spread,
            "ask_low": lows + spread,
            "ask_close": closes + spread,
            "volume": 100.0,
        },
        index=index,
    )
    return validate_bars(frame)


class FrameSource:
    """A MinuteBarSource serving slices of one frame."""

    name = "synthetic"

    def __init__(self, frame: pd.DataFrame) -> None:
        self.frame = frame

    def minute_bars(self, symbol: str, day: date) -> pd.DataFrame:
        start = pd.Timestamp(day, tz="UTC")
        part = self.frame[
            (self.frame.index >= start) & (self.frame.index < start + pd.Timedelta(days=1))
        ]
        return part if len(part) else empty_bars()


def ingested_store(root: Path, frame: pd.DataFrame, symbol: str = "EURUSD") -> ParquetBarStore:
    """A Parquet store holding `frame` as M1 and every resampled timeframe."""
    store = ParquetBarStore(root)
    first = pd.Timestamp(frame.index[0]).date()
    last = pd.Timestamp(frame.index[-1]).date()
    report = ingest(FrameSource(frame), store, symbol, first, last)
    assert not report.failed
    return store


class RecordingBroker(PaperBroker):
    """A paper broker that remembers the quotes it was fed."""

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)  # type: ignore[arg-type]
        self.quotes: list[Quote] = []

    def on_quote(self, quote: Quote) -> tuple[Fill, ...]:
        self.quotes.append(quote)
        return super().on_quote(quote)


def memory_environments(
    tmp_path: Path, made: list[ReplayEnvironment] | None = None
) -> EnvironmentFactory:
    """An environment factory on an in-memory database and the recording paper broker."""

    @contextmanager
    def open_environment(
        account_id: str, balance: Money, slippage_pips: Decimal, commission_per_lot: Decimal
    ) -> Iterator[ReplayEnvironment]:
        conn = connect(":memory:")
        migrate(conn)
        broker = RecordingBroker(
            account_id=account_id,
            balance=balance,
            slippage_pips=slippage_pips,
            commission_per_lot=commission_per_lot,
        )
        intents = SqliteIntentRepository(conn)
        events = SqliteEventRecorder(conn)
        env = ReplayEnvironment(
            broker=broker,
            executor=Executor(
                broker=broker,
                intents=intents,
                events=events,
                now=lambda: broker.account().time or pd.Timestamp(0, tz="UTC").to_pydatetime(),
            ),
            intents=intents,
            journal=SqliteJournal(conn),
            books=SqliteRiskBooks(conn),
            kill_switch=FlagFileKillSwitch(
                tmp_path / f"{account_id}.KILL", conn, account_id=account_id
            ),
            market_events=NoMarketEvents(),
            events=events,
            loop_states=SqliteLoopStates(conn),
            equity_marks=SqliteEquityMarks(conn),
        )
        if made is not None:
            made.append(env)
        try:
            yield env
        finally:
            conn.close()

    return open_environment
