from collections.abc import Iterable
from datetime import date, datetime, timedelta

import pandas as pd
import pytest

import desk.market_data.application.ingest as ingest_module
from desk.market_data.application.ingest import (
    IngestReport,
    days_without_bars,
    ingest,
    rebuild_bars,
)
from desk.market_data.application.ports import BarStore, MinuteBarSource
from desk.market_data.domain.bar import StoredTimeframe, Timeframe
from desk.market_data.domain.bars import empty_bars, validate_bars
from desk.market_data.domain.resample import resample
from tests.bar_fixtures import random_walk_bars

TUE, WED, THU = date(2024, 1, 9), date(2024, 1, 10), date(2024, 1, 11)
SAT = date(2024, 1, 13)  # no bars


def day_of_minutes(day: date, seed: int = 0) -> pd.DataFrame:
    return random_walk_bars(1440, seed=seed, start=day.isoformat(), freq="1min")


class FakeSource:
    def __init__(self, days: dict[date, pd.DataFrame | BaseException], name: str = "fake") -> None:
        self.days = days
        self.name = name
        self.calls: list[date] = []

    def minute_bars(self, symbol: str, day: date) -> pd.DataFrame:
        self.calls.append(day)
        result = self.days.get(day, empty_bars())
        if isinstance(result, BaseException):
            raise result
        return result


