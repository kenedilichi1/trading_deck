"""cTrader Open API adapter implementing the trading.application.ports.Broker protocol.

All money and volume conversions use Decimal or integer arithmetic (never float).
Demo/live account mode is verified at construction and cannot be bypassed.
"""

from collections.abc import Callable
from datetime import datetime
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from typing import Any

from desk.market_data.domain.quote import Quote
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.trading.application.ports import (
    DuplicateOrder,
    OrderRejected,
    OrderStatus,
    OrderStatusUnknown,
)
from desk.trading.domain.account import AccountState
from desk.trading.domain.fill import Fill
from desk.trading.domain.order import OrderRequest
from desk.trading.domain.position import Position
from desk.trading.infrastructure.ctrader.config import AccountModeMismatchError, CTraderConfig
from desk.trading.infrastructure.ctrader.transport import (
    CTraderTransport,
    RawDeal,
    RawPosition,
    TransportDuplicateError,
    TransportRejectedError,
    TransportTimeoutError,
)

RELATIVE_SL_SCALE = Decimal(100_000)
VOLUME_CENTS_PER_UNIT = 100


def _scaled_to_money(value_scaled: int, money_digits: int, currency: str) -> Money:
    scale = Decimal(10) ** money_digits
    return Money(amount=Decimal(value_scaled) / scale, currency=currency)


def _units_to_volume_cents(units: int) -> int:
    return units * VOLUME_CENTS_PER_UNIT


def _volume_cents_to_units(volume_cents: int) -> int:
    return volume_cents // VOLUME_CENTS_PER_UNIT


def _to_relative_distance(entry_ref: Decimal, target: Decimal, *, side: Side, is_stop: bool) -> int:
    diff = (entry_ref - target) if (is_stop == (side == Side.BUY)) else (target - entry_ref)
    if diff <= 0:
        kind = "stop" if is_stop else "take-profit"
        raise OrderRejected(f"{kind} {target} is on the wrong side of {entry_ref} for {side.value}")
    rounding = ROUND_FLOOR if is_stop else ROUND_HALF_UP
    return int((diff * RELATIVE_SL_SCALE).to_integral_value(rounding=rounding))


