import sqlite3
from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from desk.shared.domain.primitives import Side
from desk.shared.infrastructure.database import connect, migrate
from desk.trading.application.executor import Executor
from desk.trading.application.ports import DuplicateOrder, OrderRejected, OrderStatusUnknown
from desk.trading.domain.fill import Fill
from desk.trading.domain.instruction import PositionInstruction
from desk.trading.domain.intent import OrderIntent
from desk.trading.domain.order import OrderRequest
from desk.trading.domain.position import Position
from desk.trading.infrastructure.paper_broker import PaperBroker
from desk.trading.infrastructure.sqlite_intents import SqliteIntentRepository
from tests.factories import at, intent, quote, usd

D = Decimal
NOW = at(10)


class Events:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str, datetime, str]] = []

    def record(self, kind: str, account_id: str, time: datetime, detail: str) -> None:
        self.rows.append((kind, account_id, time, detail))

    def kinds(self) -> list[str]:
        return [r[0] for r in self.rows]


def without_stop(position: Position) -> Position:
    """A position as a faulty broker might report it: no stop at all."""
    fields: dict[str, Any] = position.model_dump() | {"stop_price": None}
    return Position.model_construct(**fields)


def with_raw_stop(position: Position, stop_price: Decimal) -> Position:
    """A position as a faulty broker might report it: an arbitrary stop price."""
    fields: dict[str, Any] = position.model_dump() | {"stop_price": stop_price}
    return Position.model_construct(**fields)


class ScriptedBroker(PaperBroker):
    """A paper broker whose next order attempt can fail, with or without being accepted."""

    def __init__(self) -> None:
        super().__init__(account_id="acct", balance=usd(10_000))
        self.fail_with: Exception | None = None
        self.accept_first = False
        self.drop_stop = False
        self.override_stop: Decimal | None = None
        self.attempts = 0

    def _corrupt(self, position: Position) -> Position:
        if self.drop_stop:
            return without_stop(position)
        if self.override_stop is not None:
            return with_raw_stop(position, self.override_stop)
        return position

    def place_market_order(self, request: OrderRequest) -> Position:
        self.attempts += 1
        failure, self.fail_with = self.fail_with, None
        if failure is not None:
            if self.accept_first:
                super().place_market_order(request)
            raise failure
        return self._corrupt(super().place_market_order(request))

    def position_for_client(self, client_id: str) -> Position | None:
        position = super().position_for_client(client_id)
        if position is not None:
            return self._corrupt(position)
        return position


@pytest.fixture
def conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    c = connect(tmp_path / "desk.db")
    migrate(c)
    yield c
    c.close()


@pytest.fixture
def broker() -> ScriptedBroker:
    b = ScriptedBroker()
    b.on_quote(quote("1.10000", "1.10010"))
    return b


@pytest.fixture
def events() -> Events:
    return Events()


@pytest.fixture
def repo(conn: sqlite3.Connection) -> SqliteIntentRepository:
    return SqliteIntentRepository(conn)


@pytest.fixture
def executor(broker: ScriptedBroker, repo: SqliteIntentRepository, events: Events) -> Executor:
    return Executor(broker=broker, intents=repo, events=events, now=lambda: NOW)


def tighter_by_40_pips(fill: Decimal) -> Decimal:
    return fill - D("0.00400")


def wider(fill: Decimal) -> Decimal:
    return fill - D("0.01000")


def stored(repo: SqliteIntentRepository, client_id: str | None = None) -> OrderIntent:
    got = repo.get(client_id or intent().client_id)
    assert got is not None
    return got


def request_for(i: OrderIntent) -> OrderRequest:
    return OrderRequest(
        client_id=i.client_id,
        symbol=i.symbol,
        side=i.side,
        units=i.units,
        stop_price=i.stop_price,
        take_profit_price=i.take_profit_price,
    )


# --- execute ---------------------------------------------------------------


def test_fill_tightens_stop_to_the_rule(
    executor: Executor,
    broker: ScriptedBroker,
    repo: SqliteIntentRepository,
    events: Events,
) -> None:
    result = executor.execute(intent(), tighter_by_40_pips)
    (position,) = broker.positions()
    assert position.stop_price == D("1.09610")
    assert (result.status, result.position_id) == ("filled", position.id)
    assert stored(repo) == result
    assert events.kinds() == ["stop_tightened"]
    assert events.rows[0][1] == "acct"


