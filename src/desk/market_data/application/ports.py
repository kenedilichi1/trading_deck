"""Ports for price history: where M1 bars come from and where bars are kept."""

from datetime import date, datetime
from typing import Protocol

import pandas as pd

from desk.market_data.domain.bar import StoredTimeframe


class MinuteBarSource(Protocol):
    def minute_bars(self, symbol: str, day: date) -> pd.DataFrame:
        """That UTC day's M1 bars as a validated bar frame; empty on weekends and holidays."""
        ...


class BarStore(Protocol):
    def write(self, symbol: str, timeframe: StoredTimeframe, bars: pd.DataFrame) -> None:
        """Merge bars into storage; on the same open time the newer write wins."""
        ...

    def read(
        self,
        symbol: str,
        timeframe: StoredTimeframe,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> pd.DataFrame:
        """Stored bars with open time in [start, end), as a validated bar frame."""
        ...

    def days(self, symbol: str) -> set[date]:
        """The UTC days that have M1 bars stored."""
        ...
