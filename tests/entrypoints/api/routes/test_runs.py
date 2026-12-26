"""Run discovery and selection: only runtime/desk.db and runtime/replays/*.db, by id."""

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from desk.entrypoints.api.routes.runs import RunCatalog
from desk.entrypoints.cli.dashboard import desk_flag_from_policy
from desk.risk.infrastructure.policy_file import RISK_POLICY_PATH
from tests.entrypoints.api.api_fixtures import ACCOUNT, RUN, Runtime, make_client, make_desk_db


def test_a_replay_is_listed_with_its_account_and_span(shared_client: TestClient) -> None:
    runs: list[dict[str, Any]] = shared_client.get("/api/runs").json()
    assert [r["id"] for r in runs] == [RUN]
    run = runs[0]
    assert (run["kind"], run["account_id"], run["trades"]) == ("replay", ACCOUNT, 1)
    assert run["label"] == ACCOUNT
    assert run["first_time"] < run["last_time"]


def test_the_desk_database_is_listed_first_when_it_exists(runtime: Runtime) -> None:
    make_desk_db(runtime)
    runs = make_client(runtime).get("/api/runs").json()
    assert [r["id"] for r in runs] == ["desk", RUN]
    assert runs[0]["kind"] == "desk"
    assert runs[0]["account_id"] is None  # nothing has run on it yet
    assert runs[0]["first_time"] is None and runs[0]["trades"] == 0


def test_no_runs_is_an_empty_list(tmp_path: Path, runtime: Runtime) -> None:
    empty = Runtime(root=tmp_path / "nothing", store=runtime.store, bars=0)
    assert make_client(empty).get("/api/runs").json() == []


@pytest.mark.parametrize(
    "path",
    [
        "/api/overview",
        "/api/equity",
        "/api/decisions",
        "/api/trades",
        "/api/system",
    ],
)
def test_every_run_endpoint_needs_a_run(shared_client: TestClient, path: str) -> None:
    assert shared_client.get(path).status_code == 422


@pytest.mark.parametrize(
    "run",
    [
        "nope",
        "replay:nope",
        "../desk",
        "replay:../desk",
        "replay:../../../etc/passwd",
        "replay:" + ACCOUNT + "/../" + ACCOUNT,
        "/etc/passwd",
        "replay:/etc/passwd",
        "replay:" + ACCOUNT + ".db",
        "desk.db",
        "replays/" + ACCOUNT,
        "",
    ],
)
def test_a_run_that_is_not_in_the_list_is_refused(shared_client: TestClient, run: str) -> None:
    for path in ("/api/overview", "/api/system", "/api/decisions", "/api/equity", "/api/trades"):
        assert shared_client.get(path, params={"run": run}).status_code in (404, 422)
    assert shared_client.post("/api/kill-switch", params={"run": run}, json={}).status_code in (
        404,
        422,
    )


def test_a_symlink_out_of_the_replays_directory_is_not_a_run(
    runtime: Runtime, tmp_path: Path
) -> None:
    outside = tmp_path / "outside.db"
    outside.write_bytes(runtime.replay_db.read_bytes())
    (runtime.replays / "link.db").symlink_to(outside)
    ids = [r["id"] for r in make_client(runtime).get("/api/runs").json()]
    assert ids == [RUN]


def test_desk_run_uses_the_flag_the_risk_policy_names(tmp_path: Path) -> None:
    (tmp_path / "desk.db").write_bytes(b"")
    custom = tmp_path / "elsewhere" / "STOP"
    catalog = RunCatalog(tmp_path, desk_flag=lambda: custom)
    desk = catalog.resolve("desk")
    assert desk is not None and desk.flag == custom


def test_dashboard_reads_the_desk_flag_from_the_policy(tmp_path: Path) -> None:
    policy = tmp_path / "risk.yaml"
    custom = tmp_path / "volume" / "KILL_FLAG"
    policy.write_text(
        RISK_POLICY_PATH.read_text().replace("flag_file: runtime/KILL", f"flag_file: {custom}")
    )
    assert desk_flag_from_policy(policy, tmp_path)() == custom


def test_unreadable_policy_falls_back_to_runtime_kill(tmp_path: Path) -> None:
    broken = tmp_path / "risk.yaml"
    broken.write_text("account_mode: [demo\n")
    assert desk_flag_from_policy(broken, tmp_path)() == tmp_path / "KILL"
