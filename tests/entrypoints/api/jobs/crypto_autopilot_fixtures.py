"""A fake JobManager, clock and preflight for driving the crypto autopilot synchronously."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from desk.entrypoints.api.jobs.crypto_autopilot import (
    CryptoAutopilot,
    PreflightCheckView,
    PreflightOutcome,
)
from desk.entrypoints.api.jobs.models import (
    CryptoFetchJob,
    CryptoRunStepJob,
    CryptoRunStepResult,
    Job,
    JobRequest,
    JobResult,
)
from desk.operations.application.ports import Notifier
from desk.operations.domain.crypto_autopilot import (
    AutopilotConfig,
    AutopilotDesk,
    desk_strategies,
)

T0 = datetime(2026, 3, 20, 12, 0, 20, tzinfo=UTC)  # 20s after the 12:00 H1 and H4 close


class FakeClock:
    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


def run_step_result(
    request: CryptoRunStepJob,
    *,
    outcome: str | None = None,
    halted: bool = False,
    kill: bool = False,
    kill_engage_failed: bool = False,
    halt_reason: str | None = None,
    reasons: list[str] | None = None,
    warming_up: bool = False,
    position_action: Literal["none", "hold", "closed"] = "none",
) -> CryptoRunStepResult:
    p = request.params
    return CryptoRunStepResult(
        strategy=p.spec,
        symbol=p.symbol,
        timeframe="H1",
        execution_mode=p.execution_mode,
        bars_source=p.bars_source,
        bars_evaluated=10,
        last_closed_bar_time=None,
        equity_usdt="20",
        halted=halted,
        halt_reason=halt_reason,
        warming_up=warming_up,
        position_action=position_action,
        reasons=reasons or [],
        signal_found=outcome is not None,
        outcome=outcome,
        kill_switch_triggered=kill,
        kill_engage_failed=kill_engage_failed,
    )


Handler = Callable[[JobRequest], tuple[str, JobResult | None, str | None]]


def ok_handler(request: JobRequest) -> tuple[str, JobResult | None, str | None]:
    if isinstance(request, CryptoRunStepJob):
        return "done", run_step_result(request), None
    return "done", None, None


class FakeJobs:
    """Finishes every job at once with whatever `handler` says."""

    def __init__(self, handler: Handler = ok_handler) -> None:
        self.handler = handler
        # which failed jobs carry the typed "network" failure kind (none by default)
        self.network_failure: Callable[[JobRequest], bool] = lambda request: False
        self.typed = True  # False: failed jobs carry no kind, like jobs saved by an older runner
        self.requests: list[JobRequest] = []
        self._jobs: dict[str, Job] = {}
        self.cancelled: list[str] = []

    def submit(self, request: JobRequest) -> Job:
        self.requests.append(request)
        status, result, error = self.handler(request)
        job = Job(
            id=f"j{len(self.requests)}",
            kind=request.kind,
            params={},
            status=status,
            result=result,
            error=error,
            failure_kind=self._kind(status, request),
            created_at=T0,
        )
        self._jobs[job.id] = job
        return job

    def _kind(self, status: str, request: JobRequest) -> Literal["network", "error"] | None:
        if status != "failed" or not self.typed:
            return None
        return "network" if self.network_failure(request) else "error"

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

    def recent(self, limit: int = 50) -> list[Job]:
        return list(self._jobs.values())[-limit:]

    def cancel(self, job_id: str) -> Job | None:
        self.cancelled.append(job_id)
        return self._jobs.get(job_id)

    @property
    def run_steps(self) -> list[CryptoRunStepJob]:
        return [r for r in self.requests if isinstance(r, CryptoRunStepJob)]

    @property
    def fetches(self) -> list[CryptoFetchJob]:
        return [r for r in self.requests if isinstance(r, CryptoFetchJob)]


ALL_SYMBOLS = frozenset(
    {"BTCUSDT", "ETHUSDT", "SOLUSDT", "BTCUSDT_SPOT", "ETHUSDT_SPOT", "SOLUSDT_SPOT"}
)


def all_pairs(spec: str) -> frozenset[str]:
    return ALL_SYMBOLS


Step = Callable[[Job, int], Job | None]


class SteppedJobs(FakeJobs):
    """Jobs start queued; each `get` hands the job and its get count to `step`, which moves it
    on (or returns None for a job that vanished). By default: queued, running, then done."""

    def __init__(self, step: Step | None = None) -> None:
        super().__init__()
        self.step = step or self._default_step
        self.gets: dict[str, int] = {}

    @staticmethod
    def _default_step(job: Job, n: int) -> Job | None:
        job.status = "running" if n < 3 else "done"
        return job

    def submit(self, request: JobRequest) -> Job:
        job = super().submit(request)
        job.status, job.result = "queued", ok_handler(request)[1]
        return job

    def get(self, job_id: str) -> Job | None:
        self.gets[job_id] = self.gets.get(job_id, 0) + 1
        job = self._jobs.get(job_id)
        return None if job is None else self.step(job, self.gets[job_id])


def passing_preflight() -> PreflightOutcome:
    return PreflightOutcome(
        ok=True, error=None, checks=[PreflightCheckView(name="policy", ok=True, detail="ok")]
    )


def failing_preflight() -> PreflightOutcome:
    return PreflightOutcome(
        ok=False,
        error="Set GATE_TESTNET_API_KEY and GATE_TESTNET_API_SECRET in .env",
        checks=[PreflightCheckView(name="credentials", ok=False, detail="missing keys")],
    )


def desk_config(desk: AutopilotDesk, *strategies: str) -> AutopilotConfig:
    """The config for `desk`: the given strategies, or all of that desk's when none are given."""
    chosen = strategies or tuple(s.spec for s in desk_strategies(desk))
    return AutopilotConfig(desk=desk, strategies=chosen)


