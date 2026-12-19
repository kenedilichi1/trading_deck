"""A simulated broker driven by quotes, for replays and dry runs.

Deterministic: time comes only from the quotes fed in, ids are sequential within the
account, so each run needs its own account_id. Fills are deliberately unflattering:
market orders and stops fill at the current quote plus slippage (a gap through a stop
fills beyond it), take-profits fill exactly at their level. P&L and commission are
rounded to cents when they hit the balance.
Not modelled yet: margin and stop-out, swap/financing, partial fills.
"""

from datetime import datetime
from decimal import Decimal
from typing import Final

from pydantic import ValidationError

from desk.market_data.domain.instrument import Instrument, get_instrument
from desk.market_data.domain.quote import Quote
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.trading.application.ports import DuplicateOrder, OrderRejected, OrderStatus
from desk.trading.domain.account import AccountState
from desk.trading.domain.fill import Fill, FillReason
from desk.trading.domain.order import OrderRequest
from desk.trading.domain.position import Position, StopWouldWiden

UNITS_PER_LOT: Final = 100_000


class ConversionUnavailable(LookupError):
    pass


class PaperBroker:
    def __init__(
        self,
        *,
        account_id: str,
        balance: Money,
        slippage_pips: Decimal = Decimal(0),
        commission_per_lot: Decimal = Decimal(0),
    ) -> None:
        """commission_per_lot is charged per side, in account currency, per 100k units."""
        if balance.amount <= 0:
            raise ValueError("starting balance must be positive")
        if slippage_pips < 0 or commission_per_lot < 0:
            raise ValueError("slippage and commission cannot be negative")
        self._account_id = account_id
        self._balance = balance
        self._slippage_pips = slippage_pips
        self._commission_per_lot = commission_per_lot
        self._quotes: dict[str, Quote] = {}
        self._positions: dict[str, Position] = {}
        self._fills: list[Fill] = []
        self._accepted: dict[str, str] = {}  # client_id -> position id
        self._now: datetime | None = None
        self._next_id = 1

    @property
    def _currency(self) -> str:
        return self._balance.currency

    # --- market data -------------------------------------------------------

    def on_quote(self, quote: Quote) -> tuple[Fill, ...]:
        """Advance the market. Returns any stop-loss or take-profit fills it caused."""
        get_instrument(quote.symbol)
        if self._now is not None and quote.time < self._now:
            raise ValueError(f"quote at {quote.time} is older than broker time {self._now}")
        self._quotes[quote.symbol] = quote
        self._now = quote.time

        fills = []
        for position in list(self._positions.values()):
            if position.symbol != quote.symbol:
                continue
            exit_price = quote.bid if position.side is Side.BUY else quote.ask
            sign = position.side.sign
            if sign * (exit_price - position.stop_price) <= 0:
                fills.append(self._close(position, "stop_loss"))
            elif (
                position.take_profit_price is not None
                and sign * (exit_price - position.take_profit_price) >= 0
            ):
                fills.append(self._close(position, "take_profit"))
        return tuple(fills)

    def quote(self, symbol: str) -> Quote:
        try:
            return self._quotes[symbol]
        except KeyError:
            raise OrderRejected(f"no quote for {symbol}") from None

    # --- account -----------------------------------------------------------

    def account(self) -> AccountState:
        unrealized = sum(
            (self._unrealized(p) for p in self._positions.values()), Money.zero(self._currency)
        )
        return AccountState(
            account_id=self._account_id,
            balance=self._balance,
            equity=self._balance + unrealized,
            time=self._now,
        )

    def positions(self) -> tuple[Position, ...]:
        return tuple(self._positions.values())

    def position_for_client(self, client_id: str) -> Position | None:
        position_id = self._accepted.get(client_id)
        return None if position_id is None else self._positions.get(position_id)

    def order_status(self, client_id: str) -> OrderStatus:
        position_id = self._accepted.get(client_id)
        if position_id is None:
            return "never_seen"
        return "open" if position_id in self._positions else "closed"

    def fills_since(self, time: datetime) -> tuple[Fill, ...]:
        if time.tzinfo is None:
            raise ValueError("fills_since needs a timezone-aware time")
        return tuple(f for f in self._fills if f.time >= time)

    # --- orders ------------------------------------------------------------

    def place_market_order(self, request: OrderRequest) -> Position:
        if request.client_id in self._accepted:
            raise DuplicateOrder(request.client_id)
        instrument = self._instrument(request.symbol)
        if not instrument.is_valid_units(request.units):
            raise OrderRejected(
                f"{request.units} units: need >= {instrument.min_units}, "
                f"in steps of {instrument.unit_step}"
            )
        quote = self.quote(request.symbol)
        price = self._market_price(instrument, quote, request.side)
        self._check_levels(instrument, quote, request.side, request.stop_price)
        tp = request.take_profit_price
        if tp is not None:
            if not instrument.is_on_grid(tp):
                raise OrderRejected(f"take profit {tp} is not on the {instrument.tick} grid")
            if request.side.sign * (tp - price) <= 0:
                raise OrderRejected(f"take profit {tp} is not beyond the fill price {price}")
        try:
            self._rate_to_account(instrument.quote)
        except ConversionUnavailable as e:
            raise OrderRejected(str(e)) from None

        assert self._now is not None  # a quote exists, so time is set
        position = Position(
            id=self._new_id("P"),
            client_id=request.client_id,
            symbol=request.symbol,
            side=request.side,
            units=request.units,
            entry_price=price,
            stop_price=request.stop_price,
            take_profit_price=tp,
            opened_at=self._now,
        )
        self._accepted[request.client_id] = position.id
        self._positions[position.id] = position
        self._record_fill(position, request.side, price, "open", Money.zero(self._currency))
        return position

    def modify_stop(self, position_id: str, stop_price: Decimal) -> Position:
        position = self._position(position_id)
        try:
            moved = position.with_stop(stop_price)
        except (ValidationError, StopWouldWiden) as e:
            raise OrderRejected(f"invalid stop {stop_price}: {e}") from None
        instrument = self._instrument(position.symbol)
        self._check_levels(instrument, self.quote(position.symbol), position.side, stop_price)
        self._positions[position_id] = moved
        return moved

    def modify_take_profit(self, position_id: str, price: Decimal | None) -> Position:
        position = self._position(position_id)
        if price is not None:
            instrument = self._instrument(position.symbol)
            if price <= 0 or not instrument.is_on_grid(price):
                raise OrderRejected(f"take profit {price} is not a positive price on the grid")
            quote = self.quote(position.symbol)
            exit_price = quote.bid if position.side is Side.BUY else quote.ask
            if position.side.sign * (exit_price - price) >= 0:
                raise OrderRejected(f"take profit {price} is already through the market")
        moved = position.model_copy(update={"take_profit_price": price})
        self._positions[position_id] = moved
        return moved

    def close_position(self, position_id: str) -> Fill:
        return self._close(self._position(position_id), "close")

    # --- internals ---------------------------------------------------------

    def _close(self, position: Position, reason: FillReason) -> Fill:
        instrument = self._instrument(position.symbol)
        quote = self._quotes[position.symbol]
        exit_side = Side.SELL if position.side is Side.BUY else Side.BUY
        if reason == "take_profit":
            assert position.take_profit_price is not None
            price = position.take_profit_price
        else:
            price = self._market_price(instrument, quote, exit_side)
        pnl = self._pnl(position, instrument, price)
        del self._positions[position.id]
        return self._record_fill(position, exit_side, price, reason, pnl)

    def _record_fill(
        self, position: Position, side: Side, price: Decimal, reason: FillReason, pnl: Money
    ) -> Fill:
        assert self._now is not None
        commission = Money(
            amount=self._commission_per_lot * position.units / UNITS_PER_LOT,
            currency=self._currency,
        ).rounded()
        fill = Fill(
            id=self._new_id("F"),
            account_id=self._account_id,
            position_id=position.id,
            client_id=position.client_id,
            symbol=position.symbol,
            side=side,
            units=position.units,
            price=price,
            time=self._now,
            reason=reason,
            commission=commission,
            realized_pnl=pnl.rounded(),
        )
        self._balance = self._balance + fill.realized_pnl - commission
        self._fills.append(fill)
        return fill

    def _check_levels(
        self, instrument: Instrument, quote: Quote, side: Side, stop: Decimal
    ) -> None:
        """A stop must be on the price grid and must not trigger on the current quote."""
        if not instrument.is_on_grid(stop):
            raise OrderRejected(f"stop {stop} is not on the {instrument.tick} grid")
        exit_price = quote.bid if side is Side.BUY else quote.ask
        if side.sign * (exit_price - stop) <= 0:
            raise OrderRejected(f"stop {stop} is not on the losing side of {exit_price}")

    def _market_price(self, instrument: Instrument, quote: Quote, side: Side) -> Decimal:
        slippage = self._slippage_pips * instrument.pip_size
        return quote.ask + slippage if side is Side.BUY else quote.bid - slippage

    def _unrealized(self, position: Position) -> Money:
        instrument = self._instrument(position.symbol)
        quote = self._quotes[position.symbol]
        exit_price = quote.bid if position.side is Side.BUY else quote.ask
        return self._pnl(position, instrument, exit_price)

    def _pnl(self, position: Position, instrument: Instrument, exit_price: Decimal) -> Money:
        in_quote = Money(
            amount=position.side.sign * (exit_price - position.entry_price) * position.units,
            currency=instrument.quote,
        )
        return in_quote.converted(self._currency, rate=self._rate_to_account(instrument.quote))

    def _rate_to_account(self, currency: str) -> Decimal:
        """Units of account currency per unit of `currency`, from the latest quotes."""
        if currency == self._currency:
            return Decimal(1)
        if (direct := self._quotes.get(currency + self._currency)) is not None:
            return direct.mid
        if (inverse := self._quotes.get(self._currency + currency)) is not None:
            return 1 / inverse.mid
        raise ConversionUnavailable(f"no quote to convert {currency} into {self._currency}")

    def _instrument(self, symbol: str) -> Instrument:
        try:
            return get_instrument(symbol)
        except KeyError as e:
            raise OrderRejected(str(e)) from None

    def _position(self, position_id: str) -> Position:
        try:
            return self._positions[position_id]
        except KeyError:
            raise OrderRejected(f"no open position {position_id!r}") from None

    def _new_id(self, prefix: str) -> str:
        value = f"{prefix}{self._next_id}"
        self._next_id += 1
        return value
