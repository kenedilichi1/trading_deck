from decimal import Decimal

import pytest
from pydantic import ValidationError

from desk.shared.domain.primitives import Side
from desk.trading.domain.fill import Fill
from tests.factories import T0, usd


def fill(**overrides: object) -> Fill:
    fields: dict[str, object] = {
        "id": "F1",
        "account_id": "paper-1",
        "position_id": "P1",
        "client_id": "o1",
        "symbol": "EURUSD",
        "side": Side.BUY,
        "units": 10_000,
        "price": Decimal("1.1"),
        "time": T0,
        "reason": "open",
        "commission": usd("0.35"),
        "realized_pnl": usd(0),
    }
    return Fill.model_validate(fields | overrides)


def test_valid_fill() -> None:
    assert fill().account_id == "paper-1"


def test_negative_commission_is_rejected() -> None:
    with pytest.raises(ValidationError):
        fill(commission=usd("-0.35"))


def test_commission_and_pnl_share_one_currency() -> None:
    with pytest.raises(ValidationError):
        fill(realized_pnl=usd(0).converted("EUR", rate=Decimal(1)))
