"""The /api/jobs routes. Starting and cancelling a job need the session; reading does not."""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from desk.entrypoints.api.jobs.manager import JobManager, NotCancellable
from desk.entrypoints.api.jobs.models import Job, JobRequest


def jobs_router(manager: JobManager, write: Callable[..., None]) -> APIRouter:
    router = APIRouter(prefix="/api/jobs")

    @router.post("", dependencies=[Depends(write)])
    def start_job(body: JobRequest) -> Job:
        """Queue a job; they run one at a time, in order."""
        try:
            return manager.submit(body)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e

    @router.get("")
    def list_jobs(limit: Annotated[int, Query(ge=1, le=200)] = 50) -> list[Job]:
        """Newest first."""
        return manager.recent(limit)

    @router.get("/{job_id}")
    def get_job(job_id: str) -> Job:
        job = manager.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="no such job")
        return job

    @router.post("/{job_id}/cancel", dependencies=[Depends(write)])
    def cancel_job(job_id: str) -> Job:
        """A queued job is cancelled at once; a running one stops at its next step."""
        try:
            job = manager.cancel(job_id)
        except NotCancellable as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        if job is None:
            raise HTTPException(status_code=404, detail="no such job")
        return job

    return router