def test_a_wider_rule_never_widens_the_broker_stop(
    executor: Executor, broker: ScriptedBroker, events: Events
) -> None:
    executor.execute(intent(), wider)
    assert broker.positions()[0].stop_price == D("1.09500")
    assert events.kinds() == []


def test_short_stop_tightens_downwards(executor: Executor, broker: ScriptedBroker) -> None:
    short = intent(
        side=Side.SELL,
        stop_price=D("1.10500"),
        take_profit_price=D("1.09000"),
        client_id="s1",
    )
    executor.execute(short, lambda fill: fill + D("0.00400"))
    assert broker.positions()[0].stop_price == D("1.10400")  # from 1.10500, down toward fill


def test_a_rule_through_the_market_keeps_the_broker_stop(
    executor: Executor, broker: ScriptedBroker, events: Events
) -> None:
    executor.execute(intent(), lambda fill: fill + D("0.00100"))
    # A stop above the bid cannot be placed; the broker stop stays and the refusal is recorded.
    assert broker.positions()[0].stop_price == D("1.09500")
    assert events.kinds() == ["stop_tighten_rejected"]


def test_missing_stop_closes_at_once(
    executor: Executor,
    broker: ScriptedBroker,
    repo: SqliteIntentRepository,
    events: Events,
) -> None:
    broker.drop_stop = True
    result = executor.execute(intent(), tighter_by_40_pips)
    assert broker.positions() == ()
    assert (result.status, result.reason) == ("closed", "stop_missing_closed")
    assert stored(repo) == result
    assert events.kinds() == ["stop_missing_closed"]
    assert broker.fills_since(at(0))[-1].reason == "close"


@pytest.mark.parametrize(
    ("side", "stop_price", "take_profit", "bad_stop"),
    [
        (Side.BUY, D("1.09500"), D("1.11000"), D("1.11000")),
        (Side.SELL, D("1.10500"), D("1.09000"), D("1.09000")),
    ],
)
def test_wrong_side_stop_on_initial_fill_closes_at_once(
    executor: Executor,
    broker: ScriptedBroker,
    repo: SqliteIntentRepository,
    events: Events,
    side: Side,
    stop_price: Decimal,
    take_profit: Decimal,
    bad_stop: Decimal,
) -> None:
    broker.override_stop = bad_stop
    order = intent(
        side=side,
        stop_price=stop_price,
        take_profit_price=take_profit,
        client_id=f"bad-{side}",
    )
    result = executor.execute(order, lambda fill: stop_price)
    assert broker.positions() == ()
    assert (result.status, result.reason) == ("closed", "stop_missing_closed")
    assert stored(repo, f"bad-{side}") == result
    assert events.kinds() == ["stop_missing_closed"]


def test_rejection_is_recorded(
    executor: Executor, broker: ScriptedBroker, repo: SqliteIntentRepository
) -> None:
    broker.fail_with = OrderRejected("no margin")
    result = executor.execute(intent(), tighter_by_40_pips)
    assert (result.status, result.reason) == ("rejected_by_broker", "no margin")
    assert stored(repo).status == "rejected_by_broker"


def test_unknown_outcome_is_recorded_and_not_resent(
    executor: Executor, broker: ScriptedBroker, repo: SqliteIntentRepository
) -> None:
    broker.fail_with = OrderStatusUnknown("timeout")
    result = executor.execute(intent(), tighter_by_40_pips)
    assert result.status == "unknown"
    again = executor.execute(intent(), tighter_by_40_pips)
    assert broker.attempts == 1  # an unsettled intent is reconciled, never resent
    assert again.status == "rejected_by_broker"  # the broker never saw it
    assert stored(repo).status == "rejected_by_broker"


def test_duplicate_order_reconciles_to_the_existing_position(
    executor: Executor, broker: ScriptedBroker, repo: SqliteIntentRepository
) -> None:
    i = intent()
    placed = broker.place_market_order(request_for(i))  # accepted earlier, intent not saved
    result = executor.execute(i, tighter_by_40_pips)
    assert (result.status, result.position_id) == ("filled", placed.id)
    assert len(broker.positions()) == 1


def test_execute_is_idempotent(executor: Executor, broker: ScriptedBroker) -> None:
    first = executor.execute(intent(), tighter_by_40_pips)
    second = executor.execute(intent(), tighter_by_40_pips)
    assert second == first
    assert broker.attempts == 1
    assert len(broker.positions()) == 1


