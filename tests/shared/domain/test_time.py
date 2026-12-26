"""The kernel's UTC timestamps: the normalised type and the wire format the dashboard reads."""

import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone

import pandas as pd
import pytest

from desk.shared.domain.time import iso_utc


@pytest.fixture
def lagos_machine(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A machine whose local time is UTC+1, so reading a naive moment as local would show."""
    monkeypatch.setenv("TZ", "Africa/Lagos")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_a_utc_moment_ends_in_z() -> None:
    assert iso_utc(datetime(2026, 1, 5, 10, 30, tzinfo=UTC)) == "2026-01-05T10:30:00Z"


def test_another_zone_is_converted_to_utc() -> None:
    lagos = timezone(timedelta(hours=1))
    assert iso_utc(datetime(2026, 1, 5, 23, 30, tzinfo=lagos)) == "2026-01-05T22:30:00Z"


def test_a_naive_moment_is_read_as_utc_not_local_time(lagos_machine: None) -> None:
    naive = datetime(2026, 1, 5, 10, 30)  # noqa: DTZ001 - naive on purpose
    assert iso_utc(naive) == "2026-01-05T10:30:00Z"


def test_microseconds_are_kept() -> None:
    assert iso_utc(datetime(2026, 1, 5, 10, 30, 1, 250_000, tzinfo=UTC)) == (
        "2026-01-05T10:30:01.250000Z"
    )


def test_a_naive_pandas_timestamp_is_read_as_utc(lagos_machine: None) -> None:
    assert iso_utc(pd.Timestamp("2026-01-05 10:30")) == "2026-01-05T10:30:00Z"


def test_a_pandas_timestamp_in_another_zone_is_converted() -> None:
    assert iso_utc(pd.Timestamp("2026-01-05 10:30", tz="America/New_York")) == (
        "2026-01-05T15:30:00Z"
    )
