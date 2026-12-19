from decimal import Decimal
from typing import Self

from pydantic import Field

from desk.shared.domain.primitives import Price, Side
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime


class StopWouldWiden(ValueError):
    pass


class Position(Record):
    """An open position. Its stop always exists and can only move toward the market."""

    id: str
    client_id: str
    symbol: str
    side: Side
    units: int = Field(gt=0)
    entry_price: Price
    stop_price: Price
    take_profit_price: Price | None
    opened_at: UtcDatetime

    def with_stop(self, stop_price: Decimal) -> Self:
        moved = type(self).model_validate(self.model_dump() | {"stop_price": stop_price})
        if self.side.sign * (moved.stop_price - self.stop_price) < 0:
            raise StopWouldWiden(
                f"stop {stop_price} would widen the {self.side} stop at {self.stop_price}"
            )
        return moved