class InMemoryStore:
    def __init__(self) -> None:
        self.frames: dict[tuple[str, str], pd.DataFrame] = {}
        self.writes: list[tuple[str, str]] = []
        self.recorded: dict[date, set[str]] = {}

    def write(self, symbol: str, timeframe: StoredTimeframe, bars: pd.DataFrame) -> None:
        key = (symbol, str(timeframe))
        self.writes.append(key)
        merged = pd.concat([self.frames.get(key, empty_bars()), validate_bars(bars)])
        merged = merged[~merged.index.duplicated(keep="last")].sort_index()
        self.frames[key] = validate_bars(merged)

    def read(
        self,
        symbol: str,
        timeframe: StoredTimeframe,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> pd.DataFrame:
        bars = self.frames.get((symbol, str(timeframe)), empty_bars())
        if start is not None:
            bars = bars[bars.index >= start]
        if end is not None:
            bars = bars[bars.index < end]
        return bars

    def days(self, symbol: str) -> set[date]:
        return {t.date() for t in self.read(symbol, "M1").index}

    def record_source(self, symbol: str, days: Iterable[date], source: str) -> None:
        for day in days:
            self.recorded.setdefault(day, set()).add(source)

    def sources(
        self, symbol: str, start: datetime | None = None, end: datetime | None = None
    ) -> set[str]:
        days = {t.date() for t in self.read(symbol, "M1", start, end).index}
        return set().union(*(self.recorded.get(day, {"unknown"}) for day in days))


def run(source: MinuteBarSource, store: BarStore, start: date, end: date) -> IngestReport:
    return ingest(source, store, "EURUSD", start, end)


def test_fetches_each_day_inclusive_and_reports_empty_days() -> None:
    source = FakeSource({TUE: day_of_minutes(TUE), WED: day_of_minutes(WED, seed=1)})
    store = InMemoryStore()

    report = run(source, store, TUE, THU)

    assert source.calls == [TUE, WED, THU]
    assert report.fetched == (TUE, WED)
    assert report.empty == (THU,)
    assert report.failed == ()
    assert report.skipped == 0
    assert store.days("EURUSD") == {TUE, WED}
    assert len(store.read("EURUSD", "M1")) == 2 * 1440


def test_second_run_fetches_nothing_and_changes_nothing() -> None:
    source = FakeSource({TUE: day_of_minutes(TUE)})
    store = InMemoryStore()
    run(source, store, TUE, TUE)
    before = {key: frame.copy() for key, frame in store.frames.items()}
    source.calls.clear()
    store.writes.clear()

    report = run(source, store, TUE, TUE)

    assert source.calls == []
    assert store.writes == []
    assert report.skipped == 1
    assert report.fetched == ()
    for key, frame in before.items():
        pd.testing.assert_frame_equal(store.frames[key], frame)


def test_resumes_by_fetching_only_missing_days() -> None:
    source = FakeSource({d: day_of_minutes(d, seed=i) for i, d in enumerate((TUE, WED, THU))})
    store = InMemoryStore()
    store.write("EURUSD", "M1", day_of_minutes(TUE))

    report = run(source, store, TUE, THU)

    assert source.calls == [WED, THU]
    assert report.fetched == (WED, THU)
    assert report.skipped == 1


def test_keeps_going_past_a_failed_day_and_retries_it_next_run() -> None:
    source = FakeSource(
        {TUE: day_of_minutes(TUE), WED: OSError("connection reset"), THU: day_of_minutes(THU)}
    )
    store = InMemoryStore()

    report = run(source, store, TUE, THU)

    assert report.fetched == (TUE, THU)
    assert len(report.failed) == 1
    assert report.failed[0].day == WED
    assert "connection reset" in report.failed[0].reason
    assert store.days("EURUSD") == {TUE, THU}

    source.days[WED] = day_of_minutes(WED)
    source.calls.clear()
    assert run(source, store, TUE, THU).fetched == (WED,)
    assert source.calls == [WED]


def test_bars_outside_the_requested_day_fail_that_day() -> None:
    source = FakeSource({TUE: day_of_minutes(WED)})
    store = InMemoryStore()

    report = run(source, store, TUE, TUE)

    assert report.fetched == ()
    assert report.failed[0].day == TUE
    assert "outside" in report.failed[0].reason
    assert store.days("EURUSD") == set()


def test_rebuilds_every_timeframe_from_stored_m1() -> None:
    source = FakeSource({TUE: day_of_minutes(TUE), WED: day_of_minutes(WED, seed=1)})
    store = InMemoryStore()

    run(source, store, TUE, WED)

    m1 = store.read("EURUSD", "M1")
    for timeframe in Timeframe:
        pd.testing.assert_frame_equal(store.read("EURUSD", timeframe), resample(m1, timeframe))


def test_a_later_run_completes_bars_that_span_the_day_boundary() -> None:
    # The D1 bar opening Tuesday 22:00 UTC needs Tuesday's last two hours and Wednesday.
    source = FakeSource({d: day_of_minutes(d, seed=i) for i, d in enumerate((TUE, WED, THU))})
    store = InMemoryStore()
    run(source, store, TUE, TUE)
    run(source, store, THU, THU)
    run(source, store, WED, WED)

    m1 = store.read("EURUSD", "M1")
    assert len(m1) == 3 * 1440
    for timeframe in Timeframe:
        pd.testing.assert_frame_equal(store.read("EURUSD", timeframe), resample(m1, timeframe))


def test_rebuild_leaves_bars_far_from_new_days_alone() -> None:
    # Only the New York sessions touching the new days are rebuilt, not all history.
    source = FakeSource({TUE: day_of_minutes(TUE)})
    store = InMemoryStore()
    planted = random_walk_bars(1, start="2023-06-01 21:00", freq="1D")
    store.write("EURUSD", Timeframe.D1, planted)

    run(source, store, TUE, TUE)

    d1 = store.read("EURUSD", Timeframe.D1)
    pd.testing.assert_frame_equal(d1.iloc[:1], planted, check_freq=False)
    assert list(d1.index[1:]) == [
        pd.Timestamp(TUE, tz="UTC") - timedelta(hours=2),
        pd.Timestamp(TUE, tz="UTC") + timedelta(hours=22),
    ]


def test_no_new_days_means_no_rebuild() -> None:
    store = InMemoryStore()
    report = run(FakeSource({}), store, SAT, SAT)
    assert report.empty == (SAT,)
    assert store.writes == []


def test_start_after_end_is_rejected() -> None:
    with pytest.raises(ValueError, match="start"):
        run(FakeSource({}), InMemoryStore(), WED, TUE)


def test_merging_stored_days_completes_a_day_split_across_two_imports() -> None:
    # HistData files are in UTC-5, so two consecutive monthly files each hold part of the
    # UTC day at their edge. Importing the second must not skip the day the first touched.
    full = day_of_minutes(THU)
    store = InMemoryStore()
    ingest(FakeSource({THU: full.iloc[:300]}), store, "EURUSD", THU, THU, merge_stored=True)

    report = ingest(
        FakeSource({THU: full.iloc[300:]}), store, "EURUSD", THU, THU, merge_stored=True
    )

    assert report.fetched == (THU,)
    assert report.skipped == 0
    m1 = store.read("EURUSD", "M1")
    pd.testing.assert_frame_equal(m1, full, check_freq=False)
    for timeframe in Timeframe:
        pd.testing.assert_frame_equal(store.read("EURUSD", timeframe), resample(m1, timeframe))


def test_merging_overwrites_stored_minutes_with_the_newer_import() -> None:
    store = InMemoryStore()
    store.write("EURUSD", "M1", day_of_minutes(THU, seed=1))
    newer = day_of_minutes(THU, seed=2)

    ingest(FakeSource({THU: newer}), store, "EURUSD", THU, THU, merge_stored=True)

    pd.testing.assert_frame_equal(store.read("EURUSD", "M1"), newer, check_freq=False)


def test_records_the_source_of_each_stored_day_but_not_of_empty_or_failed_days() -> None:
    source = FakeSource(
        {TUE: day_of_minutes(TUE), WED: OSError("reset"), THU: day_of_minutes(THU)},
        name="dukascopy",
    )
    store = InMemoryStore()

    run(source, store, TUE, SAT)

    assert store.recorded == {TUE: {"dukascopy"}, THU: {"dukascopy"}}
    assert store.sources("EURUSD") == {"dukascopy"}


def test_merging_another_source_into_a_stored_day_records_both() -> None:
    store = InMemoryStore()
    run(FakeSource({THU: day_of_minutes(THU)}, name="dukascopy"), store, THU, THU)

    ingest(
        FakeSource({THU: day_of_minutes(THU, seed=1)}, name="csv"),
        store,
        "EURUSD",
        THU,
        THU,
        merge_stored=True,
    )

    assert store.recorded == {THU: {"dukascopy", "csv"}}


def assert_bars_match_m1(store: InMemoryStore) -> None:
    m1 = store.read("EURUSD", "M1")
    for timeframe in Timeframe:
        pd.testing.assert_frame_equal(store.read("EURUSD", timeframe), resample(m1, timeframe))


def test_minutes_stored_without_bars_are_rebuilt_on_the_next_run() -> None:
    # A fetch stopped before its rebuild leaves minutes with no M15/H1/H4/D1 bars; fetching
    # the same range again must heal that, even though no day needs downloading.
    store = InMemoryStore()
    store.write("EURUSD", "M1", day_of_minutes(TUE))
    store.write("EURUSD", "M1", day_of_minutes(WED, seed=1))

    report = run(FakeSource({}), store, TUE, WED)

    assert report.fetched == ()
    assert_bars_match_m1(store)


def test_a_long_fetch_builds_bars_as_it_goes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ingest_module, "_CHECKPOINT_DAYS", 2)
    days = [TUE, WED, THU]
    source = FakeSource(
        {TUE: day_of_minutes(TUE), WED: day_of_minutes(WED, seed=1), THU: KeyboardInterrupt()}
    )
    store = InMemoryStore()

    with pytest.raises(KeyboardInterrupt):
        run(source, store, days[0], days[-1])

    # the owner stopped it on the third day; the first two already have their bars
    assert not store.read("EURUSD", Timeframe.H1).empty
    assert_bars_match_m1(store)


