import json
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from desk.market_data.application.ports import BarStore
from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.bars import BAR_COLUMNS, InvalidBars, empty_bars
from desk.market_data.infrastructure.parquet_store import DEFAULT_DATA_ROOT, ParquetBarStore
from desk.shared.infrastructure.paths import REPO_ROOT
from tests.bar_fixtures import random_walk_bars


def store_in(tmp_path: Path) -> BarStore:
    return ParquetBarStore(tmp_path)


def test_default_root_is_the_repo_data_folder() -> None:
    assert DEFAULT_DATA_ROOT == REPO_ROOT / "data"


def test_round_trip_keeps_values_dtypes_and_utc(tmp_path: Path) -> None:
    store = store_in(tmp_path)
    bars = random_walk_bars(500, freq="1min", start="2024-03-01")

    store.write("EURUSD", "M1", bars)
    out = store.read("EURUSD", "M1")

    pd.testing.assert_frame_equal(out, bars, check_freq=False)
    assert list(out.columns) == list(BAR_COLUMNS)
    assert all(out.dtypes == np.float64)
    assert str(out.index.dtype) == "datetime64[us, UTC]"
    assert out.index.name == "time"


def test_nanosecond_input_is_stored_at_microseconds(tmp_path: Path) -> None:
    store = store_in(tmp_path)
    bars = random_walk_bars(5, freq="1min", start="2024-03-01")
    bars.index = pd.DatetimeIndex(bars.index).as_unit("ns")

    store.write("EURUSD", "M1", bars)

    assert str(store.read("EURUSD", "M1").index.dtype) == "datetime64[us, UTC]"


def test_files_are_split_by_symbol_timeframe_and_year(tmp_path: Path) -> None:
    store = store_in(tmp_path)
    store.write("EURUSD", Timeframe.H4, random_walk_bars(12, freq="4h", start="2023-12-31"))

    folder = tmp_path / "bars" / "EURUSD" / "H4"
    assert sorted(p.name for p in folder.iterdir()) == ["2023.parquet", "2024.parquet"]
    assert len(store.read("EURUSD", Timeframe.H4)) == 12


def test_writes_merge_without_duplicates_and_the_newer_write_wins(tmp_path: Path) -> None:
    store = store_in(tmp_path)
    first = random_walk_bars(10, freq="1min", start="2024-03-01 10:00", seed=1)
    second = random_walk_bars(10, freq="1min", start="2024-03-01 10:05", seed=2)

    store.write("EURUSD", "M1", first)
    store.write("EURUSD", "M1", second)
    store.write("EURUSD", "M1", second)
    out = store.read("EURUSD", "M1")

    assert len(out) == 15
    assert out.index.is_unique
    pd.testing.assert_frame_equal(out.iloc[:5], first.iloc[:5], check_freq=False)
    pd.testing.assert_frame_equal(out.iloc[5:], second, check_freq=False)


def test_read_by_time_range_is_start_inclusive_end_exclusive(tmp_path: Path) -> None:
    store = store_in(tmp_path)
    store.write("EURUSD", Timeframe.D1, random_walk_bars(10, freq="1D", start="2023-12-28"))

    out = store.read(
        "EURUSD",
        Timeframe.D1,
        start=datetime(2023, 12, 30, tzinfo=UTC),
        end=datetime(2024, 1, 2, tzinfo=UTC),
    )

    assert [t.date() for t in out.index] == [
        date(2023, 12, 30),
        date(2023, 12, 31),
        date(2024, 1, 1),
    ]


def test_reading_nothing_stored_gives_empty_bars(tmp_path: Path) -> None:
    out = store_in(tmp_path).read("GBPUSD", Timeframe.H1)
    pd.testing.assert_frame_equal(out, empty_bars())


def test_days_lists_the_utc_days_with_m1_bars(tmp_path: Path) -> None:
    store = store_in(tmp_path)
    assert store.days("EURUSD") == set()

    store.write("EURUSD", "M1", random_walk_bars(3, freq="1min", start="2023-12-31 23:59"))
    store.write("EURUSD", Timeframe.D1, random_walk_bars(3, freq="1D", start="2024-02-01"))

    assert store.days("EURUSD") == {date(2023, 12, 31), date(2024, 1, 1)}


def test_writing_empty_bars_creates_nothing(tmp_path: Path) -> None:
    store_in(tmp_path).write("EURUSD", "M1", empty_bars())
    assert not (tmp_path / "bars").exists()


