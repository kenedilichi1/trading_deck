import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from desk.operations.domain.strategy_pause import (
    StrategyPauseEntry,
    paused_entry,
    resumed_entry,
)
from desk.operations.infrastructure.strategy_pause_store import (
    JsonStrategyPauseStore,
    StrategyPauseStoreError,
)

T0 = datetime(2026, 6, 1, 8, 0, tzinfo=UTC)


def paused(desk: str = "testnet", strategy: str = "s") -> StrategyPauseEntry:
    return paused_entry(None, desk=desk, strategy=strategy, reason="drawdown 10.00R", now=T0)  # type: ignore[arg-type]


def test_a_missing_file_is_an_empty_state(tmp_path: Path) -> None:
    store = JsonStrategyPauseStore(tmp_path / "pauses.json")
    assert store.read_all() == {}
    assert store.get("testnet", "s") is None


def test_an_entry_round_trips_and_survives_a_new_store_object(tmp_path: Path) -> None:
    path = tmp_path / "runtime" / "pauses.json"  # the folder does not exist yet
    JsonStrategyPauseStore(path).save(paused())
    loaded = JsonStrategyPauseStore(path).get("testnet", "s")
    assert loaded == paused()


def test_desks_and_strategies_are_kept_apart(tmp_path: Path) -> None:
    store = JsonStrategyPauseStore(tmp_path / "p.json")
    store.save(paused("testnet", "a"))
    store.save(paused("spot_paper", "a"))
    store.save(paused("testnet", "b"))
    assert set(store.read_all()) == {("testnet", "a"), ("spot_paper", "a"), ("testnet", "b")}


def test_saving_twice_is_idempotent_and_the_last_write_wins(tmp_path: Path) -> None:
    path = tmp_path / "p.json"
    store = JsonStrategyPauseStore(path)
    store.save(paused())
    once = path.read_bytes()
    store.save(paused())
    assert path.read_bytes() == once
    resumed = resumed_entry(paused(), reason="ok", now=T0 + timedelta(days=1))
    store.save(resumed)
    assert store.get("testnet", "s") == resumed
    assert len(store.read_all()) == 1


def test_no_temporary_file_is_left_behind(tmp_path: Path) -> None:
    JsonStrategyPauseStore(tmp_path / "p.json").save(paused())
    assert [p.name for p in tmp_path.iterdir()] == ["p.json"]


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        '{"version": 1}',
        '{"version": 1, "entries": []}',
        '{"version": 1, "entries": {"testnet:s": {"desk": "testnet"}}}',
        '{"version": 2, "entries": {}}',
    ],
)
def test_a_corrupt_file_fails_closed_and_is_not_overwritten(tmp_path: Path, text: str) -> None:
    path = tmp_path / "p.json"
    path.write_text(text, encoding="utf-8")
    store = JsonStrategyPauseStore(path)
    with pytest.raises(StrategyPauseStoreError):
        store.read_all()
    with pytest.raises(StrategyPauseStoreError):
        store.save(paused())
    assert path.read_text(encoding="utf-8") == text


def test_the_file_is_plain_json_an_owner_can_read(tmp_path: Path) -> None:
    path = tmp_path / "p.json"
    JsonStrategyPauseStore(path).save(paused())
    body = json.loads(path.read_text(encoding="utf-8"))
    assert body["version"] == 1
    assert body["entries"]["testnet:s"]["paused"] is True


def test_data_hold_counters_round_trip_and_an_older_file_without_them_still_loads(
    tmp_path: Path,
) -> None:
    from desk.operations.domain.strategy_pause import unjudged_entry

    path = tmp_path / "p.json"
    store = JsonStrategyPauseStore(path)
    entry = None
    for i in range(6):
        entry, _ = unjudged_entry(
            entry, desk="testnet", strategy="s", now=T0 + timedelta(hours=i), bar=timedelta(hours=1)
        )
    assert entry is not None
    store.save(entry)
    loaded = JsonStrategyPauseStore(path).get("testnet", "s")
    assert loaded == entry and loaded.data_hold is True and loaded.failed_checks == 6
    old = {
        "version": 1,
        "entries": {"testnet:s": {"desk": "testnet", "strategy": "s", "paused": False}},
    }
    path.write_text(json.dumps(old), encoding="utf-8")
    older = JsonStrategyPauseStore(path).get("testnet", "s")
    assert older is not None and older.data_hold is False and older.failed_checks == 0
