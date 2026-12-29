"""Perpetual futures funding rate record."""

from decimal import Decimal
from typing import Annotated

from pydantic import Field

from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

_EIGHT_HOUR_PERIODS_PER_YEAR = Decimal(3 * 365)


class FundingRate(Record):
    symbol: str
    funding_time: UtcDatetime
    rate: Annotated[Decimal, Field(allow_inf_nan=False)]

    @property
    def annualized_pct(self) -> Decimal:
        """Annualized funding rate in percent assuming 8-hour funding intervals."""
        return self.rate * _EIGHT_HOUR_PERIODS_PER_YEAR * Decimal(100)
