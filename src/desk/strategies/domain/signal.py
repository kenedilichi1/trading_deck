from typing import Self

from pydantic import Field, model_validator

from desk.market_data.domain.bar import Timeframe
from desk.shared.domain.primitives import Price, Side
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime


class Signal(Record):
    """A strategy's proposal to enter. Strategies are the only source of signals."""

    id: str
    strategy: str
    strategy_version: int = Field(ge=1)
    symbol: str
    timeframe: Timeframe
    side: Side
    time: UtcDatetime  # close time of the bar that produced the signal
    reference_price: Price  # that bar's close
    stop_price: Price
    take_profit_price: Price | None = None

    @model_validator(mode="after")
    def _levels_on_correct_side(self) -> Self:
        sign = self.side.sign
        if sign * (self.reference_price - self.stop_price) <= 0:
            raise ValueError("stop must be on the losing side of the reference price")
        tp = self.take_profit_price
        if tp is not None and sign * (tp - self.reference_price) <= 0:
            raise ValueError("take profit must be on the winning side of the reference price")
        return self
