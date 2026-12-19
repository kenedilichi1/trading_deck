import sqlite3
from collections.abc import Iterator
from datetime import timedelta

import pytest

from desk.risk.application.ports import RiskBookRepository
from desk.risk.domain.book import RiskBook
from desk.risk.infrastructure.sqlite_risk_books import SqliteRiskBooks
from desk.shared.infrastructure.database import connect, migrate
from tests.risk.risk_fixtures import account, utc

NOW = utc("2026-12-02 10:00")


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    db = connect(":memory:")
    migrate(db)
    yield db
    db.close()


def test_an_account_without_a_book_loads_none(conn: sqlite3.Connection) -> None:
    repo: RiskBookRepository = SqliteRiskBooks(conn)
    assert repo.load("paper-1") is None


def test_a_saved_book_loads_back_exactly(conn: sqlite3.Connection) -> None:
    book = RiskBook.start(account("10000.37"), NOW).update(account("10250.10"), NOW)
    SqliteRiskBooks(conn).save(book)
    assert SqliteRiskBooks(conn).load("paper-1") == book


def test_saving_replaces_the_accounts_book(conn: sqlite3.Connection) -> None:
    repo = SqliteRiskBooks(conn)
    first = RiskBook.start(account(10_000), NOW)
    second = first.update(account(11_000), NOW + timedelta(hours=1))
    repo.save(first)
    repo.save(second)
    repo.save(second)  # idempotent
    assert repo.load("paper-1") == second
    rows = conn.execute("SELECT account_id, updated_at FROM risk_books").fetchall()
    assert rows == [("paper-1", (NOW + timedelta(hours=1)).isoformat())]


def test_books_are_kept_per_account(conn: sqlite3.Connection) -> None:
    repo = SqliteRiskBooks(conn)
    one = RiskBook.start(account(10_000, account_id="paper-1"), NOW)
    two = RiskBook.start(account(5_000, account_id="paper-2"), NOW)
    repo.save(one)
    repo.save(two)
    assert repo.load("paper-1") == one
    assert repo.load("paper-2") == two
