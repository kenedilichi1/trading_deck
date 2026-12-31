"""Volume analysis: relative volume ratio and high-volume price nodes."""

from decimal import Decimal

import pytest

from desk.strategies.domain.structure.series import PriceSeries
from desk.strategies.domain.structure.volume import analyze_volume
from tests.strategies.domain.structure.frames import mid_bars


def test_relative_volume_equals_current_over_rolling_average() -> None:
    vols = [100.0] * 19 + [300.0]
    series = PriceSeries.from_frame(mid_bars([10.0 + i * 0.5 for i in range(20)], volumes=vols))
    summary = analyze_volume(series, avg_window=20, profile_lookback=20)
    # Average of 19*100 + 300 = 2200 / 20 = 110.0
    assert summary.current_volume == pytest.approx(300.0)
    assert summary.average_volume == pytest.approx(110.0)
    assert summary.relative_volume == pytest.approx(300.0 / 110.0)


def test_volume_profile_identifies_high_volume_node_and_poc() -> None:
    # Prices span 100..110, with massive volume concentrated around 102.
    mids = [100.0, 102.0, 102.0, 102.0, 105.0, 108.0, 110.0]
    vols = [10.0, 500.0, 500.0, 500.0, 10.0, 10.0, 10.0]
    series = PriceSeries.from_frame(mid_bars(mids, volumes=vols))
    summary = analyze_volume(series, avg_window=5, profile_lookback=20, profile_bins=10)

    assert summary.point_of_control is not None
    assert Decimal("101.0") <= summary.point_of_control <= Decimal("103.0")
    assert len(summary.high_volume_nodes) >= 1
    top_node = summary.high_volume_nodes[0]
    assert top_node.low <= Decimal("102.0") <= top_node.high
    assert top_node.share > 0.8


def test_zero_volume_returns_none_ratio_and_no_nodes() -> None:
    series = PriceSeries.from_frame(mid_bars([10.0, 11.0, 12.0], volumes=[0.0, 0.0, 0.0]))
    summary = analyze_volume(series, avg_window=3, profile_lookback=10)
    assert summary.current_volume == 0.0
    assert summary.average_volume == 0.0
    assert summary.relative_volume is None
    assert summary.high_volume_nodes == ()
    assert summary.point_of_control is None


def test_too_few_bars_for_average_returns_none_average() -> None:
    series = PriceSeries.from_frame(mid_bars([10.0, 11.0], volumes=[50.0, 60.0]))
    summary = analyze_volume(series, avg_window=20)
    assert summary.current_volume == pytest.approx(60.0)
    assert summary.average_volume is None
    assert summary.relative_volume is None
