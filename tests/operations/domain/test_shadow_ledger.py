from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from desk.operations.domain.shadow_ledger import (
    ScoredShadow,
    ShadowBar,
    ShadowOutcome,
    ShadowSignal,
    reason_key,
    reason_label,
    score_triple_barrier,
    summarize_shadow,
)
from desk.shared.domain.primitives import Side

T0 = datetime(2026, 6, 1, 8, 0, tzinfo=UTC)  # the signal bar's open time
STEP = timedelta(hours=1)
D = Decimal


def bar(k: int, high: str, low: str, close: str) -> ShadowBar:
    """Bar k after the signal bar (open time T0 + k hours)."""
    return ShadowBar(time=T0 + STEP * k, high=D(high), low=D(low), close=D(close))


def score(
    bars: list[ShadowBar],
    *,
    side: Side = Side.BUY,
    entry: str = "100",
    stop: str = "99",
    take_profit: str | None = None,
    limit: int = 5,
    fee: str = "0",
    slip: str = "0",
    min_rr: str = "2",
) -> ShadowOutcome:
    return score_triple_barrier(
        side=side,
        entry=D(entry),
        stop=D(stop),
        take_profit=None if take_profit is None else D(take_profit),
        min_reward_risk=D(min_rr),
        signal_time=T0,
        bar_step=STEP,
        time_limit_bars=limit,
        round_trip_fee_rate=D(fee),
        slippage_bps=D(slip),
        bars=bars,
    )


def test_a_long_that_touches_its_target_first_is_a_win_of_the_target_r() -> None:
    out = score(
        [bar(1, "100.5", "99.5", "100.2"), bar(2, "102.1", "100", "102")], take_profit="102"
    )
    assert out.status == "resolved" and out.exit_reason == "target"
    assert out.exit_price == D("102") and out.exit_time == T0 + STEP * 2
    assert out.gross_r == D("2") and out.net_r == D("2")


def test_a_long_that_touches_its_stop_first_is_minus_one_r() -> None:
    out = score([bar(1, "100.4", "98.9", "99.5"), bar(2, "103", "99", "103")], take_profit="102")
    assert out.exit_reason == "stop" and out.net_r == D("-1")


def test_a_bar_touching_both_barriers_counts_as_the_stop() -> None:
    out = score([bar(1, "103", "98", "100")], take_profit="102")
    assert out.exit_reason == "stop" and out.net_r == D("-1")


def test_the_target_defaults_to_min_reward_risk_times_r() -> None:
    out = score([bar(1, "102.2", "100", "102")], min_rr="2")  # R = 1, target 102
    assert out.exit_reason == "target" and out.net_r == D("2")


def test_a_take_profit_on_the_wrong_side_falls_back_to_min_reward_risk() -> None:
    out = score([bar(1, "102.2", "100", "102")], take_profit="98", min_rr="2")
    assert out.exit_reason == "target" and out.gross_r == D("2")


def test_a_short_mirrors_the_long() -> None:
    win = score([bar(1, "100.2", "97.9", "98")], side=Side.SELL, entry="100", stop="101")
    assert win.exit_reason == "target" and win.net_r == D("2")
    loss = score([bar(1, "101.1", "99.5", "100")], side=Side.SELL, entry="100", stop="101")
    assert loss.exit_reason == "stop" and loss.net_r == D("-1")


def test_the_time_limit_exits_at_that_bars_close() -> None:
    bars = [bar(k, "100.5", "99.5", "100.5") for k in (1, 2, 3)]
    bars[2] = bar(3, "100.6", "99.5", "100.5")
    out = score(bars, limit=3)
    assert out.exit_reason == "time" and out.exit_price == D("100.5")
    assert out.exit_time == T0 + STEP * 3 and out.net_r == D("0.5")


def test_barriers_after_the_time_limit_are_ignored() -> None:
    bars = [
        bar(1, "100.5", "99.5", "100"),
        bar(2, "100.5", "99.5", "100.1"),
        bar(3, "110", "90", "95"),
    ]
    out = score(bars, limit=2)
    assert out.exit_reason == "time" and out.exit_price == D("100.1")


def test_fewer_bars_than_the_limit_and_no_barrier_is_pending() -> None:
    out = score([bar(1, "100.5", "99.5", "100"), bar(2, "100.5", "99.5", "100")], limit=5)
    assert out.status == "pending" and out.net_r is None and out.bars_seen == 2


def test_a_pending_signal_still_resolves_on_a_barrier_before_the_limit() -> None:
    out = score([bar(1, "99.5", "98", "98.5")], limit=5)
    assert out.status == "resolved" and out.exit_reason == "stop"


def test_no_bars_at_all_is_pending() -> None:
    assert score([]).status == "pending"


