from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from desk.entrypoints.runners.data import fetch_history
from desk.entrypoints.runners.progress import Cancelled, RunFailed
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from tests.entrypoints.runners.recording import RecordingReporter
from tests.operations.replay_fixtures import FrameSource, m1_history

TODAY = date(2024, 6, 1)
SOURCE = FrameSource(m1_history(2))  # Mon 8 and Tue 9 January 2024 (plus Sunday evening)


def test_the_range_is_fetched_and_reported(tmp_path: Path) -> None:
    outcome = fetch_history(
        SOURCE, ParquetBarStore(tmp_path), "EURUSD", date(2024, 1, 8), date(2024, 1, 9), today=TODAY
    )
    assert (outcome.start, outcome.end) == (date(2024, 1, 8), date(2024, 1, 9))
    assert not outcome.end_moved
    assert len(outcome.report.fetched) >= 1 and not outcome.report.failed


def test_the_end_moves_back_to_yesterday(tmp_path: Path) -> None:
    outcome = fetch_history(
        SOURCE, ParquetBarStore(tmp_path), "EURUSD", date(2024, 1, 8), date(2024, 7, 1), today=TODAY
    )
    assert outcome.end == date(2024, 5, 31) and outcome.end_moved


def test_nothing_to_fetch_is_a_failure(tmp_path: Path) -> None:
    with pytest.raises(RunFailed, match="nothing to fetch"):
        fetch_history(
            SOURCE,
            ParquetBarStore(tmp_path),
            "EURUSD",
            date(2024, 6, 1),
            date(2024, 6, 5),
            today=TODAY,
        )


def test_chunks_report_progress_and_merge_into_one_report(tmp_path: Path) -> None:
    reporter = RecordingReporter()
    outcome = fetch_history(
        SOURCE,
        ParquetBarStore(tmp_path),
        "EURUSD",
        date(2024, 1, 1),
        date(2024, 1, 14),
        today=TODAY,
        reporter=reporter,
        chunk_days=3,
    )
    assert reporter.fractions == sorted(reporter.fractions) and reporter.fractions[-1] == 1.0
    assert len(reporter.fractions) == 5 and reporter.checks == 5
    report = outcome.report
    assert len(report.fetched) + len(report.empty) + report.skipped + len(report.failed) == 14


def test_cancelling_stops_between_chunks_and_a_rerun_stores_nothing_twice(tmp_path: Path) -> None:
    store = ParquetBarStore(tmp_path)
    with pytest.raises(Cancelled):
        fetch_history(
            SOURCE,
            store,
            "EURUSD",
            date(2024, 1, 1),
            date(2024, 1, 14),
            today=TODAY,
            reporter=RecordingReporter(cancel_at_check=4),
            chunk_days=3,
        )
    stored = store.days("EURUSD")
    assert date(2024, 1, 8) in stored  # the chunk before the cancel was kept
    again = fetch_history(
        SOURCE, store, "EURUSD", date(2024, 1, 1), date(2024, 1, 14), today=TODAY, chunk_days=3
    )
    assert not (set(again.report.fetched) & stored)


class UnreachableSource:
    """A source whose every day fails, like Dukascopy when its host can't be resolved."""

    name = "unreachable"

    def __init__(self) -> None:
        self.days: list[date] = []

    def minute_bars(self, symbol: str, day: date) -> pd.DataFrame:
        self.days.append(day)
        raise ConnectionError("nodename nor servname provided, or not known")


def test_failed_days_show_in_the_log_and_a_week_of_them_stops_the_fetch(tmp_path: Path) -> None:
    source, reporter = UnreachableSource(), RecordingReporter()
    with pytest.raises(RunFailed, match="7 days in a row failed") as stopped:
        fetch_history(
            source,
            ParquetBarStore(tmp_path),
            "EURUSD",
            date(2024, 1, 1),
            date(2024, 3, 31),
            today=TODAY,
            reporter=reporter,
            chunk_days=7,
        )
    assert "not known" in str(stopped.value) and "Market data → Update" in str(stopped.value)
    assert "rate limit" in str(stopped.value)
    assert "can't be reached" not in str(stopped.value)
    assert len(source.days) == 7
    assert reporter.lines == [
        "EURUSD 2024-01-01 to 2024-01-07: 0 fetched, 7 failed"
        " (ConnectionError: nodename nor servname provided, or not known)"
    ]
