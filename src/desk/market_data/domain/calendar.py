"""The FX calendar. A trade date runs from 17:00 New York (DST-aware) on the previous
calendar day to 17:00 New York on that day, so the week's first session opens on Sunday
evening and counts as Monday. These are the same sessions as the NY-close D1 bars.
"""

from datetime import date, datetime, timedelta
from typing import Final

import pandas as pd

NEW_YORK: Final = "America/New_York"
# Trade dates on which FX is closed or barely trades: 25 December and 1 January. They are
# not reported as missing data.
HOLIDAYS: Final = frozenset({(12, 25), (1, 1)})
# Shifting New York wall-clock time by 7 hours puts the 17:00 roll at midnight.
_ROLL_SHIFT: Final = pd.Timedelta(hours=7)
# A value stamped at a bar's close belongs with the bar, so a close exactly at the roll
# ends the trade date rather than starting the next one.
_JUST_BEFORE: Final = pd.Timedelta(1, "ns")


def trade_dates(times: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """The trade date (naive midnight) of each instant, e.g. a bar's open time. An instant
    at exactly 17:00 New York starts the next trade date."""
    wall_clock = times.tz_convert(NEW_YORK).tz_localize(None)
    return (wall_clock + _ROLL_SHIFT).normalize()


def closing_trade_dates(times: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """The trade date of each close time: a close at exactly 17:00 New York ends that
    trade date."""
    return trade_dates(times - _JUST_BEFORE)


def session_open(trade_date: date) -> pd.Timestamp:
    """The UTC time the trade date's session opens: 17:00 New York the day before."""
    eve = trade_date - timedelta(days=1)
    wall_clock = pd.Timestamp(year=eve.year, month=eve.month, day=eve.day, hour=17)
    # 17:00 is never inside a New York DST transition, so localising is unambiguous.
    return wall_clock.tz_localize(NEW_YORK).tz_convert("UTC")


def missing_trade_days(index: pd.DatetimeIndex, start: datetime, end: datetime) -> list[date]:
    """Weekday (Mon to Fri) trade dates whose whole session lies in [start, end) and that
    have no bar opening in it, except 25 December and 1 January (market holidays).
    `index` holds bar open times. Sessions cut by the window's
    edges are not checked, so a window starting mid-session never reports a false gap.
    """
    first, last = pd.Timestamp(start), pd.Timestamp(end)
    have = {t.date() for t in trade_dates(index)}
    day = first.date() - timedelta(days=1)
    missing: list[date] = []
    while day <= last.date() + timedelta(days=1):
        whole_session = first <= session_open(day) and session_open(day + timedelta(1)) <= last
        open_day = day.weekday() < 5 and (day.month, day.day) not in HOLIDAYS
        if open_day and whole_session and day not in have:
            missing.append(day)
        day += timedelta(days=1)
    return missing
