"""The job queue: one worker, FIFO, progress and log, cancel between steps, and a history on
disk that survives a restart."""

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from desk.entrypoints.api.jobs.manager import JobManager, NotCancellable
from desk.entrypoints.api.jobs.models import Job
from tests.entrypoints.api.jobs.job_fixtures import FakeRunner, fetch_request, fetch_result

NOW = datetime(2026, 12, 20, 10, 0, tzinfo=UTC)


def manager(path: Path, runner: FakeRunner) -> JobManager:
    return JobManager(path, runner, clock=lambda: NOW)


@pytest.fixture
def jobs_dir(tmp_path: Path) -> Path:
    return tmp_path / "jobs"


@pytest.fixture
def started(jobs_dir: Path) -> Iterator[list[JobManager]]:
    made: list[JobManager] = []
    yield made
    for m in made:
        m.close()


def make(jobs_dir: Path, runner: FakeRunner, started: list[JobManager]) -> JobManager:
    m = manager(jobs_dir, runner)
    started.append(m)
    return m


def test_a_job_runs_and_ends_done_with_its_result_log_and_file(
    jobs_dir: Path, started: list[JobManager]
) -> None:
    m = make(jobs_dir, FakeRunner(), started)
    job = m.submit(fetch_request())
    assert job.status in ("queued", "running") and job.kind == "data_fetch"
    assert m.wait_idle(10)
    done = m.get(job.id)
    assert done is not None and done.status == "done" and done.error is None
    assert done.progress == 1.0 and done.log == ["step 0"]
    assert done.result == fetch_result()
    assert done.created_at == NOW and done.finished_at == NOW
    saved = json.loads((jobs_dir / f"{job.id}.json").read_text())
    assert saved["status"] == "done" and saved["result"]["kind"] == "data_fetch"


def test_jobs_run_one_at_a_time_in_the_order_submitted(
    jobs_dir: Path, started: list[JobManager]
) -> None:
    runner = FakeRunner(hold=True)
    m = make(jobs_dir, runner, started)
    ids = [m.submit(fetch_request(s)).id for s in ("EURUSD", "GBPUSD", "AUDUSD")]
    assert runner.first_started.wait(10)
    statuses = [j.status for j in map(m.get, ids) if j is not None]
    assert statuses == ["running", "queued", "queued"]
    runner.release()
    assert m.wait_idle(10)
    assert runner.started == ["EURUSD", "GBPUSD", "AUDUSD"] and runner.max_running == 1


def test_a_queued_job_can_be_cancelled_and_never_runs(
    jobs_dir: Path, started: list[JobManager]
) -> None:
    runner = FakeRunner(hold=True)
    m = make(jobs_dir, runner, started)
    first, second = m.submit(fetch_request("EURUSD")), m.submit(fetch_request("GBPUSD"))
    assert runner.first_started.wait(10)
    cancelled = m.cancel(second.id)
    assert cancelled is not None and cancelled.status == "cancelled"
    runner.release()
    assert m.wait_idle(10)
    assert runner.started == ["EURUSD"]
    finished = m.get(first.id)
    assert finished is not None and finished.status == "done"


def test_a_running_job_is_cancelled_at_its_next_checkpoint(
    jobs_dir: Path, started: list[JobManager]
) -> None:
    runner = FakeRunner(hold=True)
    m = make(jobs_dir, runner, started)
    first, later = m.submit(fetch_request("EURUSD")), m.submit(fetch_request("GBPUSD"))
    assert runner.first_started.wait(10)
    asked = m.cancel(first.id)
    assert asked is not None and asked.cancel_requested and asked.status == "running"
    runner.release()
    assert m.wait_idle(10)
    stopped, next_job = m.get(first.id), m.get(later.id)
    assert stopped is not None and stopped.status == "cancelled" and stopped.result is None
    assert next_job is not None and next_job.status == "done"  # the queue goes on


def test_a_failed_job_keeps_the_reason(jobs_dir: Path, started: list[JobManager]) -> None:
    runner = FakeRunner()
    runner.fail_with = "nothing to fetch"
    m = make(jobs_dir, runner, started)
    job = m.submit(fetch_request())
    assert m.wait_idle(10)
    failed = m.get(job.id)
    assert failed is not None and failed.status == "failed" and failed.error == "nothing to fetch"


