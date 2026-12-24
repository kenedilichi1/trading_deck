"""Transport protocol and raw records isolating cTrader wire calls from broker logic."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal, Protocol

from desk.shared.domain.primitives import Side


class TransportRejectedError(Exception):
    """Broker rejected the request; nothing was changed."""


class TransportDuplicateError(Exception):
    """Broker reported a duplicate client order id."""


class TransportTimeoutError(Exception):
    """Request outcome unknown due to timeout or disconnect."""


@dataclass(frozen=True)
class RawAccountInfo:
    account_id: int
    is_live: bool
    balance_scaled: int
    equity_scaled: int
    money_digits: int
    currency: str
    leverage_in_cents: int


@dataclass(frozen=True)
class RawSpotQuote:
    symbol: str
    bid: Decimal
    ask: Decimal
    time: datetime


@dataclass(frozen=True)
class RawSymbolSpec:
    symbol: str
    symbol_id: int
    digits: int
    pip_position: int
    lot_size_cents: int
    min_volume_cents: int
    step_volume_cents: int


@dataclass(frozen=True)
class RawPosition:
    position_id: str
    client_id: str
    symbol: str
    side: Side
    volume_cents: int
    entry_price: Decimal
    stop_price: Decimal | None
    take_profit_price: Decimal | None
    opened_at: datetime


@dataclass(frozen=True)
class RawDeal:
    deal_id: str
    position_id: str
    client_id: str
    symbol: str
    side: Side
    volume_cents: int
    price: Decimal
    commission_scaled: int
    swap_scaled: int
    gross_profit_scaled: int
    money_digits: int
    currency: str
    time: datetime
    is_close: bool = False


@dataclass(frozen=True)
class RawOrderRecord:
    client_id: str
    position_id: str | None
    status: Literal["open", "closed"]


class CTraderTransport(Protocol):
    def account_info(self) -> RawAccountInfo: ...

    def spot_quote(self, symbol: str) -> RawSpotQuote: ...

    def symbol_spec(self, symbol: str) -> RawSymbolSpec: ...

    def open_positions(self) -> tuple[RawPosition, ...]: ...

    def deals_since(self, since: datetime) -> tuple[RawDeal, ...]: ...

    def order_by_client_id(self, client_id: str) -> RawOrderRecord | None: ...

    def place_market_order(
        self,
        *,
        client_id: str,
        symbol: str,
        side: Side,
        volume_cents: int,
        relative_stop_loss: int,
        relative_take_profit: int | None,
    ) -> RawPosition: ...

    def amend_position_sltp(
        self,
        *,
        position_id: str,
        stop_price: Decimal | None,
        take_profit_price: Decimal | None,
    ) -> RawPosition: ...

    def close_position(self, position_id: str) -> RawDeal: ...
