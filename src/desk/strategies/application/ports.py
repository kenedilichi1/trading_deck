from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Protocol

import pandas as pd

from desk.market_data.domain.bar import Timeframe


class SpecFileError(Exception):
    """A spec file that can't be read or parsed. The message names the file and the problem."""


class SpecFiles(Protocol):
    def find(self, paths: Sequence[Path]) -> list[Path]:
        """Expand folders to their *.yaml files (sorted); other paths pass through as given."""
        ...

    def load(self, path: Path) -> object:
        """The parsed content of one spec file. Raises SpecFileError."""
        ...


class BarReader(Protocol):
    """The read side of market_data's BarStore port, as the consistency checks use it."""

    def read(
        self,
        symbol: str,
        timeframe: Timeframe,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> pd.DataFrame: ...
