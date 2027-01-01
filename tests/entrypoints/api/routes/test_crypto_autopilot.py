"""POST/GET /api/crypto/autopilot through the real app, job queue and worker thread."""

import time
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from fastapi.testclient import TestClient

from desk.entrypoints.api.app import AppConfig, create_app
from desk.entrypoints.api.jobs.models import (
    CryptoFetchJob,
    CryptoFetchResult,
    CryptoRunStepJob,
    JobOutcome,
    JobRequest,
)
from desk.entrypoints.runners.progress import Reporter
from desk.risk.domain.crypto_policy import (
    CryptoExposure,
    CryptoKillSwitch,
    CryptoLeverage,
    CryptoLossLimits,
    CryptoPerTrade,
    CryptoRiskPolicy,
)
from desk.trading.infrastructure.gateio_broker import GateBroker
from tests.entrypoints.api.jobs.crypto_autopilot_fixtures import run_step_result
from tests.risk.risk_fixtures import policy

NOW = datetime(2026, 3, 20, 12, 0, 30, tzinfo=UTC)


class StubRunner:
    def __init__(self) -> None:
        self.run_steps = 0

    def check(self, request: JobRequest) -> None:
        return None

    def run(self, request: JobRequest, reporter: Reporter) -> JobOutcome:
        if isinstance(request, CryptoRunStepJob):
            self.run_steps += 1
            return JobOutcome(run_step_result(request), None)
        assert isinstance(request, CryptoFetchJob)
        return JobOutcome(
            CryptoFetchResult(
                kind="crypto_fetch",
                symbol=request.params.symbol,
                timeframe=request.params.timeframe,
                bars_fetched=1,
                funding_fetched=0,
                start=NOW,
                end=NOW,
            ),
            None,
        )


def crypto_policy(mode: Literal["paper", "testnet", "live"] = "testnet") -> CryptoRiskPolicy:
    return CryptoRiskPolicy(
        account_mode=mode,
        allowed_pairs=("BTCUSDT",),
        per_trade=CryptoPerTrade(
            risk_pct=Decimal("0.5"), max_risk_pct=Decimal("1.0"), min_stop_pct=Decimal("0.1")
        ),
        leverage=CryptoLeverage(default_leverage=Decimal("1"), max_leverage=Decimal("2")),
        loss_limits=CryptoLossLimits(
            daily_loss_pct=Decimal("3.0"),
            weekly_loss_pct=Decimal("6.0"),
            max_drawdown_pct=Decimal("15.0"),
        ),
        exposure=CryptoExposure(
            max_open_positions=2,
            max_group_risk_pct=Decimal("1.5"),
            correlated_groups={"g": ("BTCUSDT",)},
        ),
        kill_switch=CryptoKillSwitch(
            flag_file=Path("runtime/KILL_CRYPTO"), global_flag_file=Path("runtime/KILL")
        ),
    )


def ok_http(method: str, url: str, headers: dict[str, str], data: Any) -> dict[str, Any]:
    return {
        "user": 1,
        "currency": "USDT",
        "total": "10000.0",
        "permissions": {"spot": ["SpotTrade"], "wallet": []},
    }


def make(
    tmp_path: Path,
    *,
    mode: Literal["paper", "testnet", "live"] = "testnet",
    keys: bool = True,
    require_sign_in: bool = False,
) -> tuple[TestClient, StubRunner]:
    env = tmp_path / ".env"
    env.write_text(
        "GATE_TESTNET_API_KEY=k\nGATE_TESTNET_API_SECRET=s\n" if keys else "# none\n",
        encoding="utf-8",
    )
    runner = StubRunner()
    app = create_app(
        AppConfig(
            runtime_dir=tmp_path / "runtime",
            data_root=tmp_path / "data",
            policy_loader=lambda: policy(),
            frontend_dir=None,
            clock=lambda: NOW,
            job_runner=runner,
            crypto_policy_loader=lambda: crypto_policy(mode),
            gateio_preflight_factory=lambda creds: GateBroker(
                account_mode="testnet", credentials=creds, http_request=ok_http
            ),
            env_path=env,
            require_sign_in=require_sign_in,
            session_token="tok" if require_sign_in else None,
        )
    )
    return TestClient(app, base_url="http://127.0.0.1:8765"), runner


def wait_cycles(client: TestClient, n: int = 1) -> dict[str, Any]:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        body: dict[str, Any] = client.get("/api/crypto/autopilot").json()
        if body["cycles_completed"] >= n:
            return body
        time.sleep(0.01)
    raise AssertionError("no cycle completed")


def test_a_fresh_app_is_stopped(tmp_path: Path) -> None:
    client, _ = make(tmp_path)
    body = client.get("/api/crypto/autopilot").json()
    assert body["state"] == "stopped"
    assert body["cycles_completed"] == 0 and body["lanes"] == []
    assert body["config"] == {
        "enable_testnet": True,
        "enable_spot_paper": True,
        "bar_close_buffer_seconds": 15,
        "max_consecutive_errors": 3,
    }


def test_start_with_both_toggles_off_is_422(tmp_path: Path) -> None:
    client, _ = make(tmp_path)
    r = client.post(
        "/api/crypto/autopilot/start", json={"enable_testnet": False, "enable_spot_paper": False}
    )
    assert r.status_code == 422
    assert client.get("/api/crypto/autopilot").json()["state"] == "stopped"


