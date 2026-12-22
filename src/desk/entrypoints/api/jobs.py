"""Jobs: the long-running actions of the dashboard (fetch data, validate strategies, backtest,
replay), run one at a time by a single background worker, first come first served.

Each job is written to `<jobs_dir>/<id>.json` whenever it changes, so the history survives a
restart; a job that was queued or running when the server stopped is marked failed
(interrupted) when the next server starts. A running job is cancelled between steps: the
runner calls `Reporter.checkpoint()`, which raises Cancelled once the owner asked.
"""

import contextlib
import json
import os
import queue
import re
import tempfile
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Any, Final, Literal, Protocol

from pydantic import BaseModel, Field, JsonValue, ValidationError, model_validator

from desk.entrypoints.runners.progress import Cancelled, Reporter, RunFailed
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.market_data.infrastructure.csv_source import CsvFormat
from desk.research.domain.result import Metrics

LOG_LINES: Final = 200
INTERRUPTED: Final = "interrupted: the dashboard stopped while this job was queued or running"
_SAFE_BATCH_ID: Final = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

JobKind = Literal[
    "data_fetch",
    "data_import",
    "rebuild_bars",
    "strategy_validate",
    "backtest",
    "replay",
    "intelligence_refresh",
]
JobStatus = Literal["queued", "running", "done", "failed", "cancelled"]
_ACTIVE: Final = ("queued", "running")


# --- what a job is asked to do -------------------------------------------------------------


class DataFetchParams(BaseModel):
    symbol: str
    start: date
    end: date

    @model_validator(mode="after")
    def _valid(self) -> "DataFetchParams":
        if self.symbol not in INSTRUMENTS:
            raise ValueError(f"unknown symbol {self.symbol!r}")
        if self.end < self.start:
            raise ValueError("end is before start")
        return self


class RebuildBarsParams(BaseModel):
    symbol: str
    start: date | None = None  # default: the first stored day
    end: date | None = None  # default: the last stored day

    @model_validator(mode="after")
    def _valid(self) -> "RebuildBarsParams":
        if self.symbol not in INSTRUMENTS:
            raise ValueError(f"unknown symbol {self.symbol!r}")
        if self.start and self.end and self.end < self.start:
            raise ValueError("end is before start")
        return self


class StrategyValidateParams(BaseModel):
    paths: list[str] = Field(default_factory=list, max_length=100)  # empty: inbox and baselines


class BacktestParams(BaseModel):
    spec: str | None = None  # a path under strategies/
    baselines: bool = False
    pair: str | None = None
    start: date | None = None
    end: date | None = None

    @model_validator(mode="after")
    def _valid(self) -> "BacktestParams":
        if (self.spec is None) == (not self.baselines):
            raise ValueError("give either a spec or baselines: true, not both or neither")
        if self.pair is not None and self.pair not in INSTRUMENTS:
            raise ValueError(f"unknown pair {self.pair!r}")
        if self.start and self.end and self.end < self.start:
            raise ValueError("end is before start")
        return self


