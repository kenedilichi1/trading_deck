"""Hand-built bar frames for MarketMap golden tests.

Each bar is drawn around a "mid": high = mid + 0.5, low = mid - 0.5 and open = close = mid,
so swings, closes and true ranges are easy to work out by hand.
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import numpy as np
import pandas as pd

from desk.market_data.domain.bars import validate_bars

START = datetime(2025, 1, 6, tzinfo=UTC)  # a Monday


def mid_bars(
    mids: Sequence[float],
    *,
    start: datetime = START,
    step: timedelta = timedelta(hours=1),
    volumes: Sequence[float] | None = None,
    half_range: float = 0.5,
) -> pd.DataFrame:
    closes = [float(m) for m in mids]
    times = [start + step * i for i in range(len(closes))]
    highs = [c + half_range for c in closes]
    lows = [c - half_range for c in closes]
    return frame(times, closes, highs, lows, closes, volumes)


def frame(
    times: Sequence[datetime],
    opens: Sequence[float],
    highs: Sequence[float],
    lows: Sequence[float],
    closes: Sequence[float],
    volumes: Sequence[float] | None = None,
) -> pd.DataFrame:
    n = len(times)
    vol = np.full(n, 100.0) if volumes is None else np.asarray(volumes, dtype=np.float64)
    cols = {
        "open": np.asarray(opens, dtype=np.float64),
        "high": np.asarray(highs, dtype=np.float64),
        "low": np.asarray(lows, dtype=np.float64),
        "close": np.asarray(closes, dtype=np.float64),
    }
    data = {f"{side}_{k}": v for side in ("bid", "ask") for k, v in cols.items()}
    data["volume"] = vol
    df = pd.DataFrame(data, index=pd.DatetimeIndex(list(times), name="time"))
    return validate_bars(df)


# Uptrend with a final break against it (worked out by hand, fractal_bars=2):
# swing highs at 2 (12.5), 7 (14.5 HH), 12 (16.5 HH), 16 (17.5 HH);
# swing lows at 4 (9.5), 9 (11.5 HL), 14 (13.5 HL);
# BOS up at 11 (close 15 > 14.5) and 16 (close 17 > 16.5); CHoCH down at 19 (13 < 13.5).
UPTREND_MIDS = (10, 11, 12, 11, 10, 11, 13, 14, 13, 12, 13, 15, 16, 15, 14, 15, 17, 16, 15, 13)

# A range: highs at 2, 6, 10 (14.5) and lows at 4, 8, 12 (9.5); last close 13.
RANGE_MIDS = (10, 12, 14, 12, 10, 12, 14, 12, 10, 12, 14, 12, 10, 12, 13)


def zigzag_up_mids(n: int, start: float = 100.0) -> list[float]:
    """Three bars up, two bars down, repeated: higher highs and higher lows."""
    pattern = (1.0, 1.0, 1.0, -1.0, -1.0)
    mids = [start]
    for i in range(1, n):
        mids.append(mids[-1] + pattern[i % len(pattern)])
    return mids


def zigzag_down_mids(n: int, start: float = 200.0) -> list[float]:
    return [2 * start - m for m in zigzag_up_mids(n, start)]
