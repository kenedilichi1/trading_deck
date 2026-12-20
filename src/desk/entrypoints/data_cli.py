"""`desk data ...`: fetch, import and inspect price history. Wired into cli.py via register()."""

import argparse
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from desk.entrypoints.runners.data import fetch_history
from desk.entrypoints.runners.progress import RunFailed
from desk.market_data.application.ingest import IngestReport, ingest
from desk.market_data.domain.bar import StoredTimeframe, Timeframe
from desk.market_data.domain.instrument import INSTRUMENTS, get_instrument
from desk.market_data.infrastructure.csv_source import CsvMinuteSource
from desk.market_data.infrastructure.dukascopy import DukascopySource
from desk.market_data.infrastructure.parquet_store import DEFAULT_DATA_ROOT, ParquetBarStore

_STORED_TIMEFRAMES: tuple[StoredTimeframe, ...] = ("M1", *Timeframe)


def utc_today() -> date:
    return datetime.now(UTC).date()


def dukascopy_source(root: Path) -> DukascopySource:
    return DukascopySource(cache_dir=root / "raw" / "dukascopy")


def register(subparsers: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    data = subparsers.add_parser("data", help="fetch, import and inspect price history")
    commands = data.add_subparsers(required=True)

    def command(name: str, help_text: str) -> argparse.ArgumentParser:
        parser = commands.add_parser(name, help=help_text)
        parser.add_argument("--symbol", required=True, choices=sorted(INSTRUMENTS))
        parser.add_argument("--root", type=Path, default=DEFAULT_DATA_ROOT)
        return parser

    fetch = command("fetch", "download M1 history from Dukascopy and resample it")
    fetch.add_argument("--start", required=True, type=date.fromisoformat)
    fetch.add_argument("--end", required=True, type=date.fromisoformat)
    fetch.set_defaults(handler=_fetch)

    import_csv = command("import-csv", "import M1 CSV files and resample them")
    import_csv.add_argument("paths", nargs="+", type=Path)
    import_csv.add_argument("--format", required=True, choices=["histdata", "generic"])
    import_csv.add_argument(
        "--utc-offset-hours", type=float, help="offset of naive times (histdata: -5)"
    )
    import_csv.add_argument("--spread", type=float, help="ask - bid when the file has no ask")
    import_csv.set_defaults(handler=_import_csv)

    status = command("status", "show stored range and bar counts per timeframe")
    status.set_defaults(handler=_status)


def _fetch(args: argparse.Namespace) -> int:
    try:
        outcome = fetch_history(
            dukascopy_source(args.root),
            ParquetBarStore(args.root),
            args.symbol,
            args.start,
            args.end,
            today=utc_today(),
        )
    except RunFailed as e:
        for line in e.lines:
            print(line, file=sys.stderr)
        return 1
    if outcome.end_moved:
        print(f"end moved to {outcome.end}: today (UTC) is not complete yet")
    return _print_report(outcome.report, outcome.start, outcome.end)


def _import_csv(args: argparse.Namespace) -> int:
    spread: float = (
        args.spread if args.spread is not None else float(get_instrument(args.symbol).pip_size)
    )
    try:
        source = CsvMinuteSource(
            args.paths,
            args.symbol,
            csv_format=args.format,
            utc_offset_hours=args.utc_offset_hours,
            spread=spread,
        )
    except (OSError, ValueError) as e:
        print(f"cannot import: {e}", file=sys.stderr)
        return 1
    days = source.day_range()
    if days is None:
        print("cannot import: the files hold no bars", file=sys.stderr)
        return 1
    if source.assumed_spread:
        print(
            f"warning: the files have no ask prices, so ask = bid + an assumed spread of "
            f"{spread}: backtest costs on these days are assumed, not real. The days are "
            f"recorded as source '{source.name}'.",
            file=sys.stderr,
        )
    # A file in another time zone holds only part of the UTC days at its edges, so the
    # import merges into stored days instead of skipping them.
    report = ingest(source, ParquetBarStore(args.root), args.symbol, *days, merge_stored=True)
    return _print_report(report, *days)


def _status(args: argparse.Namespace) -> int:
    store = ParquetBarStore(args.root)
    rows = [(tf, store.read(args.symbol, tf)) for tf in _STORED_TIMEFRAMES]
    if all(bars.empty for _, bars in rows):
        print(f"no bars stored for {args.symbol} under {args.root}")
        return 0
    print(f"{args.symbol} under {args.root}")
    for timeframe, bars in rows:
        span = (
            ""
            if bars.empty
            else f"  {bars.index[0]:%Y-%m-%d %H:%M} to {bars.index[-1]:%Y-%m-%d %H:%M} UTC"
        )
        print(f"{timeframe:<4} {len(bars):>9}{span}")
    print(f"sources: {', '.join(sorted(store.sources(args.symbol)))}")
    return 0


def _print_report(report: IngestReport, start: date, end: date) -> int:
    print(
        f"{report.symbol} {start} to {end}: {len(report.fetched)} fetched, "
        f"{len(report.empty)} empty, {len(report.failed)} failed, {report.skipped} already stored"
    )
    for failure in report.failed:
        print(f"  failed {failure.day}: {failure.reason}")
    return 1 if report.failed else 0
