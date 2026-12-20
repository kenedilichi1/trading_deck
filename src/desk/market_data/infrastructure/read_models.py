"""Read models of market data for the dashboard: bars for the charts, and data freshness."""

from datetime import datetime
from typing import Final

import pandas as pd

from desk.market_data.domain.bar import StoredTimeframe, Timeframe
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

MAX_BARS: Final = 5000
STORED_TIMEFRAMES: Final[tuple[StoredTimeframe, ...]] = ("M1", *Timeframe)


class BarView(Record):
    time: UtcDatetime  # open time
    open: str  # bid prices
    high: str
    low: str
    close: str
    volume: int


class BarsView(Record):
    symbol: str
    timeframe: str
    bars: list[BarView]


class FreshnessView(Record):
    symbol: str
    timeframe: str
    last_bar_time: UtcDatetime  # open time of the newest stored bar


def read_bars(
    store: ParquetBarStore,
    symbol: str,
    timeframe: StoredTimeframe,
    start: datetime | None,
    end: datetime | None,
) -> BarsView:
    """Bars with open time in [start, end), at most the newest MAX_BARS."""
    frame = store.read(symbol, timeframe, start, end).tail(MAX_BARS)
    times = pd.DatetimeIndex(frame.index)
    columns = {name: frame[f"bid_{name}"].to_numpy() for name in ("open", "high", "low", "close")}
    volumes = frame["volume"].to_numpy()
    bars = [
        BarView(
            time=times[i].to_pydatetime(),
            open=_price(columns["open"][i]),
            high=_price(columns["high"][i]),
            low=_price(columns["low"][i]),
            close=_price(columns["close"][i]),
            volume=int(volumes[i]),
        )
        for i in range(len(frame))
    ]
    return BarsView(symbol=symbol, timeframe=str(timeframe), bars=bars)


def data_freshness(store: ParquetBarStore, symbols: list[str]) -> list[FreshnessView]:
    """The newest stored bar per symbol and timeframe; those with no data are left out."""
    found: list[FreshnessView] = []
    for symbol in symbols:
        for timeframe in STORED_TIMEFRAMES:
            last = store.last_bar_time(symbol, timeframe)
            if last is not None:
                found.append(
                    FreshnessView(symbol=symbol, timeframe=str(timeframe), last_bar_time=last)
                )
    return found


def _price(value: float) -> str:
    return f"{value:.5f}"