def test_duplicate_raised_by_broker_is_handled(executor: Executor, broker: ScriptedBroker) -> None:
    i = intent()
    placed = broker.place_market_order(request_for(i))
    broker.attempts = 0
    broker.fail_with = DuplicateOrder(i.client_id)
    result = executor.execute(i, tighter_by_40_pips)
    assert result.position_id == placed.id


# --- reconcile -------------------------------------------------------------


def test_reconcile_unknown_that_was_accepted_becomes_filled(
    executor: Executor, broker: ScriptedBroker, events: Events
) -> None:
    broker.fail_with = OrderStatusUnknown("timeout")
    broker.accept_first = True
    assert executor.execute(intent(), tighter_by_40_pips).status == "unknown"
    (resolved,) = executor.reconcile("acct")
    (position,) = broker.positions()
    assert (resolved.status, resolved.position_id) == ("filled", position.id)
    assert "reconciled" in events.kinds()


def test_reconcile_never_seen_pending_is_rejected(
    executor: Executor, broker: ScriptedBroker, repo: SqliteIntentRepository
) -> None:
    repo.save(intent())  # crashed after saving, before sending
    (resolved,) = executor.reconcile("acct")
    assert resolved.status == "rejected_by_broker"
    assert resolved.reason == "never_seen"
    assert broker.attempts == 0


def test_reconcile_accepted_then_closed_ends_closed(
    executor: Executor, broker: ScriptedBroker, repo: SqliteIntentRepository
) -> None:
    i = intent()
    repo.save(i)
    position = broker.place_market_order(request_for(i))
    broker.close_position(position.id)
    (resolved,) = executor.reconcile("acct")
    assert (resolved.status, resolved.position_id) == ("closed", position.id)


def test_reconcile_closes_filled_intent_whose_position_is_gone(
    executor: Executor, broker: ScriptedBroker, repo: SqliteIntentRepository
) -> None:
    executor.execute(intent(), wider)
    broker.on_quote(quote("1.09000", "1.09010", minutes=1))  # stopped out
    (resolved,) = executor.reconcile("acct")
    assert resolved.status == "closed"
    assert stored(repo).status == "closed"
    assert executor.reconcile("acct") == ()


def test_reconcile_leaves_live_positions_alone(executor: Executor) -> None:
    executor.execute(intent(), wider)
    assert executor.reconcile("acct") == ()


@pytest.mark.parametrize("new_stop", [D("1.10010"), D("1.10500")])
def test_reconcile_keeps_long_position_with_breakeven_or_profit_stop(
    executor: Executor,
    broker: ScriptedBroker,
    repo: SqliteIntentRepository,
    events: Events,
    new_stop: Decimal,
) -> None:
    executor.execute(intent(take_profit_price=None), wider)
    broker.on_quote(quote("1.11000", "1.11010", minutes=1))
    position = broker.positions()[0]
    assert executor.manage(position, instruct(stop=new_stop)) is None
    assert executor.reconcile("acct") == ()
    assert broker.positions()[0].stop_price == new_stop
    assert stored(repo).status == "filled"
    assert "stop_missing_closed" not in events.kinds()


@pytest.mark.parametrize("new_stop", [D("1.10000"), D("1.09500")])
def test_reconcile_keeps_short_position_with_breakeven_or_profit_stop(
    executor: Executor,
    broker: ScriptedBroker,
    repo: SqliteIntentRepository,
    events: Events,
    new_stop: Decimal,
) -> None:
    short = intent(
        side=Side.SELL,
        stop_price=D("1.10500"),
        take_profit_price=D("1.08000"),
        client_id="s-profit",
    )
    executor.execute(short, lambda fill: fill + D("0.01000"))
    broker.on_quote(quote("1.09000", "1.09010", minutes=1))
    position = broker.positions()[0]
    assert executor.manage(position, instruct(stop=new_stop)) is None
    assert executor.reconcile("acct") == ()
    assert broker.positions()[0].stop_price == new_stop
    assert stored(repo, "s-profit").status == "filled"
    assert "stop_missing_closed" not in events.kinds()


def test_reconcile_ignores_other_accounts(executor: Executor, repo: SqliteIntentRepository) -> None:
    repo.save(intent(account_id="other"))
    assert executor.reconcile("acct") == ()


