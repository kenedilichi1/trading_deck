import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from desk.shared.infrastructure.database import connect, migrate
from desk.trading.application.ports import EventRecorder, OrderIntentRepository
from desk.trading.domain.intent import IllegalTransition
from desk.trading.infrastructure.sqlite_intents import SqliteEventRecorder, SqliteIntentRepository
from tests.factories import at, intent


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    c = connect(tmp_path / "desk.db")
    migrate(c)
    yield c
    c.close()


def test_satisfy_ports(conn: sqlite3.Connection) -> None:
    repo: OrderIntentRepository = SqliteIntentRepository(conn)
    rec: EventRecorder = SqliteEventRecorder(conn)
    assert repo.get("nope") is None
    assert rec is not None


def test_round_trip_and_idempotent_save(conn: sqlite3.Connection) -> None:
    repo = SqliteIntentRepository(conn)
    i = intent()
    assert repo.save(i) is True
    assert repo.save(i) is False
    assert repo.get(i.client_id) == i
    assert conn.execute("SELECT COUNT(*) FROM order_intents").fetchone()[0] == 1


def test_legal_transition_updates_row(conn: sqlite3.Connection) -> None:
    repo = SqliteIntentRepository(conn)
    pending = intent()
    repo.save(pending)
    filled = pending.moved_to("filled", at=at(1), position_id="P1")
    assert repo.save(filled) is True
    assert repo.get(pending.client_id) == filled
    assert repo.save(filled) is False


def test_stale_or_illegal_save_is_refused(conn: sqlite3.Connection) -> None:
    repo = SqliteIntentRepository(conn)
    pending = intent()
    repo.save(pending)
    repo.save(pending.moved_to("filled", at=at(1), position_id="P1"))
    with pytest.raises(IllegalTransition):
        repo.save(pending)  # filled -> pending
    stored = repo.get(pending.client_id)
    assert stored is not None
    assert stored.status == "filled"


def test_immutable_fields_cannot_change(conn: sqlite3.Connection) -> None:
    repo = SqliteIntentRepository(conn)
    repo.save(intent())
    with pytest.raises(IllegalTransition):
        repo.save(intent(units=20_000, status="filled", position_id="P"))


def test_open_intents_are_unsettled_and_per_account(conn: sqlite3.Connection) -> None:
    repo = SqliteIntentRepository(conn)
    repo.save(intent(client_id="a"))
    repo.save(intent(client_id="b", status="unknown"))
    repo.save(intent(client_id="c", status="filled", position_id="P"))
    repo.save(intent(client_id="d", status="rejected_by_broker"))
    repo.save(intent(client_id="e", status="closed", position_id="P"))
    repo.save(intent(client_id="f", account_id="other"))
    assert {i.client_id for i in repo.open_intents("acct")} == {"a", "b", "c"}


def test_event_recorder_writes_account_scoped_rows(conn: sqlite3.Connection) -> None:
    rec = SqliteEventRecorder(conn)
    rec.record("stop_tightened", "acct", at(2), "P1 1.0950 -> 1.0960")
    row = conn.execute("SELECT kind, account_id, time, detail FROM events").fetchone()
    assert tuple(row) == ("stop_tightened", "acct", at(2).isoformat(), "P1 1.0950 -> 1.0960")


def test_event_recorder_counts_an_accounts_events_by_kind(conn: sqlite3.Connection) -> None:
    rec = SqliteEventRecorder(conn)
    rec.record("stop_tightened", "acct", at(2), "a")
    rec.record("stop_tightened", "acct", at(3), "b")
    rec.record("reconciled", "acct", at(4), "c")
    rec.record("reconciled", "other", at(4), "d")
    assert rec.counts("acct") == {"reconciled": 1, "stop_tightened": 2}
    assert rec.counts("nobody") == {}
