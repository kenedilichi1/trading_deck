from decimal import Decimal
from typing import Literal, Self

from pydantic import Field, model_validator

from desk.shared.domain.record import Record

MarketKind = Literal["fx", "crypto_spot", "crypto_perp"]


class Instrument(Record):
    symbol: str
    base: str
    quote: str
    digits: int = Field(ge=0)
    pip_size: Decimal = Field(gt=0)
    min_units: int = Field(gt=0)
    unit_step: int = Field(gt=0)
    market_kind: MarketKind = "fx"
    min_qty: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    qty_step: Decimal | None = Field(default=None, gt=0, allow_inf_nan=False)
    funding_interval_hours: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _qty_bounds_paired(self) -> Self:
        if (self.min_qty is None) != (self.qty_step is None):
            raise ValueError("min_qty and qty_step must be either both set or both None")
        return self

    @property
    def tick(self) -> Decimal:
        return Decimal(1).scaleb(-self.digits)

    def is_on_grid(self, price: Decimal) -> bool:
        return price == price.quantize(self.tick)

    def is_valid_units(self, units: int) -> bool:
        return units >= self.min_units and units % self.unit_step == 0

    def is_valid_qty(self, qty: Decimal) -> bool:
        if not qty.is_finite():
            return False
        if self.min_qty is not None and self.qty_step is not None:
            return qty >= self.min_qty and (qty - self.min_qty) % self.qty_step == 0
        if qty % 1 != 0:
            return False
        return self.is_valid_units(int(qty))


def _fx(symbol: str, digits: int, pip_size: str) -> Instrument:
    return Instrument(
        symbol=symbol,
        base=symbol[:3],
        quote=symbol[3:],
        digits=digits,
        pip_size=Decimal(pip_size),
        min_units=1000,
        unit_step=1000,
    )


def _crypto(
    symbol: str,
    *,
    base: str,
    quote: str,
    digits: int,
    pip_size: str,
    min_qty: str,
    qty_step: str,
    market_kind: Literal["crypto_spot", "crypto_perp"],
    funding_interval_hours: int | None = None,
) -> Instrument:
    return Instrument(
        symbol=symbol,
        base=base,
        quote=quote,
        digits=digits,
        pip_size=Decimal(pip_size),
        min_units=1,
        unit_step=1,
        market_kind=market_kind,
        min_qty=Decimal(min_qty),
        qty_step=Decimal(qty_step),
        funding_interval_hours=funding_interval_hours,
    )


# Defaults for FX research and paper trading. Kept strictly FX-only so existing
# RiskPolicy.allowed_pairs validation stays isolated from crypto.
INSTRUMENTS: dict[str, Instrument] = {
    i.symbol: i
    for i in (
        _fx("EURUSD", 5, "0.0001"),
        _fx("GBPUSD", 5, "0.0001"),
        _fx("AUDUSD", 5, "0.0001"),
        _fx("USDJPY", 3, "0.01"),
    )
}

# Defaults for Gate.io v4 crypto markets (isolated from FX INSTRUMENTS).
CRYPTO_INSTRUMENTS: dict[str, Instrument] = {
    i.symbol: i
    for i in (
        _crypto(
            "BTCUSDT",
            base="BTC",
            quote="USDT",
            digits=2,
            pip_size="0.01",
            min_qty="0.0001",
            qty_step="0.0001",
            market_kind="crypto_perp",
            funding_interval_hours=8,
        ),
        _crypto(
            "ETHUSDT",
            base="ETH",
            quote="USDT",
            digits=2,
            pip_size="0.01",
            min_qty="0.01",
            qty_step="0.01",
            market_kind="crypto_perp",
            funding_interval_hours=8,
        ),
        _crypto(
            "SOLUSDT",
            base="SOL",
            quote="USDT",
            digits=2,
            pip_size="0.01",
            min_qty="1",
            qty_step="1",
            market_kind="crypto_perp",
            funding_interval_hours=8,
        ),
        _crypto(
            "BTCUSDT_SPOT",
            base="BTC",
            quote="USDT",
            digits=2,
            pip_size="0.01",
            min_qty="0.000001",
            qty_step="0.000001",
            market_kind="crypto_spot",
        ),
        _crypto(
            "ETHUSDT_SPOT",
            base="ETH",
            quote="USDT",
            digits=2,
            pip_size="0.01",
            min_qty="0.001",
            qty_step="0.0001",
            market_kind="crypto_spot",
        ),
        _crypto(
            "SOLUSDT_SPOT",
            base="SOL",
            quote="USDT",
            digits=2,
            pip_size="0.01",
            min_qty="0.001",
            qty_step="0.001",
            market_kind="crypto_spot",
        ),
    )
}


def get_instrument(symbol: str) -> Instrument:
    try:
        return INSTRUMENTS[symbol]
    except KeyError:
        raise KeyError(f"unknown instrument {symbol!r}") from None


def get_crypto_instrument(symbol: str) -> Instrument:
    try:
        return CRYPTO_INSTRUMENTS[symbol]
    except KeyError:
        raise KeyError(f"unknown crypto instrument {symbol!r}") from None
