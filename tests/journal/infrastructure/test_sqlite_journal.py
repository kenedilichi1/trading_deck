from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest

from desk.journal.application.ports import Journal, JournalConflict
from desk.journal.domain.decision import Decision
from desk.journal.infrastructure.sqlite_journal import SqliteJournal
from desk.shared.domain.primitives import Side
from desk.shared.infrastructure.database import connect, migrate
from desk.trading.domain.fill import Fill
from desk.trading.domain.order import OrderRequest
from desk.trading.infrastructure.paper_broker import PaperBroker
from tests.factories import T0, decision, quote, usd


@pytest.fixture
def journal(tmp_path: Path) -> Iterator[SqliteJournal]:
    conn = connect(tmp_path / "desk.db")
    migrate(conn)
    yield SqliteJournal(conn)
    conn.close()


def run_paper_trade(account_id: str) -> tuple[Fill, ...]:
    broker = PaperBroker(account_id=account_id, balance=usd(10_000), commission_per_lot=Decimal(7))
    broker.on_quote(quote("1.10000", "1.10010"))
    broker.place_market_order(
        OrderRequest(
            client_id="o1",
            symbol="EURUSD",
            side=Side.BUY,
            units=10_000,
            stop_price=Decimal("1.09500"),
        )
    )
    broker.on_quote(quote("1.09000", "1.09010", minutes=5))
    return broker.fills_since(T0)


def test_satisfies_journal_port(journal: SqliteJournal) -> None:
    port: Journal = journal
    assert port.get_decision("missing") is None


def test_decision_round_trips_and_replay_is_a_no_op(journal: SqliteJournal) -> None:
    d = decision()
    assert journal.record_decision(d) is True
    assert journal.record_decision(d) is False
    assert journal.get_decision(d.id) == d


def test_same_decision_id_with_different_content_raises(journal: SqliteJournal) -> None:
    journal.record_decision(decision(approved=True))
    with pytest.raises(JournalConflict):
        journal.record_decision(decision(approved=False))


def test_two_decisions_sharing_an_order_raise(journal: SqliteJournal) -> None:
    journal.record_decision(decision(decision_id="a"))
    with pytest.raises(JournalConflict):
        journal.record_decision(decision(decision_id="b"))  # same order_client_id


def test_fills_round_trip_exactly_and_replay_is_a_no_op(journal: SqliteJournal) -> None:
    fills = run_paper_trade("paper-1")
    for fill in fills:
        assert journal.record_fill(fill) is True
        assert journal.record_fill(fill) is False
    assert journal.fills_for("paper-1") == list(fills)
    assert journal.fills_for("paper-2") == []


def test_same_fill_ids_in_different_accounts_are_both_kept(journal: SqliteJournal) -> None:
    for account in ("paper-run-1", "paper-run-2"):  # each run restarts ids at F1
        for fill in run_paper_trade(account):
            assert journal.record_fill(fill) is True
    losses = [f.realized_pnl for f in journal.fills_for("paper-run-2") if f.reason != "open"]
    assert losses == [usd("-101.00")]


def test_same_fill_id_with_different_content_raises(journal: SqliteJournal) -> None:
    fill = run_paper_trade("paper-1")[1]
    journal.record_fill(fill)
    altered = Fill.model_validate(fill.model_dump() | {"realized_pnl": usd("-1.00")})
    with pytest.raises(JournalConflict):
        journal.record_fill(altered)


def test_decision_payload_survives_unusual_text(journal: SqliteJournal) -> None:
    d = decision(decision_id='it\'s "quoted" ✓')
    journal.record_decision(d)
    assert journal.get_decision(d.id) == Decision.model_validate_json(d.model_dump_json())
