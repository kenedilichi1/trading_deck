"""Tests for pure drawdown throttling (Rule 4: only reduce, never enlarge)."""

from decimal import Decimal

import pytest

from desk.risk.domain.drawdown_throttle import (
    DEFAULT_THROTTLE_BANDS,
    DrawdownBand,
    drawdown_throttle,
)


@pytest.mark.parametrize(
    ("dd", "expected"),
    [
        (Decimal("-1.5"), Decimal("1")),
        (Decimal("0"), Decimal("1")),
        (Decimal("4.99"), Decimal("1")),
        (Decimal("5"), Decimal("0.50")),
        (Decimal("7.99"), Decimal("0.50")),
        (Decimal("8"), Decimal("0.25")),
        (Decimal("9.99"), Decimal("0.25")),
        (Decimal("10"), Decimal("0")),
        (Decimal("15"), Decimal("0")),
    ],
)
def test_default_drawdown_throttle_bands(dd: Decimal, expected: Decimal) -> None:
    decision = drawdown_throttle(dd)
    assert decision.multiplier == expected
    assert Decimal("0") <= decision.multiplier <= Decimal("1")


def test_band_rejects_multiplier_above_one_or_below_zero() -> None:
    with pytest.raises(ValueError):
        DrawdownBand(min_drawdown_pct=Decimal("3"), multiplier=Decimal("1.5"))
    with pytest.raises(ValueError):
        DrawdownBand(min_drawdown_pct=Decimal("3"), multiplier=Decimal("-0.1"))


def test_custom_unsorted_bands_pick_tightest_active_band() -> None:
    bands = (
        DrawdownBand(min_drawdown_pct=Decimal("2"), multiplier=Decimal("0.75")),
        DrawdownBand(min_drawdown_pct=Decimal("6"), multiplier=Decimal("0.30")),
    )
    assert drawdown_throttle(Decimal("6.5"), bands=bands).multiplier == Decimal("0.30")
    assert drawdown_throttle(Decimal("2.5"), bands=bands).multiplier == Decimal("0.75")
    assert DEFAULT_THROTTLE_BANDS[0].multiplier <= Decimal("1")
