"""A real job wiring on a temporary tree: copies of the baselines, a small stored history, a
fixed risk policy, and a fake data source. Nothing here touches the repository's own files
except reading the baseline specs."""

import shutil
import time
from datetime import date
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from desk.shared.infrastructure.paths import REPO_ROOT
from tests.entrypoints.api.api_fixtures import Runtime, make_client, open_session
from tests.operations.replay_fixtures import FrameSource, m1_history
from tests.risk.risk_fixtures import policy


class Wired:
    def __init__(self, runtime: Runtime, root: Path) -> None:
        self.strategies = root / "strategies"
        self.reports = root / "reports"
        (self.strategies / "inbox").mkdir(parents=True)
        shutil.copytree(REPO_ROOT / "strategies" / "baselines", self.strategies / "baselines")
        self.client = make_client(
            runtime,
            data_root=root / "data",
            strategies_root=self.strategies,
            reports_dir=self.reports,
            source_factory=lambda _root: FrameSource(m1_history(2)),
            today=lambda: date(2024, 6, 1),
            policy_loader=lambda: policy(),
        )
        self.csrf = open_session(self.client)

    def submit(self, kind: str, params: dict[str, Any]) -> Any:
        return self.client.post(
            "/api/jobs", json={"kind": kind, "params": params}, headers=self.csrf
        )

    def finished(self, job_id: str, timeout: float = 60) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job: dict[str, Any] = self.client.get(f"/api/jobs/{job_id}").json()
            if job["status"] not in ("queued", "running"):
                return job
            time.sleep(0.02)
        raise AssertionError(f"job {job_id} did not finish")

    def run(self, kind: str, params: dict[str, Any]) -> dict[str, Any]:
        response = self.submit(kind, params)
        assert response.status_code == 200, response.text
        return self.finished(response.json()["id"])


def finished(client: TestClient, job_id: str, timeout: float = 10) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job: dict[str, Any] = client.get(f"/api/jobs/{job_id}").json()
        if job["status"] not in ("queued", "running"):
            return job
        time.sleep(0.01)
    raise AssertionError(f"job {job_id} did not finish")
