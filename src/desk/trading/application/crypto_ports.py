"""Exchange-agnostic crypto broker port and shared pure records (application layer).

Pure data records and `CryptoBrokerPort` live here so `desk.operations.application`
depends only on `desk.trading.application`, never on `desk.trading.infrastructure`.
"""

from decimal import Decimal
from typing import Final, Literal, Protocol, Self

from pydantic import Field, model_validator

from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS
from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record

_MAX_CLIENT_ORDER_ID_LEN: Final = 36

CryptoAccountMode = Literal["testnet", "live"]
CryptoCategory = Literal["linear", "spot"]


class CryptoUnprotectedPositionError(RuntimeError):
    """Raised when an order filled without a stop-loss and rollback close failed."""


class CryptoOrderOutcomeUnknownError(RuntimeError):
    """Raised when an entry order's fate is unknown (timeout, transport error, 5xx, garbled
    reply): it may have filled. Callers must check the exchange and fail closed."""


class CryptoApiPermissions(Record):
    read_only: bool
    has_contract_trade: bool
    has_spot_trade: bool
    has_withdrawal_or_transfer: bool
    raw_permissions: dict[str, list[str]]


class CryptoAccountSnapshot(Record):
    currency: str = "USDT"
    total: Decimal = Field(allow_inf_nan=False)
    available: Decimal = Field(allow_inf_nan=False)
    unrealised_pnl: Decimal = Field(allow_inf_nan=False)
    equity: Decimal = Field(allow_inf_nan=False)
    position_margin: Decimal = Field(default=Decimal(0), allow_inf_nan=False)
    order_margin: Decimal = Field(default=Decimal(0), allow_inf_nan=False)
    in_dual_mode: bool = False


class CryptoOrderRequest(Record):
    client_order_id: str
    symbol: str
    side: Side
    qty: Decimal = Field(gt=0, allow_inf_nan=False)
    entry_price_hint: Decimal = Field(gt=0, allow_inf_nan=False)
    stop_loss: Decimal = Field(gt=0, allow_inf_nan=False)
    take_profit: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _validate_order(self) -> Self:
        if not self.client_order_id.strip():
            raise ValueError("client_order_id must not be empty or whitespace")
        if len(self.client_order_id) > _MAX_CLIENT_ORDER_ID_LEN:
            raise ValueError(f"client_order_id exceeds max length {_MAX_CLIENT_ORDER_ID_LEN}")

        instrument = CRYPTO_INSTRUMENTS.get(self.symbol)
        if instrument is None:
            raise ValueError(f"unknown crypto instrument {self.symbol!r}")

        if not instrument.is_valid_qty(self.qty):
            raise ValueError(
                f"invalid qty {self.qty} for {self.symbol} "
                f"(min_qty={instrument.min_qty}, qty_step={instrument.qty_step})"
            )

        if self.side.sign * (self.entry_price_hint - self.stop_loss) <= 0:
            raise ValueError(
                f"stop_loss {self.stop_loss} is on the wrong side of "
                f"entry_price_hint {self.entry_price_hint} for {self.side.value}"
            )

        if (
            self.take_profit is not None
            and self.side.sign * (self.take_profit - self.entry_price_hint) <= 0
        ):
            raise ValueError(
                f"take_profit {self.take_profit} is on the wrong side of "
                f"entry_price_hint {self.entry_price_hint} for {self.side.value}"
            )

        return self


class CryptoOrderResult(Record):
    order_id: str
    client_order_id: str
    symbol: str
    side: Side
    qty: Decimal
    stop_loss: Decimal
    dry_run: bool = False


class CryptoOpenPosition(Record):
    symbol: str
    side: Side
    qty: Decimal
    avg_price: Decimal
    stop_loss: Decimal | None
    unrealised_pnl: Decimal


class EmergencyCloseReport(Record):
    cancelled_orders: bool
    closed_positions: tuple[str, ...]
    errors: tuple[str, ...]


class CryptoBrokerPort(Protocol):
    @property
    def account_mode(self) -> CryptoAccountMode: ...

    def is_kill_switch_engaged(self) -> bool: ...

    def open_positions(
        self,
        category: CryptoCategory = "linear",
    ) -> tuple[CryptoOpenPosition, ...]: ...

    def place_market_order(
        self,
        request: CryptoOrderRequest,
        *,
        category: CryptoCategory | None = None,
    ) -> CryptoOrderResult: ...

    def emergency_cancel_and_close_all(
        self,
        category: CryptoCategory = "linear",
    ) -> EmergencyCloseReport: ...
