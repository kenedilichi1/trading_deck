"""Auto-pause of crypto strategies: evaluate, persist, report and resume.

Reduce-only. A paused strategy keeps managing and exiting its open position but opens nothing
new. The rule (`operations.domain.strategy_pause`) reads the strategy's closed trades from the
ledger; the state lives in `runtime/crypto_strategy_pauses.json`. Only the owner resumes a
strategy, from the dashboard; nothing here resumes one on its own.

Fail-closed in the reducing direction: an unreadable state file counts as paused. An
incomplete ledger (the exchange history could not be fetched) changes nothing: the last state
stands, so a strategy is never paused or un-paused on partial data."""

import json
import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal, Protocol

from desk.operations.application.ports import Notifier
from desk.operations.domain.crypto_autopilot import AUTOPILOT_DESKS, AutopilotDesk
from desk.operations.domain.strategy_pause import (
    PauseWindow,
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
from desk.operations.infrastructure.strategy_pause_store import (
    JsonStrategyPauseStore,
    StrategyPauseStoreError,
)
from desk.risk.domain.crypto_policy import CryptoAutoPause, CryptoRiskPolicy

log = logging.getLogger(__name__)

UNREADABLE = (
    "Pause records can't be read; every strategy is held for safety until a developer repairs them"
)


UNSAVED_HOLD = "trade history unavailable and pause records can't be saved"


class ClosedTradeSource(Protocol):
    def closed_trades(
        self,
        desk: AutopilotDesk,
        policy: CryptoRiskPolicy | None,
        warnings: list[str],
        *,
        fresh: bool = False,
    ) -> tuple[LedgerTrade, ...] | None: ...


@dataclass(frozen=True)
class PauseCheck:
    """`paused` means the strategy may not open new positions now. `kind` says why: an owner
    pause (`"pause"`, which needs the owner to resume it) or a data hold (`"data_hold"`, which
    lifts by itself once the trade history can be read again)."""

    paused: bool
    reason: str | None
    warnings: tuple[str, ...] = ()
    kind: Literal["pause", "data_hold"] = "pause"


@dataclass(frozen=True)
class PauseStatus:
    desk: AutopilotDesk
    strategy: str
    paused: bool
    paused_at: datetime | None
    reason: str | None
    resumed_at: datetime | None
    resume_reason: str | None
    since: datetime | None
    evaluated: bool  # False: the ledger could not be read in full, the numbers are missing
    trades_since_resume: int | None
    cumulative_r: Decimal | None
    drawdown_r: Decimal | None
    max_drawdown_r: Decimal | None
    expectancy_r: Decimal | None
    resumable: bool  # True only for a normally paused row whose pause records are readable
    assumed_loss_trades: int | None  # trades in the window counted as -1R for lack of a price
    data_hold: bool  # no new entries: its trade history could not be read for too long
    unjudged_since: datetime | None
    failed_checks: int


@dataclass(frozen=True)
class PauseReport:
    rows: tuple[PauseStatus, ...]
    warnings: list[str]
    unevaluated: int  # active (not paused) strategies whose trade history could not be judged
    data_holds: int  # of those, the ones on a data hold (no new entries)
    attention: str | None  # a plain-words message when `unevaluated` is above zero


class ResumeNotAudited(Exception):
    """The resume could not be written to the audit log, so nothing was resumed."""


class StrategyNotPaused(Exception):
    """The strategy has no pause to resume."""


def _attention(unevaluated: int, holds: int) -> str | None:
    if unevaluated <= 0:
        return None
    many = unevaluated > 1
    head = (
        f"Auto-pause can't judge {unevaluated} {'strategies' if many else 'strategy'} because "
        "the trade history is incomplete; "
    )
    until = "(no new entries) until the history can be read again"
    if holds <= 0:
        return head + f"{'they keep' if many else 'it keeps'} trading unjudged."
    if holds >= unevaluated:
        return head + f"{'they are' if many else 'it is'} on a data hold {until}."
    return (
        head
        + f"{holds} {'is' if holds == 1 else 'are'} on a data hold {until}, "
        + "the rest keep trading unjudged."
    )


class StrategyPauseService:
    def __init__(
        self,
        *,
        trades: ClosedTradeSource,
        store: JsonStrategyPauseStore,
        clock: Callable[[], datetime],
        audit_path: Path,
        known_strategies: Callable[[AutopilotDesk], Iterable[str]] = lambda desk: (),
        notifier: Notifier | None = None,
    ) -> None:
        self._trades = trades
        self._store = store
        self._clock = clock
        self._audit_path = audit_path
        self._known = known_strategies
        self._notifier = notifier

    def check(
        self,
        desk: AutopilotDesk,
        strategy: str,
        policy: CryptoRiskPolicy,
        *,
        fresh: bool = False,
        bar: timedelta = timedelta(hours=1),
    ) -> PauseCheck:
        """Whether `strategy` may open new positions on `desk` right now. Run at the start of a
        run step. It pauses (and persists) a strategy whose closed trades breach the rule; a
        paused strategy stays paused, whatever its numbers do, until the owner resumes it. A
        strategy that cannot be judged (the history is incomplete) for
        `DATA_HOLD_AFTER_UNJUDGED`, or for `DATA_HOLD_AFTER_FAILED_CHECKS` bars in a row (`bar` is
        the strategy's timeframe; several checks in one bar count once), goes on a data hold:
        no new entries until the first successful evaluation lifts it."""
        try:
            entry = self._store.get(desk, strategy)
        except StrategyPauseStoreError as exc:
            return PauseCheck(True, UNREADABLE, (f"Strategy pause state: {exc}",))
        if entry is not None and entry.paused:
            return PauseCheck(True, entry.reason)
        warnings: list[str] = []
        window = self._window(desk, strategy, entry, policy, warnings, fresh)
        now = self._clock()
        if window is None:
            return self._unjudged(desk, strategy, entry, now, bar, warnings)
        if entry is not None:
            entry = self._judged(entry, now, warnings)
        verdict = evaluate_auto_pause(
            list(window.rs), policy.auto_pause, window.assumed_loss_trades
        )
        if verdict.pause_reason is None:
            return PauseCheck(False, None, tuple(warnings))
        paused = paused_entry(
            entry, desk=desk, strategy=strategy, reason=verdict.pause_reason, now=now
        )
        try:
            self._store.save(paused)
        except StrategyPauseStoreError as exc:
            warnings.append(f"The pause of {strategy} could not be saved ({exc}).")
            self._announce(f"{strategy} on {desk} was auto-paused: {verdict.pause_reason}")
            return PauseCheck(True, verdict.pause_reason, tuple(warnings))
        self._announce(f"{strategy} on {desk} was auto-paused: {verdict.pause_reason}")
        self._audit(
            {
                "time": now.isoformat(),
                "event": "strategy_auto_paused",
                "desk": desk,
                "strategy": strategy,
                "reason": verdict.pause_reason,
            },
            warnings,
        )
        return PauseCheck(True, verdict.pause_reason, tuple(warnings))

    def _unjudged(
        self,
        desk: AutopilotDesk,
        strategy: str,
        entry: StrategyPauseEntry | None,
        now: datetime,
        bar: timedelta,
        warnings: list[str],
    ) -> PauseCheck:
        """A check that could not judge the strategy: count it, and hold new entries once the
        thresholds are reached. Fails closed: if the count cannot be saved (a read-only or full
        volume), nothing would ever accumulate toward a hold, so the strategy is held for this
        step instead, and the same happens on every later check until the records can be saved."""
        updated, newly_held = unjudged_entry(entry, desk=desk, strategy=strategy, now=now, bar=bar)
        reason = data_hold_reason(updated)
        try:
            self._store.save(updated)
        except StrategyPauseStoreError as exc:
            warnings.append(f"The trade-history count for {strategy} could not be saved ({exc}).")
            return PauseCheck(True, UNSAVED_HOLD, tuple(warnings), kind="data_hold")
        else:
            if newly_held:
                self._announce(f"{strategy} on {desk} is on a data hold (no new entries): {reason}")
                self._audit(
                    {
                        "time": now.isoformat(),
                        "event": "strategy_data_hold_on",
                        "desk": desk,
                        "strategy": strategy,
                        "reason": reason,
                    },
                    warnings,
                )
        if updated.data_hold:
            return PauseCheck(True, reason, tuple(warnings), kind="data_hold")
        return PauseCheck(False, None, tuple(warnings))

    def _judged(
        self, entry: StrategyPauseEntry, now: datetime, warnings: list[str]
    ) -> StrategyPauseEntry:
        """A successful evaluation: clear the failure count and lift any data hold."""
        cleared, lifted = judged_entry(entry)
        if cleared == entry:
            return entry
        try:
            self._store.save(cleared)
        except StrategyPauseStoreError as exc:
            warnings.append(
                f"The trade-history count for {entry.strategy} could not be reset ({exc})."
            )
            return cleared  # a pause built from this must not carry the stale hold fields
        if lifted:
            self._announce(
                f"Data hold lifted for {entry.strategy} on {entry.desk}: "
                "trade history readable again"
            )
            self._audit(
                {
                    "time": now.isoformat(),
                    "event": "strategy_data_hold_lifted",
                    "desk": entry.desk,
                    "strategy": entry.strategy,
                    "reason": "trade history readable again",
                },
                warnings,
            )
        return cleared

    def report(self, policy: CryptoRiskPolicy | None) -> PauseReport:
        """Every (desk, strategy) the desk knows, traded or stored, with its pause state and the
        numbers the rule reads. Read-only: it never pauses anything, and it reads the ledger
        through its cache."""
        rule = policy.auto_pause if policy is not None else CryptoAutoPause()
        warnings: list[str] = []
        try:
            stored = self._store.read_all()
            unreadable = False
        except StrategyPauseStoreError as exc:
            stored = {}
            unreadable = True
            warnings.append(f"Strategy pause state: {exc}")
        rows: list[PauseStatus] = []
        for desk in AUTOPILOT_DESKS:
            ledger = self._ledger(desk, policy, warnings, fresh=False)
            names = set(self._known(desk))
            names |= {strategy for (d, strategy) in stored if d == desk}
            if ledger is not None:
                names |= {t.strategy for t in ledger}
            for name in sorted(names):
                entry = stored.get((desk, name))
                rows.append(self._status(desk, name, entry, ledger, rule, unreadable))
        unevaluated = sum(1 for r in rows if not r.paused and not r.evaluated)
        holds = sum(1 for r in rows if r.data_hold and not r.evaluated)
        return PauseReport(
            rows=tuple(rows),
            warnings=list(dict.fromkeys(warnings)),
            unevaluated=unevaluated,
            data_holds=holds,
            attention=_attention(unevaluated, holds),
        )

    def persisted(self) -> dict[tuple[AutopilotDesk, str], StrategyPauseEntry] | None:
        """The saved pause state (no ledger read), or None when the file is unreadable."""
        try:
            return self._store.read_all()
        except StrategyPauseStoreError:
            return None

    def resume(self, desk: AutopilotDesk, strategy: str, reason: str) -> StrategyPauseEntry:
        """Owner-only (the dashboard's typed RESUME). The rule then counts only trades that
        close after now, so the old ones cannot pause the strategy again at once. The audit row
        is written first: if that fails nothing is resumed (`ResumeNotAudited`)."""
        entry = self._store.get(desk, strategy)
        if entry is None or not entry.paused:
            raise StrategyNotPaused(f"{strategy} is not paused on {desk}")
        now = self._clock()
        resumed = resumed_entry(entry, reason=reason, now=now)
        problems: list[str] = []
        self._audit(
            {
                "time": now.isoformat(),
                "event": "strategy_resumed",
                "desk": desk,
                "strategy": strategy,
                "reason": reason,
            },
            problems,
        )
        if problems:
            raise ResumeNotAudited(
                f"{strategy} was not resumed because the audit log could not be written."
            )
        self._store.save(resumed)
        return resumed

    def _ledger(
        self,
        desk: AutopilotDesk,
        policy: CryptoRiskPolicy | None,
        warnings: list[str],
        *,
        fresh: bool,
    ) -> tuple[LedgerTrade, ...] | None:
        try:
            return self._trades.closed_trades(desk, policy, warnings, fresh=fresh)
        except Exception as exc:
            warnings.append(f"The trade ledger could not be built ({exc}).")
            return None

    def _window(
        self,
        desk: AutopilotDesk,
        strategy: str,
        entry: StrategyPauseEntry | None,
        policy: CryptoRiskPolicy | None,
        warnings: list[str],
        fresh: bool,
    ) -> PauseWindow | None:
        trades = self._ledger(
            desk, policy, warnings, fresh=fresh
        )  # a failure is "unknown", not "pause"
        if trades is None:
            return None
        mine = [t for t in trades if t.strategy == strategy]
        return pause_window(mine, entry.since if entry is not None else None)

    def _status(
        self,
        desk: AutopilotDesk,
        strategy: str,
        entry: StrategyPauseEntry | None,
        ledger: tuple[LedgerTrade, ...] | None,
        rule: CryptoAutoPause,
        unreadable: bool,
    ) -> PauseStatus:
        paused = unreadable or (entry is not None and entry.paused)
        reason = UNREADABLE if unreadable else (entry.reason if entry is not None else None)
        window = (
            None
            if ledger is None
            else pause_window(
                [t for t in ledger if t.strategy == strategy],
                entry.since if entry is not None else None,
            )
        )
        verdict = (
            evaluate_auto_pause(list(window.rs), rule, window.assumed_loss_trades)
            if window is not None
            else None
        )
        held = not unreadable and entry is not None and entry.data_hold and not entry.paused
        return PauseStatus(
            desk=desk,
            strategy=strategy,
            paused=paused,
            paused_at=entry.paused_at if entry is not None and paused else None,
            reason=reason if paused else None,
            resumed_at=entry.resumed_at if entry is not None else None,
            resume_reason=entry.resume_reason if entry is not None else None,
            since=entry.since if entry is not None else None,
            evaluated=verdict is not None,
            trades_since_resume=verdict.trades if verdict is not None else None,
            cumulative_r=verdict.cumulative_r if verdict is not None else None,
            drawdown_r=verdict.drawdown_r if verdict is not None else None,
            max_drawdown_r=verdict.max_drawdown_r if verdict is not None else None,
            expectancy_r=verdict.expectancy_r if verdict is not None else None,
            resumable=not unreadable and entry is not None and entry.paused,
            assumed_loss_trades=verdict.assumed_loss_trades if verdict is not None else None,
            data_hold=held,
            unjudged_since=entry.unjudged_since if entry is not None else None,
            failed_checks=entry.failed_checks if entry is not None else 0,
        )

    def _announce(self, message: str) -> None:
        """Tell the owner after the state change. An alert problem never touches the pause."""
        if self._notifier is None:
            return
        try:
            self._notifier.notify(message)
        except Exception:
            log.exception("could not send the owner alert")

    def _audit(self, entry: dict[str, str], warnings: list[str]) -> None:
        try:
            self._audit_path.parent.mkdir(parents=True, exist_ok=True)
            with self._audit_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry) + "\n")
        except OSError as exc:
            warnings.append(f"The audit log could not be written ({exc}).")
