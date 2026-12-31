"""Funding rate and open interest crowding & squeeze-risk flags."""

from datetime import timedelta
from decimal import Decimal

import pytest

from desk.market_data.domain.funding import FundingRate
from desk.strategies.domain.structure.positioning import (
    FundingSnapshot,
    OpenInterestSnapshot,
    analyze_positioning,
)
from desk.strategies.domain.structure.series import PriceSeries
from tests.strategies.domain.structure.frames import START, mid_bars


def test_missing_funding_and_oi_returns_neutral_summary() -> None:
    series = PriceSeries.from_frame(mid_bars([100.0, 102.0, 105.0]))
    summary = analyze_positioning(series, funding=None, open_interest=None)
    assert summary.latest_funding_rate is None
    assert summary.oi_change_pct is None
    assert summary.crowded_longs is False
    assert summary.crowded_shorts is False
    assert summary.leveraged_squeeze_risk is False


def test_crowded_longs_and_leveraged_squeeze_risk_flags() -> None:
    # 5 hourly bars: price rises +5% (100 -> 105).
    series = PriceSeries.from_frame(mid_bars([100.0, 101.0, 102.0, 104.0, 105.0]))
    as_of_time = series.times[-1]

    funding = [
        FundingRate(symbol="BTCUSDT", funding_time=START, rate=Decimal("0.0001")),
        FundingRate(
            symbol="BTCUSDT",
            funding_time=as_of_time,
            rate=Decimal("0.0008"),
        ),
        # Future funding point must be ignored!
        FundingRate(
            symbol="BTCUSDT",
            funding_time=as_of_time + timedelta(hours=8),
            rate=Decimal("-0.0050"),
        ),
    ]
    oi = [
        OpenInterestSnapshot(time=START, open_interest=Decimal("1000")),
        OpenInterestSnapshot(time=as_of_time, open_interest=Decimal("1100")),  # +10%
        # Future OI point must be ignored!
        OpenInterestSnapshot(
            time=as_of_time + timedelta(hours=1),
            open_interest=Decimal("500"),
        ),
    ]

    summary = analyze_positioning(
        series,
        funding=funding,
        open_interest=oi,
        lookback_bars=4,
    )
    assert summary.latest_funding_rate == Decimal("0.0008")
    assert summary.price_change_pct == pytest.approx(5.0)
    assert summary.oi_change_pct == pytest.approx(10.0)
    assert summary.crowded_longs is True
    assert summary.crowded_shorts is False
    assert summary.leveraged_squeeze_risk is True
    assert any("crowded_longs" in r for r in summary.reasons)
    assert any("leveraged_squeeze_risk" in r for r in summary.reasons)


def test_crowded_shorts_flag_with_funding_snapshot() -> None:
    series = PriceSeries.from_frame(mid_bars([100.0, 98.0, 95.0]))
    funding = [FundingSnapshot(time=series.times[-1], rate=Decimal("-0.0009"))]
    summary = analyze_positioning(series, funding=funding, open_interest=None)
    assert summary.crowded_shorts is True
    assert summary.crowded_longs is False
    assert summary.leveraged_squeeze_risk is False