def test_rebuilding_in_chunks_matches_one_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ingest_module, "_REBUILD_CHUNK_DAYS", 1)
    source = FakeSource({d: day_of_minutes(d, seed=i) for i, d in enumerate((TUE, WED, THU))})
    store = InMemoryStore()
    run(source, store, TUE, THU)
    assert_bars_match_m1(store)


def minutes_only_store() -> InMemoryStore:
    store = InMemoryStore()
    for i, day in enumerate((TUE, WED, THU)):
        store.write("EURUSD", "M1", day_of_minutes(day, seed=i))
    return store


def test_days_without_bars_lists_stored_days_with_minutes_but_no_hourly_bars() -> None:
    store = minutes_only_store()
    assert days_without_bars(store, "EURUSD", TUE, THU) == [TUE, WED, THU]
    assert days_without_bars(store, "EURUSD", WED, WED) == [WED]
    rebuild_bars(store, "EURUSD", TUE, TUE)
    # a session runs past midnight UTC, so rebuilding Tuesday also builds Wednesday's start
    assert days_without_bars(store, "EURUSD", TUE, THU) == [THU]


def test_days_without_bars_leaves_saturdays_out() -> None:
    store = InMemoryStore()
    store.write("EURUSD", "M1", day_of_minutes(SAT))
    assert days_without_bars(store, "EURUSD", SAT, SAT) == []


def test_rebuild_bars_builds_every_timeframe_from_stored_minutes() -> None:
    store = minutes_only_store()
    rebuild_bars(store, "EURUSD", TUE, THU)
    assert_bars_match_m1(store)


def test_rebuild_bars_twice_changes_nothing() -> None:
    store = minutes_only_store()
    rebuild_bars(store, "EURUSD", TUE, THU)
    once = {key: frame.copy() for key, frame in store.frames.items()}
    rebuild_bars(store, "EURUSD", TUE, THU)
    for key, frame in once.items():
        pd.testing.assert_frame_equal(store.frames[key], frame)


def test_rebuild_bars_reports_each_chunk_before_doing_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ingest_module, "_REBUILD_CHUNK_DAYS", 1)
    store = minutes_only_store()
    seen: list[tuple[date, date]] = []
    rebuild_bars(store, "EURUSD", TUE, THU, before_chunk=lambda a, b: seen.append((a, b)))
    assert seen == [(TUE, TUE), (WED, WED), (THU, THU)]


def test_a_before_chunk_that_raises_stops_the_rebuild(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ingest_module, "_REBUILD_CHUNK_DAYS", 1)
    store = minutes_only_store()

    def stop(first: date, last: date) -> None:
        if first == WED:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        rebuild_bars(store, "EURUSD", TUE, THU, before_chunk=stop)
    assert days_without_bars(store, "EURUSD", TUE, THU) == [THU]  # only Tuesday's chunk ran
