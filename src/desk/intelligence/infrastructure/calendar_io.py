"""Strict CSV and JSON importers for economic calendar schedules."""

import csv
import io
import json
from datetime import UTC, datetime
from typing import Any

from desk.intelligence.domain.calendar import CalendarEvent, ImpactLevel, make_event_id

_VALID_IMPACTS: dict[str, ImpactLevel] = {
    "low": "low",
    "medium": "medium",
    "high": "high",
}


def _parse_utc_timestamp(raw: Any) -> datetime:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("scheduled_at must be a non-empty ISO 8601 UTC string")
    dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"scheduled_at must be timezone-aware: {raw!r}")
    return dt.astimezone(UTC)


def _parse_impact(raw: Any) -> ImpactLevel:
    if not isinstance(raw, str):
        raise ValueError(f"invalid impact level: {raw!r}")
    key = raw.strip().lower()
    if key not in _VALID_IMPACTS:
        raise ValueError(f"invalid impact level: {raw!r} (expected low, medium, or high)")
    return _VALID_IMPACTS[key]


def _parse_optional_float(raw: Any) -> float | None:
    if raw is None:
        return None
    if isinstance(raw, int | float):
        return float(raw)
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        return float(text)
    raise ValueError(f"expected numeric value or null, got {raw!r}")


def _build_event(record: dict[str, Any], default_source: str) -> CalendarEvent:
    currency = str(record.get("currency") or "").strip().upper()
    if not currency:
        raise ValueError("calendar event missing currency")
    title = str(record.get("title") or "").strip()
    if not title:
        raise ValueError("calendar event missing title")
    impact = _parse_impact(record.get("impact"))
    scheduled_at = _parse_utc_timestamp(record.get("scheduled_at"))
    event_source = str(record.get("source") or "").strip() or default_source
    return CalendarEvent(
        event_id=make_event_id(event_source, currency, scheduled_at, title),
        source=event_source,
        currency=currency,
        title=title,
        impact=impact,
        scheduled_at=scheduled_at,
        actual=_parse_optional_float(record.get("actual")),
        forecast=_parse_optional_float(record.get("forecast")),
        previous=_parse_optional_float(record.get("previous")),
        unit=str(record.get("unit") or "").strip(),
    )


def parse_calendar_csv(
    text: str,
    *,
    source: str = "calendar_csv",
) -> tuple[CalendarEvent, ...]:
    """Parse an economic calendar CSV into validated CalendarEvent records."""
    reader = csv.DictReader(io.StringIO(text))
    events = [_build_event(dict(row), source) for row in reader if any(row.values())]
    return tuple(events)


def parse_calendar_json(
    text: str,
    *,
    source: str = "calendar_json",
) -> tuple[CalendarEvent, ...]:
    """Parse an economic calendar JSON array (or `{"events": [...]}`) into CalendarEvents."""
    payload = json.loads(text)
    if isinstance(payload, dict):
        items = payload.get("events")
    elif isinstance(payload, list):
        items = payload
    else:
        raise ValueError("calendar JSON must be a list or an object with an 'events' list")

    if not isinstance(items, list):
        raise ValueError("calendar JSON 'events' field must be a list")

    events: list[CalendarEvent] = []
    for entry in items:
        if not isinstance(entry, dict):
            raise ValueError("each calendar JSON entry must be an object")
        events.append(_build_event(entry, source))
    return tuple(events)
