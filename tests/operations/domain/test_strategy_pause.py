from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from desk.operations.domain.crypto_autopilot import AutopilotDesk
from desk.operations.domain.strategy_pause import (
    StrategyPauseEntry,
    data_hold_reason,
    evaluate_auto_pause,
    judged_entry,
    pause_window,
    paused_entry,
    resumed_entry,
    unjudged_entry,
)
from desk.operations.domain.trade_ledger import LedgerTrade
from desk.risk.domain.crypto_policy import CryptoAutoPause
from desk.shared.domain.primitives import Side

T0 = datetime(2026, 6, 1, 8, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)
FOUR_HOURS = timedelta(hours=4)
RULE = CryptoAutoPause()  # 10R and 40 trades, the owner-approved defaults


def unjudged(
    previous: StrategyPauseEntry | None,
    *,
    desk: AutopilotDesk,
    strategy: str,
    now: datetime,
    bar: timedelta = HOUR,
) -> tuple[StrategyPauseEntry, bool]:
    return unjudged_entry(previous, desk=desk, strategy=strategy, now=now, bar=bar)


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
    assert result.pause_reason == "fell 10.0R below its peak (limit 10R)"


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
    assert result.pause_reason == "average \u22120.10R after 40 trades (must be positive)"


def test_zero_or_positive_expectancy_at_the_sample_keeps_trading() -> None:
    flat = rs(*["1", "-1"] * 20)
    result = evaluate_auto_pause(flat, RULE)
    assert result.expectancy_r == 0
    assert result.pause_reason is None
    assert evaluate_auto_pause(rs(*["0.2"] * 40), RULE).pause_reason is None


def test_the_drawdown_reason_wins_when_both_apply() -> None:
    result = evaluate_auto_pause(rs(*["-0.5"] * 40), RULE)  # 20R down and negative
    assert result.pause_reason is not None and "below its peak" in result.pause_reason


def test_custom_thresholds_apply() -> None:
    rule = CryptoAutoPause(max_drawdown_r=Decimal(2), min_trades_for_expectancy=3)
    assert evaluate_auto_pause(rs("-1", "-1"), rule).pause_reason is not None
    assert evaluate_auto_pause(rs("1", "-0.5", "-0.6"), rule).pause_reason is not None  # mean < 0


def test_the_window_keeps_trades_closed_after_the_baseline_oldest_first() -> None:
    trades = [ledger_trade(5, "-1"), ledger_trade(1, "2"), ledger_trade(4, "0.5")]
    assert pause_window(trades, None).rs == tuple(rs("2", "0.5", "-1"))
    assert pause_window(trades, T0 + timedelta(hours=4)).rs == tuple(rs("-1"))  # strictly after
    assert pause_window(trades, T0 + timedelta(hours=9)).rs == ()


def test_an_unpriced_trade_counts_as_a_minus_one_r_loss_in_closed_order() -> None:
    trades = [ledger_trade(3, "1"), ledger_trade(2, None), ledger_trade(1, "2")]
    window = pause_window(trades, None)
    assert window.rs == tuple(rs("2", "-1", "1"))
    assert window.assumed_loss_trades == 1


def test_unpriced_trades_before_the_baseline_are_not_counted() -> None:
    window = pause_window([ledger_trade(1, None), ledger_trade(5, None)], T0 + timedelta(hours=2))
    assert window.rs == tuple(rs("-1")) and window.assumed_loss_trades == 1


def test_unpriced_losses_push_a_strategy_over_the_drawdown_limit() -> None:
    trades = [ledger_trade(i, None) for i in range(1, 11)]  # ten unpriced closes
    window = pause_window(trades, None)
    result = evaluate_auto_pause(list(window.rs), RULE, window.assumed_loss_trades)
    assert result.pause_reason == (
        "fell 10.0R below its peak (limit 10R) (includes 10 unpriced trades counted as \u22121R)"
    )
    assert result.assumed_loss_trades == 10


def test_unpriced_trades_count_toward_the_expectancy_sample() -> None:
    priced = [ledger_trade(i, "-0.05") for i in range(1, 36)]  # 35 trades: below the sample of 40
    assert evaluate_auto_pause(list(pause_window(priced, None).rs), RULE).pause_reason is None
    unpriced = [ledger_trade(100 + i, None) for i in range(5)]  # five more, assumed -1R each
    window = pause_window([*priced, *unpriced], None)
    result = evaluate_auto_pause(list(window.rs), RULE, window.assumed_loss_trades)
    assert result.trades == 40  # the unpriced trades made the sample
    assert result.pause_reason == (
        "average \u22120.17R after 40 trades (must be positive)"
        " (includes 5 unpriced trades counted as \u22121R)"
    )


