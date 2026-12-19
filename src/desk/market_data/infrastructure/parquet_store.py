"""BarStore on Parquet: {root}/bars/{SYMBOL}/{TF}/{YYYY}.parquet, one file per UTC year."""

import os
from datetime import date, datetime
from pathlib import Path
from typing import Final

import pandas as pd

from desk.market_data.domain.bar import StoredTimeframe
from desk.market_data.domain.bars import empty_bars, validate_bars
from desk.shared.infrastructure.paths import REPO_ROOT

DEFAULT_DATA_ROOT: Final = REPO_ROOT / "data"
_ENGINE: Final = "pyarrow"


class ParquetBarStore:
    def __init__(self, root: Path = DEFAULT_DATA_ROOT) -> None:
        self.root = root

    def write(self, symbol: str, timeframe: StoredTimeframe, bars: pd.DataFrame) -> None:
        """Merge bars into the year files; on the same open time the newer write wins."""
        new = _normalised(bars)
        for year, chunk in new.groupby(pd.DatetimeIndex(new.index).year):
            path = self._folder(symbol, timeframe) / f"{year}.parquet"
            merged = pd.concat([_read_file(path), chunk]) if path.exists() else chunk
            merged = merged[~merged.index.duplicated(keep="last")].sort_index()
            _write_file(path, validate_bars(merged))

    def read(
        self,
        symbol: str,
        timeframe: StoredTimeframe,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> pd.DataFrame:
        """Bars with open time in [start, end)."""
        paths = [
            path
            for path in sorted(self._folder(symbol, timeframe).glob("*.parquet"))
            if (start is None or int(path.stem) >= start.year)
            and (end is None or int(path.stem) <= end.year)
        ]
        if not paths:
            return empty_bars()
        bars = pd.concat([_read_file(path) for path in paths])
        if start is not None:
            bars = bars[bars.index >= start]
        if end is not None:
            bars = bars[bars.index < end]
        return validate_bars(bars)

    def days(self, symbol: str) -> set[date]:
        days: set[date] = set()
        for path in self._folder(symbol, "M1").glob("*.parquet"):
            times = pd.DatetimeIndex(pd.read_parquet(path, engine=_ENGINE, columns=[]).index)
            days.update(times.normalize().unique().date)
        return days

    def _folder(self, symbol: str, timeframe: StoredTimeframe) -> Path:
        return self.root / "bars" / symbol / str(timeframe)


def _normalised(bars: pd.DataFrame) -> pd.DataFrame:
    out = validate_bars(bars)
    out.index = pd.DatetimeIndex(out.index).as_unit("us")
    return out


def _read_file(path: Path) -> pd.DataFrame:
    return pd.read_parquet(path, engine=_ENGINE)


def _write_file(path: Path, bars: pd.DataFrame) -> None:
    # Write then rename, so an interrupted write never leaves a half-written year file.
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".parquet.tmp")
    bars.to_parquet(tmp, engine=_ENGINE)
    os.replace(tmp, path)
