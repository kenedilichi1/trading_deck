from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.trading.application.ports import Broker, DuplicateOrder, OrderRejected
from desk.trading.domain.order import OrderRequest
from desk.trading.infrastructure.paper_broker import PaperBroker
from tests.factories import T0, quote, usd

D = Decimal
ZERO = D(0)
START = usd(10_000)


def make_broker(
    *, slippage_pips: Decimal = ZERO, commission_per_lot: Decimal = ZERO
) -> PaperBroker:
    broker = PaperBroker(
        account_id="paper-test",
        balance=START,
        slippage_pips=slippage_pips,
        commission_per_lot=commission_per_lot,
    )
    broker.on_quote(quote("1.10000", "1.10010"))
    return broker


def order(side: Side = Side.BUY, client_id: str = "o1", **overrides: object) -> OrderRequest:
    long_levels = {"stop_price": D("1.09500"), "take_profit_price": D("1.11000")}
    short_levels = {"stop_price": D("1.10500"), "take_profit_price": D("1.09000")}
    fields: dict[str, object] = {
        "client_id": client_id,
        "symbol": "EURUSD",
        "side": side,
        "units": 10_000,
        **(long_levels if side is Side.BUY else short_levels),
    }
    return OrderRequest.model_validate(fields | overrides)


def test_satisfies_broker_protocol() -> None:
    broker: Broker = make_broker()
    account = broker.account()
    assert (account.account_id, account.balance) == ("paper-test", START)


def test_buy_fills_at_ask_and_sell_at_bid_plus_slippage() -> None:
    broker = make_broker(slippage_pips=D("0.5"))
    long = broker.place_market_order(order(Side.BUY, "a"))
    short = broker.place_market_order(order(Side.SELL, "b"))
    assert long.entry_price == D("1.10015")
    assert short.entry_price == D("1.09995")


def test_stop_loss_fills_at_market_through_a_gap() -> None:
    broker = make_broker()
    position = broker.place_market_order(order())
    fills = broker.on_quote(quote("1.09400", "1.09410", minutes=60))  # gaps past 1.09500
    assert len(fills) == 1
    fill = fills[0]
    assert (fill.reason, fill.price, fill.side) == ("stop_loss", D("1.09400"), Side.SELL)
    assert fill.realized_pnl == usd("-61.00")  # (1.09400 - 1.10010) * 10,000
    assert (fill.account_id, fill.position_id) == ("paper-test", position.id)
    assert broker.positions() == ()
    assert broker.account().balance == usd("9939.00")


def test_stop_triggers_exactly_at_the_stop_price() -> None:
    broker = make_broker()
    broker.place_market_order(order())
    assert broker.on_quote(quote("1.09500", "1.09510", minutes=1))[0].reason == "stop_loss"


def test_short_stop_triggers_on_ask() -> None:
    broker = make_broker()
    broker.place_market_order(order(Side.SELL))
    assert broker.on_quote(quote("1.10495", "1.10505", minutes=1))[0].reason == "stop_loss"


def test_take_profit_fills_exactly_at_level_long_and_short() -> None:
    broker = make_broker()
    broker.place_market_order(order(Side.BUY, "a"))
    broker.place_market_order(order(Side.SELL, "b"))
    long_tp = broker.on_quote(quote("1.11200", "1.11210", minutes=60))
    assert [(f.reason, f.price) for f in long_tp] == [
        ("take_profit", D("1.11000")),
        ("stop_loss", D("1.11210")),
    ]
    assert long_tp[0].realized_pnl == usd("99.00")

    broker2 = make_broker()
    broker2.place_market_order(order(Side.SELL))
    fill = broker2.on_quote(quote("1.08900", "1.08910", minutes=60))[0]
    assert (fill.reason, fill.price, fill.realized_pnl) == ("take_profit", D("1.09000"), usd(100))


def test_commission_charged_each_side_and_rounded() -> None:
    broker = make_broker(commission_per_lot=D("3.5"))
    position = broker.place_market_order(order(units=13_000))  # 0.13 lot -> 0.455 -> 0.46
    fill = broker.close_position(position.id)
    assert fill.commission == usd("0.46")
    assert broker.account().balance == START + fill.realized_pnl - usd("0.92")


def test_equity_includes_unrealized_pnl() -> None:
    broker = make_broker()
    broker.place_market_order(order())
    broker.on_quote(quote("1.10110", "1.10120", minutes=5))
    account = broker.account()
    assert account.balance == START
    assert account.equity == usd("10010.00")
    assert account.time == T0 + timedelta(minutes=5)


def test_jpy_pnl_is_converted_and_rounded_to_cents() -> None:
    broker = PaperBroker(account_id="paper-test", balance=START)
    broker.on_quote(quote("150.000", "150.010", symbol="USDJPY"))
    broker.place_market_order(
        OrderRequest(
            client_id="j", symbol="USDJPY", side=Side.BUY, units=10_000, stop_price=D("149.000")
        )
    )
    broker.on_quote(quote("151.000", "151.010", symbol="USDJPY", minutes=1))
    fill = broker.close_position(broker.positions()[0].id)
    assert fill.realized_pnl == usd("65.56")  # 9,900 JPY / 151.005
    assert broker.account().balance == usd("10065.56")


def test_order_whose_pnl_cannot_be_valued_is_rejected_up_front() -> None:
    eur_account = PaperBroker(
        account_id="paper-eur", balance=Money(amount=D(10_000), currency="EUR")
    )
    eur_account.on_quote(quote("1.27000", "1.27010", symbol="GBPUSD"))
    with pytest.raises(OrderRejected, match="convert"):
        eur_account.place_market_order(
            OrderRequest(
                client_id="g", symbol="GBPUSD", side=Side.BUY, units=1000, stop_price=D("1.26")
            )
        )
    assert eur_account.positions() == ()