def test_one_assumed_trade_reads_in_the_singular() -> None:
    result = evaluate_auto_pause(rs("-10"), RULE, 1)
    assert result.pause_reason is not None
    assert result.pause_reason.endswith("(includes 1 unpriced trade counted as \u22121R)")


def test_no_note_when_nothing_was_assumed() -> None:
    result = evaluate_auto_pause(rs("-10"), RULE, 0)
    assert result.pause_reason == "fell 10.0R below its peak (limit 10R)"


# ---- data hold: a strategy that cannot be judged ------------------------------------------


def test_the_first_failed_check_starts_the_clock_and_the_count() -> None:
    entry, held = unjudged(None, desk="testnet", strategy="s", now=T0)
    assert held is False
    assert entry.unjudged_since == T0 and entry.failed_checks == 1 and entry.data_hold is False
    assert entry.paused is False


def test_five_failed_checks_in_a_short_time_is_no_hold_and_the_sixth_is() -> None:
    entry = None
    for i in range(5):
        entry, held = unjudged(entry, desk="testnet", strategy="s", now=T0 + timedelta(hours=i))
        assert held is False
    assert entry is not None and entry.failed_checks == 5 and entry.data_hold is False
    entry, held = unjudged(entry, desk="testnet", strategy="s", now=T0 + timedelta(hours=5))
    assert held is True and entry.data_hold is True and entry.failed_checks == 6
    assert entry.unjudged_since == T0


def test_twenty_four_hours_unjudged_holds_with_fewer_checks() -> None:
    first, _ = unjudged(None, desk="testnet", strategy="s", now=T0)
    just_under, held = unjudged(
        first, desk="testnet", strategy="s", now=T0 + timedelta(hours=23, minutes=59)
    )
    assert held is False and just_under.data_hold is False
    later, held = unjudged(just_under, desk="testnet", strategy="s", now=T0 + timedelta(hours=24))
    assert held is True and later.data_hold is True and later.failed_checks == 3


def test_a_held_strategy_stays_held_and_is_not_announced_again() -> None:
    entry = None
    for i in range(6):
        entry, _ = unjudged(entry, desk="testnet", strategy="s", now=T0 + timedelta(hours=i))
    assert entry is not None
    again, newly = unjudged(entry, desk="testnet", strategy="s", now=T0 + timedelta(hours=1))
    assert again.data_hold is True and newly is False
    assert again.unjudged_since == T0


def test_a_successful_evaluation_resets_the_counter_and_lifts_a_hold() -> None:
    entry = None
    for i in range(6):
        entry, _ = unjudged(entry, desk="testnet", strategy="s", now=T0 + timedelta(hours=i))
    assert entry is not None
    cleared, lifted = judged_entry(entry)
    assert lifted is True
    assert (
        cleared.data_hold is False and cleared.failed_checks == 0 and cleared.unjudged_since is None
    )
    again, lifted_again = judged_entry(cleared)
    assert lifted_again is False and again == cleared


def test_a_success_in_between_restarts_the_streak() -> None:
    entry = None
    for i in range(5):
        entry, _ = unjudged(entry, desk="testnet", strategy="s", now=T0 + timedelta(hours=i))
    assert entry is not None
    entry, _ = judged_entry(entry)
    entry, held = unjudged(entry, desk="testnet", strategy="s", now=T0 + timedelta(hours=2))
    assert (
        held is False
        and entry.failed_checks == 1
        and entry.unjudged_since == T0 + timedelta(hours=2)
    )


def test_the_hold_reason_names_when_the_history_went_missing() -> None:
    entry, _ = unjudged(None, desk="testnet", strategy="s", now=T0)
    assert data_hold_reason(entry) == "trade history unavailable since 2026-06-01 08:00 UTC"


def test_unjudging_keeps_an_owner_pause_record_untouched_in_shape() -> None:
    paused = paused_entry(None, desk="testnet", strategy="s", reason="x", now=T0)
    entry, _ = unjudged(paused, desk="testnet", strategy="s", now=T0 + timedelta(hours=1))
    assert entry.paused is True and entry.reason == "x"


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


def test_several_unjudged_checks_in_one_h1_bar_count_once() -> None:
    entry = None
    for minute in (0, 5, 20, 59):  # other symbols and re-runs inside 08:00-09:00
        entry, held = unjudged(
            entry, desk="testnet", strategy="s", now=T0 + timedelta(minutes=minute)
        )
        assert held is False
    assert entry is not None and entry.failed_checks == 1
    assert entry.last_failed_bar == T0


def test_a_new_bar_counts_again() -> None:
    first, _ = unjudged(None, desk="testnet", strategy="s", now=T0 + timedelta(minutes=30))
    second, _ = unjudged(first, desk="testnet", strategy="s", now=T0 + timedelta(minutes=61))
    assert second.failed_checks == 2 and second.last_failed_bar == T0 + HOUR


