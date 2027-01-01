"""Crypto autopilot: lanes, status and the bar-close scheduling rules (pure, no I/O)."""

from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Final, Literal

from pydantic import Field

from desk.market_data.domain.bar import Timeframe
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

AutopilotState = Literal["stopped", "starting", "running", "halted"]
AutopilotDesk = Literal["testnet", "spot_paper"]
DESK_TITLES: Final[dict[AutopilotDesk, str]] = {
    "testnet": "Gate.io Testnet",
    "spot_paper": "Spot Paper",
}
AUTOPILOT_DESKS: Final[tuple[AutopilotDesk, ...]] = ("testnet", "spot_paper")


class AutopilotLane(Record):
    spec: str
    symbol: str
    timeframe: Timeframe
    execution_mode: AutopilotDesk


class DeskStrategy(Record):
    """One strategy file a desk's autopilot can run, and the bar size it trades on."""

    spec: str
    timeframe: Timeframe


class AutopilotConfig(Record):
    desk: AutopilotDesk
    strategies: tuple[str, ...] = ()
    bar_close_buffer_seconds: int = Field(default=15, ge=0)
    max_consecutive_errors: int = Field(default=3, ge=1)


class AutopilotLaneStatus(Record):
    lane: AutopilotLane
    last_bar_time: UtcDatetime | None = None
    last_run_at: UtcDatetime | None = None
    last_outcome: str | None = None
    last_reason: str | None = None
    last_error: str | None = None


class AutopilotStatus(Record):
    state: AutopilotState = "stopped"
    config: AutopilotConfig
    started_at: UtcDatetime | None = None
    next_run_at: UtcDatetime | None = None
    last_cycle_at: UtcDatetime | None = None
    cycles_completed: int = 0
    trades_filled: int = 0
    trades_rejected: int = 0
    consecutive_errors: int = 0
    # Cycles in the current outage in which every failed lane could not reach the exchange.
    # They do not count toward `consecutive_errors`; the outage ends with the next clean cycle.
    network_failures: int = 0
    degraded_since: UtcDatetime | None = None
    halt_reason: str | None = None
    last_error: str | None = None
    lanes: tuple[AutopilotLaneStatus, ...] = ()


_SYMBOLS: Final = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
_TESTNET_SPECS: Final = (
    ("crypto_trend_4h.yaml", Timeframe.H4),
    ("crypto_range_1h.yaml", Timeframe.H1),
)
_SPOT_SPECS: Final = (
    ("spot_trend_continuation_4h.yaml", Timeframe.H4),
    ("spot_pullback_zone_1h.yaml", Timeframe.H1),
    ("spot_range_reversion_1h.yaml", Timeframe.H1),
    ("spot_momentum_breakout_1h.yaml", Timeframe.H1),
)


def lane_reason(
    *,
    error: str | None,
    halted: bool,
    halt_reason: str | None,
    warming_up: bool,
    signal_found: bool,
    outcome: str | None,
    position_action: str,
    reasons: Sequence[str],
) -> str:
    """A short, owner-readable line for why a lane did what it did on its last bar.

    It reads only what the run step reports: a filter that blocked an entry shows up as the first
    skip reason when the step recorded one, otherwise the lane just reads "no signal"."""
    if error is not None:
        return "error"
    if halted:
        return f"halted: {halt_reason}" if halt_reason else "halted"
    if warming_up:
        return "warming up"
    for reason in reasons:
        if reason.startswith("position_held_by:"):
            return f"held by {reason.removeprefix('position_held_by:')}"
        if reason == "position_owner_unknown":
            return "owner unknown"
        if reason.startswith("data_hold:"):
            return "held: trade history unavailable"
        if reason.startswith("strategy_paused:"):
            return f"paused: {reason.removeprefix('strategy_paused:').strip()}"
    first = reasons[0] if reasons else None
    if outcome == "rejected":
        return f"rejected: {first}" if first else "rejected"
    if position_action != "none":
        return f"managing: {position_action}"
    if signal_found:
        if outcome == "filled":
            return "entered"
        if outcome == "dry_run":
            return "entered (dry run)"
        if outcome == "emergency_closed":
            return "emergency closed"
    if first == "bar_already_processed":
        return "bar already processed"
    return f"no signal: {first}" if first else "no signal"


