"""Fakes for the job runner: slow work that waits on an event, and a recording of what ran."""

import threading
from datetime import date

from desk.entrypoints.api.jobs.models import (
    DataFetchJob,
    DataFetchParams,
    DataFetchResult,
    JobOutcome,
    JobRequest,
)
from desk.entrypoints.runners.progress import Reporter, RunFailed

DAY = date(2024, 1, 8)


def fetch_request(symbol: str = "EURUSD") -> JobRequest:
    return DataFetchJob(
        kind="data_fetch", params=DataFetchParams(symbol=symbol, start=DAY, end=DAY)
    )


def fetch_result(symbol: str = "EURUSD") -> DataFetchResult:
    return DataFetchResult(
        kind="data_fetch",
        symbol=symbol,
        start=DAY,
        end=DAY,
        end_moved=False,
        fetched=[DAY],
        empty=[],
        failed=[],
        skipped=0,
    )


class FakeRunner:
    """Each job logs, reports half progress, then waits for `release()` before a checkpoint,
    so a test can queue more jobs or cancel while one is running."""

    def __init__(self, *, hold: bool = False) -> None:
        self._gate = threading.Event()
        if not hold:
            self._gate.set()
        self._lock = threading.Lock()
        self.started: list[str] = []
        self.running = 0
        self.max_running = 0
        self.first_started = threading.Event()
        self.fail_with: str | None = None
        self.crash = False
        self.log_lines = 1

    def release(self) -> None:
        self._gate.set()

    def check(self, request: JobRequest) -> None:
        pass

    def run(self, request: JobRequest, reporter: Reporter) -> JobOutcome:
        with self._lock:
            self.running += 1
            self.max_running = max(self.max_running, self.running)
            self.started.append(request.params.symbol)  # type: ignore[union-attr]
        self.first_started.set()
        try:
            for n in range(self.log_lines):
                reporter.log(f"step {n}")
            reporter.progress(0.5)
            assert self._gate.wait(10)
            reporter.checkpoint()
            if self.crash:
                raise ZeroDivisionError("boom")
            if self.fail_with:
                raise RunFailed(self.fail_with)
            return JobOutcome(fetch_result(request.params.symbol), None)  # type: ignore[union-attr]
        finally:
            with self._lock:
                self.running -= 1
