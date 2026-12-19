from decimal import Decimal
from typing import Self

from pydantic import model_validator

from desk.shared.domain.primitives import Price
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime


class Quote(Record):
    symbol: str
    time: UtcDatetime
    bid: Price
    ask: Price

    @model_validator(mode="after")
    def _ask_not_below_bid(self) -> Self:
        if self.ask < self.bid:
            raise ValueError("ask is below bid")
        return self

    @property
    def mid(self) -> Decimal:
        return (self.bid + self.ask) / 2

    @property
    def spread(self) -> Decimal:
        return self.ask - self.bid
