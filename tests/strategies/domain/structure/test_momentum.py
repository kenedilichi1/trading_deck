"""Momentum (ROC), volatility (ATR percentile), and regime classification."""

import pytest

from desk.strategies.domain.structure.momentum import (
    MarketRegime,
    analyze_momentum_volatility,
)
from desk.strategies.domain.structure.series import PriceSeries
from tests.strategies.domain.structure.frames import mid_bars


def test_strong_trend_classifies_as_trend_regime() -> None:
    # Steady upward trend over 60 bars -> high ADX, normal ATR percentile.
    mids = [100.0 + i * 1.0 for i in range(60)]
    series = PriceSeries.from_frame(mid_bars(mids, half_range=0.5))
    mv = analyze_momentum_volatility(series, roc_period=10, atr_period=14, adx_period=14)

    assert mv.roc_pct == pytest.approx((159.0 - 149.0) / 149.0 * 100.0)
    assert mv.atr is not None and mv.atr > 0
    assert mv.adx is not None and mv.adx >= 25.0
    assert mv.regime is MarketRegime.TREND


def test_volatility_spike_classifies_as_volatile_regime() -> None:
    # 50 calm bars, then a sudden huge range expansion at the end.
    mids = [100.0 + (i % 2) * 0.5 for i in range(50)]
    df = mid_bars(mids, half_range=0.5)
    # Widen the last 5 bars sharply so ATR jumps to the top of its lookback distribution.
    df.loc[df.index[-5:], ["bid_high", "ask_high"]] = 115.0
    df.loc[df.index[-5:], ["bid_low", "ask_low"]] = 85.0

    series = PriceSeries.from_frame(df)
    mv = analyze_momentum_volatility(series, roc_period=5, atr_period=10, adx_period=10)
    assert mv.atr_percentile is not None and mv.atr_percentile >= 85.0
    assert mv.regime is MarketRegime.VOLATILE


def test_sideways_bars_classify_as_range_regime() -> None:
    mids = [100.0 + (2.0 if i % 4 in (1, 2) else 0.0) for i in range(60)]
    series = PriceSeries.from_frame(mid_bars(mids, half_range=0.5))
    mv = analyze_momentum_volatility(series, roc_period=10, atr_period=14, adx_period=14)
    assert mv.regime is MarketRegime.RANGE


def test_too_few_bars_returns_range_without_crash() -> None:
    series = PriceSeries.from_frame(mid_bars([100.0, 101.0]))
    mv = analyze_momentum_volatility(series)
    assert mv.roc_pct is None
    assert mv.atr is None
    assert mv.atr_percentile is None
    assert mv.adx is None
    assert mv.regime is MarketRegime.RANGE
