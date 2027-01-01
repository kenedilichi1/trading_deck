from datetime import datetime
from typing import Protocol

import pandas as pd

from desk.market_data.domain.bar import Timeframe
from desk.research.domain.trial import Trial


class BarReader(Protocol):
    """The read side of market_data's BarStore port (docs/M1-DESIGN.md), as research uses it.

    Any BarStore adapter satisfies it structurally. Returns a validated bar frame; the range
    may be ignored or treated inclusively, because the backtest use case slices it again.
    """

    def read(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> pd.DataFrame: ...

    def sources(
        self, symbol: str, start: datetime | None = None, end: datetime | None = None
    ) -> set[str]:
        """Where the stored minute bars in [start, end) came from, e.g. {"dukascopy"}."""
        ...


class TrialStore(Protocol):
    """The trial registry: append-only and idempotent (see research.domain.trial)."""

    def record(self, trial: Trial) -> bool:
        """Store `trial` unless its id is already there. True when it was added."""
        ...

    def all(self) -> list[Trial]: ...
