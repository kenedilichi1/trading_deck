from datetime import UTC, datetime

import pytest

from desk.intelligence.infrastructure.calendar_io import (
    parse_calendar_csv,
    parse_calendar_json,
)

VALID_CSV = """currency,title,impact,scheduled_at,actual,forecast,previous,unit
USD,US CPI m/m,high,2026-06-12T12:30:00Z,0.3,0.2,0.2,%
EUR,ECB Rate Decision,high,2026-06-18T12:15:00+00:00,,3.50,3.75,%
"""

VALID_JSON = """{
  "events": [
    {
      "currency": "GBP",
      "title": "UK CPI y/y",
      "impact": "medium",
      "scheduled_at": "2026-06-17T06:00:00Z",
      "actual": 2.4,
      "forecast": 2.2,
      "previous": 2.3,
      "unit": "%"
    }
  ]
}"""


def test_parse_calendar_csv_valid() -> None:
    events = parse_calendar_csv(VALID_CSV, source="bls_schedule")
    assert len(events) == 2
    assert events[0].currency == "USD"
    assert events[0].impact == "high"
    assert events[0].scheduled_at == datetime(2026, 6, 12, 12, 30, tzinfo=UTC)
    assert events[0].actual == 0.3
    assert events[1].actual is None
    assert events[1].forecast == 3.50


def test_parse_calendar_json_valid() -> None:
    events = parse_calendar_json(VALID_JSON)
    assert len(events) == 1
    ev = events[0]
    assert ev.currency == "GBP"
    assert ev.impact == "medium"
    assert ev.scheduled_at == datetime(2026, 6, 17, 6, 0, tzinfo=UTC)
    assert ev.actual == 2.4


def test_calendar_parsers_reject_naive_timestamps_and_bad_impact() -> None:
    naive_csv = "currency,title,impact,scheduled_at\nUSD,US CPI,high,2026-06-12T12:30:00\n"
    with pytest.raises(ValueError, match="timezone-aware"):
        parse_calendar_csv(naive_csv)

    bad_impact_json = (
        '[{"currency":"USD","title":"US CPI","impact":"extreme",'
        '"scheduled_at":"2026-06-12T12:30:00Z"}]'
    )
    with pytest.raises(ValueError, match="impact"):
        parse_calendar_json(bad_impact_json)
