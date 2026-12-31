"""Market structure: confirmed fractal swings, HH/HL/LH/LL labels, trend, BOS and CHoCH."""

from decimal import Decimal

import numpy as np

from desk.strategies.domain.structure.series import PriceSeries
from desk.strategies.domain.structure.swings import (
    BreakKind,
    Direction,
    SwingKind,
    SwingLabel,
    Trend,
    detect_swings,
    structure_breaks,
    trend_of,
)
from tests.strategies.domain.structure.frames import UPTREND_MIDS, mid_bars

WIGGLE_MIDS = (10, 11, 12, 11, 10, 11, 11.75, 11.25, 11.0, 12, 14, 13, 12)


def _summary(swings: tuple[object, ...]) -> list[tuple[str, int, int, Decimal, str | None]]:
    out = []
    for s in swings:
        out.append((s.kind.value, s.index, s.confirmed_at_index, s.price, s.label))  # type: ignore[attr-defined]
    return out


def test_golden_uptrend_swings_are_confirmed_fractals_with_labels() -> None:
    series = PriceSeries.from_frame(mid_bars(UPTREND_MIDS))
    atr = np.full(len(series), 1.0)
    swings = detect_swings(series, atr, fractal_bars=2, atr_multiple=0.0)
    assert _summary(swings) == [
        ("high", 2, 4, Decimal("12.5"), None),
        ("low", 4, 6, Decimal("9.5"), None),
        ("high", 7, 9, Decimal("14.5"), SwingLabel.HH),
        ("low", 9, 11, Decimal("11.5"), SwingLabel.HL),
        ("high", 12, 14, Decimal("16.5"), SwingLabel.HH),
        ("low", 14, 16, Decimal("13.5"), SwingLabel.HL),
        ("high", 16, 18, Decimal("17.5"), SwingLabel.HH),
    ]
    assert swings[0].time == series.times[2]
    assert trend_of(swings) is Trend.UP


def test_golden_breaks_bos_in_trend_and_choch_against_it() -> None:
    series = PriceSeries.from_frame(mid_bars(UPTREND_MIDS))
    swings = detect_swings(series, np.full(len(series), 1.0), fractal_bars=2, atr_multiple=0.0)
    breaks = structure_breaks(series, swings)
    assert [(b.kind, b.direction, b.index, b.level, b.swing_index) for b in breaks] == [
        (BreakKind.BOS, Direction.UP, 11, Decimal("14.5"), 7),
        (BreakKind.BOS, Direction.UP, 16, Decimal("16.5"), 12),
        (BreakKind.CHOCH, Direction.DOWN, 19, Decimal("13.5"), 14),
    ]
    assert breaks[0].close == Decimal("15")
    assert breaks[0].time == series.times[11]


def test_atr_filter_drops_swings_too_close_to_the_previous_opposite_swing() -> None:
    series = PriceSeries.from_frame(mid_bars(WIGGLE_MIDS))
    atr = np.full(len(series), 1.0)
    unfiltered = detect_swings(series, atr, fractal_bars=2, atr_multiple=0.0)
    assert [(s.kind, s.index) for s in unfiltered] == [
        (SwingKind.HIGH, 2),
        (SwingKind.LOW, 4),
        (SwingKind.HIGH, 6),
        (SwingKind.LOW, 8),
        (SwingKind.HIGH, 10),
    ]
    filtered = detect_swings(series, atr, fractal_bars=2, atr_multiple=2.0)
    # low@8 (10.5) is only 1.75 below high@6 (12.25): less than 2 x ATR, so dropped.
    assert [(s.kind, s.index, s.label) for s in filtered] == [
        (SwingKind.HIGH, 2, None),
        (SwingKind.LOW, 4, None),
        (SwingKind.HIGH, 6, SwingLabel.LH),
        (SwingKind.HIGH, 10, SwingLabel.HH),
    ]


def test_atr_filter_rejects_candidates_while_atr_is_warming_up() -> None:
    series = PriceSeries.from_frame(mid_bars(WIGGLE_MIDS))
    atr = np.full(len(series), np.nan)
    atr[5:] = 1.0
    swings = detect_swings(series, atr, fractal_bars=2, atr_multiple=1.0)
    assert [s.index for s in swings] == [6, 8, 10]


def test_wider_fractal_needs_more_bars_on_each_side() -> None:
    series = PriceSeries.from_frame(mid_bars(UPTREND_MIDS))
    swings = detect_swings(series, np.full(len(series), 1.0), fractal_bars=3, atr_multiple=0.0)
    assert all(s.confirmed_at_index == s.index + 3 for s in swings)
    assert all(s.index >= 3 for s in swings)


def test_flat_prices_have_no_swings_and_a_range_trend() -> None:
    series = PriceSeries.from_frame(mid_bars([10.0] * 30))
    swings = detect_swings(series, np.full(30, 0.0), fractal_bars=2, atr_multiple=0.5)
    assert swings == ()
    assert trend_of(swings) is Trend.RANGE
    assert structure_breaks(series, swings) == ()


def test_downtrend_labels() -> None:
    series = PriceSeries.from_frame(mid_bars([40 - m for m in UPTREND_MIDS[:17]]))
    swings = detect_swings(series, np.full(len(series), 1.0), fractal_bars=2, atr_multiple=0.0)
    assert [s.label for s in swings if s.label is not None] == [
        SwingLabel.LL,
        SwingLabel.LH,
        SwingLabel.LL,
        SwingLabel.LH,
    ]
    assert trend_of(swings) is Trend.DOWN


def test_swings_on_the_full_series_filtered_by_confirmation_equal_the_prefix_swings() -> None:
    series = PriceSeries.from_frame(mid_bars(UPTREND_MIDS))
    atr = np.full(len(series), 1.0)
    full = detect_swings(series, atr, fractal_bars=2, atr_multiple=0.5)
    full_breaks = structure_breaks(series, full)
    for k in range(len(series)):
        prefix = series.head(k + 1)
        swings = detect_swings(prefix, atr[: k + 1], fractal_bars=2, atr_multiple=0.5)
        assert swings == tuple(s for s in full if s.confirmed_at_index <= k)
        assert structure_breaks(prefix, swings) == tuple(b for b in full_breaks if b.index <= k)
