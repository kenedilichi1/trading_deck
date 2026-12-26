"""The use case behind `desk data fetch` and the dashboard's data_fetch job."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from desk.entrypoints.runners.progress import SILENT, Reporter, RunFailed
from desk.market_data.application.ingest import IngestReport, ingest, rebuild_bars
from desk.market_data.application.ports import BarStore, MinuteBarSource
from desk.market_data.domain.instrument import get_instrument
from desk.market_data.infrastructure.csv_source import CsvFormat, CsvMinuteSource
from desk.market_data.infrastructure.dukascopy import DukascopySource

_ONE_DAY = timedelta(days=1)
# Stop a fetch after this many failed days in a row: the source is unreachable, so going on
# only burns retries (hours over a multi-year range) and stores nothing.
GIVE_UP_AFTER_FAILED_DAYS = 7


@dataclass(frozen=True)
class FetchOutcome:
    report: IngestReport
    start: date
    end: date  # the last day asked for after the clamp to yesterday
    end_moved: bool


def fetch_history(
    source: MinuteBarSource,
    store: BarStore,
    symbol: str,
    start: date,
    end: date,
    *,
    today: date,
    reporter: Reporter = SILENT,
    chunk_days: int | None = None,
) -> FetchOutcome:
    """Fetch [start, end] into the store. Today's file is incomplete, so history ends
    yesterday (UTC). With `chunk_days` the range is ingested in pieces, with a checkpoint and
    a progress report after each; stored days are skipped, so a cancelled run resumes."""
    last = min(end, today - _ONE_DAY)
    if last < start:
        raise RunFailed(f"nothing to fetch: {start} is not before today (UTC)")
    size = (last - start).days + 1 if chunk_days is None else chunk_days
    total = (last - start).days + 1
    parts: list[IngestReport] = []
    failed_in_a_row = 0
    first = start
    while first <= last:
        reporter.checkpoint()
        stop = min(first + timedelta(days=size - 1), last)
        part = ingest(source, store, symbol, first, stop)
        parts.append(part)
        reporter.progress(((stop - start).days + 1) / total)
        reporter.log(f"{symbol} {first} to {stop}: {_tally(part)}")
        failed_in_a_row = _failed_in_a_row(part, failed_in_a_row)
        if failed_in_a_row >= GIVE_UP_AFTER_FAILED_DAYS:
            raise RunFailed(
                f"stopped: {failed_in_a_row} days in a row failed to download "
                f"({part.failed[-1].reason}). Check the internet connection or wait for any"
                " source rate limit to clear, then Market data → Update to continue where it"
                " stopped"
            )
        first = stop + _ONE_DAY
    return FetchOutcome(_merge(symbol, parts), start, last, last != end)


def _tally(part: IngestReport) -> str:
    text = f"{len(part.fetched)} fetched"
    if part.failed:
        text += f", {len(part.failed)} failed ({part.failed[0].reason})"
    return text


def _failed_in_a_row(part: IngestReport, before: int) -> int:
    """Failed days in a row up to the end of `part`, carrying `before` across chunks.
    Fetched and empty days end a run; skipped (stored) days don't count either way."""
    worked = set(part.fetched) | set(part.empty)
    streak = before
    for day in sorted(worked | {f.day for f in part.failed}):
        streak = 0 if day in worked else streak + 1
    return streak


def _merge(symbol: str, parts: list[IngestReport]) -> IngestReport:
    return IngestReport(
        symbol=symbol,
        fetched=tuple(d for p in parts for d in p.fetched),
        empty=tuple(d for p in parts for d in p.empty),
        failed=tuple(f for p in parts for f in p.failed),
        skipped=sum(p.skipped for p in parts),
    )


@dataclass(frozen=True)
class RebuildOutcome:
    start: date  # the first and last day rebuilt, inside the stored minutes
    end: date
    days: int  # stored days with minutes in that range


def rebuild_history(
    store: BarStore,
    symbol: str,
    start: date | None,
    end: date | None,
    *,
    reporter: Reporter = SILENT,
) -> RebuildOutcome:
    """Rebuild M15/H1/H4/D1 from the stored M1 bars of [start, end] (default: all of them),
    reporting progress and checking for a cancel before each chunk."""
    stored = sorted(
        d for d in store.days(symbol) if (start is None or d >= start) and (end is None or d <= end)
    )
    if not stored:
        raise RunFailed(f"no stored minutes for {symbol} in that range: use Run, Fetch data first")
    first, last = stored[0], stored[-1]
    total = (last - first).days + 1

    def before(chunk_first: date, chunk_last: date) -> None:
        reporter.checkpoint()
        reporter.progress((chunk_first - first).days / total)
        reporter.log(f"{symbol} rebuilding {chunk_first} to {chunk_last}")

    rebuild_bars(store, symbol, first, last, before_chunk=before)
    reporter.progress(1.0)
    return RebuildOutcome(first, last, len(stored))


@dataclass(frozen=True)
class ImportOutcome:
    report: IngestReport
    start: date
    end: date
    assumed_spread: bool
    source_name: str


def import_csv_history(
    paths: Sequence[Path],
    store: BarStore,
    symbol: str,
    *,
    csv_format: CsvFormat,
    utc_offset_hours: float | None = None,
    spread: float | None = None,
    reporter: Reporter = SILENT,
    chunk_days: int = 31,
) -> ImportOutcome:
    """Load CSV or ZIP archives into the store and resample derived timeframes."""
    reporter.checkpoint()
    effective_spread = spread if spread is not None else float(get_instrument(symbol).pip_size)
    reporter.log(f"{symbol}: reading {len(paths)} file(s)")
    try:
        source = CsvMinuteSource(
            paths,
            symbol,
            csv_format=csv_format,
            utc_offset_hours=utc_offset_hours,
            spread=effective_spread,
        )
    except (OSError, ValueError) as e:
        raise RunFailed(f"cannot import: {e}") from e
    days = source.day_range()
    if days is None:
        raise RunFailed("cannot import: the files hold no bars")
    start, end = days
    total = (end - start).days + 1
    parts: list[IngestReport] = []
    first = start
    while first <= end:
        reporter.checkpoint()
        stop = min(first + timedelta(days=chunk_days - 1), end)
        part = ingest(source, store, symbol, first, stop, merge_stored=True)
        parts.append(part)
        reporter.progress(((stop - start).days + 1) / total)
        reporter.log(f"{symbol} imported {first} to {stop}: {len(part.fetched)} days")
        first = stop + _ONE_DAY
    return ImportOutcome(
        report=_merge(symbol, parts),
        start=start,
        end=end,
        assumed_spread=source.assumed_spread,
        source_name=source.name,
    )


def dukascopy_source(root: Path) -> DukascopySource:
    return DukascopySource(cache_dir=root / "raw" / "dukascopy")