def test_reconcile_closes_an_accepted_position_with_no_stop(
    executor: Executor, broker: ScriptedBroker, repo: SqliteIntentRepository, events: Events
) -> None:
    i = intent()
    repo.save(i)
    broker.place_market_order(request_for(i))
    broker.drop_stop = True
    (resolved,) = executor.reconcile("acct")
    assert (resolved.status, resolved.reason) == ("closed", "stop_missing_closed")
    assert broker.positions() == ()
    assert "stop_missing_closed" in events.kinds()


@pytest.mark.parametrize(
    ("side", "stop_price", "take_profit", "bad_stop"),
    [
        (Side.BUY, D("1.09500"), None, D("1.10000")),
        (Side.SELL, D("1.10500"), None, D("1.10010")),
    ],
)
def test_reconcile_closes_filled_position_with_wrong_side_stop(
    executor: Executor,
    broker: ScriptedBroker,
    repo: SqliteIntentRepository,
    events: Events,
    side: Side,
    stop_price: Decimal,
    take_profit: Decimal | None,
    bad_stop: Decimal,
) -> None:
    order = intent(
        side=side,
        stop_price=stop_price,
        take_profit_price=take_profit,
        client_id=f"rec-bad-{side}",
    )
    executor.execute(order, lambda fill: stop_price)
    broker.override_stop = bad_stop
    (resolved,) = executor.reconcile("acct")
    assert (resolved.status, resolved.reason) == ("closed", "stop_missing_closed")
    assert broker.positions() == ()
    assert "stop_missing_closed" in events.kinds()


# --- manage ----------------------------------------------------------------


@pytest.fixture
def opened(executor: Executor, broker: ScriptedBroker) -> Position:
    executor.execute(intent(), wider)
    return broker.positions()[0]


def instruct(**fields: object) -> PositionInstruction:
    return PositionInstruction.model_validate(fields)


def test_manage_close_closes_at_market_and_the_intent(
    executor: Executor,
    broker: ScriptedBroker,
    repo: SqliteIntentRepository,
    opened: Position,
) -> None:
    fill = executor.manage(opened, instruct(close=True, close_reason="exit_signal"))
    assert isinstance(fill, Fill)
    assert broker.positions() == ()
    closed = stored(repo)
    assert (closed.status, closed.reason) == ("closed", "exit_signal")


def test_manage_tightens_the_stop(
    executor: Executor, broker: ScriptedBroker, opened: Position, events: Events
) -> None:
    assert executor.manage(opened, instruct(stop=D("1.09800"))) is None
    assert broker.positions()[0].stop_price == D("1.09800")
    assert events.kinds() == ["stop_tightened"]


def test_manage_never_widens_the_stop(
    executor: Executor, broker: ScriptedBroker, opened: Position
) -> None:
    executor.manage(opened, instruct(stop=D("1.09000")))
    assert broker.positions()[0].stop_price == D("1.09500")


def test_manage_stop_through_the_market_closes_at_market(
    executor: Executor, broker: ScriptedBroker, repo: SqliteIntentRepository, opened: Position
) -> None:
    fill = executor.manage(opened, instruct(stop=D("1.10050")))  # above the bid of 1.10000
    assert fill is not None
    assert broker.positions() == ()
    assert stored(repo).reason == "stop_through_market"


def test_manage_target_through_the_market_closes_at_market(
    executor: Executor, broker: ScriptedBroker, repo: SqliteIntentRepository, opened: Position
) -> None:
    fill = executor.manage(opened, instruct(target=D("1.09990")))  # at or below the bid
    assert fill is not None
    assert broker.positions() == ()
    assert stored(repo).reason == "target_through_market"


def test_manage_sets_a_new_target_through_the_broker(
    executor: Executor, broker: ScriptedBroker, opened: Position, events: Events
) -> None:
    assert executor.manage(opened, instruct(target=D("1.12000"))) is None
    assert broker.positions()[0].take_profit_price == D("1.12000")
    assert "target_set" in events.kinds()


def test_manage_moves_the_target_both_ways_and_leaves_an_equal_one_alone(
    executor: Executor, broker: ScriptedBroker, opened: Position, events: Events
) -> None:
    executor.manage(opened, instruct(target=D("1.12000")))
    held = broker.positions()[0]
    executor.manage(held, instruct(target=D("1.12000")))  # unchanged: nothing is sent
    assert events.kinds().count("target_set") == 1
    executor.manage(held, instruct(target=D("1.10500")))
    assert broker.positions()[0].take_profit_price == D("1.10500")


