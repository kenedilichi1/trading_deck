"""BarStore on Parquet: {root}/bars/{SYMBOL}/{TF}/{YYYY}.parquet, one file per UTC year.

Where each stored UTC day came from is kept beside the bars in
{root}/bars/{SYMBOL}/sources.json: {"YYYY-MM-DD": ["source", ...]}, written atomically.
"""

import json
import os
from collections.abc import Iterable
from datetime import date, datetime
from pathlib import Path
from typing import Final

import pandas as pd

from desk.market_data.application.ports import UNKNOWN_SOURCE
from desk.market_data.domain.bar import StoredTimeframe
from desk.market_data.domain.bars import empty_bars, validate_bars
from desk.shared.infrastructure.paths import REPO_ROOT

DEFAULT_DATA_ROOT: Final = REPO_ROOT / "data"
_ENGINE: Final = "pyarrow"
_SOURCES_FILE: Final = "sources.json"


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
        paths = self._year_files(symbol, timeframe, start, end)
        if not paths:
            return empty_bars()
        bars = pd.concat([_read_file(path) for path in paths])
        if start is not None:
            bars = bars[bars.index >= start]
        if end is not None:
            bars = bars[bars.index < end]
        return validate_bars(bars)

    def days(self, symbol: str) -> set[date]:
        return self._m1_days(symbol)

    def last_bar_time(self, symbol: str, timeframe: StoredTimeframe) -> datetime | None:
        """Open time of the newest stored bar, reading only the index of the newest year."""
        paths = self._year_files(symbol, timeframe, None, None)
        if not paths:
            return None
        times = _read_index(paths[-1])
        return None if times.empty else times.max().to_pydatetime()

    def bar_stats(
        self, symbol: str, timeframe: StoredTimeframe
    ) -> tuple[int, datetime | None, datetime | None]:
        """How many bars are stored, and the open times of the first and the last,
        reading only the time index of each year file."""
        count = 0
        first: pd.Timestamp | None = None
        last: pd.Timestamp | None = None
        for path in self._year_files(symbol, timeframe, None, None):
            times = _read_index(path)
            if times.empty:
                continue
            count += len(times)
            first = times.min() if first is None else min(first, times.min())
            last = times.max() if last is None else max(last, times.max())
        return (
            count,
            None if first is None else first.to_pydatetime(),
            None if last is None else last.to_pydatetime(),
        )

    def record_source(self, symbol: str, days: Iterable[date], source: str) -> None:
        """Add `source` to each day's sources in the manifest; a day keeps every source."""
        manifest = self._read_sources(symbol)
        for day in days:
            known = manifest.setdefault(day.isoformat(), [])
            if source not in known:
                known.append(source)
                known.sort()
        path = self.root / "bars" / symbol / _SOURCES_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(dict(sorted(manifest.items())), indent=1) + "\n")
        os.replace(tmp, path)

    def sources(
        self, symbol: str, start: datetime | None = None, end: datetime | None = None
    ) -> set[str]:
        """Sources of the stored days holding M1 bars in [start, end); unrecorded: unknown."""
        manifest = self._read_sources(symbol)
        found: set[str] = set()
        for day in self._m1_days(symbol, start, end):
            found.update(manifest.get(day.isoformat(), [UNKNOWN_SOURCE]))
        return found

    def _read_sources(self, symbol: str) -> dict[str, list[str]]:
        path = self.root / "bars" / symbol / _SOURCES_FILE
        if not path.exists():
            return {}
        manifest: dict[str, list[str]] = json.loads(path.read_text())
        return manifest

    def _m1_days(
        self, symbol: str, start: datetime | None = None, end: datetime | None = None
    ) -> set[date]:
        """UTC days with M1 bars in [start, end), reading only the time index."""
        days: set[date] = set()
        for path in self._year_files(symbol, "M1", start, end):
            times = _read_index(path)
            if start is not None:
                times = times[times >= pd.Timestamp(start)]
            if end is not None:
                times = times[times < pd.Timestamp(end)]
            days.update(times.normalize().unique().date)
        return days

    def _year_files(
        self,
        symbol: str,
        timeframe: StoredTimeframe,
        start: datetime | None,
        end: datetime | None,
    ) -> list[Path]:
        return [
            path
            for path in sorted(self._folder(symbol, timeframe).glob("*.parquet"))
            if (start is None or int(path.stem) >= start.year)
            and (end is None or int(path.stem) <= end.year)
        ]

    def _folder(self, symbol: str, timeframe: StoredTimeframe) -> Path:
        return self.root / "bars" / symbol / str(timeframe)


def _normalised(bars: pd.DataFrame) -> pd.DataFrame:
    out = validate_bars(bars)
    out.index = pd.DatetimeIndex(out.index).as_unit("us")
    return out


def _read_file(path: Path) -> pd.DataFrame:
    # Open the file once so concurrent os.replace() swaps cannot mix old and new inodes.
    with path.open("rb") as f:
        return pd.read_parquet(f, engine=_ENGINE)


def _read_index(path: Path) -> pd.DatetimeIndex:
    with path.open("rb") as f:
        return pd.DatetimeIndex(pd.read_parquet(f, engine=_ENGINE, columns=[]).index)


def _write_file(path: Path, bars: pd.DataFrame) -> None:
    # Write then rename, so an interrupted write never leaves a half-written year file.
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".parquet.tmp")
    bars.to_parquet(tmp, engine=_ENGINE)
    os.replace(tmp, path)
