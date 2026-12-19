from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from pydantic import ValidationError

from desk.market_data.domain.bar import Bar, Timeframe
from desk.market_data.domain.instrument import Instrument, get_instrument
from desk.market_data.domain.quote import Quote
from tests.factories import T0


def bar(**overrides: object) -> Bar:
    fields: dict[str, object] = {
        "symbol": "EURUSD",
        "timeframe": Timeframe.H1,
        "open_time": T0,
        "open": Decimal("1.1000"),
        "high": Decimal("1.1050"),
        "low": Decimal("1.0950"),
        "close": Decimal("1.1020"),
        "volume": 100,
    }
    return Bar.model_validate(fields | overrides)


def test_naive_datetime_is_rejected() -> None:
    with pytest.raises(ValidationError):
        bar(open_time=datetime(2026, 12, 1, 8, 0))  # noqa: DTZ001


def test_aware_datetime_is_normalised_to_utc() -> None:
    lagos = timezone(timedelta(hours=1))
    b = bar(open_time=datetime(2026, 12, 1, 9, 0, tzinfo=lagos))
    assert b.open_time == T0
    assert b.open_time.utcoffset() == timedelta(0)


def test_bar_close_time_follows_timeframe() -> None:
    assert bar(timeframe=Timeframe.H4).close_time == T0 + timedelta(hours=4)


@pytest.mark.parametrize(
    "overrides",
    [
        {"high": Decimal("1.1010")},  # below close
        {"low": Decimal("1.1005")},  # above open
        {"close": Decimal("NaN")},
        {"volume": -1},
    ],
)
def test_inconsistent_bar_is_rejected(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        bar(**overrides)


def test_quote_with_ask_below_bid_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Quote(symbol="EURUSD", time=T0, bid=Decimal("1.1001"), ask=Decimal("1.1000"))


def test_records_are_immutable_and_strict() -> None:
    b = bar()
    with pytest.raises(ValidationError):
        b.close = Decimal(2)  # type: ignore[misc]
    with pytest.raises(ValidationError):
        bar(colour="red")


def test_instrument_grid_and_units() -> None:
    eurusd = get_instrument("EURUSD")
    assert eurusd.is_on_grid(Decimal("1.10001"))
    assert not eurusd.is_on_grid(Decimal("1.100015"))
    assert eurusd.is_valid_units(1000)
    assert not eurusd.is_valid_units(1500)
    assert not eurusd.is_valid_units(0)
    assert get_instrument("USDJPY").pip_size == Decimal("0.01")
    with pytest.raises(KeyError):
        get_instrument("USDNGN")


@pytest.mark.parametrize("pip_size", ["0", "-0.0001"])
def test_instrument_pip_size_must_be_positive(pip_size: str) -> None:
    fields = get_instrument("EURUSD").model_dump() | {"pip_size": Decimal(pip_size)}
    with pytest.raises(ValidationError):
        Instrument.model_validate(fields)
