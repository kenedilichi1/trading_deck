"""Shadow ledger: signals the desk did not take, scored as if they had been.

Pure and causal. Each signal is scored with the triple barrier: entry at the proposed entry on
the signal bar's close, then the first of the stop, the target or the time limit decides. The
result is in R, net of a round-trip taker fee and slippage. It is analytics only: nothing here
places an order, proposes a trade or changes a limit (the strategies stay the only source of
signals)."""

import re
from collections.abc import Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Final, Literal

from pydantic import Field

from desk.operations.domain.crypto_autopilot import AutopilotDesk
from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

DEFAULT_TIME_LIMIT_BARS: Final = 24
_BPS: Final = Decimal(10_000)
DEFAULT_SLIPPAGE_BPS: Final = Decimal("5")  # per side, as the risk manager and paper broker use


class ShadowBar(Record):
    """One bar after the signal, on the side that matters for the trade (bid for a long)."""

    time: UtcDatetime  # open time
    high: Decimal
    low: Decimal
    close: Decimal


class ShadowSignal(Record):
    signal_id: str
    desk: AutopilotDesk
    strategy: str
    symbol: str
    side: Side
    bar_time: UtcDatetime  # open time of the signal bar
    journaled_at: UtcDatetime
    reason: str  # normalised first reason, see `reason_key`
    reason_text: str
    entry_price: Decimal = Field(gt=0)
    stop_loss: Decimal = Field(gt=0)
    take_profit: Decimal | None = None


class ShadowOutcome(Record):
    status: Literal["resolved", "pending"]
    exit_reason: Literal["stop", "target", "time"] | None = None
    exit_time: UtcDatetime | None = None
    exit_price: Decimal | None = None
    gross_r: Decimal | None = None
    cost_r: Decimal | None = None
    net_r: Decimal | None = None
    bars_seen: int = 0


def reason_key(first_reason: str | None) -> str:
    """The attribution key of a journal row's first reason: the micro-mode fee gate, the research
    fee gate, the kill switch and the one-owner rule each get a stable key; any other reason (a
    risk rule) is slugged from its text, so the same cause groups together whatever numbers it
    quotes."""
    text = (first_reason or "").strip()
    if not text:
        return "unknown"
    if text.startswith("fee_gate"):
        return "fee_gate_research" if "(research gate" in text else "fee_gate"
    if text.startswith(("global_kill_switch", "crypto_kill_switch", "kill_switch", "halted")):
        return "kill_switch"
    if text.startswith(("max_drawdown", "weekly_loss", "daily_loss", "crypto max drawdown")):
        return "loss_limit"
    if text.startswith("strategy_paused"):
        return "paused"
    if text.startswith("data_hold"):
        return "data_hold"
    if text.startswith("reward_risk"):
        return "reward_risk"
    if text.startswith(("position_held_by", "position_owner_unknown")):
        return "held_by_owner"
    head = re.split(r"[:(]", text, maxsplit=1)[0]
    slug = re.sub(r"[^a-z0-9]+", "_", head.lower()).strip("_")
    return slug[:48] or "unknown"


