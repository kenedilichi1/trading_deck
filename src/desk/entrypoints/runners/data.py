"""The use case behind `desk data fetch` and the dashboard's data_fetch job."""

from dataclasses import dataclass
from datetime import date, timedelta

from desk.entrypoints.runners.progress import SILENT, Reporter, RunFailed
from desk.market_data.application.ingest import IngestReport, ingest
from desk.market_data.application.ports import BarStore, MinuteBarSource

_ONE_DAY = timedelta(days=1)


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
    first = start
    while first <= last:
        reporter.checkpoint()
        stop = min(first + timedelta(days=size - 1), last)
        parts.append(ingest(source, store, symbol, first, stop))
        reporter.progress(((stop - start).days + 1) / total)
        reporter.log(f"{symbol} {first} to {stop}: {len(parts[-1].fetched)} fetched")
        first = stop + _ONE_DAY
    return FetchOutcome(_merge(symbol, parts), start, last, last != end)


def _merge(symbol: str, parts: list[IngestReport]) -> IngestReport:
    return IngestReport(
        symbol=symbol,
        fetched=tuple(d for p in parts for d in p.fetched),
        empty=tuple(d for p in parts for d in p.empty),
        failed=tuple(f for p in parts for f in p.failed),
        skipped=sum(p.skipped for p in parts),
    )
