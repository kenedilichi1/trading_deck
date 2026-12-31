"""Momentum (rate of change), volatility (ATR percentile), and regime classification."""

from dataclasses import dataclass
from enum import StrEnum

import numpy as np

from desk.strategies.domain.indicators import FloatArray, adx, atr
from desk.strategies.domain.structure.series import PriceSeries


class MarketRegime(StrEnum):
    TREND = "trend"
    RANGE = "range"
    VOLATILE = "volatile"


@dataclass(frozen=True)
class MomentumVolatility:
    """Causal momentum, volatility, and regime snapshot."""

    roc_pct: float | None
    atr: float | None
    atr_pct: float | None
    atr_percentile: float | None
    adx: float | None
    regime: MarketRegime
    regime_reason: str


def empty_momentum_volatility() -> MomentumVolatility:
    return MomentumVolatility(
        roc_pct=None,
        atr=None,
        atr_pct=None,
        atr_percentile=None,
        adx=None,
        regime=MarketRegime.RANGE,
        regime_reason="insufficient_bars",
    )


def analyze_momentum_volatility(
    series: PriceSeries,
    *,
    roc_period: int = 10,
    atr_period: int = 14,
    adx_period: int = 14,
    atr_percentile_lookback: int = 100,
    trend_adx_threshold: float = 25.0,
    volatile_atr_percentile: float = 85.0,
    atr_series: FloatArray | None = None,
) -> MomentumVolatility:
    """Compute ROC, ATR percentile, ADX, and regime label strictly from bars [0..n-1]."""
    n = len(series)
    if n == 0:
        return empty_momentum_volatility()

    # Rate of change (%)
    roc_pct: float | None = None
    if roc_period >= 1 and n > roc_period:
        prev_close = float(series.close[n - 1 - roc_period])
        curr_close = float(series.close[-1])
        if prev_close > 0.0:
            roc_pct = (curr_close - prev_close) / prev_close * 100.0

    # ATR and ATR percentile over lookback
    atr_arr = (
        atr_series
        if atr_series is not None
        else atr(series.high, series.low, series.close, atr_period)
    )
    curr_atr_raw = float(atr_arr[-1])
    curr_atr: float | None = curr_atr_raw if np.isfinite(curr_atr_raw) else None

    curr_close = float(series.close[-1])
    atr_pct: float | None = (
        (curr_atr / curr_close * 100.0) if (curr_atr is not None and curr_close > 0.0) else None
    )

    atr_percentile: float | None = None
    if curr_atr is not None:
        window = atr_arr[max(0, n - atr_percentile_lookback) : n]
        valid = window[np.isfinite(window)]
        if len(valid) >= 2:
            less = float(np.sum(valid < curr_atr))
            equal = float(np.sum(valid == curr_atr))
            atr_percentile = (less + 0.5 * equal) / len(valid) * 100.0

    # ADX
    adx_arr = adx(series.high, series.low, series.close, adx_period)
    curr_adx_raw = float(adx_arr[-1])
    curr_adx: float | None = curr_adx_raw if np.isfinite(curr_adx_raw) else None

    # Regime classification: volatile takes priority over trend, else range.
    if atr_percentile is not None and atr_percentile >= volatile_atr_percentile:
        regime = MarketRegime.VOLATILE
        reason = f"atr_percentile {atr_percentile:.1f} >= {volatile_atr_percentile:.1f}"
    elif curr_adx is not None and curr_adx >= trend_adx_threshold:
        regime = MarketRegime.TREND
        reason = f"adx {curr_adx:.1f} >= {trend_adx_threshold:.1f}"
    elif curr_adx is None and curr_atr is None:
        regime = MarketRegime.RANGE
        reason = "insufficient_bars"
    else:
        regime = MarketRegime.RANGE
        adx_txt = f"{curr_adx:.1f}" if curr_adx is not None else "n/a"
        reason = f"adx {adx_txt} < {trend_adx_threshold:.1f}"

    return MomentumVolatility(
        roc_pct=roc_pct,
        atr=curr_atr,
        atr_pct=atr_pct,
        atr_percentile=atr_percentile,
        adx=curr_adx,
        regime=regime,
        regime_reason=reason,
    )