def test_the_signal_bar_itself_is_never_walked() -> None:
    out = score([bar(0, "150", "50", "100"), bar(1, "100.5", "99.5", "100")], limit=1)
    assert out.exit_reason == "time" and out.bars_seen == 1


def test_a_gap_over_the_limit_bar_still_resolves_on_the_last_bar_inside_the_window() -> None:
    bars = [
        bar(1, "100.5", "99.5", "100.2"),
        bar(2, "100.5", "99.5", "100.4"),
        bar(6, "100", "99.9", "100"),
    ]
    out = score(bars, limit=4)  # bars 3 and 4 are missing; bar 6 proves the window has closed
    assert out.exit_reason == "time" and out.exit_price == D("100.4")


def test_costs_come_off_in_r_and_fees_scale_with_the_stop_distance() -> None:
    # R = 1 on a price of 100; round trip fee 0.4% = 0.4R, slippage 5 bps per side = 0.1R.
    out = score([bar(1, "102.2", "100", "102")], fee="0.004", slip="5", min_rr="2")
    assert out.gross_r == D("2") and out.cost_r == D("0.5") and out.net_r == D("1.5")


def test_a_stop_loss_costs_more_than_one_r_net() -> None:
    out = score([bar(1, "100", "98", "98")], fee="0.004", slip="5")
    assert out.net_r == D("-1.5")


def test_a_stop_on_the_wrong_side_is_refused() -> None:
    with pytest.raises(ValueError):
        score([bar(1, "101", "99", "100")], stop="100")
    with pytest.raises(ValueError):
        score([bar(1, "101", "99", "100")], side=Side.SELL, stop="99")


@pytest.mark.parametrize(
    ("first", "key"),
    [
        ("fee_gate_failed: expected move 0.86% < 8x round-trip fee (3.20%)", "fee_gate"),
        ("reward_risk_below_minimum: 1.20 < 1.5", "reward_risk"),
        ("position_held_by:crypto_trend_4h", "held_by_owner"),
        ("position_owner_unknown", "held_by_owner"),
        ("correlated group risk cap (1.5%) reached", "correlated_group_risk_cap"),
        ("max_open_positions reached", "max_open_positions_reached"),
        (
            "fee_gate_failed: expected move 0.86% < 3x round-trip fee (1.20%) (research gate 3x)",
            "fee_gate_research",
        ),
        ("max_drawdown limit (15.0%) hit: equity 80 vs peak 100", "loss_limit"),
        ("weekly_loss limit (6.0%) hit: equity 90 vs week start 100", "loss_limit"),
        ("daily_loss limit (3.0%) hit: equity 95 vs day start 100", "loss_limit"),
        ("crypto max drawdown breached", "loss_limit"),
        ("strategy_paused: drawdown 10.20R from peak >= 10R", "paused"),
        ("data_hold: trade history unavailable since 2026-06-01 08:00 UTC", "data_hold"),
        ("global_kill_switch", "kill_switch"),
        ("crypto_kill_switch", "kill_switch"),
        ("halted: crypto kill switch engaged", "kill_switch"),
        ("", "unknown"),
        (None, "unknown"),
    ],
)
def test_reason_keys_group_the_same_cause(first: str | None, key: str) -> None:
    assert reason_key(first) == key


# --- summary -------------------------------------------------------------------------------


def scored(
    net_r: str | None,
    *,
    reason: str = "fee_gate",
    strategy: str = "s1",
    desk: str = "spot_paper",
    n: int = 0,
    bar_n: int | None = None,
) -> ScoredShadow:
    signal = ShadowSignal(
        signal_id=f"id-{strategy}-{reason}-{n}",
        desk=desk,
        strategy=strategy,
        symbol="BTCUSDT_SPOT",
        side=Side.BUY,
        bar_time=T0 + STEP * (n if bar_n is None else bar_n),
        journaled_at=T0 + STEP * n,
        reason=reason,
        reason_text=reason,
        entry_price=D("100"),
        stop_loss=D("99"),
    )
    outcome = (
        ShadowOutcome(status="pending")
        if net_r is None
        else ShadowOutcome(status="resolved", exit_reason="time", net_r=D(net_r))
    )
    return ScoredShadow(signal=signal, outcome=outcome)


def test_the_strategy_rows_count_signals_and_average_the_resolved_ones() -> None:
    summary = summarize_shadow(
        [scored("1", n=1), scored("-1", n=2), scored("-0.5", n=3), scored(None, n=4)]
    )
    (row,) = summary.strategies
    assert (row.signals, row.resolved, row.pending) == (4, 3, 1)
    assert row.expectancy_net_r == D("-0.5") / D(3)
    assert row.win_rate == D(1) / D(3)


def test_a_strategy_with_nothing_resolved_has_no_expectancy() -> None:
    (row,) = summarize_shadow([scored(None)]).strategies
    assert row.expectancy_net_r is None and row.win_rate is None


