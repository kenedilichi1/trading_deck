"""Offline tests for the cTrader Open API config, host separation, and Broker adapter."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.trading.application.ports import DuplicateOrder, OrderRejected, OrderStatusUnknown
from desk.trading.domain.order import OrderRequest
from desk.trading.infrastructure.ctrader.broker import CTraderBroker
from desk.trading.infrastructure.ctrader.config import (
    CTRADER_DEMO_HOST,
    CTRADER_LIVE_HOST,
    CTRADER_PORT,
    AccountMode,
    AccountModeMismatchError,
    CTraderConfig,
    CTraderConfigError,
    load_ctrader_config,
    resolve_host,
)
from desk.trading.infrastructure.ctrader.transport import (
    RawAccountInfo,
    RawDeal,
    RawOrderRecord,
    RawPosition,
    RawSpotQuote,
    RawSymbolSpec,
    TransportDuplicateError,
    TransportRejectedError,
    TransportTimeoutError,
)

D = Decimal
NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)


class FakeTransport:
    def __init__(self, *, is_live: bool = False) -> None:
        self.is_live = is_live
        self.balance_cents = 1_000_000  # $10,000.00
        self.equity_cents = 1_000_000
        self.currency = "USD"
        self.money_digits = 2
        self.quote = RawSpotQuote(symbol="EURUSD", bid=D("1.10000"), ask=D("1.10010"), time=NOW)
        self.positions_by_id: dict[str, RawPosition] = {}
        self.orders_by_client_id: dict[str, RawOrderRecord] = {}
        self.deals: list[RawDeal] = []
        self.last_order_call: dict[str, object] | None = None
        self.fail_next: Exception | None = None
        self._next_pos = 1

    def account_info(self) -> RawAccountInfo:
        return RawAccountInfo(
            account_id=123456,
            is_live=self.is_live,
            balance_scaled=self.balance_cents,
            equity_scaled=self.equity_cents,
            money_digits=self.money_digits,
            currency=self.currency,
            leverage_in_cents=3000,
        )

    def spot_quote(self, symbol: str) -> RawSpotQuote:
        if symbol != self.quote.symbol:
            raise TransportRejectedError(f"unknown symbol {symbol}")
        return self.quote

    def symbol_spec(self, symbol: str) -> RawSymbolSpec:
        return RawSymbolSpec(
            symbol=symbol,
            symbol_id=1,
            digits=5,
            pip_position=4,
            lot_size_cents=10_000_000,
            min_volume_cents=100_000,
            step_volume_cents=100_000,
        )

    def open_positions(self) -> tuple[RawPosition, ...]:
        return tuple(self.positions_by_id.values())

    def deals_since(self, since: datetime) -> tuple[RawDeal, ...]:
        return tuple(d for d in self.deals if d.time >= since)

    def order_by_client_id(self, client_id: str) -> RawOrderRecord | None:
        return self.orders_by_client_id.get(client_id)

    def place_market_order(
        self,
        *,
        client_id: str,
        symbol: str,
        side: Side,
        volume_cents: int,
        relative_stop_loss: int,
        relative_take_profit: int | None,
    ) -> RawPosition:
        self.last_order_call = {
            "client_id": client_id,
            "symbol": symbol,
            "side": side,
            "volume_cents": volume_cents,
            "relative_stop_loss": relative_stop_loss,
            "relative_take_profit": relative_take_profit,
        }
        if self.fail_next is not None:
            err, self.fail_next = self.fail_next, None
            raise err
        entry = self.quote.ask if side == Side.BUY else self.quote.bid
        rel = D(relative_stop_loss) / D(100_000)
        stop = entry - rel if side == Side.BUY else entry + rel
        tp = None
        if relative_take_profit is not None:
            rel_tp = D(relative_take_profit) / D(100_000)
            tp = entry + rel_tp if side == Side.BUY else entry - rel_tp
        pos_id = f"P{self._next_pos}"
        self._next_pos += 1
        pos = RawPosition(
            position_id=pos_id,
            client_id=client_id,
            symbol=symbol,
            side=side,
            volume_cents=volume_cents,
            entry_price=entry,
            stop_price=stop,
            take_profit_price=tp,
            opened_at=NOW,
        )
        self.positions_by_id[pos_id] = pos
        self.orders_by_client_id[client_id] = RawOrderRecord(
            client_id=client_id, position_id=pos_id, status="open"
        )
        return pos

    def amend_position_sltp(
        self,
        *,
        position_id: str,
        stop_price: Decimal | None,
        take_profit_price: Decimal | None,
    ) -> RawPosition:
        pos = self.positions_by_id[position_id]
        updated = RawPosition(
            position_id=pos.position_id,
            client_id=pos.client_id,
            symbol=pos.symbol,
            side=pos.side,
            volume_cents=pos.volume_cents,
            entry_price=pos.entry_price,
            stop_price=pos.stop_price if stop_price is None else stop_price,
            take_profit_price=take_profit_price,
            opened_at=pos.opened_at,
        )
        self.positions_by_id[position_id] = updated
        return updated

    def close_position(self, position_id: str) -> RawDeal:
        pos = self.positions_by_id.pop(position_id)
        price = self.quote.bid if pos.side == Side.BUY else self.quote.ask
        deal = RawDeal(
            deal_id=f"D{len(self.deals) + 1}",
            position_id=position_id,
            client_id=pos.client_id,
            symbol=pos.symbol,
            side=pos.side,
            volume_cents=pos.volume_cents,
            price=price,
            commission_scaled=0,
            swap_scaled=0,
            gross_profit_scaled=0,
            money_digits=self.money_digits,
            currency=self.currency,
            time=NOW,
        )
        self.deals.append(deal)
        self.orders_by_client_id[pos.client_id] = RawOrderRecord(
            client_id=pos.client_id, position_id=position_id, status="closed"
        )
        return deal


def _config(account_mode: AccountMode = "demo") -> CTraderConfig:
    return CTraderConfig(
        account_mode=account_mode,
        client_id="cid-123",
        client_secret="secret-xyz",
        access_token="access-abc",
        refresh_token="refresh-def",
        account_id=123456,
        redirect_uri="http://127.0.0.1:8765/callback",
    )


# --- config & host separation ------------------------------------------------


def test_resolve_host_separates_demo_and_live() -> None:
    assert resolve_host("demo") == (CTRADER_DEMO_HOST, CTRADER_PORT)
    assert resolve_host("live") == (CTRADER_LIVE_HOST, CTRADER_PORT)
    assert CTRADER_DEMO_HOST != CTRADER_LIVE_HOST


def test_load_ctrader_config_reads_env_and_masks_secrets() -> None:
    env = {
        "CTRADER_CLIENT_ID": "cid-1",
        "CTRADER_CLIENT_SECRET": "super-secret-value",
        "CTRADER_ACCESS_TOKEN": "tok-access-secret",
        "CTRADER_REFRESH_TOKEN": "tok-refresh-secret",
        "CTRADER_ACCOUNT_ID": "998877",
    }
    cfg = load_ctrader_config(env, account_mode="demo")
    assert cfg.host == CTRADER_DEMO_HOST
    assert cfg.port == CTRADER_PORT
    assert cfg.account_id == 998877
    rendered = repr(cfg)
    assert "super-secret-value" not in rendered
    assert "tok-access-secret" not in rendered
    assert "tok-refresh-secret" not in rendered


def test_load_ctrader_config_fails_closed_on_missing_var() -> None:
    with pytest.raises(CTraderConfigError, match="CTRADER_"):
        load_ctrader_config({"CTRADER_CLIENT_ID": "cid"}, account_mode="demo")


def test_broker_refuses_live_account_in_demo_mode() -> None:
    transport = FakeTransport(is_live=True)
    with pytest.raises(AccountModeMismatchError, match="demo"):
        CTraderBroker(config=_config("demo"), transport=transport, now=lambda: NOW)


def test_broker_refuses_demo_account_in_live_mode() -> None:
    transport = FakeTransport(is_live=False)
    with pytest.raises(AccountModeMismatchError, match="live"):
        CTraderBroker(config=_config("live"), transport=transport, now=lambda: NOW)


# --- Broker operations -------------------------------------------------------


def test_account_converts_scaled_balance_to_decimal_money() -> None:
    broker = CTraderBroker(config=_config(), transport=FakeTransport(), now=lambda: NOW)
    acct = broker.account()
    assert acct.account_id == "ctrader-123456"
    assert acct.equity == Money(amount=D("10000.00"), currency="USD")


def test_place_market_order_converts_units_and_relative_stop() -> None:
    transport = FakeTransport()
    broker = CTraderBroker(config=_config(), transport=transport, now=lambda: NOW)
    req = OrderRequest(
        client_id="c-1",
        symbol="EURUSD",
        side=Side.BUY,
        units=10_000,
        stop_price=D("1.09510"),
        take_profit_price=D("1.11010"),
    )
    pos = broker.place_market_order(req)
    assert transport.last_order_call is not None
    # 10,000 units * 100 = 1,000,000 volume cents
    assert transport.last_order_call["volume_cents"] == 1_000_000
    # 1.10010 - 1.09510 = 0.00500 -> 500 in 1/100000 units
    assert transport.last_order_call["relative_stop_loss"] == 500
    assert transport.last_order_call["relative_take_profit"] == 1000
    assert pos.units == 10_000
    assert pos.stop_price == D("1.09510")


def test_place_market_order_refuses_wrong_side_stop() -> None:
    broker = CTraderBroker(config=_config(), transport=FakeTransport(), now=lambda: NOW)
    req = OrderRequest(
        client_id="c-bad",
        symbol="EURUSD",
        side=Side.BUY,
        units=10_000,
        stop_price=D("1.10500"),  # above ask for a long!
        take_profit_price=None,
    )
    with pytest.raises(OrderRejected, match="stop"):
        broker.place_market_order(req)


def test_modify_stop_tighten_only() -> None:
    broker = CTraderBroker(config=_config(), transport=FakeTransport(), now=lambda: NOW)
    pos = broker.place_market_order(
        OrderRequest(
            client_id="c-1",
            symbol="EURUSD",
            side=Side.BUY,
            units=10_000,
            stop_price=D("1.09510"),
            take_profit_price=None,
        )
    )
    with pytest.raises(OrderRejected, match="widen"):
        broker.modify_stop(pos.id, D("1.09400"))

    updated = broker.modify_stop(pos.id, D("1.09800"))
    assert updated.stop_price == D("1.09800")


def test_order_status_and_close_position() -> None:
    broker = CTraderBroker(config=_config(), transport=FakeTransport(), now=lambda: NOW)
    assert broker.order_status("unknown") == "never_seen"

    pos = broker.place_market_order(
        OrderRequest(
            client_id="c-1",
            symbol="EURUSD",
            side=Side.BUY,
            units=10_000,
            stop_price=D("1.09510"),
            take_profit_price=None,
        )
    )
    assert broker.order_status("c-1") == "open"
    assert broker.position_for_client("c-1") is not None

    fill = broker.close_position(pos.id)
    assert fill.position_id == pos.id
    assert broker.order_status("c-1") == "closed"
    assert broker.position_for_client("c-1") is None


@pytest.mark.parametrize(
    ("transport_err", "expected_err"),
    [
        (TransportRejectedError("bad volume"), OrderRejected),
        (TransportDuplicateError("dup"), DuplicateOrder),
        (TransportTimeoutError("timeout"), OrderStatusUnknown),
    ],
)
def test_error_mapping(transport_err: Exception, expected_err: type[Exception]) -> None:
    transport = FakeTransport()
    transport.fail_next = transport_err
    broker = CTraderBroker(config=_config(), transport=transport, now=lambda: NOW)
    req = OrderRequest(
        client_id="c-err",
        symbol="EURUSD",
        side=Side.BUY,
        units=10_000,
        stop_price=D("1.09510"),
        take_profit_price=None,
    )
    with pytest.raises(expected_err):
        broker.place_market_order(req)


# --- Audit fixes (risk-officer & reviewer) -----------------------------------


def test_account_reports_unrealised_equity_distinct_from_balance() -> None:
    transport = FakeTransport()
    transport.balance_cents = 1_000_000
    transport.equity_cents = 960_000  # -$400 unrealised loss
    broker = CTraderBroker(config=_config(), transport=transport, now=lambda: NOW)
    acct = broker.account()
    assert acct.balance == Money(amount=D("10000.00"), currency="USD")
    assert acct.equity == Money(amount=D("9600.00"), currency="USD")


def test_missing_stop_from_broker_returns_unprotected_position_instead_of_crashing() -> None:
    transport = FakeTransport()
    transport.positions_by_id["P1"] = RawPosition(
        position_id="P1",
        client_id="c-no-stop",
        symbol="EURUSD",
        side=Side.BUY,
        volume_cents=1_000_000,
        entry_price=D("1.10010"),
        stop_price=None,
        take_profit_price=None,
        opened_at=NOW,
    )
    broker = CTraderBroker(config=_config(), transport=transport, now=lambda: NOW)
    pos = broker.position_for_client("c-no-stop")
    assert pos is not None
    assert pos.stop_price is None


def test_modify_stop_rejects_zero_negative_and_nan_on_sell() -> None:
    broker = CTraderBroker(config=_config(), transport=FakeTransport(), now=lambda: NOW)
    pos = broker.place_market_order(
        OrderRequest(
            client_id="c-sell",
            symbol="EURUSD",
            side=Side.SELL,
            units=10_000,
            stop_price=D("1.10500"),
            take_profit_price=None,
        )
    )
    for bad in (D("0"), D("-1.0"), D("NaN"), D("Infinity")):
        with pytest.raises(OrderRejected, match="valid stop"):
            broker.modify_stop(pos.id, bad)


def test_relative_stop_distance_rounds_toward_entry() -> None:
    transport = FakeTransport()
    broker = CTraderBroker(config=_config(), transport=transport, now=lambda: NOW)
    # ask = 1.10010, stop = 1.095094 -> diff = 0.005006 -> 500.6 -> must floor to 500, not 501
    broker.place_market_order(
        OrderRequest(
            client_id="c-round",
            symbol="EURUSD",
            side=Side.BUY,
            units=10_000,
            stop_price=D("1.095094"),
            take_profit_price=None,
        )
    )
    assert transport.last_order_call is not None
    assert transport.last_order_call["relative_stop_loss"] == 500


def test_place_market_order_rejects_volume_below_min_or_off_step() -> None:
    broker = CTraderBroker(config=_config(), transport=FakeTransport(), now=lambda: NOW)
    # min_volume_cents is 100_000 (1,000 units), step is 100_000 (1,000 units)
    too_small = OrderRequest(
        client_id="c-small",
        symbol="EURUSD",
        side=Side.BUY,
        units=500,
        stop_price=D("1.09510"),
        take_profit_price=None,
    )
    with pytest.raises(OrderRejected, match="minimum"):
        broker.place_market_order(too_small)

    off_step = OrderRequest(
        client_id="c-step",
        symbol="EURUSD",
        side=Side.BUY,
        units=1_500,
        stop_price=D("1.09510"),
        take_profit_price=None,
    )
    with pytest.raises(OrderRejected, match="step"):
        broker.place_market_order(off_step)


def test_modify_stop_and_close_map_transport_timeout_to_order_status_unknown() -> None:
    transport = FakeTransport()
    broker = CTraderBroker(config=_config(), transport=transport, now=lambda: NOW)
    pos = broker.place_market_order(
        OrderRequest(
            client_id="c-1",
            symbol="EURUSD",
            side=Side.BUY,
            units=10_000,
            stop_price=D("1.09510"),
            take_profit_price=None,
        )
    )

    orig_amend = transport.amend_position_sltp

    def timeout_amend(**_: object) -> RawPosition:
        raise TransportTimeoutError("amend timeout")

    transport.amend_position_sltp = timeout_amend  # type: ignore[method-assign]
    with pytest.raises(OrderStatusUnknown, match="amend timeout"):
        broker.modify_stop(pos.id, D("1.09800"))
    with pytest.raises(OrderStatusUnknown, match="amend timeout"):
        broker.modify_take_profit(pos.id, D("1.11000"))
    transport.amend_position_sltp = orig_amend  # type: ignore[method-assign]

    def timeout_close(position_id: str) -> RawDeal:
        raise TransportTimeoutError("close timeout")

    transport.close_position = timeout_close  # type: ignore[method-assign]
    with pytest.raises(OrderStatusUnknown, match="close timeout"):
        broker.close_position(pos.id)


def test_symbol_spec_timeout_and_invalid_step_reject_before_sending() -> None:
    transport = FakeTransport()
    broker = CTraderBroker(config=_config(), transport=transport, now=lambda: NOW)
    req = OrderRequest(
        client_id="c-spec",
        symbol="EURUSD",
        side=Side.BUY,
        units=10_000,
        stop_price=D("1.09510"),
        take_profit_price=None,
    )

    def timeout_spec(symbol: str) -> RawSymbolSpec:
        raise TransportTimeoutError("spec timeout")

    transport.symbol_spec = timeout_spec  # type: ignore[method-assign]
    with pytest.raises(OrderRejected, match="symbol_spec unavailable"):
        broker.place_market_order(req)

    def bad_step_spec(symbol: str) -> RawSymbolSpec:
        return RawSymbolSpec(
            symbol=symbol,
            symbol_id=1,
            digits=5,
            pip_position=4,
            lot_size_cents=10_000_000,
            min_volume_cents=100_000,
            step_volume_cents=0,
        )

    transport.symbol_spec = bad_step_spec  # type: ignore[method-assign]
    with pytest.raises(OrderRejected, match="step_volume_cents"):
        broker.place_market_order(req)
