"""Pure, causal regime classification and per-regime trade breakdown for M6 research."""

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Literal

import numpy as np
import pandas as pd

from desk.research.domain.result import Trade
from desk.shared.domain.record import Record
from desk.strategies.domain.indicators import adx, atr

Dimension = Literal["trend", "volatility", "session"]

_ADX_TREND_THRESHOLD = 25.0
_INDICATOR_PERIOD = 14
_VOL_MEDIAN_WINDOW = 100
_VOL_MIN_PERIODS = 20

_BUCKET_ORDER: dict[Dimension, tuple[tuple[str, str], ...]] = {
    "trend": (
        ("trending", "Trending (ADX ≥ 25)"),
        ("ranging", "Ranging (ADX < 25)"),
    ),
    "volatility": (
        ("high_vol", "High volatility (ATR ≥ rolling median)"),
        ("low_vol", "Low volatility (ATR < rolling median)"),
    ),
    "session": (
        ("asian", "Asian (00-07 UTC)"),
        ("london", "London (07-13 UTC)"),
        ("ny", "New York (13-21 UTC)"),
        ("rollover", "Rollover (21-00 UTC)"),
    ),
}


class RegimeBucketStats(Record):
    dimension: Dimension
    bucket: str
    label: str
    trades: int
    win_rate_pct: float
    net_pnl: float
    average_r: float
    profit_factor: float | None


def classify_session(ts: datetime) -> str:
    """Classify a UTC timestamp into its FX trading session."""
    hour = ts.astimezone(UTC).hour
    if hour < 7:
        return "asian"
    if hour < 13:
        return "london"
    if hour < 21:
        return "ny"
    return "rollover"


def _compute_stats(
    dimension: Dimension,
    bucket: str,
    label: str,
    trades: list[Trade],
) -> RegimeBucketStats:
    n = len(trades)
    if n == 0:
        return RegimeBucketStats(
            dimension=dimension,
            bucket=bucket,
            label=label,
            trades=0,
            win_rate_pct=0.0,
            net_pnl=0.0,
            average_r=0.0,
            profit_factor=None,
        )
    wins = sum(1 for t in trades if t.pnl > 0)
    gross_profit = sum(t.pnl for t in trades if t.pnl > 0)
    gross_loss = abs(sum(t.pnl for t in trades if t.pnl < 0))
    pf = round(gross_profit / gross_loss, 2) if gross_loss > 0 else None
    return RegimeBucketStats(
        dimension=dimension,
        bucket=bucket,
        label=label,
        trades=n,
        win_rate_pct=round(wins / n * 100.0, 2),
        net_pnl=round(sum(t.pnl for t in trades), 2),
        average_r=round(sum(t.r_multiple for t in trades) / n, 3),
        profit_factor=pf,
    )


def compute_regime_breakdown(
    trades: Sequence[Trade],
    bars: pd.DataFrame,
) -> tuple[RegimeBucketStats, ...]:
    """Group realised trades by causal trend, volatility, and session regimes at signal time."""
    grouped: dict[tuple[Dimension, str], list[Trade]] = {
        (dim, key): [] for dim, items in _BUCKET_ORDER.items() for key, _ in items
    }

    if bars.empty or not trades:
        return tuple(
            _compute_stats(dim, key, label, grouped[(dim, key)])
            for dim, items in _BUCKET_ORDER.items()
            for key, label in items
        )

    high = bars["bid_high"].to_numpy(dtype=np.float64)
    low = bars["bid_low"].to_numpy(dtype=np.float64)
    close = bars["bid_close"].to_numpy(dtype=np.float64)
    adx_vals = adx(high, low, close, _INDICATOR_PERIOD)
    atr_vals = atr(high, low, close, _INDICATOR_PERIOD)
    atr_median = (
        pd.Series(atr_vals)
        .rolling(_VOL_MEDIAN_WINDOW, min_periods=_VOL_MIN_PERIODS)
        .median()
        .to_numpy(dtype=np.float64)
    )

    idx = pd.DatetimeIndex(bars.index)
    idx_utc = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
    pos_by_time: dict[pd.Timestamp, int] = {ts: i for i, ts in enumerate(idx_utc)}

    for trade in trades:
        session_bucket = classify_session(trade.signal_time)
        grouped[("session", session_bucket)].append(trade)

        ts = pd.Timestamp(trade.signal_time)
        ts_utc = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
        bar_pos = pos_by_time.get(ts_utc)
        if bar_pos is None:
            continue

        adx_v = adx_vals[bar_pos]
        if np.isfinite(adx_v):
            trend_bucket = "trending" if adx_v >= _ADX_TREND_THRESHOLD else "ranging"
            grouped[("trend", trend_bucket)].append(trade)

        atr_v = atr_vals[bar_pos]
        med_v = atr_median[bar_pos]
        if np.isfinite(atr_v) and np.isfinite(med_v):
            vol_bucket = "high_vol" if atr_v >= med_v else "low_vol"
            grouped[("volatility", vol_bucket)].append(trade)

    return tuple(
        _compute_stats(dim, key, label, grouped[(dim, key)])
        for dim, items in _BUCKET_ORDER.items()
        for key, label in items
    )
