"""Support and resistance zones: swing clusters, prior day/week levels, round numbers."""

from datetime import timedelta
from decimal import Decimal

import numpy as np

from desk.strategies.domain.structure.series import PriceSeries
from desk.strategies.domain.structure.swings import detect_swings
from desk.strategies.domain.structure.zones import (
    ZoneKind,
    ZoneSource,
    detect_zones,
)
from tests.strategies.domain.structure.frames import RANGE_MIDS, mid_bars


def test_golden_range_clusters_swings_into_support_and_resistance() -> None:
    series = PriceSeries.from_frame(mid_bars(RANGE_MIDS))
    atr = np.full(len(series), 1.0)
    swings = detect_swings(series, atr, fractal_bars=2, atr_multiple=0.0)
    zones = detect_zones(series, swings, current_atr=1.0, include_round_numbers=False)

    swing_zones = [z for z in zones if ZoneSource.SWING_CLUSTER in z.sources]
    assert len(swing_zones) == 2

    support, resistance = swing_zones
    assert support.kind is ZoneKind.SUPPORT
    assert support.low == Decimal("9.5")
    assert support.high == Decimal("9.5")
    assert support.touches == 3
    assert support.last_touch_index == 12
    assert 0.0 < support.strength <= 1.0

    assert resistance.kind is ZoneKind.RESISTANCE
    assert resistance.low == Decimal("14.5")
    assert resistance.high == Decimal("14.5")
    assert resistance.touches == 3
    assert resistance.last_touch_index == 10
    assert 0.0 < resistance.strength <= 1.0


def test_higher_volume_and_more_recent_touches_increase_zone_strength() -> None:
    # Two identical swing clusters except the second has higher volume at touches.
    low_vol = [100.0] * len(RANGE_MIDS)
    high_vol = [100.0] * len(RANGE_MIDS)
    for idx in (4, 8, 12):
        high_vol[idx] = 300.0

    s_low = PriceSeries.from_frame(mid_bars(RANGE_MIDS, volumes=low_vol))
    s_high = PriceSeries.from_frame(mid_bars(RANGE_MIDS, volumes=high_vol))
    atr = np.full(len(RANGE_MIDS), 1.0)

    z_low = next(
        z
        for z in detect_zones(
            s_low,
            detect_swings(s_low, atr, fractal_bars=2, atr_multiple=0.0),
            current_atr=1.0,
            include_round_numbers=False,
        )
        if z.kind is ZoneKind.SUPPORT
    )
    z_high = next(
        z
        for z in detect_zones(
            s_high,
            detect_swings(s_high, atr, fractal_bars=2, atr_multiple=0.0),
            current_atr=1.0,
            include_round_numbers=False,
        )
        if z.kind is ZoneKind.SUPPORT
    )
    assert z_high.strength > z_low.strength


def test_prior_day_and_prior_week_high_low_are_causal() -> None:
    # 10 days of H1 bars (240 bars): Monday 2025-01-06 through Wednesday 2025-01-15.
    # Week 1 (days 0..6, bars 0..167): high = 200.5 on day 2, low = 50.5 on day 3.
    # Week 2 day 7 (bars 168..191): mids = 120.
    # Week 2 day 8 (bars 192..215, prior day): high = 135.5, low = 115.5.
    # Week 2 day 9 (bars 216..220, current day): mids = 125.
    mids = [100.0] * 221
    mids[50] = 200.0  # Week 1 high -> 200.5
    mids[75] = 51.0  # Week 1 low -> 50.5
    for i in range(168, 192):
        mids[i] = 120.0
    for i in range(192, 216):
        mids[i] = 125.0
    mids[200] = 135.0  # Prior day high -> 135.5
    mids[205] = 116.0  # Prior day low -> 115.5
    for i in range(216, 221):
        mids[i] = 125.0

    series = PriceSeries.from_frame(mid_bars(mids, step=timedelta(hours=1)))
    zones = detect_zones(series, (), current_atr=2.0, include_round_numbers=False)

    day_levels = {z.low for z in zones if ZoneSource.PRIOR_DAY in z.sources}
    week_levels = {z.low for z in zones if ZoneSource.PRIOR_WEEK in z.sources}
    assert day_levels == {Decimal("115.5"), Decimal("135.5")}
    assert week_levels == {Decimal("50.5"), Decimal("200.5")}


def test_round_numbers_near_price_are_included() -> None:
    series = PriceSeries.from_frame(mid_bars([64850.0, 64900.0, 64950.0], half_range=50.0))
    zones = detect_zones(series, (), current_atr=500.0, include_round_numbers=True)
    round_levels = {z.low for z in zones if ZoneSource.ROUND_NUMBER in z.sources}
    assert Decimal("65000") in round_levels
    assert Decimal("64000") in round_levels


def test_empty_or_nan_atr_returns_empty_without_crash() -> None:
    series = PriceSeries.from_frame(mid_bars([10.0, 10.0, 10.0]))
    zones = detect_zones(series, (), current_atr=float("nan"))
    assert zones == ()
