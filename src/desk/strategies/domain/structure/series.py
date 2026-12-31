"""Pure-domain OHLCV price series wrapper for MarketMap calculations."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

import numpy as np
import pandas as pd

from desk.market_data.domain.bar import Bar, Timeframe
from desk.strategies.domain.indicators import FloatArray


def to_price_decimal(value: float) -> Decimal:
    """Convert a finite float price into an exact Decimal."""
    return Decimal(str(float(value)))


def _empty_array() -> FloatArray:
    return np.empty(0, dtype=np.float64)


@dataclass(frozen=True)
class PriceSeries:
    """Causal, immutable OHLCV arrays indexed by UTC bar open times."""

    times: tuple[datetime, ...]
    open: FloatArray
    high: FloatArray
    low: FloatArray
    close: FloatArray
    volume: FloatArray
    timeframe: Timeframe | None = None

    def __len__(self) -> int:
        return len(self.times)

    def head(self, count: int) -> "PriceSeries":
        """Return the prefix containing the first `count` bars."""
        n = max(0, min(count, len(self.times)))
        return PriceSeries(
            times=self.times[:n],
            open=self.open[:n],
            high=self.high[:n],
            low=self.low[:n],
            close=self.close[:n],
            volume=self.volume[:n],
            timeframe=self.timeframe,
        )

    def closed_by(self, as_of_time: datetime, timeframe: Timeframe) -> "PriceSeries":
        """Return the prefix of bars fully closed at or before `as_of_time`."""
        duration = timeframe.duration
        count = 0
        for open_time in self.times:
            if open_time + duration <= as_of_time:
                count += 1
            else:
                break
        return self.head(count)

    @classmethod
    def empty(cls, *, timeframe: Timeframe | None = None) -> "PriceSeries":
        return cls(
            times=(),
            open=_empty_array(),
            high=_empty_array(),
            low=_empty_array(),
            close=_empty_array(),
            volume=_empty_array(),
            timeframe=timeframe,
        )

    @classmethod
    def from_frame(
        cls,
        df: pd.DataFrame,
        *,
        timeframe: Timeframe | None = None,
    ) -> "PriceSeries":
        if df.empty:
            return cls.empty(timeframe=timeframe)
        times = tuple(ts.to_pydatetime().astimezone(UTC) for ts in df.index)
        return cls(
            times=times,
            open=df["bid_open"].to_numpy(dtype=np.float64, copy=True),
            high=df["bid_high"].to_numpy(dtype=np.float64, copy=True),
            low=df["bid_low"].to_numpy(dtype=np.float64, copy=True),
            close=df["bid_close"].to_numpy(dtype=np.float64, copy=True),
            volume=df["volume"].to_numpy(dtype=np.float64, copy=True),
            timeframe=timeframe,
        )

    @classmethod
    def from_bars(
        cls,
        bars: Sequence[Bar],
        *,
        timeframe: Timeframe | None = None,
    ) -> "PriceSeries":
        if not bars:
            return cls.empty(timeframe=timeframe)
        resolved_tf = timeframe if timeframe is not None else bars[0].timeframe
        return cls(
            times=tuple(b.open_time.astimezone(UTC) for b in bars),
            open=np.array([float(b.open) for b in bars], dtype=np.float64),
            high=np.array([float(b.high) for b in bars], dtype=np.float64),
            low=np.array([float(b.low) for b in bars], dtype=np.float64),
            close=np.array([float(b.close) for b in bars], dtype=np.float64),
            volume=np.array([float(b.volume) for b in bars], dtype=np.float64),
            timeframe=resolved_tf,
        )


BarInput = pd.DataFrame | Sequence[Bar] | PriceSeries


def coerce_series(
    bars: BarInput,
    *,
    timeframe: Timeframe | None = None,
) -> PriceSeries:
    """Convert a DataFrame bar frame, Sequence[Bar], or PriceSeries into a PriceSeries."""
    if isinstance(bars, PriceSeries):
        if timeframe is not None and bars.timeframe is None:
            return PriceSeries(
                times=bars.times,
                open=bars.open,
                high=bars.high,
                low=bars.low,
                close=bars.close,
                volume=bars.volume,
                timeframe=timeframe,
            )
        return bars
    if isinstance(bars, pd.DataFrame):
        return PriceSeries.from_frame(bars, timeframe=timeframe)
    return PriceSeries.from_bars(bars, timeframe=timeframe)
