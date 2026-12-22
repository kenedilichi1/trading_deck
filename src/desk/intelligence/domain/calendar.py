"""Pure economic calendar domain model, blackout checks, and surprise scoring."""

import hashlib
import math
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import Field

from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

ImpactLevel = Literal["low", "medium", "high"]

_IMPACT_RANK: dict[ImpactLevel, int] = {
    "low": 1,
    "medium": 2,
    "high": 3,
}

_IMPACT_WEIGHT: dict[ImpactLevel, float] = {
    "low": 0.25,
    "medium": 0.5,
    "high": 1.0,
}


class CalendarEvent(Record):
    """Scheduled macroeconomic release with optional actual/forecast/previous values."""

    event_id: str
    source: str
    currency: str
    title: str
    impact: ImpactLevel
    scheduled_at: UtcDatetime
    actual: float | None = Field(default=None, allow_inf_nan=False)
    forecast: float | None = Field(default=None, allow_inf_nan=False)
    previous: float | None = Field(default=None, allow_inf_nan=False)
    unit: str = ""


def _require_utc(dt: datetime, name: str) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return dt.astimezone(UTC)


def make_event_id(source: str, currency: str, scheduled_at: datetime, title: str) -> str:
    """Deterministic SHA-256 hex digest identifying a calendar event."""
    scheduled_utc = _require_utc(scheduled_at, "scheduled_at")
    canonical = (
        f"{source.strip().lower()}:"
        f"{currency.strip().upper()}:"
        f"{scheduled_utc.isoformat()}:"
        f"{' '.join(title.strip().lower().split())}"
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def is_in_blackout(
    events: Sequence[CalendarEvent],
    currency: str,
    now: datetime,
    *,
    min_impact: ImpactLevel,
    minutes_before: int,
    minutes_after: int,
) -> bool:
    """Return True if now falls inside [scheduled_at - minutes_before, scheduled_at + minutes_after]
    for any event matching currency and impact >= min_impact."""
    if minutes_before < 0 or minutes_after < 0:
        raise ValueError("minutes_before and minutes_after must be non-negative")

    now_utc = _require_utc(now, "now")
    target_ccy = currency.strip().upper()
    min_rank = _IMPACT_RANK[min_impact]
    before_delta = timedelta(minutes=minutes_before)
    after_delta = timedelta(minutes=minutes_after)

    for event in events:
        if event.currency.strip().upper() != target_ccy:
            continue
        if _IMPACT_RANK[event.impact] < min_rank:
            continue
        if event.scheduled_at - before_delta <= now_utc <= event.scheduled_at + after_delta:
            return True
    return False


def calendar_surprise_score(
    events: Sequence[CalendarEvent],
    currency: str,
    now: datetime,
    *,
    lookback_hours: float = 24.0,
) -> float:
    """Bounded [-1.0, 1.0] surprise score from released events with
    now - lookback_hours <= scheduled_at <= now (strictly no lookahead)."""
    if lookback_hours < 0:
        raise ValueError("lookback_hours must be non-negative")

    now_utc = _require_utc(now, "now")
    cutoff = now_utc - timedelta(hours=lookback_hours)
    target_ccy = currency.strip().upper()

    weighted_sum = 0.0
    weight_total = 0.0

    for event in events:
        if event.currency.strip().upper() != target_ccy:
            continue
        if not (cutoff <= event.scheduled_at <= now_utc):
            continue
        if event.actual is None or event.forecast is None:
            continue

        prev_abs = abs(event.previous) if event.previous is not None else 0.0
        scale = max(abs(event.forecast), prev_abs, 0.1)
        raw_surprise = (event.actual - event.forecast) / scale
        bounded = math.tanh(raw_surprise)

        weight = _IMPACT_WEIGHT[event.impact]
        weighted_sum += bounded * weight
        weight_total += weight

    if weight_total == 0.0:
        return 0.0
    return max(-1.0, min(1.0, weighted_sum / weight_total))
