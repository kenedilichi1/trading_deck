"""The bar frame: the shared format for price history across the desk.

A bar frame is a pandas DataFrame with:
- index: tz-aware UTC DatetimeIndex named "time", the bar's OPEN time, strictly increasing
- columns (float64, in this order): bid and ask OHLC, plus tick volume

Research code works on float64 arrays for speed. Money and order sizes at the broker
boundary stay Decimal (see trading).
"""

from typing import Final

import numpy as np
import pandas as pd

BAR_COLUMNS: Final = (
    "bid_open",
    "bid_high",
    "bid_low",
    "bid_close",
    "ask_open",
    "ask_high",
    "ask_low",
    "ask_close",
    "volume",
)
_PRICE_COLUMNS: Final = BAR_COLUMNS[:-1]


class InvalidBars(ValueError):
    pass


def to_utc[Moments: (pd.DatetimeIndex, pd.Timestamp)](moments: Moments) -> Moments:
    """`moments` in UTC: a naive time is read as UTC (never as local time), an aware one is
    converted to the same instant. Takes an index or a single timestamp."""
    if moments.tzinfo is None:
        return moments.tz_localize("UTC")
    return moments.tz_convert("UTC")


def empty_bars() -> pd.DataFrame:
    index = pd.DatetimeIndex([], tz="UTC", name="time")
    return pd.DataFrame({c: pd.Series(dtype=np.float64) for c in BAR_COLUMNS}, index=index)


def _validate_columns(df: pd.DataFrame) -> None:
    missing = set(BAR_COLUMNS) - set(df.columns)
    extra = set(df.columns) - set(BAR_COLUMNS)
    if missing or extra:
        raise InvalidBars(f"columns: missing {sorted(missing)}, unexpected {sorted(extra)}")


def _validate_index(index: pd.Index) -> None:
    if not isinstance(index, pd.DatetimeIndex) or index.tz is None:
        raise InvalidBars("index must be a tz-aware DatetimeIndex")
    if str(index.tz) != "UTC":
        raise InvalidBars(f"index must be in UTC, not {index.tz}")
    if index.name != "time":
        raise InvalidBars(f"index must be named 'time', not {index.name!r}")
    if not index.is_monotonic_increasing or not index.is_unique:
        raise InvalidBars("bar times must be strictly increasing")


def _validate_values(out: pd.DataFrame) -> None:
    if not np.isfinite(out.to_numpy()).all():
        raise InvalidBars("bars contain NaN or infinite values")
    if (out[list(_PRICE_COLUMNS)].to_numpy() <= 0).any():
        raise InvalidBars("prices must be positive")
    if (out["volume"].to_numpy() < 0).any():
        raise InvalidBars("volume cannot be negative")


def _validate_ohlc(out: pd.DataFrame) -> None:
    for side in ("bid", "ask"):
        o, h, low, c = (out[f"{side}_{f}"] for f in ("open", "high", "low", "close"))
        if (h < np.maximum(o, c)).any() or (low > np.minimum(o, c)).any():
            raise InvalidBars(f"{side} high/low inconsistent with open/close")
    for field in ("open", "high", "low", "close"):
        if (out[f"ask_{field}"] < out[f"bid_{field}"]).any():
            raise InvalidBars(f"ask_{field} below bid_{field}")


def validate_bars(df: pd.DataFrame) -> pd.DataFrame:
    """Return a copy in canonical form, or raise InvalidBars describing the first problem."""
    _validate_columns(df)
    _validate_index(df.index)

    out = df.loc[:, list(BAR_COLUMNS)].astype(np.float64)
    _validate_values(out)
    _validate_ohlc(out)
    return out
