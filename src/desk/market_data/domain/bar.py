from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal, Self

from pydantic import Field, model_validator

from desk.shared.domain.primitives import Price
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime


class Timeframe(StrEnum):
    M15 = "M15"
    H1 = "H1"
    H4 = "H4"
    D1 = "D1"

    @property
    def duration(self) -> timedelta:
        return _TIMEFRAME_DURATIONS[self]


# M1 is a storage timeframe only: history is stored as M1 and resampled to a Timeframe.
# Strategies run on Timeframe, so M1 is deliberately not a member of it.
StoredTimeframe = Timeframe | Literal["M1"]

_TIMEFRAME_DURATIONS = {
    Timeframe.M15: timedelta(minutes=15),
    Timeframe.H1: timedelta(hours=1),
    Timeframe.H4: timedelta(hours=4),
    Timeframe.D1: timedelta(days=1),
}


class Bar(Record):
    """One OHLC bar of bid prices, labelled by its open time."""

    symbol: str
    timeframe: Timeframe
    open_time: UtcDatetime
    open: Price
    high: Price
    low: Price
    close: Price
    volume: int = Field(ge=0)

    @model_validator(mode="after")
    def _ohlc_consistent(self) -> Self:
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("high is below open, close or low")
        if self.low > min(self.open, self.close):
            raise ValueError("low is above open or close")
        return self

    @property
    def close_time(self) -> datetime:
        return self.open_time + self.timeframe.duration
