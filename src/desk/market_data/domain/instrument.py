from decimal import Decimal

from pydantic import Field

from desk.shared.domain.record import Record


class Instrument(Record):
    symbol: str
    base: str
    quote: str
    digits: int = Field(ge=0)
    pip_size: Decimal = Field(gt=0)
    min_units: int = Field(gt=0)
    unit_step: int = Field(gt=0)

    @property
    def tick(self) -> Decimal:
        return Decimal(1).scaleb(-self.digits)

    def is_on_grid(self, price: Decimal) -> bool:
        return price == price.quantize(self.tick)

    def is_valid_units(self, units: int) -> bool:
        return units >= self.min_units and units % self.unit_step == 0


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


# Defaults for research and paper trading. The live broker adapter checks these
# against the broker's own symbol specs.
INSTRUMENTS: dict[str, Instrument] = {
    i.symbol: i
    for i in (
        _fx("EURUSD", 5, "0.0001"),
        _fx("GBPUSD", 5, "0.0001"),
        _fx("AUDUSD", 5, "0.0001"),
        _fx("USDJPY", 3, "0.01"),
    )
}


def get_instrument(symbol: str) -> Instrument:
    try:
        return INSTRUMENTS[symbol]
    except KeyError:
        raise KeyError(f"unknown instrument {symbol!r}") from None
