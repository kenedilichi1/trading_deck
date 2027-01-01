from datetime import UTC, datetime
from pathlib import Path

from desk.strategies.application.ports import StoredChecks
from desk.strategies.domain.consistency import ConsistencyCheck
from desk.strategies.infrastructure.check_results_file import JsonCheckResults

WHEN = datetime(2025, 2, 3, 4, 5, tzinfo=UTC)


def _stored(spec_hash: str = "abc") -> StoredChecks:
    return StoredChecks(
        spec_hash=spec_hash,
        checks=(
            ConsistencyCheck("lookahead", "pass", "fine"),
            ConsistencyCheck("warmup", "warn", "slightly short", ("x1 warm-up: 2 of 9",)),
        ),
        checked_on="EURUSD H4, 3000 bars (2024-01-01 to 2024-12-31)",
        checked_at=WHEN,
    )


def test_nothing_stored_is_none(tmp_path: Path) -> None:
    assert JsonCheckResults(tmp_path / "runtime" / "checks.json").load("strategies/a.yaml") is None


def test_results_round_trip_per_spec_path(tmp_path: Path) -> None:
    store = JsonCheckResults(tmp_path / "runtime" / "checks.json")
    store.save("strategies/a.yaml", _stored("h1"))
    store.save("strategies/b.yaml", _stored("h2"))
    store.save("strategies/a.yaml", _stored("h3"))  # the latest replaces
    again = JsonCheckResults(tmp_path / "runtime" / "checks.json")
    assert again.load("strategies/a.yaml") == _stored("h3")
    assert again.load("strategies/b.yaml") == _stored("h2")


def test_an_unreadable_file_is_nothing_not_a_crash(tmp_path: Path) -> None:
    path = tmp_path / "checks.json"
    path.write_text("{not json")
    store = JsonCheckResults(path)
    assert store.load("strategies/a.yaml") is None
    store.save("strategies/a.yaml", _stored())  # and it can be written over
    assert store.load("strategies/a.yaml") == _stored()