def test_start_while_killed_is_409_and_points_to_the_dashboard(tmp_path: Path) -> None:
    client, _ = make(tmp_path)
    flag = tmp_path / "runtime" / "KILL_CRYPTO"
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text("")
    r = client.post("/api/crypto/autopilot/start", json={})
    assert r.status_code == 409
    assert "Safety → Clear kill switch" in r.json()["detail"]
    assert flag.exists()
    assert client.get("/api/crypto/autopilot").json()["state"] == "stopped"


def test_the_global_kill_flag_also_refuses(tmp_path: Path) -> None:
    client, _ = make(tmp_path)
    flag = tmp_path / "runtime" / "KILL"
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text("")
    assert client.post("/api/crypto/autopilot/start", json={}).status_code == 409


def test_a_failed_testnet_preflight_is_422_with_the_check_details(tmp_path: Path) -> None:
    client, runner = make(tmp_path, keys=False)
    r = client.post("/api/crypto/autopilot/start", json={"enable_spot_paper": False})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert "GATE_TESTNET_API_KEY" in detail and "credentials" in detail
    assert client.get("/api/crypto/autopilot").json()["state"] == "stopped"
    assert runner.run_steps == 0


def test_a_live_crypto_policy_is_refused(tmp_path: Path) -> None:
    client, _ = make(tmp_path, mode="live")
    r = client.post("/api/crypto/autopilot/start", json={"enable_testnet": False})
    assert r.status_code == 422 and "live" in r.json()["detail"]


def test_start_runs_cycles_and_a_second_start_is_409_then_stop_and_start_again(
    tmp_path: Path,
) -> None:
    client, runner = make(tmp_path)
    with client:
        started = client.post("/api/crypto/autopilot/start", json={})
        assert started.status_code == 200
        assert started.json()["state"] in ("starting", "running")
        body = wait_cycles(client)
        assert body["state"] == "running" and len(body["lanes"]) == 16  # no SOLUSDT testnet lanes
        assert runner.run_steps == 16
        assert client.post("/api/crypto/autopilot/start", json={}).status_code == 409

        stopped = client.post("/api/crypto/autopilot/stop")
        assert stopped.status_code == 200 and stopped.json()["state"] == "stopped"

        again = client.post("/api/crypto/autopilot/start", json={"enable_testnet": False})
        assert again.status_code == 200
        body = wait_cycles(client)
        assert body["state"] == "running" and len(body["lanes"]) == 12
        assert client.post("/api/crypto/autopilot/stop").json()["state"] == "stopped"


def test_app_shutdown_joins_the_worker_thread(tmp_path: Path) -> None:
    client, _ = make(tmp_path)
    with client:
        client.post("/api/crypto/autopilot/start", json={"enable_testnet": False})
        wait_cycles(client)
        autopilot = client.app.state.autopilot  # type: ignore[attr-defined]
        assert autopilot.thread_alive
    assert not autopilot.thread_alive


def test_start_and_stop_need_the_session_when_sign_in_is_on(tmp_path: Path) -> None:
    client, _ = make(tmp_path, require_sign_in=True)
    assert client.post("/api/crypto/autopilot/start", json={}).status_code in (401, 403)
    assert client.post("/api/crypto/autopilot/stop").status_code in (401, 403)
    assert client.get("/api/crypto/autopilot").status_code == 200


def test_the_autopilot_routes_are_in_the_schema(tmp_path: Path) -> None:
    client, _ = make(tmp_path)
    paths = client.get("/openapi.json").json()["paths"]
    assert {
        "/api/crypto/autopilot",
        "/api/crypto/autopilot/start",
        "/api/crypto/autopilot/stop",
    } <= set(paths)


def test_lanes_follow_the_pairs_in_the_real_strategy_files(tmp_path: Path) -> None:
    client, runner = make(tmp_path)
    try:
        assert client.post("/api/crypto/autopilot/start", json={}).status_code == 200
        body = wait_cycles(client)
        lanes = [(s["lane"]["spec"], s["lane"]["symbol"]) for s in body["lanes"]]
        assert ("crypto_trend_4h.yaml", "SOLUSDT") not in lanes  # the spec lists BTC and ETH
        assert ("crypto_range_1h.yaml", "BTCUSDT") in lanes
        assert ("spot_pullback_zone_1h.yaml", "SOLUSDT_SPOT") in lanes
        assert len(lanes) == 16
        assert runner.run_steps == 16
        assert body["consecutive_errors"] == 0
    finally:
        client.post("/api/crypto/autopilot/stop")


def test_testnet_in_paper_mode_is_refused_but_spot_paper_alone_starts(tmp_path: Path) -> None:
    client, _ = make(tmp_path, mode="paper")
    refused = client.post("/api/crypto/autopilot/start", json={})
    assert refused.status_code == 422
    assert "Run Gate.io Testnet" in refused.json()["detail"]
    try:
        spot = client.post("/api/crypto/autopilot/start", json={"enable_testnet": False})
        assert spot.status_code == 200
    finally:
        client.post("/api/crypto/autopilot/stop")
