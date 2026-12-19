"""Ports for price history: where M1 bars come from and where bars are kept."""

from collections.abc import Iterable
from datetime import date, datetime
from typing import Final, Protocol

import pandas as pd

from desk.market_data.domain.bar import StoredTimeframe

# What `BarStore.sources` reports for a stored day whose source was never recorded.
UNKNOWN_SOURCE: Final = "unknown"


class MinuteBarSource(Protocol):
    @property
    def name(self) -> str:
        """Where the bars come from, recorded per stored day, e.g. "dukascopy"."""
        ...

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

    def record_source(self, symbol: str, days: Iterable[date], source: str) -> None:
        """Add `source` to the sources of these UTC days; a day keeps every source added."""
        ...

    def sources(
        self, symbol: str, start: datetime | None = None, end: datetime | None = None
    ) -> set[str]:
        """The sources of the stored UTC days holding M1 bars with open time in [start, end).

        A stored day with no recorded source counts as UNKNOWN_SOURCE.
        """
        ...