class Rig:
    def __init__(
        self,
        tmp_path: Path,
        *,
        desk: AutopilotDesk = "testnet",
        handler: Handler = ok_handler,
        preflight: Callable[[], PreflightOutcome] = passing_preflight,
        account_mode: str = "testnet",
        spec_pairs: Callable[[str], frozenset[str]] = all_pairs,
        jobs: FakeJobs | None = None,
        notifier: Notifier | None = None,
        job_timeout_seconds: float = 900.0,
        join_timeout_seconds: float = 10.0,
        stop_check: Callable[[], tuple[str, ...]] | None = None,
    ) -> None:
        self.notifier = notifier
        self.kills: list[tuple[str, datetime]] = []
        self.stop_check_calls = 0
        self._stop_check = stop_check or (lambda: ())
        self.desk: AutopilotDesk = desk
        self.clock = FakeClock()
        self.jobs = jobs or FakeJobs(handler)
        self.crypto_flag = tmp_path / "KILL_CRYPTO"
        self.global_flag = tmp_path / "KILL"
        self.preflight_calls = 0
        self.account_mode = account_mode
        self._preflight = preflight
        self.desks: dict[AutopilotDesk, CryptoAutopilot] = {
            d: self.build(d, job_timeout_seconds, join_timeout_seconds, spec_pairs)
            for d in ("testnet", "spot_paper")
        }
        self.autopilot = self.desks[desk]  # both desks share the jobs, clock and kill flags

    def config(self, *strategies: str) -> AutopilotConfig:
        return desk_config(self.desk, *strategies)

    def build(
        self,
        desk: AutopilotDesk,
        job_timeout_seconds: float,
        join_timeout_seconds: float,
        spec_pairs: Callable[[str], frozenset[str]],
    ) -> CryptoAutopilot:
        return CryptoAutopilot(
            desk=desk,
            jobs=self.jobs,
            clock=self.clock,
            crypto_flag=self.crypto_flag,
            global_flag=lambda: self.global_flag,
            account_mode=lambda: self.account_mode,
            preflight=self._counted_preflight,
            spec_pairs=spec_pairs,
            job_timeout_seconds=job_timeout_seconds,
            join_timeout_seconds=join_timeout_seconds,
            poll_seconds=0.001,
            use_thread=False,
            notifier=self.notifier,
            stop_check=self._counted_stop_check,
            engage_kill=lambda reason, when: self.kills.append((reason, when)),
        )

    def _counted_stop_check(self) -> tuple[str, ...]:
        self.stop_check_calls += 1
        return self._stop_check()

    def _counted_preflight(self) -> PreflightOutcome:
        self.preflight_calls += 1
        return self._preflight()
