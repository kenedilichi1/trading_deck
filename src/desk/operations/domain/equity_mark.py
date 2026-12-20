"""The account's balance and equity at one bar close, for the equity curve."""

from typing import Self

from pydantic import model_validator

from desk.shared.domain.money import Money
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime


class EquityMark(Record):
    account_id: str
    time: UtcDatetime  # the bar close
    balance: Money
    equity: Money  # balance plus unrealised P&L

    @model_validator(mode="after")
    def _one_currency(self) -> Self:
        if self.balance.currency != self.equity.currency:
            raise ValueError("balance and equity must be in the account currency")
        return self