def test_six_unjudged_h1_bars_hold_and_five_do_not() -> None:
    entry = None
    for i in range(5):
        for minute in (0, 10, 40):  # three lanes a bar
            entry, held = unjudged(
                entry,
                desk="testnet",
                strategy="s",
                now=T0 + timedelta(hours=i, minutes=minute),
            )
            assert held is False
    assert entry is not None and entry.failed_checks == 5 and entry.data_hold is False
    entry, held = unjudged(entry, desk="testnet", strategy="s", now=T0 + timedelta(hours=5))
    assert held is True and entry.data_hold is True and entry.failed_checks == 6


def test_the_24_hour_rule_still_holds_inside_a_bar_that_is_not_counted() -> None:
    first, _ = unjudged(None, desk="testnet", strategy="s", now=T0, bar=FOUR_HOURS)
    held_entry, held = unjudged(
        first, desk="testnet", strategy="s", now=T0 + timedelta(hours=24), bar=FOUR_HOURS
    )
    assert held is True and held_entry.data_hold is True


def test_h4_reaches_the_24_hour_limit_as_six_bars_or_as_time() -> None:
    entry = None
    for i in range(6):
        entry, held = unjudged(
            entry, desk="testnet", strategy="s", now=T0 + timedelta(hours=4 * i), bar=FOUR_HOURS
        )
    assert held is True  # the sixth bar is 20 h in: the count reaches six before 24 h
    assert entry is not None and entry.failed_checks == 6
    time_only, held = unjudged(None, desk="testnet", strategy="s", now=T0, bar=FOUR_HOURS)
    later, held = unjudged(
        time_only, desk="testnet", strategy="s", now=T0 + timedelta(hours=24), bar=FOUR_HOURS
    )
    assert held is True and later.failed_checks == 2


def test_a_success_clears_the_bar_marker_too() -> None:
    entry, _ = unjudged(None, desk="testnet", strategy="s", now=T0)
    cleared, _ = judged_entry(entry)
    assert cleared.last_failed_bar is None and cleared.failed_checks == 0
    again, _ = unjudged(cleared, desk="testnet", strategy="s", now=T0 + timedelta(minutes=10))
    assert again.failed_checks == 1  # the same bar counts afresh after a success


def test_an_h4_check_counts_as_a_new_bar_only_across_the_04_00_boundary() -> None:
    before = datetime(2026, 6, 2, 3, 59, tzinfo=UTC)
    first, _ = unjudged(None, desk="testnet", strategy="s", now=before, bar=FOUR_HOURS)
    assert first.last_failed_bar == datetime(2026, 6, 2, 0, 0, tzinfo=UTC)
    same, _ = unjudged(
        first, desk="testnet", strategy="s", now=before.replace(second=59), bar=FOUR_HOURS
    )
    assert same.failed_checks == 1  # 03:59:59 is still the 00:00 bar
    across, _ = unjudged(
        same,
        desk="testnet",
        strategy="s",
        now=datetime(2026, 6, 2, 4, 0, tzinfo=UTC),
        bar=FOUR_HOURS,
    )
    assert across.failed_checks == 2
    assert across.last_failed_bar == datetime(2026, 6, 2, 4, 0, tzinfo=UTC)


def test_a_d1_bar_runs_from_midnight_to_midnight_utc() -> None:
    day = timedelta(days=1)
    late = datetime(2026, 6, 2, 23, 59, tzinfo=UTC)
    first, _ = unjudged(None, desk="testnet", strategy="s", now=late, bar=day)
    assert first.last_failed_bar == datetime(2026, 6, 2, 0, 0, tzinfo=UTC)
    morning, _ = unjudged(
        first, desk="testnet", strategy="s", now=datetime(2026, 6, 2, 0, 1, tzinfo=UTC), bar=day
    )
    assert morning.failed_checks == 1  # still the same day's bar
    midnight, _ = unjudged(
        first, desk="testnet", strategy="s", now=datetime(2026, 6, 3, 0, 0, tzinfo=UTC), bar=day
    )
    assert midnight.failed_checks == 2
    assert midnight.last_failed_bar == datetime(2026, 6, 3, 0, 0, tzinfo=UTC)


def test_resuming_clears_any_data_hold_fields_left_on_the_entry() -> None:
    base = paused_entry(None, desk="testnet", strategy="s", reason="x", now=T0)
    stale = StrategyPauseEntry.model_validate(
        {
            **base.model_dump(),
            "data_hold": True,
            "unjudged_since": T0 - timedelta(days=3),
            "failed_checks": 9,
            "last_failed_bar": T0 - timedelta(days=3),
        }
    )
    resumed = resumed_entry(stale, reason="ok", now=T0 + timedelta(days=1))
    assert resumed.paused is False
    assert resumed.data_hold is False and resumed.failed_checks == 0
    assert resumed.unjudged_since is None and resumed.last_failed_bar is None
