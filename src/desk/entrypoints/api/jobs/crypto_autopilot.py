"""The crypto autopilot: one daemon thread that runs the crypto lanes at each closed bar.

It only submits `crypto_fetch` and `crypto_run_step` jobs through the job queue, so it never
collides with a manual run and every step shows in Activity. It never clears a kill flag: it
refuses to start while one is engaged and halts (fail-closed) when one appears. The one flag it
may engage is the crypto kill switch, when an open testnet position has no stop on its losing
side (it never places a stop itself). State lives in memory only, so a fresh app always starts
stopped.
"""

import contextlib
import logging
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final, Literal, Protocol

from pydantic import BaseModel

from desk.entrypoints.api.jobs.manager import NotCancellable
from desk.entrypoints.api.jobs.models import (
    CryptoFetchJob,
    CryptoFetchParams,
    CryptoRunStepJob,
    CryptoRunStepParams,
    Job,
    JobRequest,
)
from desk.entrypoints.runners.network import ExchangeUnreachable
from desk.operations.application.ports import Notifier
from desk.operations.domain.crypto_autopilot import (
    DESK_TITLES,
    AutopilotConfig,
    AutopilotDesk,
    AutopilotLane,
    AutopilotLaneStatus,
    AutopilotState,
    AutopilotStatus,
    default_autopilot_lanes,
    due_lanes,
    lane_key,
    lane_reason,
    latest_closed_bar_utc,
    next_bar_close_utc,
    strategy_selection_error,
    tradable_lanes,
)
from desk.risk.infrastructure.kill_switch import flag_engaged

log = logging.getLogger(__name__)

GLOBAL_RESUME_HINT: Final = "Safety → Resume Global"
CRYPTO_RESUME_HINT: Final = "Safety → Resume Crypto"
WARM_UP_TIMEFRAMES: Final = ("H1", "H4", "D1")
MAX_IDLE_WAIT_SECONDS: Final = 2.0  # re-check the kill flags at least this often
JOB_TIMEOUT_SECONDS: Final = 900.0
JOIN_TIMEOUT_SECONDS: Final = 10.0
MAX_NETWORK_OUTAGE: Final = timedelta(hours=6)  # longer than this blind, the owner decides
STOP_CHECK_INTERVAL_SECONDS: Final = 60.0  # how often every open position's stop is checked
NETWORK_DOWN_MESSAGE: Final = "network unavailable; will retry at the next bar"
_ACTIVE: Final = ("starting", "running")
LaneResult = Literal["ok", "network", "error"]


class PreflightCheckView(BaseModel):
    name: str
    ok: bool
    detail: str


class PreflightOutcome(BaseModel):
    ok: bool
    error: str | None
    checks: list[PreflightCheckView]


