"""A fake JobManager, clock and preflight for driving the crypto autopilot synchronously."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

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
    halt_reason: str | None = None,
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
        signal_found=outcome is not None,
        outcome=outcome,
        kill_switch_triggered=kill,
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
            created_at=T0,
        )
        self._jobs[job.id] = job
        return job

    def get(self, job_id: str) -> Job | None:
        return self._jobs.get(job_id)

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


class Rig:
    def __init__(
        self,
        tmp_path: Path,
        *,
        handler: Handler = ok_handler,
        preflight: Callable[[], PreflightOutcome] = passing_preflight,
        account_mode: str = "testnet",
        spec_pairs: Callable[[str], frozenset[str]] = all_pairs,
    ) -> None:
        self.clock = FakeClock()
        self.jobs = FakeJobs(handler)
        self.crypto_flag = tmp_path / "KILL_CRYPTO"
        self.global_flag = tmp_path / "KILL"
        self.preflight_calls = 0
        self.account_mode = account_mode
        self._preflight = preflight
        self.autopilot = CryptoAutopilot(
            jobs=self.jobs,
            clock=self.clock,
            crypto_flag=self.crypto_flag,
            global_flag=lambda: self.global_flag,
            account_mode=lambda: self.account_mode,
            preflight=self._counted_preflight,
            spec_pairs=spec_pairs,
            poll_seconds=0.001,
            use_thread=False,
        )

    def _counted_preflight(self) -> PreflightOutcome:
        self.preflight_calls += 1
        return self._preflight()
