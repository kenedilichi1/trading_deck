"""POST/GET /api/jobs: the protection, the validation of requests, and the four kinds of job
end to end on a real wiring (fakes only for the network)."""

import json
from pathlib import Path
from typing import Any

import pytest

from desk.market_data.domain.bar import Timeframe
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from tests.bar_fixtures import random_walk_bars
from tests.entrypoints.api.api_fixtures import Runtime, make_client, open_session
from tests.entrypoints.api.jobs.job_fixtures import FakeRunner
from tests.entrypoints.api.jobs.job_wiring import Wired, finished

FETCH = {"symbol": "EURUSD", "start": "2024-01-08", "end": "2024-01-09"}


@pytest.fixture
def wired(runtime: Runtime, tmp_path: Path) -> Wired:
    return Wired(runtime, tmp_path / "tree")


# --- protection and validation ---------------------------------------------------------------


def test_the_job_writes_need_the_session(runtime: Runtime) -> None:
    client = make_client(runtime, job_runner=FakeRunner())
    body = {"kind": "data_fetch", "params": FETCH}
    assert client.post("/api/jobs", json=body).status_code == 401
    assert client.post("/api/jobs/abc/cancel").status_code == 401
    open_session(client)
    assert client.post("/api/jobs", json=body).status_code == 403  # no CSRF header
    assert client.get("/api/jobs").json() == []  # reading needs none


def test_a_job_is_submitted_polled_and_listed(runtime: Runtime) -> None:
    client = make_client(runtime, job_runner=FakeRunner())
    csrf = open_session(client)
    response = client.post("/api/jobs", json={"kind": "data_fetch", "params": FETCH}, headers=csrf)
    assert response.status_code == 200, response.text
    job = response.json()
    assert job["kind"] == "data_fetch" and job["status"] in ("queued", "running", "done")
    assert job["params"] == FETCH
    done = finished(client, job["id"])
    assert done["status"] == "done" and done["progress"] == 1.0 and done["log"] == ["step 0"]
    assert done["result"]["kind"] == "data_fetch" and done["result"]["fetched"] == ["2024-01-08"]
    assert [j["id"] for j in client.get("/api/jobs").json()] == [job["id"]]
    assert client.get("/api/jobs/nope").status_code == 404


@pytest.mark.parametrize(
    ("kind", "params"),
    [
        ("nonsense", {}),
        ("data_fetch", {**FETCH, "symbol": "XXXYYY"}),
        ("data_fetch", {**FETCH, "end": "2024-01-01"}),
        ("data_fetch", {"symbol": "EURUSD"}),
        ("backtest", {}),
        ("backtest", {"spec": "strategies/baselines/ema_crossover.yaml", "baselines": True}),
        ("backtest", {"baselines": True, "pair": "XXXYYY"}),
        ("replay", {"spec": "strategies/baselines/ema_crossover.yaml"}),
        ("replay", {"spec": "x.yaml", "start": "2024-01-10", "end": "2024-01-01"}),
        ("replay", {"spec": "x.yaml", "start": "2024-01-01", "end": "2024-01-10", "balance": 0}),
    ],
)
def test_a_bad_request_is_422(runtime: Runtime, kind: str, params: dict[str, Any]) -> None:
    client = make_client(runtime, job_runner=FakeRunner())
    csrf = open_session(client)
    assert (
        client.post("/api/jobs", json={"kind": kind, "params": params}, headers=csrf).status_code
        == 422
    )
    assert client.get("/api/jobs").json() == []


@pytest.mark.parametrize(
    "spec",
    ["../secret.yaml", "strategies/../secret.yaml", "/etc/passwd", "strategies/inbox/nope.yaml"],
)
def test_a_spec_outside_strategies_is_refused_for_every_kind(wired: Wired, spec: str) -> None:
    for kind, extra in (
        ("backtest", {}),
        ("replay", {"start": "2024-01-08", "end": "2024-01-09"}),
        ("strategy_validate", {}),
    ):
        params = {"paths": [spec]} if kind == "strategy_validate" else {"spec": spec, **extra}
        response = wired.submit(kind, params)
        assert response.status_code == 422, (kind, response.text)
    assert wired.client.get("/api/jobs").json() == []