def test_manage_a_refused_target_is_recorded_and_the_position_stays_open(
    executor: Executor, broker: ScriptedBroker, opened: Position, events: Events
) -> None:
    assert executor.manage(opened, instruct(target=D("1.120005"))) is None  # off the grid
    assert broker.positions()[0].take_profit_price == D("1.11000")
    assert "target_rejected" in events.kinds()


def test_manage_target_not_reached_does_nothing(
    executor: Executor, broker: ScriptedBroker, opened: Position
) -> None:
    assert executor.manage(opened, instruct(target=D("1.12000"))) is None
    assert len(broker.positions()) == 1


def test_manage_with_nothing_to_do_returns_none(executor: Executor, opened: Position) -> None:
    assert executor.manage(opened, instruct()) is None


def test_instruction_close_needs_a_reason() -> None:
    with pytest.raises(ValueError):
        PositionInstruction(close=True)


# --- M5a: realised risk check & never_seen grace window --------------------


def test_realised_risk_breach_closes_position_immediately(
    broker: ScriptedBroker, repo: SqliteIntentRepository, events: Events
) -> None:
    ex = Executor(
        broker=broker,
        intents=repo,
        events=events,
        now=lambda: NOW,
        risk_limit_check=lambda pos: "slippage pushed risk to 1.8% > 1.0%",
    )
    result = ex.execute(intent(), tighter_by_40_pips)
    assert result.status == "closed"
    assert result.reason == "realised_risk_breached_closed"
    assert broker.positions() == ()
    assert "realised_risk_breached_closed" in events.kinds()


def test_realised_risk_check_passing_keeps_position_open(
    broker: ScriptedBroker, repo: SqliteIntentRepository, events: Events
) -> None:
    ex = Executor(
        broker=broker,
        intents=repo,
        events=events,
        now=lambda: NOW,
        risk_limit_check=lambda pos: None,
    )
    result = ex.execute(intent(), tighter_by_40_pips)
    assert result.status == "filled"
    assert len(broker.positions()) == 1
    assert "stop_tightened" in events.kinds()


def test_never_seen_within_grace_window_stays_unknown(
    broker: ScriptedBroker, repo: SqliteIntentRepository, events: Events
) -> None:
    now_box = [NOW]
    ex = Executor(
        broker=broker,
        intents=repo,
        events=events,
        now=lambda: now_box[0],
        never_seen_grace_seconds=30.0,
    )
    broker.fail_with = OrderStatusUnknown("timeout")
    sent = ex.execute(intent(created_at=NOW), tighter_by_40_pips)
    assert sent.status == "unknown"

    # 10s later: still within 30s grace window -> must not reject.
    from datetime import timedelta

    now_box[0] = NOW + timedelta(seconds=10)
    changed = ex.reconcile("acct")
    assert changed == ()
    assert stored(repo).status == "unknown"
    assert "reconciled_deferred" in events.kinds()


def test_never_seen_after_grace_window_marks_rejected(
    broker: ScriptedBroker, repo: SqliteIntentRepository, events: Events
) -> None:
    from datetime import timedelta

    now_box = [NOW]
    ex = Executor(
        broker=broker,
        intents=repo,
        events=events,
        now=lambda: now_box[0],
        never_seen_grace_seconds=30.0,
    )
    broker.fail_with = OrderStatusUnknown("timeout")
    ex.execute(intent(created_at=NOW), tighter_by_40_pips)

    now_box[0] = NOW + timedelta(seconds=31)
    changed = ex.reconcile("acct")
    assert len(changed) == 1
    assert changed[0].status == "rejected_by_broker"
    assert changed[0].reason == "never_seen"


def test_reconcile_filled_retries_risk_limit_breach_close(
    broker: ScriptedBroker, repo: SqliteIntentRepository, events: Events
) -> None:
    # First execute fills normally (check passes once), then simulate a breach left open.
    breach_active = [False]

    def check(pos: Position) -> str | None:
        return "slippage pushed risk over ceiling" if breach_active[0] else None

    ex = Executor(
        broker=broker,
        intents=repo,
        events=events,
        now=lambda: NOW,
        risk_limit_check=check,
    )
    filled = ex.execute(intent(created_at=NOW), tighter_by_40_pips)
    assert filled.status == "filled"
    assert len(broker.positions()) == 1

    breach_active[0] = True
    changed = ex.reconcile("acct")
    assert len(changed) == 1
    assert changed[0].status == "closed"
    assert changed[0].reason == "realised_risk_breached_closed"
    assert broker.positions() == ()
    assert "realised_risk_breached_closed" in events.kinds()