def test_an_unexpected_error_fails_the_job_and_not_the_worker(
    jobs_dir: Path, started: list[JobManager]
) -> None:
    runner = FakeRunner()
    runner.crash = True
    m = make(jobs_dir, runner, started)
    bad = m.submit(fetch_request("EURUSD"))
    assert m.wait_idle(10)
    runner.crash = False
    good = m.submit(fetch_request("GBPUSD"))
    assert m.wait_idle(10)
    failed, ok = m.get(bad.id), m.get(good.id)
    assert failed is not None and failed.status == "failed"
    assert failed.error is not None and "ZeroDivisionError" in failed.error
    assert ok is not None and ok.status == "done"


def test_the_log_keeps_only_its_tail(jobs_dir: Path, started: list[JobManager]) -> None:
    runner = FakeRunner()
    runner.log_lines = 500
    m = make(jobs_dir, runner, started)
    job = m.submit(fetch_request())
    assert m.wait_idle(10)
    done = m.get(job.id)
    assert done is not None and done.log[-1] == "step 499" and 0 < len(done.log) <= 200


def test_cancelling_a_finished_or_unknown_job(jobs_dir: Path, started: list[JobManager]) -> None:
    m = make(jobs_dir, FakeRunner(), started)
    job = m.submit(fetch_request())
    assert m.wait_idle(10)
    with pytest.raises(NotCancellable):
        m.cancel(job.id)
    assert m.cancel("nope") is None and m.get("nope") is None


def test_cancelling_a_queued_job_releases_its_request(
    jobs_dir: Path, started: list[JobManager]
) -> None:
    runner = FakeRunner()
    m = make(jobs_dir, runner, started)
    with m._lock:
        queued = m.submit(fetch_request())
        cancelled = m.cancel(queued.id)
    assert cancelled is not None and cancelled.status == "cancelled"
    assert m.wait_idle(10)
    assert queued.id not in m._requests


def test_jobs_are_listed_newest_first(jobs_dir: Path, started: list[JobManager]) -> None:
    m = make(jobs_dir, FakeRunner(), started)
    ids = [m.submit(fetch_request(s)).id for s in ("EURUSD", "GBPUSD", "AUDUSD")]
    assert m.wait_idle(10)
    assert [j.id for j in m.recent()] == ids[::-1]
    assert len(m.recent(limit=2)) == 2


def test_history_survives_a_restart_and_interrupted_jobs_are_marked_failed(
    jobs_dir: Path, started: list[JobManager]
) -> None:
    first = make(jobs_dir, FakeRunner(), started)
    done = first.submit(fetch_request())
    assert first.wait_idle(10)
    template = json.loads((jobs_dir / f"{done.id}.json").read_text())
    for name, status in (("running1", "running"), ("queued1", "queued")):
        (jobs_dir / f"{name}.json").write_text(
            json.dumps({**template, "id": name, "status": status, "result": None})
        )
    (jobs_dir / "broken.json").write_text("{not json")
    (jobs_dir / "notes.txt").write_text("ignored")

    second = make(jobs_dir, FakeRunner(), started)
    by_id = {j.id: j for j in second.recent()}
    assert set(by_id) == {done.id, "running1", "queued1"}
    assert by_id[done.id].status == "done"
    for name in ("running1", "queued1"):
        assert by_id[name].status == "failed" and "interrupted" in (by_id[name].error or "")
        saved = json.loads((jobs_dir / f"{name}.json").read_text())
        assert saved["status"] == "failed"  # the correction is written back
    assert isinstance(second.get(done.id), Job)


def test_a_network_failure_is_recorded_as_a_network_failure_kind(
    jobs_dir: Path, started: list[JobManager]
) -> None:
    from desk.entrypoints.runners.progress import NetworkRunFailed

    class Offline(FakeRunner):
        def run(self, request, reporter):  # type: ignore[no-untyped-def]
            raise NetworkRunFailed("Live Gate.io bars unavailable: unreachable")

    m = make(jobs_dir, Offline(), started)
    job = m.submit(fetch_request())
    assert m.wait_idle(10)
    done = m.get(job.id)
    assert done is not None and done.status == "failed" and done.failure_kind == "network"
    saved = json.loads((jobs_dir / f"{job.id}.json").read_text())
    assert saved["failure_kind"] == "network"


def test_an_ordinary_failure_is_recorded_as_an_error_kind(
    jobs_dir: Path, started: list[JobManager]
) -> None:
    runner = FakeRunner()
    runner.fail_with = "bad spec"
    m = make(jobs_dir, runner, started)
    job = m.submit(fetch_request())
    assert m.wait_idle(10)
    done = m.get(job.id)
    assert done is not None and done.status == "failed" and done.failure_kind == "error"