@pytest.mark.parametrize(
    "bad_order",
    [
        order(stop_price=D("1.10100")),  # long stop above bid: would trigger at once
        order(Side.SELL, stop_price=D("1.09900")),  # short stop below ask
        order(take_profit_price=D("1.09000")),  # long target below market
        order(take_profit_price=D("1.10005")),  # long target inside the spread
        order(stop_price=D("1.095001")),  # off the 5-digit grid
        order(units=1500),  # not a multiple of 1000
        order(units=500),  # below minimum
        order(symbol="USDNGN"),  # unknown instrument
        order(symbol="GBPUSD"),  # no quote yet
    ],
)
def test_invalid_orders_are_rejected_without_side_effects(bad_order: OrderRequest) -> None:
    broker = make_broker()
    with pytest.raises(OrderRejected):
        broker.place_market_order(bad_order)
    assert broker.positions() == ()
    assert broker.fills_since(T0) == ()
    assert broker.account().balance == START
    # a rejected client_id is free to retry
    broker.place_market_order(order(client_id=bad_order.client_id))


def test_duplicate_client_id_is_not_a_rejection() -> None:
    broker = make_broker()
    first = broker.place_market_order(order(client_id="same"))
    with pytest.raises(DuplicateOrder) as raised:
        broker.place_market_order(order(client_id="same"))
    assert not isinstance(raised.value, OrderRejected)
    assert raised.value.client_id == "same"
    assert broker.position_for_client("same") == first
    assert broker.position_for_client("other") is None
    assert len(broker.positions()) == 1


def test_stop_can_tighten_but_never_widen_or_vanish() -> None:
    broker = make_broker()
    position = broker.place_market_order(order())
    moved = broker.modify_stop(position.id, D("1.09800"))
    assert moved.stop_price == D("1.09800")
    assert broker.positions() == (moved,)
    for bad_stop in (D("1.09500"), D(0), D(-1), D("1.10200")):  # wider, zero, negative, past bid
        with pytest.raises(OrderRejected):
            broker.modify_stop(position.id, bad_stop)
    assert broker.positions() == (moved,)
    with pytest.raises(OrderRejected):
        broker.modify_stop("nope", D("1.09800"))


def test_modify_take_profit_sets_moves_and_clears_the_target() -> None:
    broker = make_broker()
    position = broker.place_market_order(order(take_profit_price=None))
    set_ = broker.modify_take_profit(position.id, D("1.11000"))
    assert set_.take_profit_price == D("1.11000")
    assert broker.positions() == (set_,)
    moved = broker.modify_take_profit(position.id, D("1.10500"))  # either direction is fine
    assert moved.take_profit_price == D("1.10500")
    cleared = broker.modify_take_profit(position.id, None)
    assert cleared.take_profit_price is None
    assert broker.positions() == (cleared,)


def test_modify_take_profit_rejects_off_grid_unknown_and_through_the_market() -> None:
    broker = make_broker()  # EURUSD 1.10000 / 1.10010
    long = broker.place_market_order(order(Side.BUY, "a", take_profit_price=None))
    short = broker.place_market_order(order(Side.SELL, "b", take_profit_price=None))
    for bad in (D("1.110005"), D(0), D(-1), D("1.10000"), D("1.09000")):
        with pytest.raises(OrderRejected):  # off grid, non-positive, at or below the bid
            broker.modify_take_profit(long.id, bad)
    for bad in (D("1.10010"), D("1.11000")):  # at or above the ask
        with pytest.raises(OrderRejected):
            broker.modify_take_profit(short.id, bad)
    with pytest.raises(OrderRejected):
        broker.modify_take_profit("nope", D("1.11000"))
    assert [p.take_profit_price for p in broker.positions()] == [None, None]


def test_a_take_profit_set_later_fills_at_its_level() -> None:
    broker = make_broker()
    position = broker.place_market_order(order(take_profit_price=None))
    broker.modify_take_profit(position.id, D("1.10500"))
    fills = broker.on_quote(quote("1.10600", "1.10610", minutes=1))
    assert [(f.reason, f.price) for f in fills] == [("take_profit", D("1.10500"))]


def test_quotes_cannot_go_back_in_time() -> None:
    broker = make_broker()
    broker.on_quote(quote("1.1", "1.1001", minutes=10))
    with pytest.raises(ValueError, match="older"):
        broker.on_quote(quote("1.1", "1.1001", minutes=5))


def test_fills_since_filters_by_time_and_needs_aware_time() -> None:
    broker = make_broker()
    position = broker.place_market_order(order())
    broker.on_quote(quote("1.10050", "1.10060", minutes=30))
    broker.close_position(position.id)
    assert [f.reason for f in broker.fills_since(T0)] == ["open", "close"]
    assert [f.reason for f in broker.fills_since(T0 + timedelta(minutes=1))] == ["close"]
    with pytest.raises(ValueError, match="aware"):
        broker.fills_since(datetime(2026, 12, 1))  # noqa: DTZ001


def test_order_status_never_seen_open_closed() -> None:
    broker = make_broker()
    assert broker.order_status("o1") == "never_seen"
    position = broker.place_market_order(order())
    assert broker.order_status("o1") == "open"
    broker.close_position(position.id)
    assert broker.order_status("o1") == "closed"


def test_order_status_after_rejection_and_stop_out() -> None:
    broker = make_broker()
    with pytest.raises(OrderRejected):
        broker.place_market_order(order(stop_price=D("1.10500")))
    assert broker.order_status("o1") == "never_seen"
    broker.place_market_order(order(client_id="o2"))
    broker.on_quote(quote("1.09000", "1.09010", minutes=1))
    assert broker.order_status("o2") == "closed"
