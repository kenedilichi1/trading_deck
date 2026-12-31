"""Multiple-timeframe alignment: D1 direction, H4 setup, H1 timing, strictly causal."""

from datetime import timedelta

from desk.strategies.domain.structure.market_map import MarketMapParams
from desk.strategies.domain.structure.mtf import align_timeframes
from desk.strategies.domain.structure.swings import Trend
from tests.strategies.domain.structure.frames import (
    START,
    mid_bars,
    zigzag_down_mids,
    zigzag_up_mids,
)


def test_all_three_timeframes_uptrend_is_aligned_long() -> None:
    # 30 days of D1, 180 bars of H4, 720 bars of H1 all starting at START.
    d1 = mid_bars(zigzag_up_mids(30, start=100.0), start=START, step=timedelta(days=1))
    h4 = mid_bars(zigzag_up_mids(180, start=100.0), start=START, step=timedelta(hours=4))
    h1 = mid_bars(zigzag_up_mids(720, start=100.0), start=START, step=timedelta(hours=1))

    params = MarketMapParams(fractal_bars=2, swing_atr_multiple=0.0)
    alignment = align_timeframes(d1, h4, h1, params=params)

    assert alignment.d1_trend is Trend.UP
    assert alignment.h4_trend is Trend.UP
    assert alignment.h1_trend is Trend.UP
    assert alignment.aligned_long is True
    assert alignment.aligned_short is False


def test_mtf_alignment_excludes_unclosed_higher_timeframe_bars() -> None:
    # Build 20 days of D1, 120 bars of H4, 480 bars of H1.
    d1 = mid_bars(zigzag_up_mids(20, start=100.0), start=START, step=timedelta(days=1))
    h4 = mid_bars(zigzag_up_mids(120, start=100.0), start=START, step=timedelta(hours=4))
    h1 = mid_bars(zigzag_up_mids(480, start=100.0), start=START, step=timedelta(hours=1))

    # Pick an H1 bar at day 15, hour 10 (open=10:00, close=11:00).
    # The day-15 D1 bar closes at day 16 00:00, so it MUST NOT be used!
    # The day-15 08:00 H4 bar closes at 12:00 (> 11:00), so it MUST NOT be used!
    h1_index = 15 * 24 + 10
    params = MarketMapParams(fractal_bars=2, swing_atr_multiple=0.0)
    baseline = align_timeframes(d1, h4, h1, as_of_index=h1_index, params=params)

    assert baseline.as_of_time == START + timedelta(days=15, hours=11)
    # Latest closed D1 bar opened on day 14 (closed at day 15 00:00).
    assert baseline.d1_bar_time == START + timedelta(days=14)
    # Latest closed H4 bar opened on day 15 04:00 (closed at day 15 08:00).
    assert baseline.h4_bar_time == START + timedelta(days=15, hours=4)

    # Perturb the still-open D1 bar (day 15+) and still-open H4 bar (day 15 08:00+)
    # into a massive crash: alignment at h1_index MUST NOT change.
    d1_perturbed = d1.copy()
    d1_perturbed.iloc[15:, :8] = 1.0
    h4_perturbed = h4.copy()
    h4_perturbed.iloc[15 * 6 + 2 :, :8] = 1.0
    h1_perturbed = h1.copy()
    h1_perturbed.iloc[h1_index + 1 :, :8] = 1.0

    after_perturbation = align_timeframes(
        d1_perturbed,
        h4_perturbed,
        h1_perturbed,
        as_of_index=h1_index,
        params=params,
    )
    assert after_perturbation == baseline


def test_downtrend_across_all_timeframes_is_aligned_short() -> None:
    d1 = mid_bars(zigzag_down_mids(30, start=200.0), start=START, step=timedelta(days=1))
    h4 = mid_bars(zigzag_down_mids(180, start=200.0), start=START, step=timedelta(hours=4))
    h1 = mid_bars(zigzag_down_mids(720, start=200.0), start=START, step=timedelta(hours=1))

    params = MarketMapParams(fractal_bars=2, swing_atr_multiple=0.0)
    alignment = align_timeframes(d1, h4, h1, params=params)
    assert alignment.aligned_short is True
    assert alignment.aligned_long is False
