"""Tests for DryRunBroker: reads delegate, every write is physically blocked."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from desk.market_data.domain.quote import Quote
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.trading.application.ports import OrderRejected, OrderStatus
from desk.trading.domain.account import AccountState
from desk.trading.domain.fill import Fill
from desk.trading.domain.order import OrderRequest
from desk.trading.domain.position import Position
from desk.trading.infrastructure.dry_run_broker import DryRunAction, DryRunBroker

_T = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


class _ExplodingWriteBroker:
    def account(self) -> AccountState:
        return AccountState(
            account_id="ctrader-50037977",
            balance=Money(amount=Decimal("200"), currency="USD"),
            equity=Money(amount=Decimal("200"), currency="USD"),
            time=_T,
        )

    def quote(self, symbol: str) -> Quote:
        return Quote(symbol=symbol, bid=Decimal("1.07049"), ask=Decimal("1.07061"), time=_T)

    def positions(self) -> tuple[Position, ...]:
        return ()

    def position_for_client(self, client_id: str) -> Position | None:
        return None

    def order_status(self, client_id: str) -> OrderStatus:
        return "never_seen"

    def fills_since(self, time: datetime) -> tuple[Fill, ...]:
        return ()

    def place_market_order(self, request: OrderRequest) -> Position:
        raise AssertionError("inner place_market_order must never be called")

    def modify_stop(self, position_id: str, stop_price: Decimal) -> Position:
        raise AssertionError("inner modify_stop must never be called")

    def modify_take_profit(self, position_id: str, price: Decimal | None) -> Position:
        raise AssertionError("inner modify_take_profit must never be called")

    def close_position(self, position_id: str) -> Fill:
        raise AssertionError("inner close_position must never be called")


def test_dry_run_broker_delegates_all_reads() -> None:
    broker = DryRunBroker(_ExplodingWriteBroker(), now=lambda: _T)
    assert broker.account().account_id == "ctrader-50037977"
    assert broker.quote("EURUSD").bid == Decimal("1.07049")
    assert broker.positions() == ()
    assert broker.position_for_client("cid-1") is None
    assert broker.order_status("cid-1") == "never_seen"
    assert broker.fills_since(_T) == ()
    assert broker.actions == ()


def test_dry_run_broker_blocks_every_write_and_records_action() -> None:
    recorded: list[DryRunAction] = []
    broker = DryRunBroker(_ExplodingWriteBroker(), on_action=recorded.append, now=lambda: _T)

    req = OrderRequest(
        client_id="cid-1",
        symbol="EURUSD",
        side=Side.BUY,
        units=1000,
        stop_price=Decimal("1.06900"),
    )

    with pytest.raises(OrderRejected, match="dry-run mode"):
        broker.place_market_order(req)
    with pytest.raises(OrderRejected, match="dry-run mode"):
        broker.modify_stop("pos-1", Decimal("1.06950"))
    with pytest.raises(OrderRejected, match="dry-run mode"):
        broker.modify_take_profit("pos-1", Decimal("1.07500"))
    with pytest.raises(OrderRejected, match="dry-run mode"):
        broker.close_position("pos-1")

    kinds = [a.kind for a in broker.actions]
    assert kinds == [
        "place_market_order",
        "modify_stop",
        "modify_take_profit",
        "close_position",
    ]
    assert recorded == list(broker.actions)
