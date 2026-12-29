from decimal import Decimal

import pytest
from pydantic import ValidationError

from desk.shared.domain.money import CurrencyMismatch, Money

D = Decimal


def usd(amount: str) -> Money:
    return Money(amount=D(amount), currency="USD")


def test_same_currency_arithmetic() -> None:
    assert usd("10.50") + usd("2.25") == usd("12.75")
    assert usd("10") - usd("12.5") == usd("-2.5")
    assert -usd("3") == usd("-3")
    assert usd("2.5") * D(4) == usd("10")
    assert sum([usd("1"), usd("2")], Money.zero("USD")) == usd("3")


def test_mixing_currencies_is_an_error() -> None:
    jpy = Money(amount=D(100), currency="JPY")
    with pytest.raises(CurrencyMismatch):
        _ = usd("1") + jpy
    with pytest.raises(CurrencyMismatch):
        _ = usd("1") < jpy


def test_comparisons() -> None:
    assert usd("1") < usd("2")
    assert usd("2") >= usd("2")
    assert usd("-1").is_negative()
    assert not usd("0").is_negative()


def test_rounding_to_minor_unit_is_bankers() -> None:
    assert usd("2.145").rounded() == usd("2.14")
    assert usd("2.155").rounded() == usd("2.16")
    assert Money(amount=D("1234.5"), currency="JPY").rounded().amount == D(1234)


def test_conversion_is_explicit() -> None:
    eur = Money(amount=D(100), currency="EUR")
    assert eur.converted("USD", rate=D("1.10")) == usd("110.00")
    with pytest.raises(ValueError, match="rate"):
        eur.converted("USD", rate=D(0))


@pytest.mark.parametrize("currency", ["USD", "EUR", "JPY", "USDT", "USDC", "STETH"])
def test_three_to_five_letter_currencies_are_valid(currency: str) -> None:
    m = Money(amount=D("100.25"), currency=currency)
    assert m.currency == currency
    assert m + Money.zero(currency) == m


def test_mixing_crypto_and_fiat_currencies_is_an_error() -> None:
    usdt = Money(amount=D("100"), currency="USDT")
    with pytest.raises(CurrencyMismatch):
        _ = usd("100") + usdt


@pytest.mark.parametrize(
    "fields",
    [
        {"amount": "1", "currency": "usd"},
        {"amount": "1", "currency": "usdt"},
        {"amount": "1", "currency": "US"},
        {"amount": "1", "currency": "ABCDEF"},
        {"amount": "1", "currency": "USD1"},
        {"amount": "NaN", "currency": "USD"},
        {"amount": "Infinity", "currency": "USD"},
        {"amount": "-Infinity", "currency": "USDT"},
        {"amount": "1", "currency": ""},
    ],
)
def test_invalid_money_is_rejected(fields: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        Money.model_validate(fields)


def test_money_round_trips_through_json_exactly() -> None:
    m = usd("10002.14849206454788543149437")
    assert Money.model_validate_json(m.model_dump_json()) == m
