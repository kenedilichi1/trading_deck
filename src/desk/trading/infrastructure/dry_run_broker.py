"""Dry-run (shadow mode) Broker wrapper: live reads, zero writes.

Wraps any `Broker` implementation so the desk can run against real broker market data,
account state, and positions while making it physically impossible to send, modify, or
close an order.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from desk.market_data.domain.quote import Quote
from desk.trading.application.ports import Broker, OrderRejected, OrderStatus
from desk.trading.domain.account import AccountState
from desk.trading.domain.fill import Fill
from desk.trading.domain.order import OrderRequest
from desk.trading.domain.position import Position

DryRunActionKind = Literal[
    "place_market_order",
    "modify_stop",
    "modify_take_profit",
    "close_position",
]


@dataclass(frozen=True)
class DryRunAction:
    kind: DryRunActionKind
    time: datetime
    detail: str


class DryRunBroker:
    """Read-through Broker proxy that intercepts and blocks every order mutation."""

    def __init__(
        self,
        inner: Broker,
        *,
        on_action: Callable[[DryRunAction], None] | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._inner = inner
        self._on_action = on_action
        self._now = now or (lambda: datetime.now(tz=UTC))
        self._actions: list[DryRunAction] = []

    @property
    def actions(self) -> tuple[DryRunAction, ...]:
        return tuple(self._actions)

    def _block(self, kind: DryRunActionKind, detail: str) -> OrderRejected:
        action = DryRunAction(kind=kind, time=self._now(), detail=detail)
        self._actions.append(action)
        if self._on_action is not None:
            self._on_action(action)
        return OrderRejected(f"dry-run mode: {kind} blocked ({detail})")

    # --- Read methods: delegate straight to the wrapped broker ---

    def account(self) -> AccountState:
        return self._inner.account()

    def quote(self, symbol: str) -> Quote:
        return self._inner.quote(symbol)

    def positions(self) -> tuple[Position, ...]:
        return self._inner.positions()

    def position_for_client(self, client_id: str) -> Position | None:
        return self._inner.position_for_client(client_id)

    def order_status(self, client_id: str) -> OrderStatus:
        return self._inner.order_status(client_id)

    def fills_since(self, time: datetime) -> tuple[Fill, ...]:
        return self._inner.fills_since(time)

    # --- Write methods: physically blocked, never forwarded ---

    def place_market_order(self, request: OrderRequest) -> Position:
        raise self._block(
            "place_market_order",
            f"client_id={request.client_id} symbol={request.symbol} "
            f"side={request.side.value} units={request.units} stop={request.stop_price}",
        )

    def modify_stop(self, position_id: str, stop_price: Decimal) -> Position:
        raise self._block(
            "modify_stop",
            f"position_id={position_id} stop_price={stop_price}",
        )

    def modify_take_profit(self, position_id: str, price: Decimal | None) -> Position:
        raise self._block(
            "modify_take_profit",
            f"position_id={position_id} price={price}",
        )

    def close_position(self, position_id: str) -> Fill:
        raise self._block(
            "close_position",
            f"position_id={position_id}",
        )
