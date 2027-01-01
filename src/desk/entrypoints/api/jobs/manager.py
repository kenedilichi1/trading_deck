"""The job queue: submit, run one at a time, cancel, and remember what ended."""

import contextlib
import json
import os
import queue
import tempfile
import threading
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Final, Protocol

from pydantic import ValidationError

from desk.entrypoints.api.jobs.models import FailureKind, Job, JobOutcome, JobRequest, JobStatus
from desk.entrypoints.runners.progress import Cancelled, NetworkRunFailed, Reporter, RunFailed

LOG_LINES: Final = 200
INTERRUPTED: Final = "interrupted: the dashboard stopped while this job was queued or running"
_ACTIVE: Final = ("queued", "running")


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
        except NetworkRunFailed as e:
            self._finish(job_id, "failed", error="; ".join(e.lines), failure_kind="network")
        except RunFailed as e:
            self._finish(job_id, "failed", error="; ".join(e.lines), failure_kind="error")
        except Exception as e:
            self._finish(
                job_id,
                "failed",
                error=f"unexpected error: {type(e).__name__}: {e}",
                failure_kind="error",
            )
        else:
            self._finish(
                job_id,
                "failed" if outcome.failure else "done",
                result=outcome.result,
                error=outcome.failure,
                failure_kind="error" if outcome.failure else None,
            )

    def _finish(
        self,
        job_id: str,
        status: JobStatus,
        *,
        result: Any = None,
        error: str | None = None,
        failure_kind: FailureKind | None = None,
    ) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job.status, job.result, job.error = status, result, error
            job.failure_kind = failure_kind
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
