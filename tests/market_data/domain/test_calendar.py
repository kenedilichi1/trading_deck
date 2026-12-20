"""The FX calendar: trade dates roll at 17:00 New York (DST-aware)."""

from datetime import date, datetime

import pandas as pd

from desk.market_data.domain.calendar import closing_trade_dates, missing_trade_days, trade_dates


def utc(*times: str) -> pd.DatetimeIndex:
    return pd.DatetimeIndex([pd.Timestamp(t, tz="UTC") for t in times])


def as_dates(index: pd.DatetimeIndex) -> list[date]:
    return [t.date() for t in index]


def test_an_instant_at_or_after_17_00_new_york_starts_the_next_trade_date() -> None:
    # January: New York is UTC-5, so the roll is 22:00 UTC.
    times = utc("2024-01-07 21:59", "2024-01-07 22:00", "2024-01-08 12:00", "2024-01-12 21:00")
    assert as_dates(trade_dates(times)) == [
        date(2024, 1, 7),  # Sunday, before the week opens
        date(2024, 1, 8),
        date(2024, 1, 8),
        date(2024, 1, 12),
    ]


def test_the_roll_follows_new_york_daylight_saving() -> None:
    # July: New York is UTC-4, so the roll is 21:00 UTC.
    assert as_dates(trade_dates(utc("2024-07-07 20:59", "2024-07-07 21:00"))) == [
        date(2024, 7, 7),
        date(2024, 7, 8),
    ]


def hourly(start: str, end: str) -> pd.DatetimeIndex:
    return pd.date_range(start, end, freq="h", tz="UTC", inclusive="left", name="time")


def ts(text: str) -> datetime:
    return pd.Timestamp(text, tz="UTC").to_pydatetime()


WEEK = ("2024-01-07 22:00", "2024-01-12 22:00")  # Monday's to Friday's sessions, January


def test_missing_trade_days_lists_weekdays_without_bars() -> None:
    index = hourly(*WEEK)
    wednesday = trade_dates(index) == pd.Timestamp("2024-01-10")
    gappy = index[~wednesday]
    assert missing_trade_days(gappy, ts(WEEK[0]), ts(WEEK[1])) == [date(2024, 1, 10)]
    assert missing_trade_days(index, ts(WEEK[0]), ts(WEEK[1])) == []


def test_weekends_are_never_missing() -> None:
    # Two full weeks of H1 bars, Sunday 17:00 to Friday 17:00 New York, nothing at the weekend.
    index = pd.DatetimeIndex(hourly(*WEEK).append(hourly("2024-01-14 22:00", "2024-01-19 22:00")))
    assert missing_trade_days(index, ts("2024-01-06 00:00"), ts("2024-01-21 00:00")) == []


def test_only_sessions_wholly_inside_the_window_count() -> None:
    # No bars at all. From Wednesday 00:00 UTC to Saturday 00:00 UTC, Thursday's and
    # Friday's sessions lie inside; Wednesday's started on Tuesday evening, before the window.
    empty = pd.DatetimeIndex([], tz="UTC", name="time")
    got = missing_trade_days(empty, ts("2024-01-10 00:00"), ts("2024-01-13 00:00"))
    assert got == [date(2024, 1, 11), date(2024, 1, 12)]


def test_missing_trade_days_follow_new_york_daylight_saving() -> None:
    # July NY-close D1 bars open at 21:00 UTC, Sunday to Thursday. The bar opening Tuesday
    # evening, Wednesday's trade date, is missing.
    opens = ["2024-07-07", "2024-07-08", "2024-07-10", "2024-07-11"]
    index = pd.DatetimeIndex([pd.Timestamp(f"{d} 21:00", tz="UTC") for d in opens], name="time")
    got = missing_trade_days(index, ts("2024-07-07 21:00"), ts("2024-07-12 21:00"))
    assert got == [date(2024, 7, 10)]


def test_a_close_stamped_at_the_roll_belongs_to_the_trade_date_it_ends() -> None:
    # Equity is stamped at bar closes: the close at 17:00 New York ends that trade date.
    closes = utc("2024-01-08 21:00", "2024-01-08 22:00", "2024-01-08 23:00")
    assert as_dates(closing_trade_dates(closes)) == [
        date(2024, 1, 8),
        date(2024, 1, 8),
        date(2024, 1, 9),
    ]


def test_christmas_day_and_new_years_day_are_not_reported_missing() -> None:
    # No bars at all over 24 Dec to 3 Jan: 25 Dec (Wed) and 1 Jan (Wed) are holidays, the
    # other weekdays are genuinely missing.
    empty = pd.DatetimeIndex([], tz="UTC", name="time")
    got = missing_trade_days(empty, ts("2024-12-22 00:00"), ts("2025-01-04 00:00"))
    assert date(2024, 12, 25) not in got
    assert date(2025, 1, 1) not in got
    assert got == [
        date(2024, 12, 23),
        date(2024, 12, 24),
        date(2024, 12, 26),
        date(2024, 12, 27),
        date(2024, 12, 30),
        date(2024, 12, 31),
        date(2025, 1, 2),
        date(2025, 1, 3),
    ]
