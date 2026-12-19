"""Technical indicators on float64 arrays. Pure numpy/pandas; no TA-Lib at runtime.

Callers pass bid prices (the bar frame's bid_* columns). Every output has the input's
length and is NaN during warm-up. Values at bar i use only inputs [0..i], so computing
on a prefix of the data gives the same values as computing on all of it.

Warm-up and seeding follow TA-Lib (the test oracle) exactly:
- SMA, EMA, Bollinger: first value at index period-1. EMA is seeded with the SMA of
  the first `period` values.
- True range needs the previous close, so it starts at index 1. ATR and RSI start at
  index `period`, seeded with the plain mean of the first `period` values, then use
  Wilder's smoothing.
- ADX starts at index 2*period-1 (TA-Lib's seeding of the smoothed sums).
- RSI is 50 when there has been no movement at all; DX is 0 when +DI and -DI are both 0.

Two channel definitions, used for different jobs:
- Donchian levels (breakouts, channel trailing) cover the PREVIOUS `lookback` bars and
  exclude the current one, so "close breaks the channel" can be true.
- Swing levels (swing stops) cover the last `lookback` bars INCLUDING the current one,
  which has closed when a signal on it is evaluated.
"""

from typing import Literal, NamedTuple

import numpy as np
import numpy.typing as npt
import pandas as pd

FloatArray = npt.NDArray[np.float64]
MaType = Literal["sma", "ema"]


class BollingerBands(NamedTuple):
    lower: FloatArray
    middle: FloatArray
    upper: FloatArray


def _check(value: int, minimum: int, name: str = "period") -> None:
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}, got {value}")


def _nans(n: int) -> FloatArray:
    return np.full(n, np.nan, dtype=np.float64)


def _smooth(values: FloatArray, alpha: float, seed_index: int, seed: float) -> FloatArray:
    """Exponential smoothing that starts at `seed_index` with value `seed`:
    out[k] = (1 - alpha) * out[k-1] + alpha * values[k] for k > seed_index; NaN before.
    """
    out = _nans(len(values))
    if len(values) <= seed_index:
        return out
    out[seed_index] = seed
    out[seed_index + 1 :] = values[seed_index + 1 :]
    smoothed = pd.Series(out).ewm(alpha=alpha, adjust=False).mean().to_numpy(np.float64, copy=True)
    smoothed[:seed_index] = np.nan
    return smoothed


def _wilder(values: FloatArray, period: int, seed_index: int, seed: float) -> FloatArray:
    return _smooth(values, 1.0 / period, seed_index, seed)


def sma(values: FloatArray, period: int) -> FloatArray:
    _check(period, 1)
    return pd.Series(values).rolling(period).mean().to_numpy(np.float64)


def ema(values: FloatArray, period: int) -> FloatArray:
    _check(period, 1)
    if len(values) < period:
        return _nans(len(values))
    seed = float(np.mean(values[:period]))
    return _smooth(values, 2.0 / (period + 1), period - 1, seed)


def moving_average(values: FloatArray, period: int, ma_type: MaType) -> FloatArray:
    return sma(values, period) if ma_type == "sma" else ema(values, period)


def true_range(high: FloatArray, low: FloatArray, close: FloatArray) -> FloatArray:
    prev_close = np.concatenate([[np.nan], close[:-1]])
    ranges = np.vstack([high - low, np.abs(high - prev_close), np.abs(low - prev_close)])
    out = ranges.max(axis=0)
    out[:1] = np.nan
    return out


def atr(high: FloatArray, low: FloatArray, close: FloatArray, period: int) -> FloatArray:
    """Wilder's average true range."""
    _check(period, 1)
    tr = true_range(high, low, close)
    if len(tr) <= period:
        return _nans(len(tr))
    return _wilder(tr, period, period, float(np.mean(tr[1 : period + 1])))


def rsi(close: FloatArray, period: int) -> FloatArray:
    """Wilder's relative strength index, 0..100."""
    _check(period, 2)
    if len(close) <= period:
        return _nans(len(close))
    change = np.diff(close, prepend=np.nan)
    gain, loss = np.clip(change, 0.0, None), np.clip(-change, 0.0, None)
    avg_gain = _wilder(gain, period, period, float(np.mean(gain[1 : period + 1])))
    avg_loss = _wilder(loss, period, period, float(np.mean(loss[1 : period + 1])))
    total = avg_gain + avg_loss
    with np.errstate(invalid="ignore", divide="ignore"):
        out = np.where(total > 0, 100.0 * avg_gain / total, 50.0)
    out[np.isnan(total)] = np.nan
    return out.astype(np.float64)


def adx(high: FloatArray, low: FloatArray, close: FloatArray, period: int) -> FloatArray:
    """Wilder's average directional index, seeded as TA-Lib does."""
    _check(period, 2)
    n = len(close)
    if n < 2 * period:
        return _nans(n)
    up = np.diff(high, prepend=np.nan)
    down = -np.diff(low, prepend=np.nan)
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    tr = true_range(high, low, close)

    # TA-Lib seeds the smoothed sums with the first period-1 values (bars 1..period-1).
    # Dividing those sums by `period` turns its update rule into plain Wilder smoothing.
    def smoothed(x: FloatArray) -> FloatArray:
        return _wilder(x, period, period - 1, float(np.sum(x[1:period])) / period)

    s_plus, s_minus, s_tr = smoothed(plus_dm), smoothed(minus_dm), smoothed(tr)
    with np.errstate(invalid="ignore", divide="ignore"):
        plus_di = np.where(s_tr > 0, s_plus / s_tr, 0.0)
        minus_di = np.where(s_tr > 0, s_minus / s_tr, 0.0)
        di_sum = plus_di + minus_di
        dx = np.where(di_sum > 0, 100.0 * np.abs(plus_di - minus_di) / di_sum, 0.0)
    first = 2 * period - 1
    return _wilder(dx, period, first, float(np.mean(dx[period : first + 1])))


def bollinger_bands(close: FloatArray, period: int, num_std: float) -> BollingerBands:
    """SMA middle band +/- num_std population standard deviations (ddof=0, as TA-Lib)."""
    _check(period, 2)
    rolling = pd.Series(close).rolling(period)
    middle = rolling.mean().to_numpy(np.float64)
    std = rolling.std(ddof=0).to_numpy(np.float64)
    return BollingerBands(middle - num_std * std, middle, middle + num_std * std)


def donchian_high(high: FloatArray, lookback: int) -> FloatArray:
    """Highest high of the previous `lookback` bars, excluding the current bar."""
    _check(lookback, 1, "lookback")
    return pd.Series(high).rolling(lookback).max().shift(1).to_numpy(np.float64)


def donchian_low(low: FloatArray, lookback: int) -> FloatArray:
    """Lowest low of the previous `lookback` bars, excluding the current bar."""
    _check(lookback, 1, "lookback")
    return pd.Series(low).rolling(lookback).min().shift(1).to_numpy(np.float64)


def swing_high(high: FloatArray, lookback: int) -> FloatArray:
    """Highest high of the last `lookback` bars, including the current bar."""
    _check(lookback, 1, "lookback")
    return pd.Series(high).rolling(lookback).max().to_numpy(np.float64)


def swing_low(low: FloatArray, lookback: int) -> FloatArray:
    """Lowest low of the last `lookback` bars, including the current bar."""
    _check(lookback, 1, "lookback")
    return pd.Series(low).rolling(lookback).min().to_numpy(np.float64)