class AutopilotRefused(Exception):
    """Start was refused; `status_code` is 409 (conflict, killed) or 422 (invalid, preflight)."""

    def __init__(
        self, status_code: int, message: str, checks: list[PreflightCheckView] | None = None
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.checks = checks or []


class AutopilotJobs(Protocol):
    def submit(self, request: JobRequest) -> Job: ...
    def get(self, job_id: str) -> Job | None: ...
    def cancel(self, job_id: str) -> Job | None: ...
    def recent(self, limit: int = 50) -> list[Job]: ...


class CryptoAutopilot:
    def __init__(
        self,
        *,
        desk: AutopilotDesk,
        jobs: AutopilotJobs,
        clock: Callable[[], datetime],
        crypto_flag: Path,
        global_flag: Callable[[], Path],
        account_mode: Callable[[], str],
        preflight: Callable[[], PreflightOutcome],
        spec_pairs: Callable[[str], frozenset[str]],
        job_timeout_seconds: float = JOB_TIMEOUT_SECONDS,
        join_timeout_seconds: float = JOIN_TIMEOUT_SECONDS,
        poll_seconds: float = 0.25,
        use_thread: bool = True,
        notifier: Notifier | None = None,
        stop_check: Callable[[], tuple[str, ...]] | None = None,
        engage_kill: Callable[[str, datetime], None] | None = None,
    ) -> None:
        if desk == "testnet" and (stop_check is None or engage_kill is None):
            raise ValueError(
                "the testnet autopilot needs a stop_check and an engage_kill "
                "(every open position's stop is verified; fail closed)"
            )
        self._stop_check = stop_check
        self._engage_kill = engage_kill
        self._desk: AutopilotDesk = desk
        self._jobs = jobs
        self._clock = clock
        self._crypto_flag = crypto_flag
        self._global_flag = global_flag
        self._account_mode = account_mode
        self._preflight = preflight
        self._spec_pairs = spec_pairs
        self._job_timeout = job_timeout_seconds
        self._join_timeout = join_timeout_seconds
        self._poll = poll_seconds
        self._use_thread = use_thread
        self._notifier = notifier
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self.worker: threading.Thread | None = None
        self._reset(AutopilotConfig(desk=desk))

    def _reset(self, config: AutopilotConfig) -> None:
        self._state: AutopilotState = "stopped"
        self._config = config
        self._lanes: tuple[AutopilotLane, ...] = ()
        self._lane_status: dict[str, AutopilotLaneStatus] = {}
        self._last_bar: dict[str, datetime] = {}
        self._started_at: datetime | None = None
        self._next_run_at: datetime | None = None
        self._last_cycle_at: datetime | None = None
        self._cycles = 0
        self._filled = 0
        self._rejected = 0
        self._consecutive_errors = 0
        self._network_failures = 0
        self._degraded_since: datetime | None = None
        self._halt_reason: str | None = None
        self._last_error: str | None = None
        self._last_stop_check: datetime | None = None
        self._last_stop_check_ok = True
        self._stop_check_failures = 0
        self._stop_degraded_since: datetime | None = None

    # --- the API used by the routes -----------------------------------------------------------

    def status(self) -> AutopilotStatus:
        with self._lock:
            return AutopilotStatus(
                state=self._state,
                config=self._config,
                started_at=self._started_at,
                next_run_at=self._next_run_at,
                last_cycle_at=self._last_cycle_at,
                cycles_completed=self._cycles,
                trades_filled=self._filled,
                trades_rejected=self._rejected,
                consecutive_errors=self._consecutive_errors,
                network_failures=self._network_failures,
                degraded_since=self._degraded_since,
                halt_reason=self._halt_reason,
                last_error=self._last_error,
                lanes=tuple(
                    self._lane_status[lane_key(lane)]
                    for lane in self._lanes
                    if lane_key(lane) in self._lane_status
                ),
            )

    def start(self, config: AutopilotConfig) -> AutopilotStatus:
        self._refuse_if_busy()
        if config.desk != self._desk:
            raise AutopilotRefused(
                422, f"This autopilot runs the {self._desk} desk, not {config.desk}."
            )
        problem = strategy_selection_error(config.desk, config.strategies)
        if problem is not None:
            raise AutopilotRefused(422, problem)
        candidates = default_autopilot_lanes(config)
        self._refuse_if_killed()
        self._refuse_bad_mode()
        lanes = self._tradable(candidates)
        if self._desk == "testnet":
            outcome = self._preflight()
            if not outcome.ok:
                raise AutopilotRefused(
                    422,
                    outcome.error or "Gate.io testnet preflight failed.",
                    list(outcome.checks),
                )
            self._refuse_if_position_unprotected()
        with self._lock:
            self._refuse_if_busy()
            now = self._clock()
            self._reset(config)
            self._state = "starting"
            self._lanes = lanes
            self._started_at = now
            self._lane_status = {lane_key(lane): AutopilotLaneStatus(lane=lane) for lane in lanes}
            self._reset_repeat_guard()
            self._wake = threading.Event()
            if self._use_thread:
                self.worker = threading.Thread(
                    target=self._run, name=f"desk-crypto-autopilot-{self._desk}", daemon=True
                )
                self.worker.start()
        return self.status()

    def signal_stop(self) -> None:
        """Ask the loop to end and return at once (no kill flag is touched). Clears a halt."""
        with self._lock:
            self._state = "stopped"
            self._next_run_at = None
            self._halt_reason = None
            self._wake.set()

    def join(self) -> None:
        """Wait (up to the join timeout) for the worker thread to finish."""
        self._join(self.worker)

    def stop(self) -> AutopilotStatus:
        """Pause: end the loop without touching any kill flag."""
        self.signal_stop()
        self.join()
        return self.status()

    def close(self) -> None:
        self.stop()

    @property
    def thread_alive(self) -> bool:
        worker = self.worker
        return worker is not None and worker.is_alive()

    # --- guards -------------------------------------------------------------------------------

    def _refuse_if_busy(self) -> None:
        with self._lock:
            if self._state in _ACTIVE:
                raise AutopilotRefused(
                    409, f"The {DESK_TITLES[self._desk]} autopilot is already running."
                )
            worker = self.worker
        if worker is not None and worker is not threading.current_thread():
            self._join(worker)
            if worker.is_alive():
                raise AutopilotRefused(
                    409, f"The {DESK_TITLES[self._desk]} autopilot is still stopping; try again."
                )

    def _kill_reason(self) -> str | None:
        if flag_engaged(self._global_flag()):
            return f"The global kill switch is engaged. Use {GLOBAL_RESUME_HINT}, then start again."
        if flag_engaged(self._crypto_flag):
            return f"The crypto kill switch is engaged. Use {CRYPTO_RESUME_HINT}, then start again."
        return None

    def _refuse_if_killed(self) -> None:
        reason = self._kill_reason()
        if reason is not None:
            raise AutopilotRefused(409, reason)

    def _mode_reason(self) -> str | None:
        """Why the crypto policy's account_mode rules the run out, or None when it fits."""
        try:
            mode = self._account_mode()
        except Exception as exc:
            return f"The crypto risk policy could not be read: {exc}"
        if mode == "live":
            return "The crypto policy is in live mode; the autopilot only runs testnet and paper."
        if self._desk == "testnet" and mode != "testnet":
            return (
                f"The crypto policy is in {mode} mode, so the Gate.io Testnet desk can't run. "
                "The Spot Paper desk can still run."
            )
        return None

    def _refuse_bad_mode(self) -> None:
        reason = self._mode_reason()
        if reason is not None:
            raise AutopilotRefused(422, reason)

    def _refuse_if_position_unprotected(self) -> None:
        """Refuse to start while any open position has no stop on its losing side, or while
        that cannot be verified. Read-only: it never places a stop or touches a flag."""
        if self._stop_check is None:
            raise AutopilotRefused(422, "Open position stops cannot be checked.")
        try:
            missing = self._stop_check()
        except Exception as exc:
            raise AutopilotRefused(
                422,
                f"Could not verify the open positions' stops ({exc}). "
                "Check the exchange connection, then start again.",
            ) from exc
        if missing:
            raise AutopilotRefused(
                422,
                f"Open position(s) without a stop-loss on the losing side: {', '.join(missing)}. "
                "Use Safety → Flatten, then start again.",
            )

    def _tradable(self, candidates: tuple[AutopilotLane, ...]) -> tuple[AutopilotLane, ...]:
        """Keep the lanes whose strategy file lists the symbol in its pairs."""
        try:
            pairs = {spec: self._spec_pairs(spec) for spec in {lane.spec for lane in candidates}}
        except Exception as exc:
            raise AutopilotRefused(422, f"A crypto strategy could not be read: {exc}") from exc
        lanes = tradable_lanes(candidates, pairs)
        if not lanes:
            raise AutopilotRefused(422, "No crypto strategy trades the symbols these lanes use.")
        return lanes

    def _join(self, worker: threading.Thread | None) -> None:
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=self._join_timeout)

    # --- the worker ---------------------------------------------------------------------------

    def _run(self) -> None:
        try:
            self.warm_up()
            while True:
                wait = self.tick()
                if wait is None:
                    return
                self._wake.wait(min(wait, MAX_IDLE_WAIT_SECONDS))
        except Exception as exc:
            self._halt(f"The autopilot stopped on an unexpected error: {type(exc).__name__}: {exc}")

    def _active(self) -> bool:
        with self._lock:
            return self._state in _ACTIVE

    def warm_up(self) -> None:
        """Fetch H1/H4/D1 for each lane symbol. A failure is recorded but never blocks the run.

        The lane symbols are fetched as they are: spot run steps read only spot bars, so the
        spot desk pulls no perp bars and no funding rates."""
        with self._lock:
            lanes = self._lanes
        symbols = sorted({lane.symbol for lane in lanes})
        for symbol in symbols:
            for timeframe in WARM_UP_TIMEFRAMES:
                if not self._active():
                    return
                request = CryptoFetchJob(
                    kind="crypto_fetch",
                    params=CryptoFetchParams(
                        symbol=symbol,
                        timeframe=timeframe,
                    ),
                )
                _, error = self._submit_and_wait(request)
                if error is not None and self._active():
                    self._note_error(f"warm-up {symbol} {timeframe}: {error}")

    def tick(self) -> float | None:
        """Run every lane with a new closed bar. Returns seconds to wait, or None when the
        autopilot is not active (stopped or halted)."""
        if not self._active():
            return None
        reason = self._kill_reason()
        if reason is not None:
            self._halt(reason)
            return None
        with self._lock:
            config = self._config
        reason = self._mode_reason()
        if reason is not None:
            self._halt(reason)
            return None
        stops = self._positions_protected()
        if stops == "halt":
            return None
        with self._lock:
            if self._state not in _ACTIVE:  # stopped or halted while the guards ran
                return None
            self._state = "running"
            lanes = self._lanes
            last_bar = dict(self._last_bar)
        now = self._clock()
        buffer = config.bar_close_buffer_seconds
        if stops == "skip":  # the stops could not be verified: no lane trades this tick
            return self._schedule_next(now, lanes, buffer)
        due = due_lanes(now, lanes, last_bar, buffer_seconds=buffer)
        if due:
            results: list[LaneResult] = []
            for lane in due:
                if not self._active():
                    return None
                reason = self._kill_reason()
                if reason is not None:
                    self._halt(reason)
                    return None
                results.append(self._run_lane(lane, now, buffer))
                if not self._active():
                    return None
            if not self._finish_cycle(results, config):
                return None
        return self._schedule_next(now, lanes, buffer)

    def _crypto_job_busy(self) -> bool:
        """A crypto run step is queued or running (it may sit between an entry and its stop).
        Fail closed for the check's purposes: a queue that cannot be read counts as busy."""
        try:
            return any(
                j.kind == "crypto_run_step" and j.status in ("queued", "running")
                for j in self._jobs.recent(200)
            )
        except Exception:
            return True

    def _positions_protected(self) -> Literal["ok", "skip", "halt"]:
        """Testnet desk: at most once per STOP_CHECK_INTERVAL_SECONDS, check that every open
        position on the account (covered by a lane or not) has a stop on its losing side.
        - a missing stop engages the crypto kill switch and halts ("halt");
        - a check that failed (or whose answer is still the last failure) skips the lanes for
          the tick ("skip"): transport failures count as a network outage (degraded mode, with
          the same backstop as the lanes), other failures count toward the error limit;
        - while a crypto run step is queued or running the check is skipped and not counted,
          because a position may sit between its entry and its stop;
        - otherwise "ok"."""
        if self._desk != "testnet" or self._stop_check is None:
            return "ok"
        now = self._clock()
        with self._lock:
            last = self._last_stop_check
            if last is not None and (now - last).total_seconds() < STOP_CHECK_INTERVAL_SECONDS:
                return "ok" if self._last_stop_check_ok else "skip"
            limit = self._config.max_consecutive_errors
        if self._crypto_job_busy():
            return "ok" if self._last_stop_check_ok else "skip"
        with self._lock:
            self._last_stop_check = now
        try:
            missing = self._stop_check()
        except Exception as exc:
            return self._stop_check_failed(exc, now, limit)
        if missing and self._crypto_job_busy():  # a run step began while the query ran
            with self._lock:
                self._last_stop_check = None  # look again at the next tick
            return "ok"
        recovered = self._stop_check_succeeded(now)
        if recovered is not None:
            self._announce(recovered)
        if not missing:
            return "ok"
        reason = (
            f"position_stop_missing: {', '.join(missing)} has no stop-loss on its losing side; "
            "use Safety → Flatten, then Resume Crypto"
        )
        engage_error: str | None = None
        try:
            if self._engage_kill is not None:
                self._engage_kill(reason, now)
        except Exception as exc:
            log.exception("could not engage the crypto kill switch")
            engage_error = f"{type(exc).__name__}: {exc}"
        if engage_error is None:
            self._halt(f"{reason}. The crypto kill switch was engaged.")
        else:
            self._halt(f"{reason}. The crypto kill switch could not be engaged ({engage_error}).")
        return "halt"

    def _stop_check_succeeded(self, now: datetime) -> str | None:
        with self._lock:
            self._last_stop_check_ok = True
            self._stop_check_failures = 0
            since = self._stop_degraded_since
            if since is None:
                return None
            self._stop_degraded_since = None
            self._network_failures = 0
            self._degraded_since = None
            minutes = int((now - since).total_seconds() // 60)
        return f"{DESK_TITLES[self._desk]}: connection back after {minutes} min"

    def _stop_check_failed(
        self, exc: Exception, now: datetime, limit: int
    ) -> Literal["ok", "skip", "halt"]:
        outage_note: str | None = None
        halt: str | None = None
        with self._lock:
            self._last_stop_check_ok = False
            if isinstance(exc, ExchangeUnreachable):
                self._network_failures += 1
                if self._stop_degraded_since is None:
                    self._stop_degraded_since = now
                    self._degraded_since = self._degraded_since or now
                    outage_note = (
                        f"{DESK_TITLES[self._desk]}: Gate.io unreachable since {now:%H:%M} UTC; "
                        "positions' stops cannot be checked, lanes paused, retrying"
                    )
                self._last_error = NETWORK_DOWN_MESSAGE
                if now - self._stop_degraded_since > MAX_NETWORK_OUTAGE:
                    hours = MAX_NETWORK_OUTAGE.total_seconds() / 3600
                    halt = (
                        f"The exchange has been unreachable for more than {hours:g} hours "
                        f"(since {self._stop_degraded_since:%Y-%m-%d %H:%M} UTC), so the open "
                        "positions' stops could not be checked. Existing positions keep their "
                        "exchange stops. Check the network and the positions, then start again."
                    )
            else:
                self._stop_check_failures += 1
                self._last_error = f"position stop check failed: {exc}"
                if self._stop_check_failures >= limit:
                    halt = (
                        f"{self._stop_check_failures} position stop checks in a row failed "
                        f"({exc}). Check the exchange connection, then start again."
                    )
        if outage_note is not None:
            self._announce(outage_note)
        if halt is not None:
            self._halt(halt)
            return "halt"
        return "skip"

    def _schedule_next(self, now: datetime, lanes: tuple[AutopilotLane, ...], buffer: int) -> float:
        upcoming = next_bar_close_utc(now, {lane.timeframe for lane in lanes}, buffer)
        with self._lock:
            if self._state in _ACTIVE:
                self._next_run_at = upcoming
        return max((upcoming - now).total_seconds(), 0.05)

    def _finish_cycle(self, results: list[LaneResult], config: AutopilotConfig) -> bool:
        """Close a cycle. A cycle whose every failed lane could not reach the exchange does not
        count toward `max_consecutive_errors` (the autopilot keeps running and tries again at the
        next bar), but it stops the desk if the outage lasts past `MAX_NETWORK_OUTAGE`."""
        real = "error" in results
        offline = "network" in results
        backstop: str | None = None
        outage_note: str | None = None
        exhausted = False
        with self._lock:
            if self._state not in _ACTIVE:
                return False
            now = self._clock()
            self._cycles += 1
            self._last_cycle_at = now
            if real:
                self._consecutive_errors += 1
            elif not offline:
                self._consecutive_errors = 0
            if offline:
                self._network_failures += 1
                if self._degraded_since is None:
                    self._degraded_since = now
                    outage_note = (
                        f"{DESK_TITLES[self._desk]}: Gate.io unreachable since {now:%H:%M} UTC; "
                        "still running, retrying each bar"
                    )
                if not real:
                    self._last_error = NETWORK_DOWN_MESSAGE
                if now - self._degraded_since > MAX_NETWORK_OUTAGE:
                    hours = MAX_NETWORK_OUTAGE.total_seconds() / 3600
                    backstop = (
                        f"The exchange has been unreachable for more than {hours:g} hours "
                        f"(since {self._degraded_since:%Y-%m-%d %H:%M} UTC). Existing positions "
                        "keep their exchange stops. Check the network and the open positions, "
                        "then start again."
                    )
            else:
                if self._degraded_since is not None:
                    minutes = int((now - self._degraded_since).total_seconds() // 60)
                    outage_note = f"{DESK_TITLES[self._desk]}: connection back after {minutes} min"
                self._network_failures = 0
                self._degraded_since = None
                if not real:
                    self._last_error = None
            exhausted = self._consecutive_errors >= config.max_consecutive_errors
        if outage_note is not None:
            self._announce(outage_note)
        if backstop is not None:
            self._halt(backstop)
            return False
        if exhausted:
            self._halt(
                f"{config.max_consecutive_errors} cycles in a row had a failed lane. "
                "Check Activity, then start again."
            )
            return False
        return True

    def _run_lane(self, lane: AutopilotLane, now: datetime, buffer: int) -> LaneResult:
        """Run one lane's step. Says whether it worked, failed for a real reason, or failed
        because the exchange could not be reached. May halt the autopilot."""
        bar = latest_closed_bar_utc(now - timedelta(seconds=buffer), lane.timeframe)
        request = CryptoRunStepJob(
            kind="crypto_run_step",
            params=CryptoRunStepParams(
                spec=lane.spec,
                symbol=lane.symbol,
                execution_mode=lane.execution_mode,
                bars_source="live",
            ),
        )
        job, error = self._submit_and_wait(request)
        if not self._active():  # stopped or halted while the job ran: nothing to record
            return "ok"
        shown_bar = bar - lane.timeframe.duration  # the desk labels bars by open time
        outcome: str | None = None
        reason: str | None = "error" if error is not None else None
        halt: str | None = None
        result = None if job is None else job.result
        if error is None and result is not None and result.kind == "crypto_run_step":
            outcome = result.outcome
            reason = lane_reason(
                error=None,
                halted=result.halted,
                halt_reason=result.halt_reason,
                warming_up=result.warming_up,
                signal_found=result.signal_found,
                outcome=result.outcome,
                position_action=result.position_action,
                reasons=result.reasons,
            )
            shown_bar = result.last_closed_bar_time or shown_bar
            detail = result.halt_reason or "the run step reported a halt"
            if result.kill_engage_failed:
                halt = (
                    f"{lane.spec} {lane.symbol} needed the kill switch ({detail}) but it could "
                    "not be engaged: the flag file was not written. Check the open positions "
                    "and use Safety → Flatten now."
                )
            elif result.kill_switch_triggered:
                halt = (
                    f"{lane.spec} {lane.symbol} engaged the kill switch: {detail}. "
                    f"Use {CRYPTO_RESUME_HINT}."
                )
            elif result.halted:
                halt = (
                    f"{lane.spec} {lane.symbol} reported a halt: {detail}. "
                    "Check the Crypto decision journal, then start again."
                )
        with self._lock:
            key = lane_key(lane)
            self._last_bar[key] = bar  # a failed bar is not retried; the error counter tracks it
            previous = self._lane_status[key]
            self._lane_status[key] = previous.model_copy(
                update={
                    "last_bar_time": shown_bar,
                    "last_run_at": self._clock(),
                    "last_outcome": outcome if error is None else "error",
                    "last_reason": reason,
                    "last_error": error,
                }
            )
            if outcome == "filled":
                self._filled += 1
            elif outcome == "rejected":
                self._rejected += 1
            if error is not None:
                self._last_error = f"{lane.spec} {lane.symbol}: {error}"
        if halt is not None:
            self._halt(halt)
        if error is None:
            return "ok"
        # fail closed: only a typed network kind is an outage; no kind counts as an error
        return "network" if job is not None and job.failure_kind == "network" else "error"

    # --- jobs ---------------------------------------------------------------------------------

    def _submit_and_wait(self, request: JobRequest) -> tuple[Job | None, str | None]:
        """Submit and wait for the end. Returns (job, error); error is None when it was done."""
        try:
            job = self._jobs.submit(request)
        except Exception as exc:
            return None, f"{type(exc).__name__}: {exc}"
        running_since: float | None = None  # time queued behind other jobs doesn't count
        delay = min(0.005, self._poll)  # poll quickly at first, then back off
        while True:
            current = self._jobs.get(job.id)
            if current is None:
                return None, "the job disappeared from the queue"
            if current.status == "done":
                return current, None
            if current.status in ("failed", "cancelled"):
                return current, current.error or f"the job {current.status}"
            if not self._active():
                self._cancel(job.id)
                return current, "cancelled: the autopilot was stopped"
            if current.status == "running" and running_since is None:
                running_since = time.monotonic()
            if running_since is not None and time.monotonic() - running_since >= self._job_timeout:
                self._cancel(job.id)
                return current, f"timed out after running {self._job_timeout:g}s"
            self._wake.wait(delay)
            delay = min(delay * 2, self._poll)

    def _cancel(self, job_id: str) -> None:
        with contextlib.suppress(NotCancellable):  # it ended between the get and the cancel
            self._jobs.cancel(job_id)

    # --- state changes ------------------------------------------------------------------------

    def _halt(self, reason: str) -> None:
        with self._lock:
            if self._state not in _ACTIVE:
                return
            self._state = "halted"
            self._halt_reason = reason
            self._next_run_at = None
        self._wake.set()
        self._announce(f"{DESK_TITLES[self._desk]} autopilot halted: {reason}")

    def _reset_repeat_guard(self) -> None:
        """A fresh start may send a message the last run sent too (the same halt, days later)."""
        if self._notifier is None:
            return
        try:
            self._notifier.reset_repeat_guard()
        except Exception:
            log.exception("could not reset the alert repeat guard")

    def _announce(self, message: str) -> None:
        """Tell the owner after the state change; an alert problem never touches the autopilot."""
        if self._notifier is None:
            return
        try:
            self._notifier.notify(message)
        except Exception:
            log.exception("could not send the owner alert")

    def _note_error(self, message: str) -> None:
        with self._lock:
            self._last_error = message