def test_a_symlink_out_of_strategies_is_refused(wired: Wired, tmp_path: Path) -> None:
    outside = tmp_path / "outside.yaml"
    outside.write_text("name: outside\n")
    (wired.strategies / "inbox" / "link.yaml").symlink_to(outside)
    for kind, params in (
        ("backtest", {"spec": "strategies/inbox/link.yaml"}),
        ("strategy_validate", {"paths": ["strategies/inbox/link.yaml"]}),
    ):
        assert wired.submit(kind, params).status_code == 422


# --- cancelling ------------------------------------------------------------------------------


def test_cancel_endpoint(runtime: Runtime) -> None:
    runner = FakeRunner(hold=True)
    client = make_client(runtime, job_runner=runner)
    csrf = open_session(client)

    def submit(symbol: str) -> str:
        body = {"kind": "data_fetch", "params": {**FETCH, "symbol": symbol}}
        return str(client.post("/api/jobs", json=body, headers=csrf).json()["id"])

    first, second = submit("EURUSD"), submit("GBPUSD")
    assert runner.first_started.wait(10)
    queued = client.post(f"/api/jobs/{second}/cancel", headers=csrf)
    assert queued.status_code == 200 and queued.json()["status"] == "cancelled"
    running = client.post(f"/api/jobs/{first}/cancel", headers=csrf)
    assert running.status_code == 200 and running.json()["cancel_requested"] is True
    runner.release()
    assert finished(client, first)["status"] == "cancelled"
    assert client.post(f"/api/jobs/{first}/cancel", headers=csrf).status_code == 409
    assert client.post("/api/jobs/nope/cancel", headers=csrf).status_code == 404


# --- the real wiring -------------------------------------------------------------------------


def test_a_data_fetch_job_stores_the_days_and_a_rerun_stores_nothing_twice(wired: Wired) -> None:
    first = wired.run("data_fetch", FETCH)
    assert first["status"] == "done", first
    assert first["result"]["symbol"] == "EURUSD" and first["result"]["fetched"]
    assert first["result"]["failed"] == []
    again = wired.run("data_fetch", FETCH)
    assert again["result"]["fetched"] == [] and again["result"]["skipped"] == 2


def test_a_data_fetch_job_over_nothing_fails_with_the_reason(wired: Wired) -> None:
    job = wired.run("data_fetch", {**FETCH, "start": "2024-06-01", "end": "2024-06-02"})
    assert job["status"] == "failed" and "nothing to fetch" in job["error"]


def test_a_validate_job_reports_each_file(wired: Wired) -> None:
    (wired.strategies / "inbox" / "bad.yaml").write_text("name: bad\n")
    job = wired.run("strategy_validate", {})
    assert job["status"] == "done", (job["error"], job["log"])
    result = job["result"]
    files = {f["path"]: f for f in result["files"]}
    assert result["valid"] == 5 and result["invalid"] == 1
    assert files["strategies/baselines/ema_crossover.yaml"]["ok"] is True
    assert files["strategies/baselines/ema_crossover.yaml"]["name"] == "ema_crossover"
    assert files["strategies/inbox/bad.yaml"]["ok"] is False
    assert files["strategies/inbox/bad.yaml"]["errors"]
    one = wired.run("strategy_validate", {"paths": ["strategies/baselines/ema_crossover.yaml"]})
    assert [f["path"] for f in one["result"]["files"]] == [
        "strategies/baselines/ema_crossover.yaml"
    ]


def test_a_validate_job_says_when_the_consistency_checks_had_no_bars_to_run_on(
    wired: Wired,
) -> None:
    job = wired.run("strategy_validate", {"paths": ["strategies/baselines/ema_crossover.yaml"]})
    (file,) = job["result"]["files"]
    assert [(c["name"], c["status"]) for c in file["checks"]] == [
        ("lookahead", "skipped"),
        ("warmup", "skipped"),
    ]
    assert "Market data" in file["checks"][0]["summary"]
    assert file["ok"] is True  # not run is not failed


