from decimal import Decimal

import pytest
from pydantic import ValidationError

from desk.shared.domain.primitives import Side
from desk.trading.domain.order import OrderRequest
from tests.factories import signal


def test_valid_long_and_short_signals() -> None:
    signal()
    signal(
        side=Side.SELL,
        stop_price=Decimal("1.10500"),
        take_profit_price=Decimal("1.09000"),
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"stop_price": Decimal("1.10500")},  # long stop above price
        {"stop_price": Decimal("1.10000")},  # stop at price
        {"take_profit_price": Decimal("1.09000")},  # long target below price
        {"side": Side.SELL},  # short with a long's levels
    ],
)
def test_signal_levels_on_wrong_side_are_rejected(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        signal(**overrides)


def test_order_without_stop_is_rejected() -> None:
    with pytest.raises(ValidationError):
        OrderRequest.model_validate(
            {"client_id": "o1", "symbol": "EURUSD", "side": "buy", "units": 1000}
        )