def lane_key(lane: AutopilotLane) -> str:
    return f"{lane.execution_mode}:{lane.spec}:{lane.symbol}"


def desk_strategies(desk: AutopilotDesk) -> tuple[DeskStrategy, ...]:
    """The strategy files a desk's autopilot can run, in run order."""
    specs = _TESTNET_SPECS if desk == "testnet" else _SPOT_SPECS
    return tuple(DeskStrategy(spec=spec, timeframe=tf) for spec, tf in specs)


def strategy_selection_error(desk: AutopilotDesk, strategies: Iterable[str]) -> str | None:
    """Why this selection can't start on `desk`, or None when it is a valid, non-empty subset."""
    chosen = tuple(strategies)
    if not chosen:
        return "Tick at least one strategy before starting."
    own = {s.spec for s in desk_strategies(desk)}
    other = {s.spec for s in desk_strategies("spot_paper" if desk == "testnet" else "testnet")}
    for spec in chosen:
        if spec in own:
            continue
        if spec in other:
            return f"{spec} belongs to the other desk and can't run here."
        return f"Unknown strategy {spec}."
    return None


def default_autopilot_lanes(config: AutopilotConfig) -> tuple[AutopilotLane, ...]:
    """The candidate lanes for the selected strategies: every known symbol, in catalogue order.
    `tradable_lanes` then keeps the ones each spec's `pairs` allow."""
    suffix = "_SPOT" if config.desk == "spot_paper" else ""
    return tuple(
        AutopilotLane(
            spec=strategy.spec,
            symbol=f"{sym}{suffix}",
            timeframe=strategy.timeframe,
            execution_mode=config.desk,
        )
        for strategy in desk_strategies(config.desk)
        if strategy.spec in config.strategies
        for sym in _SYMBOLS
    )


def tradable_lanes(
    lanes: Iterable[AutopilotLane], pairs_by_spec: Mapping[str, Collection[str]]
) -> tuple[AutopilotLane, ...]:
    """The lanes whose spec lists their symbol in its `pairs` (a spec not in the map has none)."""
    return tuple(lane for lane in lanes if lane.symbol in pairs_by_spec.get(lane.spec, ()))


def _as_utc(moment: datetime) -> datetime:
    if moment.tzinfo is None:
        raise ValueError("autopilot times must be timezone-aware")
    return moment.astimezone(UTC)


def latest_closed_bar_utc(now: datetime, timeframe: Timeframe) -> datetime:
    """The close time of the newest bar that has closed by `now` (bars align to 00:00 UTC)."""
    moment = _as_utc(now)
    step = int(timeframe.duration.total_seconds())
    return datetime.fromtimestamp(int(moment.timestamp()) // step * step, tz=UTC)


def next_bar_close_utc(
    now: datetime, timeframes: Iterable[Timeframe], buffer_seconds: int = 15
) -> datetime:
    """The next moment (a bar close plus the buffer) strictly after `now`, for any timeframe."""
    buffer = timedelta(seconds=buffer_seconds)
    moment = _as_utc(now)
    candidates = [
        latest_closed_bar_utc(moment - buffer, tf) + tf.duration + buffer for tf in timeframes
    ]
    if not candidates:
        raise ValueError("at least one timeframe is needed")
    return min(candidates)


def due_lanes(
    now: datetime,
    lanes: Iterable[AutopilotLane],
    last_bar_by_lane: Mapping[str, datetime],
    buffer_seconds: int = 0,
) -> tuple[AutopilotLane, ...]:
    """The lanes whose newest closed bar (after the buffer) is newer than the last one run."""
    settled = _as_utc(now) - timedelta(seconds=buffer_seconds)
    due: list[AutopilotLane] = []
    for lane in lanes:
        latest = latest_closed_bar_utc(settled, lane.timeframe)
        last = last_bar_by_lane.get(lane_key(lane))
        if last is None or latest > last:
            due.append(lane)
    return tuple(due)
