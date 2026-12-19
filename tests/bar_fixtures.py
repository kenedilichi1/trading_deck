"""Synthetic bar frames for tests. Every frame passes validate_bars."""

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Final

import numpy as np
import pandas as pd

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.bars import validate_bars
from desk.market_data.domain.calendar import session_open

_GAPPY_VOLATILITY: Final = {
    Timeframe.M15: 0.0003,
    Timeframe.H1: 0.0006,
    Timeframe.H4: 0.0012,
    Timeframe.D1: 0.005,
}
_FIRST_TRADE_DATE: Final = date(2024, 1, 8)  # a Monday: the session opens Sunday 17:00 NY


def _fx_week_open_times(n: int, timeframe: Timeframe) -> pd.DatetimeIndex:
    """The first `n` bar open times from Monday 2024-01-08's session, Sunday 17:00 to
    Friday 17:00 New York, aligned like the desk's bars (UTC for M15/H1, NY close for
    H4/D1). Crosses the March US DST change when long enough."""
    times: list[pd.Timestamp] = []
    day = _FIRST_TRADE_DATE
    step = timeframe.duration
    while len(times) < n:
        if day.weekday() < 5:
            start, end = session_open(day), session_open(day + timedelta(days=1))
            # H4/D1 start at the session open; M15/H1 at the first UTC step boundary.
            new_york_aligned = timeframe in (Timeframe.H4, Timeframe.D1)
            t = start if new_york_aligned else start.ceil(step)
            while t < end and len(times) < n:
                times.append(t)
                t += step
        day += timedelta(days=1)
    return pd.DatetimeIndex(times, name="time")


def gappy_bars(n: int, timeframe: Timeframe, *, seed: int = 0) -> pd.DataFrame:
    """A reproducible FX-like frame for property tests: no bars at the weekend, every open
    away from the previous close (wide gaps after weekends), and a spread that varies
    within and between bars, now and then several pips wide."""
    rng = np.random.default_rng(seed)
    vol = _GAPPY_VOLATILITY[timeframe]
    index = _fx_week_open_times(n, timeframe)
    after_weekend = np.concatenate([[False], (index[1:] - index[:-1]) > pd.Timedelta(hours=40)])
    gaps = rng.normal(0.0, vol * 0.3, n)
    gaps[after_weekend] = rng.normal(0.0, vol * 3, int(after_weekend.sum()))
    gaps[0] = 0.0
    moves = rng.normal(0.0, vol, n)
    closes = np.maximum(1.10 + np.cumsum(gaps + moves), 0.5)
    opens = np.concatenate([[1.10], closes[:-1] + gaps[1:]])
    opens = np.maximum(opens, 0.5)
    highs = np.maximum(opens, closes) + np.abs(rng.normal(0.0, vol / 2, n))
    lows = np.minimum(opens, closes) - np.abs(rng.normal(0.0, vol / 2, n))

    def spread() -> np.ndarray[tuple[int], np.dtype[np.float64]]:
        base = 0.00005 + rng.gamma(2.0, 0.00002, n)
        wide = rng.random(n) < 0.05
        return np.asarray(np.where(wide, base * 6, base), dtype=np.float64)

    ask_open, ask_close = opens + spread(), closes + spread()
    frame = pd.DataFrame(
        {
            "bid_open": opens,
            "bid_high": highs,
            "bid_low": lows,
            "bid_close": closes,
            "ask_open": ask_open,
            "ask_high": np.maximum.reduce([ask_open, ask_close, highs + spread()]),
            "ask_low": np.minimum.reduce([ask_open, ask_close, lows + spread()]),
            "ask_close": ask_close,
            "volume": 100.0,
        },
        index=index,
    )
    return validate_bars(frame)


def bars_from_ohlc(
    rows: Sequence[tuple[float, float, float, float]],
    *,
    start: str = "2024-01-01 00:00",
    freq: str = "1h",
    spread: float = 0.0001,
    volume: float = 100.0,
) -> pd.DataFrame:
    """Hand-crafted bid OHLC rows; ask = bid + spread on every field."""
    index = pd.date_range(start, periods=len(rows), freq=freq, tz="UTC", name="time")
    bid = np.asarray(rows, dtype=np.float64).reshape(len(rows), 4)
    frame = pd.DataFrame(
        {
            "bid_open": bid[:, 0],
            "bid_high": bid[:, 1],
            "bid_low": bid[:, 2],
            "bid_close": bid[:, 3],
            "ask_open": bid[:, 0] + spread,
            "ask_high": bid[:, 1] + spread,
            "ask_low": bid[:, 2] + spread,
            "ask_close": bid[:, 3] + spread,
            "volume": volume,
        },
        index=index,
    )
    return validate_bars(frame)


def bars_from_closes(
    closes: Sequence[float], *, wick: float = 0.0005, **kwargs: object
) -> pd.DataFrame:
    """Each bar opens at the previous close; high/low extend `wick` beyond the body."""
    rows = []
    prev = closes[0]
    for close in closes:
        o, c = prev, close
        rows.append((o, max(o, c) + wick, min(o, c) - wick, c))
        prev = close
    return bars_from_ohlc(rows, **kwargs)  # type: ignore[arg-type]


def random_walk_bars(
    n: int,
    *,
    seed: int = 0,
    start_price: float = 1.10,
    volatility: float = 0.0008,
    start: str = "2024-01-01 00:00",
    freq: str = "1h",
    spread: float = 0.0001,
) -> pd.DataFrame:
    """A reproducible random walk with realistic-looking wicks, for property tests."""
    rng = np.random.default_rng(seed)
    closes = start_price + np.cumsum(rng.normal(0.0, volatility, n))
    closes = np.maximum(closes, 0.5)
    opens = np.concatenate([[start_price], closes[:-1]])
    wick_up = np.abs(rng.normal(0.0, volatility / 2, n))
    wick_down = np.abs(rng.normal(0.0, volatility / 2, n))
    rows = [
        (o, max(o, c) + up, min(o, c) - down, c)
        for o, c, up, down in zip(opens, closes, wick_up, wick_down, strict=True)
    ]
    return bars_from_ohlc(rows, start=start, freq=freq, spread=spread)
