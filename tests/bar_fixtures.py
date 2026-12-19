"""Synthetic bar frames for tests. Every frame passes validate_bars."""

from collections.abc import Sequence

import numpy as np
import pandas as pd

from desk.market_data.domain.bars import validate_bars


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
