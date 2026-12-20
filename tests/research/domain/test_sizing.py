from decimal import Decimal

import pytest

from desk.market_data.domain.instrument import INSTRUMENTS, Instrument
from desk.research.domain.sizing import quote_to_account
from desk.risk.domain.sizing import UnsupportedConversion

EURGBP = Instrument(
    symbol="EURGBP",
    base="EUR",
    quote="GBP",
    digits=5,
    pip_size=Decimal("0.0001"),
    min_units=1000,
    unit_step=1000,
)
USD = quote_to_account(INSTRUMENTS["EURUSD"], "USD")
JPY_TO_USD = quote_to_account(INSTRUMENTS["USDJPY"], "USD")


def test_quote_currency_is_the_account_currency() -> None:
    assert USD(1.1) == 1.0


def test_base_currency_is_the_account_currency_divides_by_price() -> None:
    assert JPY_TO_USD(150.0) == pytest.approx(1 / 150.0)


def test_cross_pairs_are_refused() -> None:
    with pytest.raises(UnsupportedConversion, match=r"EURGBP.*USD"):
        quote_to_account(EURGBP, "USD")
