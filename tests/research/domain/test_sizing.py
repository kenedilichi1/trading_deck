from decimal import Decimal

import pytest

from desk.market_data.domain.instrument import INSTRUMENTS, Instrument
from desk.research.domain.sizing import UnsupportedConversion, position_units, quote_to_account

EURGBP = Instrument(
    symbol="EURGBP",
    base="EUR",
    quote="GBP",
    digits=5,
    pip_size=Decimal("0.0001"),
    min_units=1000,
    unit_step=1000,
)


def test_quote_currency_is_the_account_currency() -> None:
    rate = quote_to_account(INSTRUMENTS["EURUSD"], "USD")
    assert rate(1.1) == 1.0


def test_base_currency_is_the_account_currency_divides_by_price() -> None:
    rate = quote_to_account(INSTRUMENTS["USDJPY"], "USD")
    assert rate(150.0) == pytest.approx(1 / 150.0)


def test_cross_pairs_are_refused_in_m1() -> None:
    with pytest.raises(UnsupportedConversion, match=r"EURGBP.*USD"):
        quote_to_account(EURGBP, "USD")


def test_units_risk_the_fraction_of_equity() -> None:
    # 0.5% of 10,000 = 50 USD over a 20-pip stop = 25,000 units (despite float noise).
    units = position_units(10_000, 0.5, 1.10012, 1.09812, 1.0, unit_step=1000)
    assert units == 25_000


def test_units_round_down_to_the_unit_step() -> None:
    # 50 / 0.0030 = 16,666.7 -> 16,000.
    assert position_units(10_000, 0.5, 1.1030, 1.1000, 1.0, unit_step=1000) == 16_000


def test_units_for_a_usd_base_pair() -> None:
    # 30 JPY-pip stop at 150.00: 0.30 / 150 = 0.002 USD per unit -> 25,000 units.
    assert position_units(10_000, 0.5, 150.0, 149.7, 1 / 150.0, unit_step=1000) == 25_000


def test_units_never_negative() -> None:
    assert position_units(-100, 0.5, 1.1, 1.09, 1.0, unit_step=1000) == 0
