from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from desk.market_data.domain.bar import Timeframe
from desk.operations.domain.crypto_autopilot import (
    AutopilotConfig,
    AutopilotLane,
    AutopilotStatus,
    default_autopilot_lanes,
    desk_strategies,
    due_lanes,
    lane_key,
    lane_reason,
    latest_closed_bar_utc,
    next_bar_close_utc,
    strategy_selection_error,
    tradable_lanes,
)


def utc(
    year: int, month: int, day: int, hour: int = 0, minute: int = 0, second: int = 0
) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=UTC)


def test_latest_closed_bar_h1_floors_to_the_hour() -> None:
    assert latest_closed_bar_utc(utc(2026, 3, 20, 10, 42, 7), Timeframe.H1) == utc(2026, 3, 20, 10)


def test_latest_closed_bar_h1_exactly_on_the_boundary_is_that_boundary() -> None:
    assert latest_closed_bar_utc(utc(2026, 3, 20, 10), Timeframe.H1) == utc(2026, 3, 20, 10)


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (utc(2026, 3, 20, 0, 0, 0), utc(2026, 3, 20, 0)),
        (utc(2026, 3, 20, 3, 59, 59), utc(2026, 3, 20, 0)),
        (utc(2026, 3, 20, 4, 0, 0), utc(2026, 3, 20, 4)),
        (utc(2026, 3, 20, 11, 30), utc(2026, 3, 20, 8)),
        (utc(2026, 3, 20, 23, 59), utc(2026, 3, 20, 20)),
    ],
)
def test_latest_closed_bar_h4_closes_at_00_04_08_utc(now: datetime, expected: datetime) -> None:
    assert latest_closed_bar_utc(now, Timeframe.H4) == expected


def test_latest_closed_bar_d1_is_midnight_utc() -> None:
    assert latest_closed_bar_utc(utc(2026, 3, 20, 23, 59), Timeframe.D1) == utc(2026, 3, 20)


def test_latest_closed_bar_normalises_other_timezones_and_rejects_naive() -> None:
    from datetime import timedelta, timezone

    plus2 = timezone(timedelta(hours=2))
    assert latest_closed_bar_utc(datetime(2026, 3, 20, 14, 10, tzinfo=plus2), Timeframe.H4) == utc(
        2026, 3, 20, 12
    )
    with pytest.raises(ValueError):
        latest_closed_bar_utc(datetime(2026, 3, 20, 14, 10), Timeframe.H4)  # noqa: DTZ001


def test_next_bar_close_adds_buffer_and_picks_the_soonest_timeframe() -> None:
    now = utc(2026, 3, 20, 10, 42)
    assert next_bar_close_utc(now, [Timeframe.H1, Timeframe.H4]) == utc(2026, 3, 20, 11, 0, 15)
    assert next_bar_close_utc(now, [Timeframe.H4]) == utc(2026, 3, 20, 12, 0, 15)
    assert next_bar_close_utc(now, [Timeframe.H4], buffer_seconds=0) == utc(2026, 3, 20, 12)


def test_next_bar_close_inside_the_buffer_waits_for_the_buffer_not_the_next_bar() -> None:
    assert next_bar_close_utc(utc(2026, 3, 20, 12, 0, 5), [Timeframe.H4]) == utc(
        2026, 3, 20, 12, 0, 15
    )
    assert next_bar_close_utc(utc(2026, 3, 20, 12, 0, 15), [Timeframe.H4]) == utc(
        2026, 3, 20, 16, 0, 15
    )


def test_next_bar_close_needs_a_timeframe() -> None:
    with pytest.raises(ValueError):
        next_bar_close_utc(utc(2026, 3, 20, 10), [])


TESTNET_SPECS = ("crypto_trend_4h.yaml", "crypto_range_1h.yaml")
SPOT_SPECS = (
    "spot_trend_continuation_4h.yaml",
    "spot_pullback_zone_1h.yaml",
    "spot_range_reversion_1h.yaml",
    "spot_momentum_breakout_1h.yaml",
)


def desk_tn(*strategies: str) -> AutopilotConfig:
    return AutopilotConfig(desk="testnet", strategies=strategies or TESTNET_SPECS)


def desk_sp(*strategies: str) -> AutopilotConfig:
    return AutopilotConfig(desk="spot_paper", strategies=strategies or SPOT_SPECS)


def test_each_desk_lists_its_own_strategies_with_their_timeframes() -> None:
    testnet = {s.spec: s.timeframe for s in desk_strategies("testnet")}
    assert testnet == {
        "crypto_trend_4h.yaml": Timeframe.H4,
        "crypto_range_1h.yaml": Timeframe.H1,
    }
    spot = {s.spec: s.timeframe for s in desk_strategies("spot_paper")}
    assert spot == {
        "spot_trend_continuation_4h.yaml": Timeframe.H4,
        "spot_pullback_zone_1h.yaml": Timeframe.H1,
        "spot_range_reversion_1h.yaml": Timeframe.H1,
        "spot_momentum_breakout_1h.yaml": Timeframe.H1,
    }


