from decimal import Decimal

import pytest
from pydantic import ValidationError

from desk.market_data.domain.instrument import (
    CRYPTO_INSTRUMENTS,
    INSTRUMENTS,
    Instrument,
    get_crypto_instrument,
    get_instrument,
)


def test_fx_instruments_remain_fx_only() -> None:
    assert set(INSTRUMENTS) == {"EURUSD", "GBPUSD", "AUDUSD", "USDJPY"}
    for inst in INSTRUMENTS.values():
        assert inst.market_kind == "fx"
        assert inst.min_qty is None
        assert inst.qty_step is None
        assert inst.funding_interval_hours is None

    with pytest.raises(KeyError):
        get_instrument("BTCUSDT")


def test_crypto_instruments_registry() -> None:
    assert set(CRYPTO_INSTRUMENTS) == {
        "BTCUSDT",
        "ETHUSDT",
        "SOLUSDT",
        "BTCUSDT_SPOT",
        "ETHUSDT_SPOT",
        "SOLUSDT_SPOT",
    }

    btc_perp = get_crypto_instrument("BTCUSDT")
    assert btc_perp.market_kind == "crypto_perp"
    assert btc_perp.base == "BTC"
    assert btc_perp.quote == "USDT"
    assert btc_perp.min_qty == Decimal("0.0001")
    assert btc_perp.qty_step == Decimal("0.0001")
    assert btc_perp.funding_interval_hours == 8

    eth_perp = get_crypto_instrument("ETHUSDT")
    assert eth_perp.market_kind == "crypto_perp"
    assert eth_perp.min_qty == Decimal("0.01")
    assert eth_perp.qty_step == Decimal("0.01")
    assert eth_perp.funding_interval_hours == 8

    sol_perp = get_crypto_instrument("SOLUSDT")
    assert sol_perp.market_kind == "crypto_perp"
    assert sol_perp.base == "SOL"
    assert sol_perp.quote == "USDT"
    assert sol_perp.digits == 2
    assert sol_perp.pip_size == Decimal("0.01")
    assert sol_perp.min_qty == Decimal("1")
    assert sol_perp.qty_step == Decimal("1")
    assert sol_perp.funding_interval_hours == 8

    btc_spot = get_crypto_instrument("BTCUSDT_SPOT")
    assert btc_spot.market_kind == "crypto_spot"
    assert btc_spot.min_qty == Decimal("0.000001")
    assert btc_spot.qty_step == Decimal("0.000001")
    assert btc_spot.funding_interval_hours is None

    eth_spot = get_crypto_instrument("ETHUSDT_SPOT")
    assert eth_spot.market_kind == "crypto_spot"
    assert eth_spot.min_qty == Decimal("0.001")
    assert eth_spot.qty_step == Decimal("0.0001")
    assert eth_spot.funding_interval_hours is None

    sol_spot = get_crypto_instrument("SOLUSDT_SPOT")
    assert sol_spot.market_kind == "crypto_spot"
    assert sol_spot.base == "SOL"
    assert sol_spot.quote == "USDT"
    assert sol_spot.digits == 2
    assert sol_spot.pip_size == Decimal("0.01")
    assert sol_spot.min_qty == Decimal("0.001")
    assert sol_spot.qty_step == Decimal("0.001")
    assert sol_spot.funding_interval_hours is None

    with pytest.raises(KeyError):
        get_crypto_instrument("EURUSD")


def test_is_valid_qty_handles_fractional_crypto_quantities() -> None:
    btc = get_crypto_instrument("BTCUSDT")
    assert btc.is_valid_qty(Decimal("0.0001"))
    assert btc.is_valid_qty(Decimal("0.001"))
    assert btc.is_valid_qty(Decimal("0.015"))
    assert btc.is_valid_qty(Decimal("1.2345"))
    assert not btc.is_valid_qty(Decimal("0.00005"))
    assert not btc.is_valid_qty(Decimal("0.0000999999"))
    assert not btc.is_valid_qty(Decimal("0.00015"))
    assert not btc.is_valid_qty(Decimal("0"))
    assert not btc.is_valid_qty(Decimal("-0.001"))
    assert not btc.is_valid_qty(Decimal("NaN"))
    assert not btc.is_valid_qty(Decimal("sNaN"))
    assert not btc.is_valid_qty(Decimal("Infinity"))
    assert not btc.is_valid_qty(Decimal("-Infinity"))


def test_is_valid_qty_respects_distinct_min_qty_and_qty_step() -> None:
    inst = Instrument(
        symbol="SOLUSDT",
        base="SOL",
        quote="USDT",
        digits=2,
        pip_size=Decimal("0.01"),
        min_units=1,
        unit_step=1,
        market_kind="crypto_perp",
        min_qty=Decimal("0.5"),
        qty_step=Decimal("0.1"),
        funding_interval_hours=8,
    )
    assert inst.is_valid_qty(Decimal("0.5"))
    assert inst.is_valid_qty(Decimal("0.6"))
    assert inst.is_valid_qty(Decimal("1.0"))
    assert not inst.is_valid_qty(Decimal("0.4"))
    assert not inst.is_valid_qty(Decimal("0.499999"))
    assert not inst.is_valid_qty(Decimal("0.55"))


def test_is_valid_qty_falls_back_to_integer_units_for_fx() -> None:
    eurusd = get_instrument("EURUSD")
    assert eurusd.is_valid_qty(Decimal("1000"))
    assert eurusd.is_valid_qty(Decimal("1000.0"))
    assert eurusd.is_valid_qty(Decimal("5000"))
    assert not eurusd.is_valid_qty(Decimal("999"))
    assert not eurusd.is_valid_qty(Decimal("1500"))
    assert not eurusd.is_valid_qty(Decimal("1000.5"))
    assert not eurusd.is_valid_qty(Decimal("1000.0001"))
    assert not eurusd.is_valid_qty(Decimal("0"))
    assert not eurusd.is_valid_qty(Decimal("-1000"))
    assert not eurusd.is_valid_qty(Decimal("NaN"))
    assert not eurusd.is_valid_qty(Decimal("-Infinity"))


@pytest.mark.parametrize(
    ("min_qty", "qty_step"),
    [
        (Decimal("0.001"), None),
        (None, Decimal("0.001")),
    ],
)
def test_instrument_rejects_partially_configured_qty_bounds(
    min_qty: Decimal | None,
    qty_step: Decimal | None,
) -> None:
    with pytest.raises(ValidationError):
        Instrument(
            symbol="BADUSDT",
            base="BAD",
            quote="USDT",
            digits=2,
            pip_size=Decimal("0.01"),
            min_units=1,
            unit_step=1,
            market_kind="crypto_perp",
            min_qty=min_qty,
            qty_step=qty_step,
        )


@pytest.mark.parametrize(
    ("min_qty", "qty_step"),
    [
        (Decimal("Infinity"), Decimal("0.001")),
        (Decimal("0.001"), Decimal("Infinity")),
    ],
)
def test_instrument_rejects_non_finite_qty_bounds(
    min_qty: Decimal,
    qty_step: Decimal,
) -> None:
    with pytest.raises(ValidationError):
        Instrument(
            symbol="BADUSDT",
            base="BAD",
            quote="USDT",
            digits=2,
            pip_size=Decimal("0.01"),
            min_units=1,
            unit_step=1,
            market_kind="crypto_perp",
            min_qty=min_qty,
            qty_step=qty_step,
        )
