"""Ingest M1 history day by day, then rebuild the resampled timeframes.

Idempotent and resumable: by default days already stored are never fetched again, and a
failed day is reported and retried on the next run. With `merge_stored=True` (CSV import)
every day the source holds is written and merged into what is stored, because a file in
another time zone covers only part of the UTC days at its edges. Only the New York
sessions touching the written days are rebuilt, so bars elsewhere are left alone. Each
written day is recorded with the source's name (`BarStore.sources`).
"""

from collections.abc import Callable
from datetime import date, timedelta

import pandas as pd

from desk.market_data.application.ports import BarStore, MinuteBarSource
from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.bars import validate_bars
from desk.market_data.domain.resample import resample, session_starts
from desk.shared.domain.record import Record

_ONE_DAY = timedelta(days=1)


_CHECKPOINT_DAYS = 30  # build bars after this many fetched days
_REBUILD_CHUNK_DAYS = 90  # rebuild this many days at a time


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
    """Fetch and store the UTC days in [start, end], and build their M15/H1/H4/D1 bars.

    Bars are built every `_CHECKPOINT_DAYS` fetched days, so a long fetch that is stopped
    keeps most of its work. At the end, every stored day in the range that still has minutes
    but no bars (e.g. from an earlier fetch that was stopped) is rebuilt too.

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

    pending: list[date] = []  # fetched since the last bar build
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
                    pending.append(day)
                    if len(pending) >= _CHECKPOINT_DAYS:
                        rebuild_bars(store, symbol, pending[0], pending[-1])
                        pending.clear()
        day += _ONE_DAY

    if pending:
        rebuild_bars(store, symbol, pending[0], pending[-1])
    unbuilt = days_without_bars(store, symbol, start, end)
    if unbuilt:
        rebuild_bars(store, symbol, unbuilt[0], unbuilt[-1])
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


def days_without_bars(store: BarStore, symbol: str, start: date, end: date) -> list[date]:
    """Stored days in [start, end] that have minutes but no hourly bars. Saturdays are left
    out: their few minutes fall after the Friday close and never make bars."""
    days = sorted(d for d in store.days(symbol) if start <= d <= end and d.weekday() != 5)
    if not days:
        return []
    h1 = store.read(
        symbol,
        Timeframe.H1,
        _utc_midnight(days[0]).to_pydatetime(),
        _utc_midnight(days[-1] + _ONE_DAY).to_pydatetime(),
    )
    with_bars = {t.date() for t in pd.DatetimeIndex(h1.index)}
    return [d for d in days if d not in with_bars]


def rebuild_bars(
    store: BarStore,
    symbol: str,
    first: date,
    last: date,
    *,
    before_chunk: Callable[[date, date], None] | None = None,
) -> None:
    """Rebuild M15/H1/H4/D1 for [first, last] from the stored M1 bars, in chunks, so years of
    minutes never sit in memory at once. Idempotent. `before_chunk(start, end)` is called
    before each chunk, so a caller can report progress or stop the rebuild by raising."""
    chunk_start = first
    while chunk_start <= last:
        chunk_end = min(chunk_start + (_REBUILD_CHUNK_DAYS - 1) * _ONE_DAY, last)
        if before_chunk is not None:
            before_chunk(chunk_start, chunk_end)
        _rebuild_chunk(store, symbol, chunk_start, chunk_end)
        chunk_start = chunk_end + _ONE_DAY


def _rebuild_chunk(store: BarStore, symbol: str, first: date, last: date) -> None:
    # Session opens are period boundaries for every timeframe, so reading whole sessions
    # yields only complete periods: from the session holding `first` 00:00 UTC up to the
    # end of the session holding `last` 23:59 UTC.
    edges = pd.DatetimeIndex([_utc_midnight(first), _utc_midnight(last + 2 * _ONE_DAY)])
    window_start, window_end = session_starts(edges)
    m1 = store.read(symbol, "M1", window_start.to_pydatetime(), window_end.to_pydatetime())
    for timeframe in Timeframe:
        store.write(symbol, timeframe, resample(m1, timeframe))