def test_selection_error_accepts_a_subset_of_the_desks_own_strategies() -> None:
    assert strategy_selection_error("testnet", ["crypto_range_1h.yaml"]) is None
    assert strategy_selection_error("spot_paper", SPOT_SPECS) is None


def test_selection_error_refuses_empty_unknown_and_other_desk_strategies() -> None:
    empty = strategy_selection_error("testnet", [])
    assert empty is not None and "Tick at least one" in empty
    unknown = strategy_selection_error("testnet", ["nope.yaml"])
    assert unknown is not None and "nope.yaml" in unknown and "Unknown" in unknown
    other = strategy_selection_error("testnet", ["spot_pullback_zone_1h.yaml"])
    assert other is not None and "spot_pullback_zone_1h.yaml" in other and "other desk" in other
    other2 = strategy_selection_error("spot_paper", ["crypto_trend_4h.yaml"])
    assert other2 is not None and "other desk" in other2


def test_default_lanes_testnet_is_six() -> None:
    lanes = default_autopilot_lanes(desk_tn())
    assert len(lanes) == 6
    assert {lane.execution_mode for lane in lanes} == {"testnet"}
    assert {(lane.spec, lane.timeframe) for lane in lanes} == {
        ("crypto_trend_4h.yaml", Timeframe.H4),
        ("crypto_range_1h.yaml", Timeframe.H1),
    }
    assert {lane.symbol for lane in lanes} == {"BTCUSDT", "ETHUSDT", "SOLUSDT"}


def test_default_lanes_spot_paper_is_twelve() -> None:
    lanes = default_autopilot_lanes(desk_sp())
    assert len(lanes) == 12
    assert {lane.execution_mode for lane in lanes} == {"spot_paper"}
    assert {lane.symbol for lane in lanes} == {"BTCUSDT_SPOT", "ETHUSDT_SPOT", "SOLUSDT_SPOT"}
    assert {lane.spec for lane in lanes} == set(SPOT_SPECS)
    h4 = {lane.spec for lane in lanes if lane.timeframe is Timeframe.H4}
    assert h4 == {"spot_trend_continuation_4h.yaml"}
    assert len({lane_key(lane) for lane in lanes}) == 12


def test_default_lanes_follow_the_selected_subset_only() -> None:
    lanes = default_autopilot_lanes(desk_sp("spot_pullback_zone_1h.yaml"))
    assert {lane.spec for lane in lanes} == {"spot_pullback_zone_1h.yaml"}
    assert len(lanes) == 3
    only = default_autopilot_lanes(desk_tn("crypto_range_1h.yaml"))
    assert {lane.spec for lane in only} == {"crypto_range_1h.yaml"}


def test_default_lanes_of_no_strategies_is_empty() -> None:
    assert default_autopilot_lanes(AutopilotConfig(desk="testnet")) == ()


def test_tradable_lanes_keeps_only_symbols_each_spec_trades_in_order() -> None:
    lanes = default_autopilot_lanes(desk_tn())
    pairs = {
        "crypto_trend_4h.yaml": frozenset({"BTCUSDT", "ETHUSDT"}),
        "crypto_range_1h.yaml": frozenset({"BTCUSDT"}),
    }
    kept = tradable_lanes(lanes, pairs)
    assert [(lane.spec, lane.symbol) for lane in kept] == [
        ("crypto_trend_4h.yaml", "BTCUSDT"),
        ("crypto_trend_4h.yaml", "ETHUSDT"),
        ("crypto_range_1h.yaml", "BTCUSDT"),
    ]


def test_tradable_lanes_drops_a_spec_with_no_known_pairs() -> None:
    lanes = default_autopilot_lanes(desk_tn())
    assert tradable_lanes(lanes, {}) == ()


def test_config_defaults_and_validation() -> None:
    config = AutopilotConfig(desk="testnet")
    assert (config.bar_close_buffer_seconds, config.max_consecutive_errors) == (15, 3)
    with pytest.raises(ValidationError):
        AutopilotConfig(desk="testnet", max_consecutive_errors=0)
    with pytest.raises(ValidationError):
        AutopilotConfig(desk="testnet", bar_close_buffer_seconds=-1)


