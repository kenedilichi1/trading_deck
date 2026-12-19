import sqlite3
from collections.abc import Iterator
from datetime import date

import pytest

from desk.operations.application.ports import LoopStateRepository
from desk.operations.domain.loop_state import EntryMeta, LoopState
from desk.operations.infrastructure.sqlite_loop_states import SqliteLoopStates
from desk.shared.domain.primitives import Side
from desk.shared.infrastructure.database import connect, migrate
from tests.factories import at


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    db = connect(":memory:")
    migrate(db)
    yield db
    db.close()


def state(**overrides: object) -> LoopState:
    fields: dict[str, object] = {
        "account_id": "acct",
        "strategy": "ema",
        "symbol": "EURUSD",
        "updated_at": at(0),
    }
    return LoopState.model_validate(fields | overrides)


def test_a_loop_without_state_loads_none(conn: sqlite3.Connection) -> None:
    repo: LoopStateRepository = SqliteLoopStates(conn)
    assert repo.load("acct", "ema", "EURUSD") is None


def test_a_saved_state_loads_back_exactly(conn: sqlite3.Connection) -> None:
    saved = state(
        long_day=date(2026, 12, 1),
        last_bar_close=at(240),
        fills_cursor=at(1),
        entries=(
            EntryMeta(
                client_id="acct:ema:x:buy",
                side=Side.BUY,
                signal_time=at(0),
                entry_time=at(240),
                initial_stop=1.0951,
                best_price=1.1002,
            ),
        ),
    )
    SqliteLoopStates(conn).save(saved)
    assert SqliteLoopStates(conn).load("acct", "ema", "EURUSD") == saved


def test_saving_replaces_and_loops_are_kept_apart(conn: sqlite3.Connection) -> None:
    repo = SqliteLoopStates(conn)
    repo.save(state())
    repo.save(state(last_bar_close=at(240), updated_at=at(241)))
    repo.save(state(strategy="other"))
    repo.save(state(symbol="GBPUSD"))
    repo.save(state(account_id="b"))
    loaded = repo.load("acct", "ema", "EURUSD")
    assert loaded is not None and loaded.last_bar_close == at(240)
    assert conn.execute("SELECT COUNT(*) FROM loop_states").fetchone()[0] == 4
    repo.save(state(last_bar_close=at(240), updated_at=at(241)))  # the same again: no change
    assert conn.execute("SELECT COUNT(*) FROM loop_states").fetchone()[0] == 4
