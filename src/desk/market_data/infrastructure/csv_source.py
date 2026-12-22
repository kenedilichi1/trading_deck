"""MinuteBarSource over M1 CSV files, for history that does not come from Dukascopy.

Formats:
- histdata: `20240102 000000;1.10372;1.10380;1.10360;1.10375;0`, no header, bid prices
  only, times in a fixed offset from UTC (HistData uses EST without DST: UTC-5).
- generic: a header row with `time,bid_open,bid_high,bid_low,bid_close`, optionally all
  four `ask_*` columns and `volume`. Times with an offset are converted to UTC; naive
  times use the configured offset (default UTC).

Without ask prices, ask = bid + a configured fixed spread: costs are then assumed, not
real, and the source is named "csv with assumed spread" instead of "csv" so a backtest
report can say so. All files are loaded up front; on the same time a later file wins.
"""

import zipfile
from collections.abc import Sequence
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
from typing import IO, Final, Literal

import pandas as pd

from desk.market_data.domain.bars import empty_bars, validate_bars

CsvFormat = Literal["histdata", "generic"]

DEFAULT_UTC_OFFSET_HOURS: Final[dict[CsvFormat, float]] = {"histdata": -5.0, "generic": 0.0}
_BID: Final = ("bid_open", "bid_high", "bid_low", "bid_close")
_ASK: Final = ("ask_open", "ask_high", "ask_low", "ask_close")
_HISTDATA_COLUMNS: Final = ("time", *_BID, "volume")
SOURCE_NAME: Final = "csv"
ASSUMED_SPREAD_SOURCE_NAME: Final = "csv with assumed spread"


class CsvMinuteSource:
    def __init__(
        self,
        paths: Sequence[Path],
        symbol: str,
        *,
        csv_format: CsvFormat,
        utc_offset_hours: float | None = None,
        spread: float | None = None,
    ) -> None:
        self.symbol = symbol
        self._format = csv_format
        if utc_offset_hours is None:
            utc_offset_hours = DEFAULT_UTC_OFFSET_HOURS[csv_format]
        self._utc_offset = pd.Timedelta(hours=utc_offset_hours)
        self._spread = spread
        self.assumed_spread = False  # set by _to_bars when any file has no ask prices
        frames: list[pd.DataFrame] = []
        for file_path in _expand_paths(paths):
            frames.extend(self._load_file(file_path))
        merged = pd.concat(frames) if frames else empty_bars()
        self._bars = validate_bars(merged[~merged.index.duplicated(keep="last")].sort_index())

    @property
    def name(self) -> str:
        return ASSUMED_SPREAD_SOURCE_NAME if self.assumed_spread else SOURCE_NAME

    def day_range(self) -> tuple[date, date] | None:
        """The first and last UTC day with bars, or None when the files hold none."""
        if self._bars.empty:
            return None
        return self._bars.index[0].date(), self._bars.index[-1].date()

    def minute_bars(self, symbol: str, day: date) -> pd.DataFrame:
        if symbol != self.symbol:
            raise ValueError(f"these CSV files hold {self.symbol}, not {symbol}")
        start = pd.Timestamp(day, tz="UTC")
        end = pd.Timestamp(day + timedelta(days=1), tz="UTC")
        return self._bars[(self._bars.index >= start) & (self._bars.index < end)]

    def _load_file(self, path: Path) -> list[pd.DataFrame]:
        if path.suffix.lower() == ".zip":
            return self._load_zip(path)
        return [self._load_stream(path, str(path))]

    def _load_zip(self, path: Path) -> list[pd.DataFrame]:
        try:
            with zipfile.ZipFile(path) as archive:
                members = sorted(
                    name
                    for name in archive.namelist()
                    if not name.endswith("/")
                    and not name.startswith("__MACOSX/")
                    and not Path(name).name.startswith("._")
                    and name.lower().endswith(".csv")
                )
                if not members:
                    raise ValueError(f"{path}: archive contains no CSV files")
                return [
                    self._load_stream(BytesIO(archive.read(member)), f"{path}:{member}")
                    for member in members
                ]
        except zipfile.BadZipFile as e:
            raise ValueError(f"{path}: not a valid zip archive ({e})") from e

    def _load_stream(self, source: Path | IO[bytes], label: str) -> pd.DataFrame:
        try:
            if self._format == "histdata":
                raw = pd.read_csv(
                    source,
                    sep=";",
                    header=None,
                    names=list(_HISTDATA_COLUMNS),
                    dtype={"time": str},
                )
                times = pd.to_datetime(raw["time"], format="%Y%m%d %H%M%S")
            else:
                raw = pd.read_csv(source)
                missing = [c for c in ("time", *_BID) if c not in raw.columns]
                if missing:
                    raise ValueError(f"missing columns {missing}")
                times = pd.to_datetime(raw["time"], format="ISO8601")
            bars = self._to_bars(raw, pd.DatetimeIndex(times))
            return validate_bars(bars[~bars.index.duplicated(keep="last")].sort_index())
        except ValueError as e:
            raise ValueError(f"{label}: {e}") from e

    def _to_bars(self, raw: pd.DataFrame, times: pd.DatetimeIndex) -> pd.DataFrame:
        if times.tz is None:
            times = times.tz_localize("UTC") - self._utc_offset
        bars = raw[list(_BID)].astype(float)
        bars.index = times.tz_convert("UTC").rename("time")
        ask_columns = [c for c in _ASK if c in raw.columns]
        if ask_columns and len(ask_columns) < len(_ASK):
            raise ValueError(f"ask columns must be all of {list(_ASK)} or none")
        if ask_columns:
            bars[list(_ASK)] = raw[list(_ASK)].astype(float).to_numpy()
        elif self._spread is None:
            raise ValueError("no ask prices in the file, so a spread is needed")
        else:
            self.assumed_spread = True
            for bid, ask in zip(_BID, _ASK, strict=True):
                bars[ask] = bars[bid] + self._spread
        bars["volume"] = raw["volume"].astype(float).to_numpy() if "volume" in raw else 0.0
        return bars


def _expand_paths(paths: Sequence[Path]) -> list[Path]:
    expanded: list[Path] = []
    for path in paths:
        if path.is_dir():
            expanded.extend(
                sorted(
                    child
                    for child in path.iterdir()
                    if child.is_file() and child.suffix.lower() in {".csv", ".zip"}
                )
            )
        else:
            expanded.append(path)
    return expanded