def test_a_validate_job_runs_the_lookahead_and_warmup_checks_on_stored_bars(
    wired: Wired,
) -> None:
    ParquetBarStore(wired.strategies.parent / "data").write(
        "EURUSD", Timeframe.H4, random_walk_bars(3000, seed=3, volatility=0.0010, freq="4h")
    )
    job = wired.run("strategy_validate", {"paths": ["strategies/baselines/ema_crossover.yaml"]})
    assert job["status"] == "done", (job["error"], job["log"])
    (file,) = job["result"]["files"]
    assert [c["name"] for c in file["checks"]] == ["lookahead", "warmup"]
    assert file["checks"][0]["status"] == "pass"
    assert file["checks"][1]["status"] in ("pass", "warn")
    assert "EURUSD H4" in file["checked_on"]
    assert file["ok"] is True


def test_a_replay_job_makes_a_run_the_dashboard_can_open(wired: Wired) -> None:
    wired.run("data_fetch", FETCH)
    job = wired.run(
        "replay",
        {
            "spec": "strategies/baselines/london_breakout.yaml",
            "start": "2024-01-08",
            "end": "2024-01-09",
            "balance": 5000,
        },
    )
    assert job["status"] == "done", (job["error"], job["log"])
    result = job["result"]
    assert result["kind"] == "replay" and result["run_id"] == "replay:replay-london_breakout-EURUSD"
    assert result["strategy"] == "london_breakout" and result["bars"] > 0
    assert result["currency"] == "USD" and float(result["final_balance"]) > 0
    assert job["progress"] == 1.0 and job["log"]
    run_ids = [r["id"] for r in wired.client.get("/api/runs").json()]
    assert result["run_id"] in run_ids
    assert wired.client.get("/api/overview", params={"run": result["run_id"]}).status_code == 200


def test_a_replay_without_stored_data_fails_and_leaves_nothing(wired: Wired) -> None:
    job = wired.run(
        "replay",
        {
            "spec": "strategies/baselines/london_breakout.yaml",
            "start": "2024-01-08",
            "end": "2024-01-09",
        },
    )
    assert job["status"] == "failed" and "Market data → Update" in job["error"]
    assert "desk " not in job["error"]
    runs = wired.client.get("/api/runs").json()
    assert not any(r["id"].startswith("replay:replay-london") for r in runs)


def test_a_backtest_job_writes_reports_and_returns_the_metrics(wired: Wired) -> None:
    wired.run("data_fetch", FETCH)
    job = wired.run(
        "backtest",
        {
            "spec": "strategies/baselines/london_breakout.yaml",
            "start": "2024-01-08",
            "end": "2024-01-09",
        },
    )
    assert job["status"] == "done", (job["error"], job["log"])
    (run,) = job["result"]["runs"]
    assert run["strategy"] == "london_breakout" and run["pair"] == "EURUSD"
    assert run["metrics"]["trades"] >= 0 and "net_pnl" in run["metrics"]
    assert Path(run["report_markdown"]).is_file() and Path(run["report_json"]).is_file()
    assert Path(run["report_json"]).parent == wired.reports


def test_a_backtest_job_records_a_trial(wired: Wired, runtime: Runtime) -> None:
    wired.run("data_fetch", FETCH)
    params = {
        "spec": "strategies/baselines/london_breakout.yaml",
        "start": "2024-01-08",
        "end": "2024-01-09",
    }
    job = wired.run("backtest", params)
    assert job["status"] == "done", (job["error"], job["log"])
    lines = (runtime.root / "research_trials.jsonl").read_text().splitlines()
    assert len(lines) == 1
    trial = json.loads(lines[0])
    assert trial["strategy"] == "london_breakout" and trial["symbol"] == "EURUSD"
    assert trial["kind"] == "backtest" and trial["data_hash"]


def test_a_backtest_without_data_fails_with_the_problem(wired: Wired) -> None:
    job = wired.run("backtest", {"spec": "strategies/baselines/london_breakout.yaml"})
    assert job["status"] == "failed" and job["result"]["runs"] == []
    assert job["result"]["problems"] and job["error"]
