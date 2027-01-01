"""Auto-pause of a strategy (pure): when its closed trades say stop opening new positions.

Reduce-only: a paused strategy still manages and exits what it holds, it just opens nothing new
until the owner resumes it. The rule reads only the strategy's closed trades (actual R, the
research book) since its last resume."""

from collections.abc import Iterable, Sequence
from datetime import datetime
from decimal import Decimal

from desk.operations.domain.crypto_autopilot import AutopilotDesk
from desk.operations.domain.trade_ledger import LedgerTrade
from desk.risk.domain.crypto_policy import CryptoAutoPause
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime


class PauseEvaluation(Record):
    trades: int
    cumulative_r: Decimal
    drawdown_r: Decimal  # now: the fall of cumulative R from its peak (the start counts as 0)
    max_drawdown_r: Decimal  # the deepest such fall so far in the window
    expectancy_r: Decimal | None  # mean R, None with no trades
    pause_reason: str | None  # why the rule says pause; None = keep trading


class StrategyPauseEntry(Record):
    desk: AutopilotDesk
    strategy: str
    paused: bool
    paused_at: UtcDatetime | None = None
    reason: str | None = None
    resumed_at: UtcDatetime | None = None
    resume_reason: str | None = None
    # Only trades that closed after this count toward the rule (set by a resume).
    since: UtcDatetime | None = None


def _updated(entry: StrategyPauseEntry, **changes: object) -> StrategyPauseEntry:
    """A validated copy (`model_copy` skips validation, so a naive time would slip through)."""
    return StrategyPauseEntry.model_validate({**entry.model_dump(), **changes})


def trades_since(trades: Iterable[LedgerTrade], since: datetime | None) -> list[Decimal]:
    """The actual R of the priced trades closed after `since`, oldest first."""
    kept = [
        t for t in trades if t.r_multiple is not None and (since is None or t.closed_at > since)
    ]
    kept.sort(key=lambda t: (t.closed_at, t.opened_at, t.trade_id))
    return [t.r_multiple for t in kept if t.r_multiple is not None]


def evaluate_auto_pause(rs: Sequence[Decimal], rule: CryptoAutoPause) -> PauseEvaluation:
    """Pause when the cumulative-R curve has fallen `max_drawdown_r` or more from its peak (the
    deepest fall in the window counts, so a breach that later recovered is not forgotten), or
    when at least `min_trades_for_expectancy` trades average below zero R."""
    cumulative = peak = worst = Decimal(0)
    for r in rs:
        cumulative += r
        peak = max(peak, cumulative)
        worst = max(worst, peak - cumulative)
    count = len(rs)
    expectancy = cumulative / count if count else None
    reason: str | None = None
    limit = f"{rule.max_drawdown_r.normalize():f}"
    if worst >= rule.max_drawdown_r:
        reason = f"drawdown {worst:.2f}R from peak >= {limit}R"
    elif expectancy is not None and count >= rule.min_trades_for_expectancy and expectancy < 0:
        reason = (
            f"expectancy {expectancy:+.2f}R < 0 after {count} trades"
            f" (minimum {rule.min_trades_for_expectancy} trades)"
        )
    return PauseEvaluation(
        trades=count,
        cumulative_r=cumulative,
        drawdown_r=peak - cumulative,
        max_drawdown_r=worst,
        expectancy_r=expectancy,
        pause_reason=reason,
    )


def paused_entry(
    previous: StrategyPauseEntry | None,
    *,
    desk: AutopilotDesk,
    strategy: str,
    reason: str,
    now: datetime,
) -> StrategyPauseEntry:
    """The entry after pausing. Already paused: unchanged (the first pause time and reason
    stand). A resume baseline and history are kept."""
    if previous is not None and previous.paused:
        return previous
    base = (
        previous
        if previous is not None
        else StrategyPauseEntry(desk=desk, strategy=strategy, paused=False)
    )
    return _updated(base, paused=True, paused_at=now, reason=reason)


def resumed_entry(entry: StrategyPauseEntry, *, reason: str, now: datetime) -> StrategyPauseEntry:
    """The entry after the owner resumes it: the rule counts only trades closed after `now`.
    Not paused: unchanged."""
    if not entry.paused:
        return entry
    return _updated(entry, paused=False, resumed_at=now, resume_reason=reason, since=now)
