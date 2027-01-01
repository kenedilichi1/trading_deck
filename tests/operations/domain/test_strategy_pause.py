from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from desk.operations.domain.strategy_pause import (
    evaluate_auto_pause,
    paused_entry,
    resumed_entry,
    trades_since,
)
from desk.operations.domain.trade_ledger import LedgerTrade
from desk.risk.domain.crypto_policy import CryptoAutoPause
from desk.shared.domain.primitives import Side

T0 = datetime(2026, 6, 1, 8, 0, tzinfo=UTC)
RULE = CryptoAutoPause()  # 10R and 40 trades, the owner-approved defaults


def rs(*values: str) -> list[Decimal]:
    return [Decimal(v) for v in values]


def ledger_trade(hours: int, r: str | None, *, strategy: str = "s") -> LedgerTrade:
    return LedgerTrade(
        trade_id=f"t{hours}",
        desk="spot_paper",
        strategy=strategy,
        symbol="BTCUSDT_SPOT",
        side=Side.BUY,
        opened_at=T0 + timedelta(hours=hours - 1),
        closed_at=T0 + timedelta(hours=hours),
        entry_price=Decimal(100),
        initial_stop=Decimal(99),
        exit_price=Decimal(101),
        exit_reason="target",
        qty=Decimal(1),
        r_multiple=None if r is None else Decimal(r),
        source="spot_paper" if r is not None else "unpriced",
    )


def test_no_trades_means_keep_trading() -> None:
    result = evaluate_auto_pause([], RULE)
    assert result.pause_reason is None
    assert result.trades == 0 and result.expectancy_r is None
    assert result.drawdown_r == 0


def test_drawdown_from_the_peak_is_measured_in_r() -> None:
    result = evaluate_auto_pause(rs("2", "-1", "-3"), RULE)
    assert result.cumulative_r == Decimal(-2)
    assert result.drawdown_r == Decimal(4)  # peak +2 down to -2
    assert result.max_drawdown_r == Decimal(4)


def test_the_start_counts_as_the_first_peak() -> None:
    assert evaluate_auto_pause(rs("-3"), RULE).drawdown_r == Decimal(3)


def test_a_drawdown_just_under_the_limit_keeps_trading() -> None:
    result = evaluate_auto_pause(rs("-5", "-4.9"), RULE)
    assert result.pause_reason is None


def test_a_drawdown_at_the_limit_pauses() -> None:
    result = evaluate_auto_pause(rs("3", "-5", "-5"), RULE)
    assert result.pause_reason is not None
    assert "drawdown 10.00R" in result.pause_reason
    assert ">= 10R" in result.pause_reason


def test_a_deep_drawdown_that_recovered_still_pauses() -> None:
    # A missed evaluation must not hide a breach: the deepest fall in the window decides.
    result = evaluate_auto_pause(rs("-6", "-5", "12"), RULE)
    assert result.drawdown_r == 0
    assert result.max_drawdown_r == Decimal(11)
    assert result.pause_reason is not None


def test_negative_expectancy_needs_the_minimum_sample() -> None:
    thirty_nine = rs(*["-0.1"] * 39)
    assert evaluate_auto_pause(thirty_nine, RULE).pause_reason is None
    forty = rs(*["-0.1"] * 40)
    result = evaluate_auto_pause(forty, RULE)
    assert result.pause_reason is not None
    assert "expectancy" in result.pause_reason and "40 trades" in result.pause_reason


def test_zero_or_positive_expectancy_at_the_sample_keeps_trading() -> None:
    flat = rs(*["1", "-1"] * 20)
    result = evaluate_auto_pause(flat, RULE)
    assert result.expectancy_r == 0
    assert result.pause_reason is None
    assert evaluate_auto_pause(rs(*["0.2"] * 40), RULE).pause_reason is None


def test_the_drawdown_reason_wins_when_both_apply() -> None:
    result = evaluate_auto_pause(rs(*["-0.5"] * 40), RULE)  # 20R down and negative
    assert result.pause_reason is not None and "drawdown" in result.pause_reason


def test_custom_thresholds_apply() -> None:
    rule = CryptoAutoPause(max_drawdown_r=Decimal(2), min_trades_for_expectancy=3)
    assert evaluate_auto_pause(rs("-1", "-1"), rule).pause_reason is not None
    assert evaluate_auto_pause(rs("1", "-0.5", "-0.6"), rule).pause_reason is not None  # mean < 0


def test_trades_since_keeps_priced_trades_closed_after_the_baseline_oldest_first() -> None:
    trades = [
        ledger_trade(5, "-1"),
        ledger_trade(1, "2"),
        ledger_trade(3, None),  # unpriced: no R, skipped
        ledger_trade(4, "0.5"),
    ]
    assert trades_since(trades, None) == rs("2", "0.5", "-1")
    assert trades_since(trades, T0 + timedelta(hours=4)) == rs("-1")  # strictly after
    assert trades_since(trades, T0 + timedelta(hours=9)) == []


def test_pausing_records_when_and_why_and_is_idempotent() -> None:
    first = paused_entry(None, desk="testnet", strategy="s", reason="drawdown", now=T0)
    assert first.paused is True and first.paused_at == T0 and first.reason == "drawdown"
    again = paused_entry(first, desk="testnet", strategy="s", reason="other", now=T0 + timedelta(1))
    assert again == first  # already paused: nothing changes


def test_resuming_sets_the_baseline_and_keeps_the_history() -> None:
    paused = paused_entry(None, desk="testnet", strategy="s", reason="drawdown", now=T0)
    later = T0 + timedelta(days=2)
    resumed = resumed_entry(paused, reason="reviewed the trades", now=later)
    assert resumed.paused is False
    assert resumed.resumed_at == later and resumed.since == later
    assert resumed.resume_reason == "reviewed the trades"
    assert resumed.paused_at == T0 and resumed.reason == "drawdown"


def test_resuming_a_strategy_that_is_not_paused_changes_nothing() -> None:
    running = resumed_entry(
        paused_entry(None, desk="testnet", strategy="s", reason="x", now=T0),
        reason="r",
        now=T0 + timedelta(1),
    )
    assert resumed_entry(running, reason="again", now=T0 + timedelta(2)) == running


def test_pausing_after_a_resume_keeps_the_baseline() -> None:
    paused = paused_entry(None, desk="testnet", strategy="s", reason="a", now=T0)
    resumed = resumed_entry(paused, reason="r", now=T0 + timedelta(days=1))
    again = paused_entry(
        resumed, desk="testnet", strategy="s", reason="b", now=T0 + timedelta(days=3)
    )
    assert again.paused is True and again.reason == "b"
    assert again.since == resumed.since and again.resumed_at == resumed.resumed_at


def test_timestamps_must_be_timezone_aware() -> None:
    with pytest.raises(ValueError):
        paused_entry(
            None,
            desk="testnet",
            strategy="s",
            reason="x",
            now=datetime(2026, 1, 1),  # noqa: DTZ001
        )