def test_due_lanes_only_returns_lanes_with_a_newer_closed_bar() -> None:
    lanes = default_autopilot_lanes(desk_tn())
    now = utc(2026, 3, 20, 12, 0, 20)  # H4 and H1 both just closed at 12:00
    assert set(due_lanes(now, lanes, {})) == set(lanes)

    done = {lane_key(lane): utc(2026, 3, 20, 12) for lane in lanes}
    assert due_lanes(now, lanes, done) == ()

    # only the H1 lanes processed 13:00; at 13:00:20 the H4 lanes have nothing new
    later = utc(2026, 3, 20, 13, 0, 20)
    due = due_lanes(later, lanes, done)
    assert due and all(lane.timeframe is Timeframe.H1 for lane in due)
    assert len(due) == 3


def test_due_lanes_waits_for_the_buffer() -> None:
    lanes = default_autopilot_lanes(desk_tn())
    prev = {
        lane_key(lane): utc(2026, 3, 20, 11) for lane in lanes if lane.timeframe is Timeframe.H1
    }
    at_5s = utc(2026, 3, 20, 12, 0, 5)
    due = due_lanes(at_5s, lanes, prev, buffer_seconds=15)
    assert all(lane.timeframe is Timeframe.H4 for lane in due)  # the H1 bar is still inside buffer
    at_15s = utc(2026, 3, 20, 12, 0, 15)
    assert len(due_lanes(at_15s, lanes, prev, buffer_seconds=15)) == 6


def test_due_lanes_keeps_lane_order() -> None:
    lanes = default_autopilot_lanes(desk_sp())
    assert due_lanes(utc(2026, 3, 20, 12, 1), lanes, {}) == lanes


def test_status_defaults_to_stopped_and_is_frozen() -> None:
    status = AutopilotStatus(config=AutopilotConfig(desk="testnet"))
    assert status.state == "stopped"
    assert status.cycles_completed == 0
    assert status.lanes == ()
    with pytest.raises(ValidationError):
        status.state = "running"  # type: ignore[misc]


def test_lane_is_frozen_and_hashable() -> None:
    lane = AutopilotLane(
        spec="crypto_trend_4h.yaml",
        symbol="BTCUSDT",
        timeframe=Timeframe.H4,
        execution_mode="testnet",
    )
    assert hash(lane) == hash(lane.model_copy())


def _reason(**over: object) -> str:
    args: dict[str, object] = {
        "error": None,
        "halted": False,
        "halt_reason": None,
        "warming_up": False,
        "signal_found": False,
        "outcome": None,
        "position_action": "none",
        "reasons": [],
    }
    args.update(over)
    return lane_reason(**args)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("over", "expected"),
    [
        ({}, "no signal"),
        ({"reasons": ["adx_below_threshold"]}, "no signal: adx_below_threshold"),
        ({"warming_up": True, "reasons": ["warming_up"]}, "warming up"),
        ({"warming_up": True, "position_action": "hold"}, "warming up"),
        (
            {"position_action": "none", "reasons": ["position_held_by:crypto_range_1h"]},
            "held by crypto_range_1h",
        ),
        ({"reasons": ["position_owner_unknown"]}, "owner unknown"),
        (
            {
                "signal_found": True,
                "outcome": "rejected",
                "reasons": ["strategy_paused: drawdown 10.20R from peak >= 10R"],
            },
            "paused: drawdown 10.20R from peak >= 10R",
        ),
        (
            {
                "signal_found": True,
                "outcome": "rejected",
                "reasons": ["data_hold: trade history unavailable since 2026-06-01 08:00 UTC"],
            },
            "held: trade history unavailable",
        ),
        (
            {"reasons": ["strategy_paused: pause state unreadable"]},
            "paused: pause state unreadable",
        ),
        (
            {"signal_found": True, "outcome": "rejected", "reasons": ["fee_gate_failed: 0.3%"]},
            "rejected: fee_gate_failed: 0.3%",
        ),
        ({"signal_found": True, "outcome": "rejected", "reasons": []}, "rejected"),
        (
            {"position_action": "hold", "reasons": ["open_position_already_exists"]},
            "managing: hold",
        ),
        ({"position_action": "closed", "outcome": "filled"}, "managing: closed"),
        ({"position_action": "stop_tightened", "outcome": "filled"}, "managing: stop_tightened"),
        ({"halted": True, "halt_reason": "crypto_kill_switch"}, "halted: crypto_kill_switch"),
        ({"halted": True, "warming_up": True, "halt_reason": "x"}, "halted: x"),
        ({"halted": True}, "halted"),
        ({"error": "boom"}, "error"),
        ({"signal_found": True, "outcome": "filled"}, "entered"),
        ({"signal_found": True, "outcome": "dry_run"}, "entered (dry run)"),
        ({"signal_found": True, "outcome": "emergency_closed"}, "emergency closed"),
        ({"reasons": ["bar_already_processed"]}, "bar already processed"),
    ],
)
def test_lane_reason_reads_the_run_step_result(over: dict[str, object], expected: str) -> None:
    assert _reason(**over) == expected