def test_the_reason_rows_split_blocked_winners_from_blocked_losers() -> None:
    items = [
        scored("2", n=1),
        scored("-1", n=2),
        scored("-1", n=3),
        scored(None, n=4),
        scored("1", reason="held_by_owner", n=5),
    ]
    summary = summarize_shadow(items)
    fee = next(r for r in summary.reasons if r.reason == "fee_gate")
    assert (fee.blocked, fee.resolved, fee.pending) == (4, 3, 1)
    assert (fee.blocked_winners, fee.blocked_losers) == (1, 2)
    assert fee.avg_net_r == D("0") / D(3)  # (2 - 1 - 1) / 3
    assert fee.label == "The fee gate"


def test_the_reason_text_says_whether_the_block_saved_or_cost_money() -> None:
    saved = summarize_shadow([scored("-1", n=1), scored("-0.2", n=2)]).reasons[0]
    assert "blocked 2 signals" in saved.text and "saved you money" in saved.text
    cost = summarize_shadow([scored("1.5", n=1)]).reasons[0]
    assert "blocked 1 signal;" in cost.text and "cost you" in cost.text
    none = summarize_shadow([scored(None, n=1)]).reasons[0]
    assert "none has resolved yet" in none.text


def test_rows_are_separated_by_desk_and_strategy_and_ordered_by_desk_then_volume() -> None:
    summary = summarize_shadow(
        [
            scored("1", strategy="a", n=1),
            scored("1", strategy="b", n=2),
            scored("1", strategy="b", n=3),
            scored("1", strategy="b", desk="testnet", n=4),
        ]
    )
    assert [(r.desk, r.strategy, r.signals) for r in summary.strategies] == [
        ("spot_paper", "b", 2),
        ("spot_paper", "a", 1),
        ("testnet", "b", 1),
    ]


@pytest.mark.parametrize(
    ("key", "label"),
    [
        ("fee_gate", "The fee gate"),
        ("reward_risk", "The reward:risk gate"),
        ("held_by_owner", "The one-owner rule"),
        ("fee_gate_research", "The research fee gate"),
        ("paused", "Auto-pause"),
        ("data_hold", "Data hold (safety stop)"),
        ("kill_switch", "The kill switch"),
        ("loss_limit", "Loss limits (safety stop)"),
        ("max_open_positions_reached", "Risk rule: max open positions reached"),
    ],
)
def test_reason_labels_are_plain_words(key: str, label: str) -> None:
    assert reason_label(key) == label


def test_a_kill_switch_block_is_not_judged_as_a_rule_that_saved_or_cost_money() -> None:
    row = summarize_shadow([scored("-1", reason="kill_switch", n=1)]).reasons[0]
    assert "saved you money" not in row.text and "cost you" not in row.text
    assert "safety stop" in row.text


def test_strategy_rows_count_a_bar_once_however_many_reasons_blocked_it() -> None:
    a = scored("-1", reason="fee_gate", n=1, bar_n=1)
    b = scored("-1", reason="held_by_owner", n=2, bar_n=1)  # same strategy, symbol and bar
    summary = summarize_shadow([a, b])
    (row,) = summary.strategies
    assert row.signals == 1 and row.resolved == 1
    assert {r.reason: r.blocked for r in summary.reasons} == {"fee_gate": 1, "held_by_owner": 1}


def test_a_barrier_exit_counts_only_the_bars_walked_up_to_it() -> None:
    out = score(
        [bar(1, "100.5", "99.5", "100"), bar(2, "98", "97", "97.5"), bar(3, "99", "98", "98")]
    )
    assert out.exit_reason == "stop" and out.bars_seen == 2


def test_safety_stop_rows_keep_counts_but_carry_no_verdict_or_r() -> None:
    for key in ("kill_switch", "loss_limit", "data_hold"):
        row = summarize_shadow(
            [scored("-1", reason=key, n=1), scored("2", reason=key, n=2)]
        ).reasons[0]
        assert (row.blocked, row.resolved, row.pending) == (2, 2, 0)
        assert row.avg_net_r is None
        assert row.blocked_winners is None and row.blocked_losers is None
        assert "saved you money" not in row.text and "cost you" not in row.text
        assert "safety stop" in row.text


def test_safety_stop_signals_stay_out_of_strategy_expectancy_and_win_rate() -> None:
    summary = summarize_shadow(
        [
            scored("2", n=1),
            scored("-1", reason="loss_limit", n=2),
            scored("-1", reason="kill_switch", n=3),
            scored(None, reason="kill_switch", n=4),
            scored("-1", reason="data_hold", n=5),
        ]
    )
    (row,) = summary.strategies
    assert row.signals == 5 and row.safety_stop_signals == 3 + 1  # a pending halted one counts too
    assert (row.resolved, row.pending) == (1, 0)
    assert row.expectancy_net_r == D("2") and row.win_rate == D(1)
