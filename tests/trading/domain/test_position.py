from decimal import Decimal

import pytest
from pydantic import ValidationError

from desk.shared.domain.primitives import Side
from desk.trading.domain.position import Position, StopWouldWiden
from tests.factories import T0

D = Decimal


def position(side: Side = Side.BUY) -> Position:
    stop = D("1.09500") if side is Side.BUY else D("1.10500")
    return Position(
        id="P1",
        client_id="o1",
        symbol="EURUSD",
        side=side,
        units=10_000,
        entry_price=D("1.10000"),
        stop_price=stop,
        take_profit_price=None,
        opened_at=T0,
    )


def test_long_stop_can_tighten_and_stay() -> None:
    assert position().with_stop(D("1.09800")).stop_price == D("1.09800")
    assert position().with_stop(D("1.09500")).stop_price == D("1.09500")


def test_short_stop_can_tighten() -> None:
    assert position(Side.SELL).with_stop(D("1.10200")).stop_price == D("1.10200")


@pytest.mark.parametrize(("side", "stop"), [(Side.BUY, "1.09000"), (Side.SELL, "1.11000")])
def test_stop_can_never_widen(side: Side, stop: str) -> None:
    with pytest.raises(StopWouldWiden):
        position(side).with_stop(D(stop))


@pytest.mark.parametrize("stop", ["0", "-1", "NaN"])
def test_stop_can_never_be_removed(stop: str) -> None:
    with pytest.raises((ValidationError, StopWouldWiden)):
        position().with_stop(D(stop))
