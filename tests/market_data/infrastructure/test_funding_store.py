"""Tests for ParquetFundingStore."""

from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from desk.market_data.domain.funding import FundingRate
from desk.market_data.infrastructure.funding_store import ParquetFundingStore


def _rate(ts: datetime, rate: str, symbol: str = "BTCUSDT") -> FundingRate:
    return FundingRate(symbol=symbol, funding_time=ts, rate=Decimal(rate))


def test_round_trip_preserves_exact_decimal_and_sorts_ascending(tmp_path: Path) -> None:
    store = ParquetFundingStore(tmp_path)
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    t1 = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
    t2 = datetime(2026, 1, 1, 16, 0, tzinfo=UTC)

    # Write out of order with high-precision Decimal values that floats cannot represent exactly.
    store.write(
        "BTCUSDT",
        [
            _rate(t2, "0.0001234567890123456789"),
            _rate(t0, "-0.00007500000000000001"),
            _rate(t1, "0.0001"),
        ],
    )

    path = tmp_path / "funding" / "BTCUSDT.parquet"
    assert path.exists()
    assert not list((tmp_path / "funding").glob("*.tmp"))

    out = store.read("BTCUSDT")
    assert len(out) == 3
    assert [r.funding_time for r in out] == [t0, t1, t2]
    assert out[0].rate == Decimal("-0.00007500000000000001")
    assert out[1].rate == Decimal("0.0001")
    assert out[2].rate == Decimal("0.0001234567890123456789")
    assert all(r.symbol == "BTCUSDT" for r in out)


def test_write_is_idempotent_and_newer_write_wins_on_same_funding_time(tmp_path: Path) -> None:
    store = ParquetFundingStore(tmp_path)
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    t1 = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
    t2 = datetime(2026, 1, 1, 16, 0, tzinfo=UTC)

    store.write("BTCUSDT", [_rate(t0, "0.0001"), _rate(t1, "0.0002")])
    store.write("BTCUSDT", [_rate(t1, "0.00025"), _rate(t2, "-0.00005")])
    store.write("BTCUSDT", [_rate(t1, "0.00025"), _rate(t2, "-0.00005")])

    out = store.read("BTCUSDT")
    assert [r.funding_time for r in out] == [t0, t1, t2]
    assert [r.rate for r in out] == [Decimal("0.0001"), Decimal("0.00025"), Decimal("-0.00005")]


def test_read_filters_start_inclusive_end_exclusive(tmp_path: Path) -> None:
    store = ParquetFundingStore(tmp_path)
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    t1 = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
    t2 = datetime(2026, 1, 1, 16, 0, tzinfo=UTC)
    t3 = datetime(2026, 1, 2, 0, 0, tzinfo=UTC)

    store.write(
        "BTCUSDT",
        [_rate(t0, "0.0001"), _rate(t1, "0.0002"), _rate(t2, "0.0003"), _rate(t3, "0.0004")],
    )

    out = store.read("BTCUSDT", start=t1, end=t3)
    assert [r.funding_time for r in out] == [t1, t2]

    assert [r.funding_time for r in store.read("BTCUSDT", start=t2)] == [t2, t3]
    assert [r.funding_time for r in store.read("BTCUSDT", end=t1)] == [t0]


def test_read_missing_symbol_and_write_empty_sequence(tmp_path: Path) -> None:
    store = ParquetFundingStore(tmp_path)
    assert store.read("ETHUSDT") == ()

    store.write("ETHUSDT", [])
    assert not (tmp_path / "funding" / "ETHUSDT.parquet").exists()
    assert store.read("ETHUSDT") == ()


def test_write_rejects_mismatched_symbol(tmp_path: Path) -> None:
    store = ParquetFundingStore(tmp_path)
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    with pytest.raises(ValueError, match="symbol"):
        store.write("BTCUSDT", [_rate(t0, "0.0001", symbol="ETHUSDT")])


def test_read_rejects_naive_datetimes(tmp_path: Path) -> None:
    store = ParquetFundingStore(tmp_path)
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    store.write("BTCUSDT", [_rate(t0, "0.0001")])

    with pytest.raises(ValueError, match="timezone-aware"):
        store.read("BTCUSDT", start=datetime(2026, 1, 1, 0, 0))  # noqa: DTZ001

    with pytest.raises(ValueError, match="timezone-aware"):
        store.read("BTCUSDT", end=datetime(2026, 1, 2, 0, 0))  # noqa: DTZ001


# --- QA adversarial edge cases --------------------------------------------------------------


def test_write_deduplicates_within_single_batch_last_wins(tmp_path: Path) -> None:
    store = ParquetFundingStore(tmp_path)
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    store.write("BTCUSDT", [_rate(t0, "0.0001"), _rate(t0, "0.00025")])
    out = store.read("BTCUSDT")
    assert len(out) == 1
    assert out[0].rate == Decimal("0.00025")


def test_read_empty_window_and_non_utc_aware_bounds(tmp_path: Path) -> None:
    store = ParquetFundingStore(tmp_path)
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    t1 = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
    store.write("BTCUSDT", [_rate(t0, "0.0001"), _rate(t1, "0.0002")])

    # start == end and start > end yield empty tuple
    assert store.read("BTCUSDT", start=t0, end=t0) == ()
    assert store.read("BTCUSDT", start=t1, end=t0) == ()

    # Non-UTC aware datetime is converted to UTC
    tz_plus2 = timezone(timedelta(hours=2))
    start_local = datetime(2026, 1, 1, 2, 0, tzinfo=tz_plus2)  # 00:00 UTC
    end_local = datetime(2026, 1, 1, 10, 0, tzinfo=tz_plus2)  # 08:00 UTC
    out = store.read("BTCUSDT", start=start_local, end=end_local)
    assert [r.funding_time for r in out] == [t0]


@pytest.mark.parametrize(
    "bad_symbol",
    [
        "",
        "../escape",
        "../../escape",
        "sub/dir",
        "BTCUSDT\\evil",
        "..",
    ],
)
def test_funding_store_rejects_unsafe_symbol_path_traversal(
    tmp_path: Path, bad_symbol: str
) -> None:
    store = ParquetFundingStore(tmp_path / "data")
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)

    with pytest.raises(ValueError, match="symbol"):
        store.write(bad_symbol, [_rate(t0, "0.0001", symbol=bad_symbol)])

    with pytest.raises(ValueError, match="symbol"):
        store.read(bad_symbol)


def test_funding_store_rejects_absolute_path_symbol(tmp_path: Path) -> None:
    store = ParquetFundingStore(tmp_path / "data")
    abs_symbol = str(tmp_path / "abs_escape")
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)

    with pytest.raises(ValueError, match="symbol"):
        store.write(abs_symbol, [_rate(t0, "0.0001", symbol=abs_symbol)])

    with pytest.raises(ValueError, match="symbol"):
        store.read(abs_symbol)
