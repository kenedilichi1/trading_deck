from typing import Literal, Self

from pydantic import Field, model_validator

from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Price, Side
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

FillReason = Literal["open", "stop_loss", "take_profit", "close"]


class Fill(Record):
    id: str  # unique within its account
    account_id: str
    position_id: str
    client_id: str
    symbol: str
    side: Side  # direction of this fill: a long's closing fill is a sell
    units: int = Field(gt=0)
    price: Price
    time: UtcDatetime
    reason: FillReason
    commission: Money  # account currency
    realized_pnl: Money  # account currency, before commission; zero on opening fills

    @model_validator(mode="after")
    def _money_consistent(self) -> Self:
        if self.commission.is_negative():
            raise ValueError("commission cannot be negative")
        if self.commission.currency != self.realized_pnl.currency:
            raise ValueError("commission and realized P&L must be in the account currency")
        return self
