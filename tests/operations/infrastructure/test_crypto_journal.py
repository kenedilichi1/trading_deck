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


def test_read_all_on_missing_or_empty_file_returns_empty(tmp_path: Path) -> None:
    missing = JsonlCryptoDecisionJournal(tmp_path / "missing" / "crypto_journal.jsonl")
    assert missing.read_all() == ()

    empty_path = tmp_path / "empty.jsonl"
    empty_path.write_text("\n   \n", encoding="utf-8")
    empty = JsonlCryptoDecisionJournal(empty_path)
    assert empty.read_all() == ()


def test_read_all_returns_every_entry_newest_first(tmp_path: Path) -> None:
    path = tmp_path / "crypto_journal.jsonl"
    journal = JsonlCryptoDecisionJournal(path)

    entries = [_entry(i, outcome="filled") for i in range(60)]
    for entry in entries:
        journal.record(entry)

    reloaded = JsonlCryptoDecisionJournal(path)
    all_entries = reloaded.read_all()
    assert len(all_entries) == 60
    assert all_entries == tuple(reversed(entries))


def test_read_all_and_read_recent_skip_corrupt_or_truncated_lines(tmp_path: Path) -> None:
    path = tmp_path / "crypto_journal.jsonl"
    journal = JsonlCryptoDecisionJournal(path)
    e1 = _entry(1, outcome="filled")
    e2 = _entry(2, outcome="emergency_closed")
    journal.record(e1)
    with path.open("a", encoding="utf-8") as fh:
        fh.write('{"truncated": true\n')
        fh.write('{"valid_json_wrong_schema": 123}\n')
    journal.record(e2)
    with path.open("ab") as fh:
        fh.write(b"\xff\xfe\xfd\n")

    reloaded = JsonlCryptoDecisionJournal(path)
    assert reloaded.read_all() == (e2, e1)
    assert reloaded.read_recent(limit=2) == (e2, e1)


def test_a_row_without_a_take_profit_has_no_take_profit_key(tmp_path: Path) -> None:
    """An older build's extra="forbid" model must still read rows written without the key."""
    import json

    journal = JsonlCryptoDecisionJournal(tmp_path / "j.jsonl")
    journal.record(_entry(0))
    journal.record(_entry(1).model_copy(update={"take_profit": Decimal("61000")}))
    first, second = (json.loads(line) for line in journal.path.read_text().splitlines())
    assert "take_profit" not in first
    assert second["take_profit"] == "61000"


def test_read_recent_reads_only_the_tail_and_matches_read_all(tmp_path: Path) -> None:
    journal = JsonlCryptoDecisionJournal(tmp_path / "j.jsonl")
    for i in range(300):
        journal.record(_entry(i))
    with journal.path.open("a", encoding="utf-8") as fh:
        fh.write("not json\n")
    assert journal.read_recent(5) == journal.read_all()[:5]
    assert journal.read_recent(1000) == journal.read_all()
    assert len(journal.read_recent(50)) == 50


def test_a_row_with_an_unknown_future_key_is_read_not_skipped(tmp_path: Path) -> None:
    import json

    journal = JsonlCryptoDecisionJournal(tmp_path / "j.jsonl")
    journal.record(_entry(0))
    line = json.loads(journal.path.read_text().splitlines()[0])
    line["some_future_field"] = "x"
    with journal.path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(line | {"client_order_id": "cid-future"}) + "\n")
    assert [e.client_order_id for e in journal.read_all()] == ["cid-future", "cid-0"]
    assert [e.client_order_id for e in journal.read_recent(5)] == ["cid-future", "cid-0"]


def test_writing_stays_strict_about_unknown_fields() -> None:
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        CryptoDecisionEntry.model_validate(_entry(0).model_dump() | {"some_future_field": "x"})