def score_triple_barrier(
    *,
    side: Side,
    entry: Decimal,
    stop: Decimal,
    take_profit: Decimal | None,
    min_reward_risk: Decimal,
    signal_time: datetime,
    bar_step: timedelta,
    time_limit_bars: int,
    round_trip_fee_rate: Decimal,
    slippage_bps: Decimal,
    bars: Sequence[ShadowBar],
) -> ShadowOutcome:
    """Entry at `entry` on the signal bar's close (`signal_time` is that bar's open), then walk
    the bars after it, at most `time_limit_bars` of them. The first barrier touched decides: the
    stop, the target (`take_profit` when it lies beyond the entry, else `min_reward_risk` x R) or
    the time limit, which exits at the last bar's close. A bar touching both counts as the stop.
    Costs come off in R: (round-trip fee rate + slippage both ways) x entry / R. Until a barrier
    is hit and the window is still open the signal is pending. A stop or target fills at its own
    price, so a gap through a stop is understated (the real loss would be larger)."""
    sign = side.sign
    risk = sign * (entry - stop)
    if risk <= 0:
        raise ValueError(f"stop {stop} is not on the losing side of entry {entry} for a {side}")
    target = (
        take_profit
        if take_profit is not None and sign * (take_profit - entry) > 0
        else entry + sign * min_reward_risk * risk
    )
    deadline = signal_time + bar_step * time_limit_bars
    after = sorted((b for b in bars if b.time > signal_time), key=lambda b: b.time)
    window = [b for b in after if b.time <= deadline]
    window_closed = len(window) < len(after) or (bool(window) and window[-1].time == deadline)

    for walked, b in enumerate(window, start=1):
        stop_hit = b.low <= stop if side is Side.BUY else b.high >= stop
        target_hit = b.high >= target if side is Side.BUY else b.low <= target
        if stop_hit:
            return _resolved(
                "stop",
                b.time,
                stop,
                side,
                entry,
                risk,
                round_trip_fee_rate,
                slippage_bps,
                walked,
            )
        if target_hit:
            return _resolved(
                "target",
                b.time,
                target,
                side,
                entry,
                risk,
                round_trip_fee_rate,
                slippage_bps,
                walked,
            )
    if window and window_closed:
        last = window[-1]
        return _resolved(
            "time",
            last.time,
            last.close,
            side,
            entry,
            risk,
            round_trip_fee_rate,
            slippage_bps,
            len(window),
        )
    return ShadowOutcome(status="pending", bars_seen=len(window))


def _resolved(
    reason: Literal["stop", "target", "time"],
    at: datetime,
    exit_price: Decimal,
    side: Side,
    entry: Decimal,
    risk: Decimal,
    round_trip_fee_rate: Decimal,
    slippage_bps: Decimal,
    bars_seen: int,
) -> ShadowOutcome:
    gross = side.sign * (exit_price - entry) / risk
    cost = (round_trip_fee_rate + 2 * slippage_bps / _BPS) * entry / risk
    return ShadowOutcome(
        status="resolved",
        exit_reason=reason,
        exit_time=at,
        exit_price=exit_price,
        gross_r=gross,
        cost_r=cost,
        net_r=gross - cost,
        bars_seen=bars_seen,
    )


class ScoredShadow(Record):
    signal: ShadowSignal
    outcome: ShadowOutcome


class StrategyShadowRow(Record):
    desk: AutopilotDesk
    strategy: str
    signals: int
    resolved: int
    pending: int
    expectancy_net_r: Decimal | None  # safety-stop signals are left out
    win_rate: Decimal | None
    safety_stop_signals: int  # kill-switch and loss-limit blocks: counted here, never judged


class ReasonShadowRow(Record):
    reason: str
    label: str
    blocked: int
    resolved: int
    pending: int
    avg_net_r: Decimal | None
    blocked_winners: int | None  # None for safety stops, which are never judged
    blocked_losers: int | None
    text: str


class ShadowSummary(Record):
    strategies: tuple[StrategyShadowRow, ...]
    reasons: tuple[ReasonShadowRow, ...]


SAFETY_STOP_KEYS: Final = frozenset({"kill_switch", "loss_limit", "data_hold"})


def reason_label(key: str) -> str:
    """A plain-words name for an attribution key."""
    if key == "fee_gate":
        return "The fee gate"
    if key == "fee_gate_research":
        return "The research fee gate"
    if key == "kill_switch":
        return "The kill switch"
    if key == "loss_limit":
        return "Loss limits (safety stop)"
    if key == "reward_risk":
        return "The reward:risk gate"
    if key == "held_by_owner":
        return "The one-owner rule"
    if key == "paused":
        return "Auto-pause"
    if key == "data_hold":
        return "Data hold (safety stop)"
    return f"Risk rule: {key.replace('_', ' ')}"


