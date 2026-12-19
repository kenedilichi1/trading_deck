from decimal import Decimal

import pytest

from desk.market_data.domain.instrument import INSTRUMENTS, Instrument
from desk.research.domain.sizing import (
    UnsupportedConversion,
    position_units,
    quote_to_account,
    stop_out_loss_per_unit,
)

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
NO_CAP = float("inf")


def units(
    equity: float, risk_pct: float, loss: float, *, notional: float = 1.1, leverage: float = 30
) -> int:
    return position_units(
        equity, risk_pct, loss, notional_per_unit=notional, max_leverage=leverage, unit_step=1000
    )


def test_quote_currency_is_the_account_currency() -> None:
    assert USD(1.1) == 1.0


def test_base_currency_is_the_account_currency_divides_by_price() -> None:
    assert JPY_TO_USD(150.0) == pytest.approx(1 / 150.0)


def test_cross_pairs_are_refused_in_m1() -> None:
    with pytest.raises(UnsupportedConversion, match=r"EURGBP.*USD"):
        quote_to_account(EURGBP, "USD")


# --- the loss of a full stop-out ------------------------------------------------------------


def test_stop_out_loss_covers_the_distance_slippage_and_both_commissions() -> None:
    # 20 pips + 0.2 pip slippage + 2 x 3.5 USD per 100,000 units.
    loss = stop_out_loss_per_unit(
        1.10012, 1.09812, slippage=0.00002, commission_per_unit=3.5e-5, rate=USD
    )
    assert loss == pytest.approx(0.0020 + 0.00002 + 7e-5)


def test_stop_out_loss_of_a_short() -> None:
    loss = stop_out_loss_per_unit(
        1.09998, 1.10198, slippage=0.00002, commission_per_unit=0.0, rate=USD
    )
    assert loss == pytest.approx(0.00202)


def test_stop_out_loss_converts_at_the_exit_price() -> None:
    # USDJPY long: exits at 149.70 - 0.002, so 0.302 JPY per unit at that price.
    loss = stop_out_loss_per_unit(
        150.0, 149.70, slippage=0.002, commission_per_unit=0.0, rate=JPY_TO_USD
    )
    assert loss == pytest.approx(0.302 / 149.698)


# --- units ----------------------------------------------------------------------------------


def test_units_risk_the_fraction_of_equity() -> None:
    # 0.5% of 10,000 = 50 USD over 0.0020 per unit = 25,000 units (despite float noise).
    assert units(10_000, 0.5, 1.10012 - 1.09812, leverage=NO_CAP) == 25_000


def test_units_round_down_to_the_unit_step() -> None:
    # 50 / 0.0030 = 16,666.7 -> 16,000.
    assert units(10_000, 0.5, 0.0030, leverage=NO_CAP) == 16_000


def test_costs_shrink_the_size_so_a_stop_out_loses_at_most_the_budget() -> None:
    loss = 0.0020 + 0.00002 + 7e-5
    size = units(10_000, 0.5, loss)
    assert size == 23_000  # 50 / 0.00209 = 23,923
    assert size * loss <= 50


def test_units_are_capped_by_leverage() -> None:
    # 5% of 10,000 over a 2-pip stop would be 2,500,000 units; 30:1 on 10,000 USD of equity
    # allows 300,000 USD of notional, i.e. 272,727 EUR at 1.1000.
    assert units(10_000, 5.0, 0.0002) == 272_000


def test_leverage_cap_for_a_usd_base_pair_counts_units_as_usd() -> None:
    assert units(10_000, 5.0, 0.0001, notional=1.0) == 300_000


def test_units_never_negative() -> None:
    assert units(-100, 0.5, 0.01) == 0
    assert units(100, 0.5, 0.0) == 0
