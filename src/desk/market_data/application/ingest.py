"""Ingest M1 history day by day, then rebuild the resampled timeframes.

Idempotent and resumable: by default days already stored are never fetched again, and a
failed day is reported and retried on the next run. With `merge_stored=True` (CSV import)
every day the source holds is written and merged into what is stored, because a file in
another time zone covers only part of the UTC days at its edges. Only the New York
sessions touching the written days are rebuilt, so bars elsewhere are left alone. Each
written day is recorded with the source's name (`BarStore.sources`).
"""

from datetime import date, timedelta

import pandas as pd

from desk.market_data.application.ports import BarStore, MinuteBarSource
from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.bars import validate_bars
from desk.market_data.domain.resample import resample, session_starts
from desk.shared.domain.record import Record

_ONE_DAY = timedelta(days=1)


class DayFailure(Record):
    day: date
    reason: str


class IngestReport(Record):
    symbol: str
    fetched: tuple[date, ...]
    empty: tuple[date, ...]
    failed: tuple[DayFailure, ...]
    skipped: int


def ingest(
    source: MinuteBarSource,
    store: BarStore,
    symbol: str,
    start: date,
    end: date,
    *,
    merge_stored: bool = False,
) -> IngestReport:
    """Fetch and store the UTC days in [start, end], then rebuild M15/H1/H4/D1.

    Days already stored are skipped, unless `merge_stored` is set: then every day is
    fetched and its bars merged into the stored day (on the same minute the new bar wins).
    """
    if start > end:
        raise ValueError(f"start {start} is after end {end}")
    stored: set[date] = set() if merge_stored else store.days(symbol)
    fetched: list[date] = []
    empty: list[date] = []
    failed: list[DayFailure] = []
    skipped = 0

    day = start
    while day <= end:
        if day in stored:
            skipped += 1
        else:
            try:
                bars = _fetch_day(source, symbol, day)
            except Exception as e:
                failed.append(DayFailure(day=day, reason=f"{type(e).__name__}: {e}"))
            else:
                if bars.empty:
                    empty.append(day)
                else:
                    store.write(symbol, "M1", bars)
                    store.record_source(symbol, [day], source.name)
                    fetched.append(day)
        day += _ONE_DAY

    if fetched:
        _rebuild(store, symbol, fetched[0], fetched[-1])
    return IngestReport(
        symbol=symbol,
        fetched=tuple(fetched),
        empty=tuple(empty),
        failed=tuple(failed),
        skipped=skipped,
    )


def _utc_midnight(day: date) -> pd.Timestamp:
    return pd.Timestamp(day, tz="UTC")


def _fetch_day(source: MinuteBarSource, symbol: str, day: date) -> pd.DataFrame:
    bars = validate_bars(source.minute_bars(symbol, day))
    times = pd.DatetimeIndex(bars.index)
    if len(times) and (times[0] < _utc_midnight(day) or times[-1] >= _utc_midnight(day + _ONE_DAY)):
        raise ValueError(f"source returned bars outside {day}: {times[0]} to {times[-1]}")
    return bars


def _rebuild(store: BarStore, symbol: str, first: date, last: date) -> None:
    # Session opens are period boundaries for every timeframe, so reading whole sessions
    # yields only complete periods: from the session holding `first` 00:00 UTC up to the
    # end of the session holding `last` 23:59 UTC.
    edges = pd.DatetimeIndex([_utc_midnight(first), _utc_midnight(last + 2 * _ONE_DAY)])
    window_start, window_end = session_starts(edges)
    m1 = store.read(symbol, "M1", window_start.to_pydatetime(), window_end.to_pydatetime())
    for timeframe in Timeframe:
        store.write(symbol, timeframe, resample(m1, timeframe))