class CTraderBroker:
    """Broker port implementation backed by a CTraderTransport."""

    def __init__(
        self,
        *,
        config: CTraderConfig,
        transport: CTraderTransport,
        now: Callable[[], datetime],
    ) -> None:
        self._config = config
        self._transport = transport
        self._now = now
        self._verify_account_mode()

    def _verify_account_mode(self) -> None:
        info = self._transport.account_info()
        want_live = self._config.account_mode == "live"
        if info.is_live != want_live:
            actual = "live" if info.is_live else "demo"
            raise AccountModeMismatchError(
                f"account_mode is {self._config.account_mode!r} but broker account "
                f"{info.account_id} is {actual!r}"
            )

    @property
    def account_id(self) -> str:
        return f"ctrader-{self._config.account_id}"

    def account(self) -> AccountState:
        info = self._transport.account_info()
        want_live = self._config.account_mode == "live"
        if info.is_live != want_live:
            raise AccountModeMismatchError(
                f"account_mode is {self._config.account_mode!r} but account {info.account_id} "
                f"changed live flag to {info.is_live}"
            )
        balance = _scaled_to_money(info.balance_scaled, info.money_digits, info.currency)
        equity = _scaled_to_money(info.equity_scaled, info.money_digits, info.currency)
        return AccountState(
            account_id=self.account_id,
            balance=balance,
            equity=equity,
            time=self._now(),
        )

    def quote(self, symbol: str) -> Quote:
        try:
            q = self._transport.spot_quote(symbol)
        except TransportRejectedError as e:
            raise OrderRejected(str(e)) from e
        return Quote(symbol=q.symbol, bid=q.bid, ask=q.ask, time=q.time)

    def positions(self) -> tuple[Position, ...]:
        return tuple(self._to_position(p) for p in self._transport.open_positions())

    def position_for_client(self, client_id: str) -> Position | None:
        for pos in self._transport.open_positions():
            if pos.client_id == client_id:
                return self._to_position(pos)
        return None

    def order_status(self, client_id: str) -> OrderStatus:
        record = self._transport.order_by_client_id(client_id)
        if record is None:
            return "never_seen"
        return record.status

    def fills_since(self, time: datetime) -> tuple[Fill, ...]:
        return tuple(self._to_fill(d) for d in self._transport.deals_since(time))

    def place_market_order(self, request: OrderRequest) -> Position:
        if (
            request.stop_price is None
            or not request.stop_price.is_finite()
            or request.stop_price <= 0
        ):
            raise OrderRejected("every order must have a valid stop-loss")
        quote = self.quote(request.symbol)
        entry_ref = quote.ask if request.side == Side.BUY else quote.bid
        rel_sl = _to_relative_distance(
            entry_ref, request.stop_price, side=request.side, is_stop=True
        )
        rel_tp: int | None = None
        if request.take_profit_price is not None:
            rel_tp = _to_relative_distance(
                entry_ref, request.take_profit_price, side=request.side, is_stop=False
            )
        volume_cents = _units_to_volume_cents(request.units)
        try:
            spec = self._transport.symbol_spec(request.symbol)
        except (TransportRejectedError, TransportTimeoutError) as e:
            raise OrderRejected(f"symbol_spec unavailable for {request.symbol}: {e}") from e
        if spec.step_volume_cents <= 0:
            raise OrderRejected(
                f"invalid step_volume_cents {spec.step_volume_cents} for {request.symbol}"
            )
        if volume_cents < spec.min_volume_cents:
            raise OrderRejected(
                f"volume {volume_cents} cents is below minimum {spec.min_volume_cents} for "
                f"{request.symbol}"
            )
        if volume_cents % spec.step_volume_cents != 0:
            raise OrderRejected(
                f"volume {volume_cents} cents does not align with step {spec.step_volume_cents} "
                f"for {request.symbol}"
            )
        try:
            raw = self._transport.place_market_order(
                client_id=request.client_id,
                symbol=request.symbol,
                side=request.side,
                volume_cents=volume_cents,
                relative_stop_loss=rel_sl,
                relative_take_profit=rel_tp,
            )
        except TransportRejectedError as e:
            raise OrderRejected(str(e)) from e
        except TransportDuplicateError as e:
            raise DuplicateOrder(request.client_id) from e
        except TransportTimeoutError as e:
            raise OrderStatusUnknown(str(e)) from e
        return self._to_position(raw)

    def modify_stop(self, position_id: str, stop_price: Decimal) -> Position:
        if not stop_price.is_finite() or stop_price <= 0:
            raise OrderRejected(f"stop must be a valid stop price (> 0, finite): {stop_price}")
        current = self._find_position(position_id)
        if (
            current.stop_price is not None
            and current.stop_price.is_finite()
            and current.stop_price > 0
            and current.side.sign * (stop_price - current.stop_price) <= 0
        ):
            raise OrderRejected(
                f"cannot widen stop for {position_id}: {stop_price} vs {current.stop_price}"
            )
        try:
            raw = self._transport.amend_position_sltp(
                position_id=position_id,
                stop_price=stop_price,
                take_profit_price=current.take_profit_price,
            )
        except TransportRejectedError as e:
            raise OrderRejected(str(e)) from e
        except TransportTimeoutError as e:
            raise OrderStatusUnknown(str(e)) from e
        return self._to_position(raw)

    def modify_take_profit(self, position_id: str, price: Decimal | None) -> Position:
        current = self._find_position(position_id)
        try:
            raw = self._transport.amend_position_sltp(
                position_id=position_id,
                stop_price=current.stop_price,
                take_profit_price=price,
            )
        except TransportRejectedError as e:
            raise OrderRejected(str(e)) from e
        except TransportTimeoutError as e:
            raise OrderStatusUnknown(str(e)) from e
        return self._to_position(raw)

    def close_position(self, position_id: str) -> Fill:
        try:
            deal = self._transport.close_position(position_id)
        except TransportRejectedError as e:
            raise OrderRejected(str(e)) from e
        except TransportTimeoutError as e:
            raise OrderStatusUnknown(str(e)) from e
        return self._to_fill(deal)

    def _find_position(self, position_id: str) -> RawPosition:
        for pos in self._transport.open_positions():
            if pos.position_id == position_id:
                return pos
        raise OrderRejected(f"unknown position {position_id}")

    def _to_position(self, raw: RawPosition) -> Position:
        units = _volume_cents_to_units(raw.volume_cents)
        if raw.stop_price is None or not raw.stop_price.is_finite() or raw.stop_price <= 0:
            fields: dict[str, Any] = {
                "id": raw.position_id,
                "client_id": raw.client_id,
                "symbol": raw.symbol,
                "side": raw.side,
                "units": units,
                "entry_price": raw.entry_price,
                "stop_price": raw.stop_price,
                "take_profit_price": raw.take_profit_price,
                "opened_at": raw.opened_at,
            }
            return Position.model_construct(**fields)
        return Position(
            id=raw.position_id,
            client_id=raw.client_id,
            symbol=raw.symbol,
            side=raw.side,
            units=units,
            entry_price=raw.entry_price,
            stop_price=raw.stop_price,
            take_profit_price=raw.take_profit_price,
            opened_at=raw.opened_at,
        )

    def _to_fill(self, deal: RawDeal) -> Fill:
        commission = _scaled_to_money(abs(deal.commission_scaled), deal.money_digits, deal.currency)
        realized = _scaled_to_money(
            deal.gross_profit_scaled + deal.swap_scaled,
            deal.money_digits,
            deal.currency,
        )
        return Fill(
            id=deal.deal_id,
            account_id=self.account_id,
            position_id=deal.position_id,
            client_id=deal.client_id,
            symbol=deal.symbol,
            side=deal.side,
            units=_volume_cents_to_units(deal.volume_cents),
            price=deal.price,
            time=deal.time,
            reason="close",
            commission=commission,
            realized_pnl=realized,
        )
