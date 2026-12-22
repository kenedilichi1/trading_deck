from datetime import UTC, datetime

import numpy as np
import pandas as pd
import pytest

from desk.intelligence.application.rate_series import align_rate_differential
from desk.intelligence.domain.macro import RateObservation


def test_align_rate_differential_is_strictly_causal_no_lookahead() -> None:
    index = pd.date_range("2026-01-01", periods=5, freq="D", tz="UTC")
    rates = [
        RateObservation(
            currency="EUR",
            observed_at=datetime(2026, 1, 2, 0, 0, tzinfo=UTC),
            rate_pct=3.0,
            source="ecb",
        ),
        RateObservation(
            currency="USD",
            observed_at=datetime(2026, 1, 2, 0, 0, tzinfo=UTC),
            rate_pct=5.0,
            source="fred",
        ),
        # Rate hike happens AFTER Jan 3 00:00 (at 12:00 UTC) -> must NOT leak into Jan 3 bar!
        RateObservation(
            currency="EUR",
            observed_at=datetime(2026, 1, 3, 12, 0, tzinfo=UTC),
            rate_pct=4.0,
            source="ecb",
        ),
    ]

    series = align_rate_differential(index, rates, "EUR", "USD")
    assert series.dtype == np.float64
    assert len(series) == 5
    # Jan 1: before first observation -> NaN
    assert np.isnan(series[0])
    # Jan 2: 3.0 - 5.0 = -2.0
    assert series[1] == pytest.approx(-2.0)
    # Jan 3 00:00: still -2.0 (Jan 3 12:00 hike has not happened yet!)
    assert series[2] == pytest.approx(-2.0)
    # Jan 4 & Jan 5: 4.0 - 5.0 = -1.0
    assert series[3] == pytest.approx(-1.0)
    assert series[4] == pytest.approx(-1.0)


def test_align_rate_differential_empty_and_naive_index() -> None:
    empty = pd.DatetimeIndex([], tz="UTC")
    out = align_rate_differential(empty, [], "EUR", "USD")
    assert len(out) == 0

    naive = pd.date_range("2026-01-01", periods=2, freq="D")
    with pytest.raises(ValueError, match="timezone-aware"):
        align_rate_differential(naive, [], "EUR", "USD")
