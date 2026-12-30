from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from desk.operations.infrastructure.crypto_deposits import (
    CryptoDepositEntry,
    JsonlCryptoDepositsLedger,
    compute_twr,
)

T0 = datetime(2026, 5, 1, 10, 0, tzinfo=UTC)


def test_compute_twr_topup_without_trading_yields_zero_return() -> None:
    """Proves a $10 top-up onto $20 equity gives 0.00% TWR, NOT +50%."""
    cashflows = [
        CryptoDepositEntry(
            time=T0,
            kind="deposit",
            amount_usdt=Decimal("10"),
            ngn_amount=Decimal("16000"),
            effective_ngn_rate=Decimal("1600"),
            equity_before_usdt=Decimal("20"),
            note="P2P top-up",
        )
    ]
    summary = compute_twr(
        initial_equity_usdt=Decimal("20"),
        current_equity_usdt=Decimal("30"),
        cashflows=cashflows,
    )
    assert summary.total_deposited_usdt == Decimal("10")
    assert summary.total_withdrawn_usdt == Decimal("0")
    assert summary.net_deposits_usdt == Decimal("10")
    assert summary.trading_pnl_usdt == Decimal("0")
    assert summary.twr_pct == Decimal("0.00")
    assert summary.avg_ngn_rate == Decimal("1600.00")


def test_compute_twr_chains_subperiods_across_deposits_and_withdrawals() -> None:
    # Start $20 -> grow +10% to $22 -> deposit $10 (after=$32)
    # -> grow +10% to $35.20 -> withdraw $5.20 (after=$30)
    # -> grow +10% to $33.00
    # True TWR = (1.1 * 1.1 * 1.1 - 1) * 100 = 33.10%
    # Trading PnL = 33.00 - 20 - (10 - 5.20) = 8.20
    flows = [
        CryptoDepositEntry(
            time=T0 + timedelta(days=5),
            kind="withdrawal",
            amount_usdt=Decimal("5.20"),
            equity_before_usdt=Decimal("35.20"),
            note="take profits",
        ),
        CryptoDepositEntry(
            time=T0 + timedelta(days=1),
            kind="deposit",
            amount_usdt=Decimal("10"),
            ngn_amount=Decimal("16500"),
            effective_ngn_rate=Decimal("1650"),
            equity_before_usdt=Decimal("22"),
            note="top-up 1",
        ),
    ]
    summary = compute_twr(
        initial_equity_usdt=Decimal("20"),
        current_equity_usdt=Decimal("33.00"),
        cashflows=flows,
    )
    assert summary.total_deposited_usdt == Decimal("10")
    assert summary.total_withdrawn_usdt == Decimal("5.20")
    assert summary.net_deposits_usdt == Decimal("4.80")
    assert summary.trading_pnl_usdt == Decimal("8.20")
    assert summary.twr_pct == Decimal("33.10")
    assert summary.avg_ngn_rate == Decimal("1650.00")


def test_compute_twr_handles_zero_initial_equity_and_weighted_avg_ngn_rate() -> None:
    # Deposit 1: 20 USDT at 1600 NGN/USDT (32,000 NGN)
    # Deposit 2: 30 USDT at 1700 NGN/USDT (51,000 NGN)
    # Weighted avg = 83,000 / 50 = 1660.00 NGN/USDT
    flows = [
        CryptoDepositEntry(
            time=T0,
            kind="deposit",
            amount_usdt=Decimal("20"),
            ngn_amount=Decimal("32000"),
            effective_ngn_rate=Decimal("1600"),
            equity_before_usdt=Decimal("0"),
        ),
        CryptoDepositEntry(
            time=T0 + timedelta(days=1),
            kind="deposit",
            amount_usdt=Decimal("30"),
            ngn_amount=Decimal("51000"),
            effective_ngn_rate=Decimal("1700"),
            equity_before_usdt=Decimal("22"),
        ),
    ]
    # Sub-period 0->0 skipped; 20->22 = 1.1; after deposit = 52; final = 52 -> TWR = +10.00%
    summary = compute_twr(
        initial_equity_usdt=Decimal("0"),
        current_equity_usdt=Decimal("52"),
        cashflows=flows,
    )
    assert summary.twr_pct == Decimal("10.00")
    assert summary.trading_pnl_usdt == Decimal("2")
    assert summary.avg_ngn_rate == Decimal("1660.00")


def test_jsonl_deposits_ledger_records_reads_newest_first_and_skips_corrupt_lines(
    tmp_path: Path,
) -> None:
    path = tmp_path / "crypto_deposits.jsonl"
    ledger = JsonlCryptoDepositsLedger(path)
    assert ledger.read_all() == ()

    e1 = CryptoDepositEntry(
        time=T0,
        kind="deposit",
        amount_usdt=Decimal("20"),
        ngn_amount=Decimal("32000"),
        effective_ngn_rate=Decimal("1600"),
        equity_before_usdt=Decimal("0"),
        note="initial",
    )
    e2 = CryptoDepositEntry(
        time=T0 + timedelta(hours=2),
        kind="deposit",
        amount_usdt=Decimal("10"),
        equity_before_usdt=Decimal("20"),
        note="top-up",
    )
    ledger.record(e1)
    with path.open("a", encoding="utf-8") as fh:
        fh.write("{truncated bad json\n")
    ledger.record(e2)

    entries = ledger.read_all()
    assert len(entries) == 2
    assert entries[0] == e2
    assert entries[1] == e1
