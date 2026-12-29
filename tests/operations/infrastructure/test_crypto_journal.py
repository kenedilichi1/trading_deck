from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from desk.operations.application.crypto_executor import (
    CryptoDecisionEntry,
    CryptoDecisionOutcome,
)
from desk.operations.infrastructure.crypto_journal import JsonlCryptoDecisionJournal
from desk.shared.domain.primitives import Side


def _entry(idx: int, *, outcome: CryptoDecisionOutcome = "filled") -> CryptoDecisionEntry:
    return CryptoDecisionEntry(
        time=datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC) + timedelta(minutes=idx),
        strategy="btc_breakout",
        symbol="BTCUSDT",
        side=Side.BUY,
        client_order_id=f"cid-{idx}",
        outcome=outcome,
        qty=Decimal("0.015"),
        entry_price=Decimal("60000.50"),
        stop_loss=Decimal("59000.25"),
        bull_case=f"bull-{idx}",
        bear_case=f"bear-{idx}",
        reasons=("reason-a",) if outcome != "filled" else (),
        kill_switch_triggered=(outcome == "emergency_closed"),
    )


def test_read_recent_on_missing_file_returns_empty(tmp_path: Path) -> None:
    journal = JsonlCryptoDecisionJournal(tmp_path / "nested" / "crypto_journal.jsonl")
    assert journal.read_recent() == ()


def test_record_creates_parent_dirs_and_reads_newest_first(tmp_path: Path) -> None:
    path = tmp_path / "deep" / "dir" / "decisions.jsonl"
    journal = JsonlCryptoDecisionJournal(path)

    e0 = _entry(0, outcome="rejected")
    e1 = _entry(1, outcome="dry_run")
    e2 = _entry(2, outcome="filled")
    e3 = _entry(3, outcome="emergency_closed")

    for entry in (e0, e1, e2, e3):
        journal.record(entry)

    assert path.exists()

    # Re-instantiate to verify durability on disk
    reloaded = JsonlCryptoDecisionJournal(path)
    recent_all = reloaded.read_recent(limit=50)
    assert recent_all == (e3, e2, e1, e0)

    recent_two = reloaded.read_recent(limit=2)
    assert recent_two == (e3, e2)

    assert reloaded.read_recent(limit=0) == ()
