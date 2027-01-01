"""Auto-pause of a strategy (pure): when its closed trades say stop opening new positions.

Reduce-only: a paused strategy still manages and exits what it holds, it just opens nothing new
until the owner resumes it. The rule reads the strategy's closed trades since its last resume:
their actual R, with a trade that has no R counted as -1R (the scorecards never do that).

A data hold is the other way a strategy stops opening positions: its trade history could not be
read for too long, so it cannot be judged. It lifts by itself on the first successful
evaluation and needs no owner."""

from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Final

from desk.operations.domain.crypto_autopilot import AutopilotDesk
from desk.operations.domain.trade_ledger import LedgerTrade
from desk.risk.domain.crypto_policy import CryptoAutoPause
from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

DATA_HOLD_AFTER_UNJUDGED: Final = timedelta(hours=24)
"""A strategy that is not paused but whose trade history cannot be read goes on a data hold
once it has been unjudged for this long..."""

DATA_HOLD_AFTER_FAILED_CHECKS: Final = 6
"""...or after this many consecutive unjudged bars of the strategy's timeframe (6 h on H1, 24 h
on H4), whichever comes first. Several checks in one bar period (other symbols, re-runs) count
once, so a Gate hiccup does not hold a strategy because it trades three symbols.

A data hold is not an owner pause: it bars new entries only, the open position is still
managed and exited, and it lifts by itself on the first successful evaluation."""

ASSUMED_LOSS_R: Final = Decimal(-1)
"""What a closed trade with no R (an unpriced flatten or emergency close) counts as when
judging the pause. Scorecards and research statistics never use it."""


class PauseWindow(Record):
    rs: tuple[Decimal, ...]  # R per trade, oldest first; unpriced trades as ASSUMED_LOSS_R
    assumed_loss_trades: int  # how many of them are that assumption


class PauseEvaluation(Record):
    trades: int
    cumulative_r: Decimal
    drawdown_r: Decimal  # now: the fall of cumulative R from its peak (the start counts as 0)
    max_drawdown_r: Decimal  # the deepest such fall so far in the window
    expectancy_r: Decimal | None  # mean R, None with no trades
    pause_reason: str | None  # why the rule says pause; None = keep trading
    assumed_loss_trades: int = 0  # trades in the window counted as -1R for lack of a price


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
    # Data hold (not an owner pause): when the trade history first could not be read in the
    # current streak, and how many checks in a row could not judge the strategy.
    unjudged_since: UtcDatetime | None = None
    failed_checks: int = 0
    last_failed_bar: UtcDatetime | None = None  # start of the bar period last counted
    data_hold: bool = False


def _updated(entry: StrategyPauseEntry, **changes: object) -> StrategyPauseEntry:
    """A validated copy (`model_copy` skips validation, so a naive time would slip through)."""
    return StrategyPauseEntry.model_validate({**entry.model_dump(), **changes})


def pause_window(trades: Iterable[LedgerTrade], since: datetime | None) -> PauseWindow:
    """The R of the strategy's trades closed after `since`, oldest first, for the pause rule.
    A trade with no R counts as -1R (`ASSUMED_LOSS_R`)."""
    kept = [t for t in trades if since is None or t.closed_at > since]
    kept.sort(key=lambda t: (t.closed_at, t.opened_at, t.trade_id))
    rs = tuple(ASSUMED_LOSS_R if t.r_multiple is None else t.r_multiple for t in kept)
    return PauseWindow(rs=rs, assumed_loss_trades=sum(1 for t in kept if t.r_multiple is None))


def unjudged_entry(
    previous: StrategyPauseEntry | None,
    *,
    desk: AutopilotDesk,
    strategy: str,
    now: datetime,
    bar: timedelta,
) -> tuple[StrategyPauseEntry, bool]:
    """The entry after a check that could not judge the strategy, and whether this check put
    it on a data hold (after `DATA_HOLD_AFTER_FAILED_CHECKS` checks in a row, or
    `DATA_HOLD_AFTER_UNJUDGED` since the first, whichever comes first). A hold stays until a
    successful evaluation."""
    base = (
        previous
        if previous is not None
        else StrategyPauseEntry(desk=desk, strategy=strategy, paused=False)
    )
    since = base.unjudged_since or now
    period = _bar_start(now, bar)
    counted = base.last_failed_bar is None or period > base.last_failed_bar
    failed = base.failed_checks + 1 if counted else base.failed_checks
    hold = (
        base.data_hold
        or failed >= DATA_HOLD_AFTER_FAILED_CHECKS
        or now - since >= DATA_HOLD_AFTER_UNJUDGED
    )
    entry = _updated(
        base,
        unjudged_since=since,
        failed_checks=failed,
        last_failed_bar=period if counted else base.last_failed_bar,
        data_hold=hold,
    )
    return entry, hold and not base.data_hold


def _bar_start(now: datetime, bar: timedelta) -> datetime:
    """The start of the `bar`-long period `now` falls in (periods align to 00:00 UTC)."""
    step = int(bar.total_seconds())
    return datetime.fromtimestamp(int(now.timestamp()) // step * step, tz=UTC)


def judged_entry(entry: StrategyPauseEntry) -> tuple[StrategyPauseEntry, bool]:
    """The entry after a successful evaluation: counters cleared and any data hold lifted.
    Returns whether a hold was lifted."""
    if (
        entry.unjudged_since is None
        and entry.failed_checks == 0
        and entry.last_failed_bar is None
        and not entry.data_hold
    ):
        return entry, False
    return (
        _updated(
            entry, unjudged_since=None, failed_checks=0, last_failed_bar=None, data_hold=False
        ),
        entry.data_hold,
    )


def data_hold_reason(entry: StrategyPauseEntry) -> str:
    """Why a held strategy may not open new positions, in words for the owner."""
    if entry.unjudged_since is None:
        return "trade history unavailable"
    return f"trade history unavailable since {entry.unjudged_since:%Y-%m-%d %H:%M} UTC"


def evaluate_auto_pause(
    rs: Sequence[Decimal], rule: CryptoAutoPause, assumed_loss_trades: int = 0
) -> PauseEvaluation:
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
        reason = f"fell {worst:.1f}R below its peak (limit {limit}R)"
    elif expectancy is not None and count >= rule.min_trades_for_expectancy and expectancy < 0:
        average = f"{expectancy:.2f}".replace("-", "\u2212")
        reason = f"average {average}R after {count} trades (must be positive)"
    if reason is not None and assumed_loss_trades > 0:
        noun = "trade" if assumed_loss_trades == 1 else "trades"
        reason += f" (includes {assumed_loss_trades} unpriced {noun} counted as \u22121R)"
    return PauseEvaluation(
        trades=count,
        cumulative_r=cumulative,
        drawdown_r=peak - cumulative,
        max_drawdown_r=worst,
        expectancy_r=expectancy,
        pause_reason=reason,
        assumed_loss_trades=assumed_loss_trades,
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
    """The entry after the owner resumes it: the rule counts only trades closed after `now`,
    and any stale data-hold fields are cleared. Not paused: unchanged."""
    if not entry.paused:
        return entry
    return _updated(
        entry,
        paused=False,
        resumed_at=now,
        resume_reason=reason,
        since=now,
        data_hold=False,
        unjudged_since=None,
        failed_checks=0,
        last_failed_bar=None,
    )
