import sqlite3
from collections.abc import Iterator

import pytest

from desk.operations.application.ports import EquityMarks
from desk.operations.domain.equity_mark import EquityMark
from desk.operations.infrastructure.sqlite_equity_marks import SqliteEquityMarks
from desk.shared.infrastructure.database import connect, migrate
from tests.factories import at, usd


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    db = connect(":memory:")
    migrate(db)
    yield db
    db.close()


def mark(minute: int = 0, equity: str = "10000", account_id: str = "acct") -> EquityMark:
    return EquityMark(
        account_id=account_id, time=at(minute), balance=usd("10000"), equity=usd(equity)
    )


def test_a_mark_is_recorded_once(conn: sqlite3.Connection) -> None:
    marks: EquityMarks = SqliteEquityMarks(conn)
    assert marks.record(mark()) is True
    assert marks.record(mark()) is False
    assert marks.record(mark(equity="9990")) is False  # the first mark of a close stands
    rows = conn.execute("SELECT equity, currency FROM equity_marks").fetchall()
    assert rows == [("10000", "USD")]


def test_marks_come_back_oldest_first_per_account(conn: sqlite3.Connection) -> None:
    marks = SqliteEquityMarks(conn)
    marks.record(mark(2, "10020"))
    marks.record(mark(1, "10010"))
    marks.record(mark(1, "5", account_id="other"))
    assert [m.equity.amount for m in marks.for_account("acct")] == [10010, 10020]
    assert marks.for_account("nobody") == []