def test_invalid_bars_are_rejected(tmp_path: Path) -> None:
    bars = random_walk_bars(3, freq="1min")
    bars.iloc[0, 0] = -1.0
    with pytest.raises(InvalidBars):
        store_in(tmp_path).write("EURUSD", "M1", bars)


def utc(day: str) -> datetime:
    return datetime.fromisoformat(day).replace(tzinfo=UTC)


def three_days_in(tmp_path: Path) -> BarStore:
    store = store_in(tmp_path)
    store.write("EURUSD", "M1", random_walk_bars(3 * 1440, freq="1min", start="2024-01-09"))
    return store


def test_sources_are_recorded_per_day_and_read_for_a_time_range(tmp_path: Path) -> None:
    store = three_days_in(tmp_path)
    store.record_source("EURUSD", [date(2024, 1, 9), date(2024, 1, 10)], "dukascopy")
    store.record_source("EURUSD", [date(2024, 1, 11)], "csv with assumed spread")

    assert store.sources("EURUSD") == {"dukascopy", "csv with assumed spread"}
    assert store.sources("EURUSD", utc("2024-01-09"), utc("2024-01-11")) == {"dukascopy"}
    assert store.sources("EURUSD", utc("2024-01-10 12:00"), utc("2024-01-11 00:01")) == {
        "dukascopy",
        "csv with assumed spread",
    }
    assert store.sources("EURUSD", start=utc("2024-01-11")) == {"csv with assumed spread"}
    assert store.sources("EURUSD", end=utc("2024-01-09 00:01")) == {"dukascopy"}


def test_a_day_written_by_two_sources_reports_both(tmp_path: Path) -> None:
    store = three_days_in(tmp_path)
    store.record_source("EURUSD", [date(2024, 1, 9)], "dukascopy")
    store.record_source("EURUSD", [date(2024, 1, 9)], "csv")
    store.record_source("EURUSD", [date(2024, 1, 9)], "csv")

    assert store.sources("EURUSD", utc("2024-01-09"), utc("2024-01-10")) == {"dukascopy", "csv"}


def test_stored_days_without_a_recorded_source_are_unknown(tmp_path: Path) -> None:
    store = three_days_in(tmp_path)
    store.record_source("EURUSD", [date(2024, 1, 9)], "dukascopy")

    assert store.sources("EURUSD") == {"dukascopy", "unknown"}
    assert store.sources("GBPUSD") == set()


def test_sources_are_a_json_manifest_beside_the_symbol_bars(tmp_path: Path) -> None:
    store = three_days_in(tmp_path)
    store.record_source("EURUSD", [date(2024, 1, 10), date(2024, 1, 9)], "dukascopy")

    folder = tmp_path / "bars" / "EURUSD"
    assert json.loads((folder / "sources.json").read_text()) == {
        "2024-01-09": ["dukascopy"],
        "2024-01-10": ["dukascopy"],
    }
    assert not list(folder.glob("*.tmp"))
    reopened = ParquetBarStore(tmp_path)
    assert reopened.sources("EURUSD", utc("2024-01-09"), utc("2024-01-11")) == {"dukascopy"}


def test_last_bar_time_is_the_newest_open_time_or_none(tmp_path: Path) -> None:
    store = ParquetBarStore(tmp_path)
    assert store.last_bar_time("EURUSD", "M1") is None
    early = random_walk_bars(50, freq="1min", start="2023-12-30")
    late = random_walk_bars(50, freq="1min", start="2024-03-01")
    store.write("EURUSD", "M1", pd.concat([early, late]))
    assert store.last_bar_time("EURUSD", "M1") == datetime(2024, 3, 1, 0, 49, tzinfo=UTC)
    assert store.last_bar_time("EURUSD", Timeframe.H1) is None


def test_bar_stats_count_and_span_across_year_files(tmp_path: Path) -> None:
    store = ParquetBarStore(tmp_path)
    assert store.bar_stats("EURUSD", "M1") == (0, None, None)
    december = random_walk_bars(10, freq="1min", start="2023-12-29 12:00")
    january = random_walk_bars(5, freq="1min", start="2024-01-02 08:00", seed=3)
    store.write("EURUSD", "M1", december)
    store.write("EURUSD", "M1", january)
    count, first, last = store.bar_stats("EURUSD", "M1")
    assert count == 15
    assert first == december.index[0].to_pydatetime()
    assert last == january.index[-1].to_pydatetime()
