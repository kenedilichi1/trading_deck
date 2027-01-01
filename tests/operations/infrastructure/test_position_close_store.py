from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from desk.operations.infrastructure.position_close_store import JsonlPositionCloseStore
from desk.shared.domain.primitives import Side
from desk.trading.domain.position_close import PositionClose

T0 = datetime(2026, 6, 1, 8, 0, tzinfo=UTC)


def close(hours: int, pnl: str = "1") -> PositionClose:
    return PositionClose(
        symbol="BTCUSDT",
        side=Side.BUY,
        opened_at=T0,
        closed_at=T0 + timedelta(hours=hours),
        qty=Decimal("0.01"),
        entry_price=Decimal("60000"),
        exit_price=Decimal("61000"),
        pnl_usdt=Decimal(pnl),
        fees_usdt=Decimal("0.1"),
    )


def test_a_missing_file_reads_as_empty(tmp_path: Path) -> None:
    assert JsonlPositionCloseStore(tmp_path / "none" / "closes.jsonl").read_all() == ()


def test_merge_stores_new_closes_oldest_first_and_returns_all(tmp_path: Path) -> None:
    store = JsonlPositionCloseStore(tmp_path / "d" / "closes.jsonl")
    merged = store.merge([close(5), close(1)])
    assert [c.closed_at for c in merged] == [T0 + timedelta(hours=1), T0 + timedelta(hours=5)]
    assert JsonlPositionCloseStore(tmp_path / "d" / "closes.jsonl").read_all() == merged


def test_merging_the_same_closes_again_adds_nothing(tmp_path: Path) -> None:
    path = tmp_path / "closes.jsonl"
    store = JsonlPositionCloseStore(path)
    store.merge([close(1), close(2)])
    size = path.stat().st_size
    again = JsonlPositionCloseStore(path).merge([close(2), close(1), close(1)])
    assert len(again) == 2
    assert path.stat().st_size == size


def test_a_later_fetch_adds_only_the_new_close(tmp_path: Path) -> None:
    store = JsonlPositionCloseStore(tmp_path / "closes.jsonl")
    store.merge([close(1)])
    merged = store.merge([close(1), close(3)])
    assert [c.closed_at for c in merged] == [T0 + timedelta(hours=1), T0 + timedelta(hours=3)]


def test_corrupt_lines_are_skipped(tmp_path: Path) -> None:
    path = tmp_path / "closes.jsonl"
    store = JsonlPositionCloseStore(path)
    store.merge([close(1)])
    with path.open("a", encoding="utf-8") as fh:
        fh.write("{not json\n")
    assert len(store.read_all()) == 1


def test_a_revised_row_for_the_same_close_replaces_the_earlier_one(tmp_path: Path) -> None:
    path = tmp_path / "closes.jsonl"
    store = JsonlPositionCloseStore(path)
    store.merge([close(1, pnl="1")])

    merged = JsonlPositionCloseStore(path).merge([close(1, pnl="2")])

    assert [c.pnl_usdt for c in merged] == [Decimal("2")]
    assert [c.pnl_usdt for c in JsonlPositionCloseStore(path).read_all()] == [Decimal("2")]


def test_a_revised_row_is_not_appended_again_on_the_next_merge(tmp_path: Path) -> None:
    path = tmp_path / "closes.jsonl"
    store = JsonlPositionCloseStore(path)
    store.merge([close(1, pnl="1")])
    store.merge([close(1, pnl="2")])
    size = path.stat().st_size

    store.merge([close(1, pnl="2")])

    assert path.stat().st_size == size


def test_closes_with_the_same_time_are_ordered_deterministically(tmp_path: Path) -> None:
    store = JsonlPositionCloseStore(tmp_path / "closes.jsonl")
    a = close(1).model_copy(update={"symbol": "ETHUSDT"})
    b = close(1).model_copy(update={"opened_at": T0 - timedelta(hours=1)})
    assert store.merge([a, b]) == store.merge([b, a])
    assert [c.symbol for c in store.read_all()] == ["BTCUSDT", "ETHUSDT"]