class ReplayParams(BaseModel):
    spec: str
    pair: str | None = None
    start: date
    end: date
    balance: Decimal = Field(default=Decimal(10_000), gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _valid(self) -> "ReplayParams":
        if self.pair is not None and self.pair not in INSTRUMENTS:
            raise ValueError(f"unknown pair {self.pair!r}")
        if self.end < self.start:
            raise ValueError("end is before start")
        return self


class DataImportParams(BaseModel):
    symbol: str
    csv_format: CsvFormat = "histdata"
    batch_id: str
    utc_offset_hours: float | None = None
    spread: float | None = Field(default=None, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def _valid(self) -> "DataImportParams":
        if self.symbol not in INSTRUMENTS:
            raise ValueError(f"unknown symbol {self.symbol!r}")
        if not _SAFE_BATCH_ID.match(self.batch_id):
            raise ValueError("invalid batch_id")
        return self


class DataFetchJob(BaseModel):
    kind: Literal["data_fetch"]
    params: DataFetchParams


class DataImportJob(BaseModel):
    kind: Literal["data_import"]
    params: DataImportParams


class RebuildBarsJob(BaseModel):
    kind: Literal["rebuild_bars"]
    params: RebuildBarsParams


class StrategyValidateJob(BaseModel):
    kind: Literal["strategy_validate"]
    params: StrategyValidateParams = StrategyValidateParams()


class BacktestJob(BaseModel):
    kind: Literal["backtest"]
    params: BacktestParams


class ReplayJob(BaseModel):
    kind: Literal["replay"]
    params: ReplayParams


class IntelligenceRefreshParams(BaseModel):
    pass


class IntelligenceRefreshJob(BaseModel):
    kind: Literal["intelligence_refresh"]
    params: IntelligenceRefreshParams = IntelligenceRefreshParams()


JobRequest = Annotated[
    DataFetchJob
    | DataImportJob
    | RebuildBarsJob
    | StrategyValidateJob
    | BacktestJob
    | ReplayJob
    | IntelligenceRefreshJob,
    Field(discriminator="kind"),
]


# --- what a job produced -------------------------------------------------------------------


class DayFailureView(BaseModel):
    day: date
    reason: str


class DataFetchResult(BaseModel):
    kind: Literal["data_fetch"]
    symbol: str
    start: date
    end: date
    end_moved: bool
    fetched: list[date]
    empty: list[date]
    failed: list[DayFailureView]
    skipped: int


class DataImportResult(BaseModel):
    kind: Literal["data_import"]
    symbol: str
    start: date
    end: date
    days_imported: int
    assumed_spread: bool
    source: str


class RebuildBarsResult(BaseModel):
    kind: Literal["rebuild_bars"]
    symbol: str
    start: date
    end: date
    days_rebuilt: int


class SpecFileView(BaseModel):
    """The validation of one spec file."""

    path: str
    ok: bool
    name: str | None
    version: int | None
    pairs: list[str]
    timeframe: str | None
    errors: list[str]
    warnings: list[str]
    missing_blocks: list[str]
    unmet_data: list[str]
    baselines_to_beat: dict[str, list[str]]  # per pair: the baselines on the same timeframe


class StrategyValidateResult(BaseModel):
    kind: Literal["strategy_validate"]
    files: list[SpecFileView]
    valid: int
    invalid: int


class BacktestRunView(BaseModel):
    strategy: str
    pair: str
    timeframe: str
    first_bar: datetime
    last_bar: datetime
    bars: int
    metrics: Metrics
    verdict: str | None
    warnings: list[str]
    report_markdown: str  # paths of the report files
    report_json: str


class BacktestResult(BaseModel):
    kind: Literal["backtest"]
    runs: list[BacktestRunView]
    skipped: list[str]
    problems: list[str]


class ReplayResult(BaseModel):
    kind: Literal["replay"]
    run_id: str  # `replay:<account_id>`: open it with ?run=
    account_id: str
    strategy: str
    pair: str
    bars: int
    trades: int
    winners: int
    currency: str
    net_pnl: str
    final_balance: str
    open_positions: int
    decisions: dict[str, int]
    events: dict[str, int]


class IntelligenceRefreshResult(BaseModel):
    kind: Literal["intelligence_refresh"]
    news_saved: int
    rates_saved: int
    cot_saved: int
    errors: list[str]


JobResult = Annotated[
    DataFetchResult
    | DataImportResult
    | RebuildBarsResult
    | StrategyValidateResult
    | BacktestResult
    | ReplayResult
    | IntelligenceRefreshResult,
    Field(discriminator="kind"),
]


@dataclass(frozen=True)
class JobOutcome:
    result: (
        DataFetchResult
        | DataImportResult
        | RebuildBarsResult
        | StrategyValidateResult
        | BacktestResult
        | ReplayResult
        | IntelligenceRefreshResult
    )
    failure: str | None  # the job ends `failed` with this reason, but keeps its result


class Job(BaseModel):
    id: str
    kind: JobKind
    params: dict[str, JsonValue]
    status: JobStatus
    progress: float | None = None  # 0 to 1 where it can be measured
    log: list[str] = Field(default_factory=list)  # the last lines
    result: JobResult | None = None
    error: str | None = None
    cancel_requested: bool = False
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None


class JobRunner(Protocol):
    def check(self, request: JobRequest) -> None:
        """Refuse a request that could never run (a bad spec path). Raises ValueError."""
        ...

    def run(self, request: JobRequest, reporter: Reporter) -> JobOutcome:
        """Do the work. Raises RunFailed, or Cancelled from the reporter's checkpoint."""
        ...


class NotCancellable(Exception):
    """The job already ended."""


# --- the queue -----------------------------------------------------------------------------


class JobManager:
    def __init__(
        self,
        jobs_dir: Path,
        runner: JobRunner,
        *,
        clock: Callable[[], datetime],
        new_id: Callable[[], str] = lambda: uuid.uuid4().hex[:12],
    ) -> None:
        self._dir = jobs_dir
        self._runner = runner
        self._clock = clock
        self._new_id = new_id
        self._lock = threading.RLock()
        self._jobs: dict[str, Job] = {}
        self._requests: dict[str, JobRequest] = {}
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._load()

    # --- the API of the dashboard ------------------------------------------------------------

    def check(self, request: JobRequest) -> None:
        self._runner.check(request)

    def submit(self, request: JobRequest) -> Job:
        self._runner.check(request)
        job = Job(
            id=self._new_id(),
            kind=request.kind,
            params=request.params.model_dump(mode="json"),
            status="queued",
            created_at=self._clock(),
        )
        with self._lock:
            self._jobs[job.id] = job
            self._requests[job.id] = request
            self._save(job)
            self._ensure_worker()
            self._queue.put(job.id)
            return job.model_copy(deep=True)

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return None if job is None else job.model_copy(deep=True)

    def recent(self, limit: int = 50) -> list[Job]:
        """Newest first."""
        with self._lock:
            # reversed first, so jobs created at the same instant also come newest first
            ordered = sorted(
                reversed(self._jobs.values()), key=lambda j: j.created_at, reverse=True
            )
            return [j.model_copy(deep=True) for j in ordered[:limit]]

    def cancel(self, job_id: str) -> Job | None:
        """Cancel a queued job at once, or ask a running one to stop at its next checkpoint.
        None if there is no such job; NotCancellable if it already ended."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job.status not in _ACTIVE:
                raise NotCancellable(f"job {job_id} is already {job.status}")
            job.cancel_requested = True
            if job.status == "queued":
                job.status = "cancelled"
                job.finished_at = self._clock()
                self._requests.pop(job_id, None)
            self._save(job)
            return job.model_copy(deep=True)

    # --- test and shutdown hooks --------------------------------------------------------------

    def wait_idle(self, timeout: float) -> bool:
        """Wait until no job is queued or running."""
        deadline = threading.Event()
        timer = threading.Timer(timeout, deadline.set)
        timer.start()
        try:
            while not deadline.is_set():
                with self._lock:
                    if not any(j.status in _ACTIVE for j in self._jobs.values()):
                        return True
                deadline.wait(0.01)
            return False
        finally:
            timer.cancel()

    def close(self) -> None:
        """Stop the worker after the job it is running, if any."""
        with self._lock:
            worker, self._worker = self._worker, None
        if worker is not None:
            self._queue.put(None)
            worker.join(timeout=10)

    # --- the worker --------------------------------------------------------------------------

    def _ensure_worker(self) -> None:
        if self._worker is None:
            self._worker = threading.Thread(target=self._work, name="desk-jobs", daemon=True)
            self._worker.start()

    def _work(self) -> None:
        while (job_id := self._queue.get()) is not None:
            with self._lock:
                job = self._jobs[job_id]
                if job.status != "queued":  # cancelled while it waited
                    continue
                request = self._requests[job_id]
                job.status, job.started_at = "running", self._clock()
                self._save(job)
            self._run(job_id, request)

    def _run(self, job_id: str, request: JobRequest) -> None:
        reporter = _JobReporter(self, job_id)
        try:
            outcome = self._runner.run(request, reporter)
        except Cancelled:
            self._finish(job_id, "cancelled")
        except RunFailed as e:
            self._finish(job_id, "failed", error="; ".join(e.lines))
        except Exception as e:
            self._finish(job_id, "failed", error=f"unexpected error: {type(e).__name__}: {e}")
        else:
            self._finish(
                job_id,
                "failed" if outcome.failure else "done",
                result=outcome.result,
                error=outcome.failure,
            )

    def _finish(
        self,
        job_id: str,
        status: JobStatus,
        *,
        result: Any = None,
        error: str | None = None,
    ) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job.status, job.result, job.error = status, result, error
            job.finished_at = self._clock()
            if status == "done":
                job.progress = 1.0
            self._requests.pop(job_id, None)
            self._save(job)

    # --- called by the reporter -----------------------------------------------------------------

    def _log(self, job_id: str, line: str) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job.log.append(line)
            del job.log[:-LOG_LINES]
            self._save(job)

    def _progress(self, job_id: str, fraction: float) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job.progress = min(max(fraction, 0.0), 1.0)
            self._save(job)

    def _checkpoint(self, job_id: str) -> None:
        with self._lock:
            if self._jobs[job_id].cancel_requested:
                raise Cancelled

    # --- the files ------------------------------------------------------------------------------

    def _load(self) -> None:
        if not self._dir.is_dir():
            return
        for path in sorted(self._dir.glob("*.json")):
            try:
                job = Job.model_validate(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError, ValidationError):
                continue  # not one of ours, or damaged: the other jobs still load
            if job.status in _ACTIVE:
                job.status, job.error, job.finished_at = "failed", INTERRUPTED, self._clock()
                self._save(job)
            self._jobs[job.id] = job

    def _save(self, job: Job) -> None:
        self._dir.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=self._dir, prefix=".job-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(job.model_dump_json(indent=2))
            os.replace(temp, self._dir / f"{job.id}.json")
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(temp)
            raise


class _JobReporter:
    def __init__(self, manager: JobManager, job_id: str) -> None:
        self._manager, self._id = manager, job_id

    def log(self, line: str) -> None:
        self._manager._log(self._id, line)

    def progress(self, fraction: float) -> None:
        self._manager._progress(self._id, fraction)

    def checkpoint(self) -> None:
        self._manager._checkpoint(self._id)
