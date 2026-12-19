"""The Broker port: the interface every broker adapter (paper, cTrader) implements."""

from datetime import datetime
from decimal import Decimal
from typing import Protocol

from desk.market_data.domain.quote import Quote
from desk.trading.domain.account import AccountState
from desk.trading.domain.fill import Fill
from desk.trading.domain.order import OrderRequest
from desk.trading.domain.position import Position


class OrderRejected(Exception):
    """The broker refused the request. Nothing was changed; the same client_id may retry."""


class DuplicateOrder(Exception):
    """This client_id was already accepted. Look it up with position_for_client; don't resend."""

    def __init__(self, client_id: str) -> None:
        super().__init__(f"client_id {client_id!r} was already accepted")
        self.client_id = client_id


class OrderStatusUnknown(Exception):
    """The request was sent but its outcome is unknown (timeout, disconnect).

    Never retry with a new client_id. Reconcile with position_for_client and fills_since.
    """


class Broker(Protocol):
    def account(self) -> AccountState: ...

    def quote(self, symbol: str) -> Quote: ...

    def positions(self) -> tuple[Position, ...]: ...

    def position_for_client(self, client_id: str) -> Position | None: ...

    def fills_since(self, time: datetime) -> tuple[Fill, ...]:
        """Fills at or after a timezone-aware time."""
        ...

    def place_market_order(self, request: OrderRequest) -> Position:
        """Open a position with its stop attached.

        Raises OrderRejected (nothing changed), DuplicateOrder or OrderStatusUnknown.
        The returned position's stop may differ from the request by slippage where the
        broker sets stops relative to the fill; callers verify it after every fill.
        """
        ...

    def modify_stop(self, position_id: str, stop_price: Decimal) -> Position:
        """Move a stop toward the market only. Widening or removing it raises OrderRejected."""
        ...

    def close_position(self, position_id: str) -> Fill: ...
