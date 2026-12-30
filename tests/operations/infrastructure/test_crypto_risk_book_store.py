"""Tests for durable atomic JSON persistence of `CryptoRiskBook`."""

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from desk.operations.infrastructure.crypto_risk_book_store import (
    CryptoRiskBookStoreError,
    JsonCryptoRiskBookStore,
)
from desk.risk.domain.crypto_policy import CryptoOpenPosition
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side


def _usdt(amount: str) -> Money:
    return Money(amount=Decimal(amount), currency="USDT")


def test_initial_load_when_missing_creates_baselines_and_attaches_positions(tmp_path: Path) -> None:
    store = JsonCryptoRiskBookStore(tmp_path / "state" / "book.json")
    now = datetime(2026, 6, 3, 14, 0, tzinfo=UTC)  # Wednesday
    pos = CryptoOpenPosition(
        symbol="BTCUSDT",
        side=Side.BUY,
        qty=Decimal("0.01"),
        risk_amount=Decimal("50"),
    )

    book = store.load_and_roll(equity=_usdt("10000"), now=now, open_positions=(pos,))
    assert book.equity == _usdt("10000")
    assert book.day_start_equity == Decimal("10000")
    assert book.week_start_equity == Decimal("10000")
    assert book.peak_equity == Decimal("10000")
    assert book.utc_day == date(2026, 6, 3)
    assert book.utc_week_start == date(2026, 6, 1)  # Monday
    assert book.open_positions == (pos,)


def test_save_and_reload_persists_peak_and_preserves_loss_baselines_across_restarts(
    tmp_path: Path,
) -> None:
    path = tmp_path / "nested" / "crypto_risk_book_testnet.json"
    store1 = JsonCryptoRiskBookStore(path)
    t1 = datetime(2026, 6, 3, 10, 0, tzinfo=UTC)
    book1 = store1.load_and_roll(equity=_usdt("10000"), now=t1, open_positions=())
    store1.save(book1)
    assert path.is_file()

    # Equity rises to 12,000 -> peak rises to 12,000 while day/week baselines remain 10,000
    store2 = JsonCryptoRiskBookStore(path)
    t2 = datetime(2026, 6, 3, 14, 0, tzinfo=UTC)
    book2 = store2.load_and_roll(equity=_usdt("12000"), now=t2, open_positions=())
    assert book2.peak_equity == Decimal("12000")
    assert book2.day_start_equity == Decimal("10000")
    assert book2.week_start_equity == Decimal("10000")
    store2.save(book2)

    # Equity drops to 9,500 on same UTC day -> peak MUST stay 12,000!
    store3 = JsonCryptoRiskBookStore(path)
    t3 = datetime(2026, 6, 3, 18, 0, tzinfo=UTC)
    book3 = store3.load_and_roll(equity=_usdt("9500"), now=t3, open_positions=())
    assert book3.equity == _usdt("9500")
    assert book3.peak_equity == Decimal("12000")
    assert book3.day_start_equity == Decimal("10000")
    assert book3.week_start_equity == Decimal("10000")


def test_utc_day_and_week_rollover_preserves_peak_equity(tmp_path: Path) -> None:
    path = tmp_path / "book.json"
    store = JsonCryptoRiskBookStore(path)

    # Wednesday: start at 10,000, peak at 11,000
    wed = datetime(2026, 6, 3, 12, 0, tzinfo=UTC)
    b1 = store.load_and_roll(equity=_usdt("10000"), now=wed, open_positions=())
    b1 = b1.roll_utc(wed, Decimal("11000"))
    store.save(b1)

    # Thursday 00:05 UTC: day rolls to 9,800, week stays 10,000, peak stays 11,000
    thu = datetime(2026, 6, 4, 0, 5, tzinfo=UTC)
    b2 = store.load_and_roll(equity=_usdt("9800"), now=thu, open_positions=())
    assert b2.utc_day == date(2026, 6, 4)
    assert b2.day_start_equity == Decimal("9800")
    assert b2.utc_week_start == date(2026, 6, 1)
    assert b2.week_start_equity == Decimal("10000")
    assert b2.peak_equity == Decimal("11000")
    store.save(b2)

    # Next Monday 00:01 UTC: both day and week roll to 9,600, peak STILL 11,000!
    mon = datetime(2026, 6, 8, 0, 1, tzinfo=UTC)
    b3 = store.load_and_roll(equity=_usdt("9600"), now=mon, open_positions=())
    assert b3.utc_day == date(2026, 6, 8)
    assert b3.day_start_equity == Decimal("9600")
    assert b3.utc_week_start == date(2026, 6, 8)
    assert b3.week_start_equity == Decimal("9600")
    assert b3.peak_equity == Decimal("11000")


