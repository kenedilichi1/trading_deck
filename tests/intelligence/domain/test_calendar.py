from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from desk.intelligence.domain.calendar import (
    CalendarEvent,
    ImpactLevel,
    calendar_surprise_score,
    is_in_blackout,
    make_event_id,
)

T0 = datetime(2026, 6, 12, 12, 30, tzinfo=UTC)


def _event(
    *,
    currency: str = "USD",
    title: str = "US CPI m/m",
    impact: ImpactLevel = "high",
    scheduled_at: datetime = T0,
    actual: float | None = None,
    forecast: float | None = None,
    previous: float | None = None,
) -> CalendarEvent:
    return CalendarEvent(
        event_id=make_event_id("bls", currency, scheduled_at, title),
        source="bls",
        currency=currency,
        title=title,
        impact=impact,
        scheduled_at=scheduled_at,
        actual=actual,
        forecast=forecast,
        previous=previous,
        unit="%",
    )


def test_make_event_id_deterministic_and_normalizes_utc() -> None:
    non_utc = datetime(2026, 6, 12, 14, 30, tzinfo=timezone(timedelta(hours=2)))
    id1 = make_event_id("BLS", "usd", T0, "US CPI m/m")
    id2 = make_event_id("bls", "USD", non_utc, "  us cpi m/m  ")
    id3 = make_event_id("bls", "EUR", T0, "US CPI m/m")
    assert id1 == id2
    assert id1 != id3
    assert len(id1) == 64

    with pytest.raises(ValueError, match="timezone-aware"):
        make_event_id("bls", "USD", datetime(2026, 6, 12, 12, 30), "US CPI")  # noqa: DTZ001


def test_calendar_event_rejects_nan_values() -> None:
    with pytest.raises(ValidationError):
        _event(actual=float("nan"))


def test_is_in_blackout_inclusive_boundaries_and_filtering() -> None:
    high_usd = _event(currency="USD", impact="high", scheduled_at=T0)
    med_usd = _event(currency="USD", title="ISM PMI", impact="medium", scheduled_at=T0)
    high_eur = _event(currency="EUR", title="ECB Rate", impact="high", scheduled_at=T0)

    # Exact inclusive edges: [T0 - 30m, T0 + 15m]
    assert is_in_blackout(
        [high_usd],
        "usd",
        T0 - timedelta(minutes=30),
        min_impact="high",
        minutes_before=30,
        minutes_after=15,
    )
    assert is_in_blackout(
        [high_usd],
        "USD",
        T0 + timedelta(minutes=15),
        min_impact="high",
        minutes_before=30,
        minutes_after=15,
    )
    # 1 second outside
    assert not is_in_blackout(
        [high_usd],
        "USD",
        T0 - timedelta(minutes=30, seconds=1),
        min_impact="high",
        minutes_before=30,
        minutes_after=15,
    )
    assert not is_in_blackout(
        [high_usd],
        "USD",
        T0 + timedelta(minutes=15, seconds=1),
        min_impact="high",
        minutes_before=30,
        minutes_after=15,
    )

    # Impact level filtering
    assert not is_in_blackout(
        [med_usd],
        "USD",
        T0,
        min_impact="high",
        minutes_before=30,
        minutes_after=15,
    )
    assert is_in_blackout(
        [med_usd],
        "USD",
        T0,
        min_impact="medium",
        minutes_before=30,
        minutes_after=15,
    )

    # Currency isolation
    assert not is_in_blackout(
        [high_eur],
        "USD",
        T0,
        min_impact="low",
        minutes_before=30,
        minutes_after=15,
    )


def test_calendar_surprise_score_is_bounded_and_has_no_lookahead() -> None:
    released_beat = _event(
        currency="USD",
        title="US CPI",
        impact="high",
        scheduled_at=T0 - timedelta(hours=2),
        actual=0.5,
        forecast=0.2,
        previous=0.2,
    )
    future_miss = _event(
        currency="USD",
        title="US NFP",
        impact="high",
        scheduled_at=T0 + timedelta(minutes=1),
        actual=10.0,
        forecast=200.0,
        previous=190.0,
    )
    stale_miss = _event(
        currency="USD",
        title="Old Retail Sales",
        impact="high",
        scheduled_at=T0 - timedelta(hours=30),
        actual=-2.0,
        forecast=0.5,
        previous=0.3,
    )
    incomplete = _event(
        currency="USD",
        title="Pending Release",
        impact="high",
        scheduled_at=T0 - timedelta(hours=1),
        actual=None,
        forecast=0.3,
    )

    score = calendar_surprise_score(
        [released_beat, future_miss, stale_miss, incomplete],
        "usd",
        T0,
        lookback_hours=24.0,
    )
    assert 0.0 < score <= 1.0

    # Negative surprise produces negative score
    miss_score = calendar_surprise_score(
        [
            _event(
                currency="USD",
                scheduled_at=T0,
                actual=0.0,
                forecast=0.4,
                previous=0.3,
            )
        ],
        "USD",
        T0,
    )
    assert -1.0 <= miss_score < 0.0

    # No qualifying events -> 0.0
    assert calendar_surprise_score([future_miss, stale_miss, incomplete], "USD", T0) == 0.0