def _mean(values: Sequence[Decimal]) -> Decimal | None:
    return sum(values, Decimal(0)) / len(values) if values else None


def _net_rs(items: Sequence[ScoredShadow]) -> list[Decimal]:
    return [i.outcome.net_r for i in items if i.outcome.net_r is not None]


def _reason_text(key: str, label: str, blocked: int, net: Sequence[Decimal]) -> str:
    noun = "signal" if blocked == 1 else "signals"
    head = f"{label} blocked {blocked} {noun}; "
    if key in SAFETY_STOP_KEYS:
        return head + "that is a safety stop, not a rule, so it is not judged."
    avg = _mean(net)
    if avg is None:
        return head + "none has resolved yet."
    verdict = (
        "so blocking them saved you money."
        if avg < 0
        else "so blocking them cost you that much per signal."
        if avg > 0
        else "so it made no difference."
    )
    return head + f"{len(net)} resolved, averaging {float(avg):+.2f}R net, {verdict}"


def _prefer(item: ScoredShadow, kept: ScoredShadow) -> bool:
    """Which of two signals on one bar represents it: a judged block over a safety stop, then
    the earliest journaled."""
    a, b = item.signal, kept.signal
    return (a.reason in SAFETY_STOP_KEYS, a.journaled_at) < (
        b.reason in SAFETY_STOP_KEYS,
        b.journaled_at,
    )


def summarize_shadow(items: Sequence[ScoredShadow]) -> ShadowSummary:
    """Per (desk, strategy): how many signals went untaken and what they would have earned; per
    reason: what the blocker saved or cost. Winners are net R above zero, losers the rest."""
    by_strategy: dict[tuple[AutopilotDesk, str], list[ScoredShadow]] = {}
    by_reason: dict[str, list[ScoredShadow]] = {}
    # A strategy's signal on one bar is one hypothetical trade, however many rules blocked it:
    # the strategy rows count it once (the earliest journaled); the reason rows count each rule.
    first_per_bar: dict[tuple[AutopilotDesk, str, str, datetime], ScoredShadow] = {}
    for item in items:
        sig = item.signal
        by_reason.setdefault(sig.reason, []).append(item)
        bar_key = (sig.desk, sig.strategy, sig.symbol, sig.bar_time)
        kept = first_per_bar.get(bar_key)
        if kept is None or _prefer(item, kept):
            first_per_bar[bar_key] = item
    for item in first_per_bar.values():
        by_strategy.setdefault((item.signal.desk, item.signal.strategy), []).append(item)

    strategies = []
    for (desk, strategy), group in by_strategy.items():
        judged = [i for i in group if i.signal.reason not in SAFETY_STOP_KEYS]
        net = _net_rs(judged)
        strategies.append(
            StrategyShadowRow(
                desk=desk,
                strategy=strategy,
                signals=len(group),
                resolved=len(net),
                pending=len(judged) - len(net),
                expectancy_net_r=_mean(net),
                win_rate=Decimal(sum(1 for r in net if r > 0)) / len(net) if net else None,
                safety_stop_signals=len(group) - len(judged),
            )
        )
    strategies.sort(key=lambda r: (r.desk, -r.signals, r.strategy))

    reasons = []
    for key, group in by_reason.items():
        net = _net_rs(group)
        label = reason_label(key)
        is_judged = key not in SAFETY_STOP_KEYS
        reasons.append(
            ReasonShadowRow(
                reason=key,
                label=label,
                blocked=len(group),
                resolved=len(net),
                pending=len(group) - len(net),
                avg_net_r=_mean(net) if is_judged else None,
                blocked_winners=sum(1 for r in net if r > 0) if is_judged else None,
                blocked_losers=sum(1 for r in net if r <= 0) if is_judged else None,
                text=_reason_text(key, label, len(group), net),
            )
        )
    reasons.sort(key=lambda r: (-r.blocked, r.reason))
    return ShadowSummary(strategies=tuple(strategies), reasons=tuple(reasons))