@pytest.mark.parametrize(
    ("label", "raw_content"),
    [
        ("truncated_json", '{"currency": "USDT", "peak_equity":'),
        ("non_object", '["not", "a", "dict"]'),
        (
            "missing_field",
            json.dumps(
                {
                    "currency": "USDT",
                    "day_start_equity": "10000",
                    "week_start_equity": "10000",
                    # missing peak_equity
                    "utc_day": "2026-06-03",
                    "utc_week_start": "2026-06-01",
                }
            ),
        ),
        (
            "nan_decimal",
            json.dumps(
                {
                    "currency": "USDT",
                    "day_start_equity": "NaN",
                    "week_start_equity": "10000",
                    "peak_equity": "10000",
                    "utc_day": "2026-06-03",
                    "utc_week_start": "2026-06-01",
                }
            ),
        ),
        (
            "non_positive_peak",
            json.dumps(
                {
                    "currency": "USDT",
                    "day_start_equity": "10000",
                    "week_start_equity": "10000",
                    "peak_equity": "0",
                    "utc_day": "2026-06-03",
                    "utc_week_start": "2026-06-01",
                }
            ),
        ),
        (
            "bool_value",
            json.dumps(
                {
                    "currency": "USDT",
                    "day_start_equity": True,
                    "week_start_equity": "10000",
                    "peak_equity": "10000",
                    "utc_day": "2026-06-03",
                    "utc_week_start": "2026-06-01",
                }
            ),
        ),
        (
            "bad_date",
            json.dumps(
                {
                    "currency": "USDT",
                    "day_start_equity": "10000",
                    "week_start_equity": "10000",
                    "peak_equity": "10000",
                    "utc_day": "not-a-date",
                    "utc_week_start": "2026-06-01",
                }
            ),
        ),
        (
            "currency_mismatch",
            json.dumps(
                {
                    "currency": "BTC",
                    "day_start_equity": "10000",
                    "week_start_equity": "10000",
                    "peak_equity": "10000",
                    "utc_day": "2026-06-03",
                    "utc_week_start": "2026-06-01",
                }
            ),
        ),
    ],
)
def test_corrupt_or_invalid_json_fails_closed(tmp_path: Path, label: str, raw_content: str) -> None:
    path = tmp_path / f"{label}.json"
    path.write_text(raw_content, encoding="utf-8")
    store = JsonCryptoRiskBookStore(path)
    now = datetime(2026, 6, 3, 12, 0, tzinfo=UTC)

    with pytest.raises(CryptoRiskBookStoreError):
        store.load_and_roll(equity=_usdt("10000"), now=now, open_positions=())


def test_load_and_roll_capped_anchors_offset_and_tracks_virtual_drawdown(tmp_path: Path) -> None:
    path = tmp_path / "capped_book.json"
    store = JsonCryptoRiskBookStore(path)
    t1 = datetime(2026, 6, 3, 10, 0, tzinfo=UTC)

    # Cycle 1: exchange balance $1000 with capital_cap_usdt=$20 -> offset=$980, virtual equity=$20
    loaded1 = store.load_and_roll_capped(
        exchange_equity=_usdt("1000"),
        now=t1,
        open_positions=(),
        capital_cap_usdt=Decimal("20"),
    )
    assert loaded1.exchange_offset_usdt == Decimal("980")
    assert loaded1.virtual_equity_exhausted is False
    assert loaded1.book.equity == _usdt("20")
    assert loaded1.book.peak_equity == Decimal("20")
    assert loaded1.book.day_start_equity == Decimal("20")
    store.save(loaded1.book, exchange_offset_usdt=loaded1.exchange_offset_usdt)

    # Cycle 2: exchange loses $6 ($994) -> virtual equity is $14 (30% drawdown vs $20 peak!)
    t2 = datetime(2026, 6, 3, 14, 0, tzinfo=UTC)
    store2 = JsonCryptoRiskBookStore(path)
    loaded2 = store2.load_and_roll_capped(
        exchange_equity=_usdt("994"),
        now=t2,
        open_positions=(),
        capital_cap_usdt=Decimal("20"),
    )
    assert loaded2.exchange_offset_usdt == Decimal("980")
    assert loaded2.virtual_equity_exhausted is False
    assert loaded2.book.equity == _usdt("14")
    assert loaded2.book.peak_equity == Decimal("20")
    assert loaded2.book.day_start_equity == Decimal("20")
    store2.save(loaded2.book, exchange_offset_usdt=loaded2.exchange_offset_usdt)

    # Cycle 3: exchange drops to $980 (or below) -> virtual equity exhausted (<= 0), fail closed!
    t3 = datetime(2026, 6, 4, 1, 0, tzinfo=UTC)  # Next UTC day
    store3 = JsonCryptoRiskBookStore(path)
    loaded3 = store3.load_and_roll_capped(
        exchange_equity=_usdt("979"),
        now=t3,
        open_positions=(),
        capital_cap_usdt=Decimal("20"),
    )
    assert loaded3.virtual_equity_exhausted is True
    assert loaded3.book.equity.amount <= Decimal("0")
    assert loaded3.book.peak_equity == Decimal("20")
    # Saving after exhaustion keeps valid positive baselines on disk for future loads
    store3.save(loaded3.book, exchange_offset_usdt=loaded3.exchange_offset_usdt)
    reloaded = JsonCryptoRiskBookStore(path).load_and_roll_capped(
        exchange_equity=_usdt("979"),
        now=t3,
        open_positions=(),
        capital_cap_usdt=Decimal("20"),
    )
    assert reloaded.virtual_equity_exhausted is True


@pytest.mark.parametrize("bad_offset", ["-1", "NaN", "Infinity", True, "abc"])
def test_load_and_roll_capped_rejects_invalid_stored_exchange_offset(
    tmp_path: Path, bad_offset: object
) -> None:
    path = tmp_path / "bad_offset.json"
    path.write_text(
        json.dumps(
            {
                "currency": "USDT",
                "day_start_equity": "20",
                "week_start_equity": "20",
                "peak_equity": "20",
                "utc_day": "2026-06-03",
                "utc_week_start": "2026-06-01",
                "exchange_offset_usdt": bad_offset,
            }
        ),
        encoding="utf-8",
    )
    store = JsonCryptoRiskBookStore(path)
    now = datetime(2026, 6, 3, 12, 0, tzinfo=UTC)
    with pytest.raises(CryptoRiskBookStoreError):
        store.load_and_roll_capped(
            exchange_equity=_usdt("1000"),
            now=now,
            open_positions=(),
            capital_cap_usdt=Decimal("20"),
        )
