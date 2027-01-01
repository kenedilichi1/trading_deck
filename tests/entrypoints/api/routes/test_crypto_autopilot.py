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


def ok_http(method: str, url: str, headers: dict[str, str], data: Any) -> Any:
    if url.endswith(("/futures/usdt/positions", "/futures/usdt/price_orders")):
        return []  # no open positions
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
    strategies_root: Path | None = None,
) -> tuple[TestClient, StubRunner]:
    env = tmp_path / ".env"
    env.write_text(
        "GATE_TESTNET_API_KEY=k\nGATE_TESTNET_API_SECRET=s\n" if keys else "# none\n",
        encoding="utf-8",
    )
    runner = StubRunner()
    extra: dict[str, Any] = {} if strategies_root is None else {"strategies_root": strategies_root}
    app = create_app(
        AppConfig(
            **extra,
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


BASE = "/api/crypto/autopilot"
TESTNET_SPECS = ["crypto_trend_4h.yaml", "crypto_range_1h.yaml"]
SPOT_SPECS = [
    "spot_trend_continuation_4h.yaml",
    "spot_pullback_zone_1h.yaml",
    "spot_range_reversion_1h.yaml",
    "spot_momentum_breakout_1h.yaml",
]


def desk_status(client: TestClient, desk: str) -> dict[str, Any]:
    body: dict[str, Any] = client.get(BASE).json()[desk]
    return body


def wait_cycles(client: TestClient, desk: str, n: int = 1) -> dict[str, Any]:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        body = desk_status(client, desk)
        if body["cycles_completed"] >= n:
            return body
        time.sleep(0.01)
    raise AssertionError("no cycle completed")


def stop_both(client: TestClient) -> None:
    for desk in ("testnet", "spot_paper"):
        client.post(f"{BASE}/{desk}/stop")


def test_a_fresh_app_has_both_desks_stopped(tmp_path: Path) -> None:
    client, _ = make(tmp_path)
    body = client.get(BASE).json()
    assert set(body) == {"testnet", "spot_paper"}
    for desk in ("testnet", "spot_paper"):
        assert body[desk]["state"] == "stopped"
        assert body[desk]["cycles_completed"] == 0 and body[desk]["lanes"] == []
        assert body[desk]["config"] == {
            "desk": desk,
            "strategies": [],
            "bar_close_buffer_seconds": 15,
            "max_consecutive_errors": 3,
        }


def test_the_catalogue_lists_each_desks_strategies_with_pairs(tmp_path: Path) -> None:
    client, _ = make(tmp_path)
    body = client.get(f"{BASE}/catalogue").json()
    assert [s["spec"] for s in body["testnet"]] == TESTNET_SPECS
    assert [s["spec"] for s in body["spot_paper"]] == SPOT_SPECS
    trend = body["testnet"][0]
    assert trend == {
        "spec": "crypto_trend_4h.yaml",
        "name": "crypto_trend_4h",
        "timeframe": "H4",
        "pairs": ["BTCUSDT", "ETHUSDT"],
        "error": None,
    }
    pullback = body["spot_paper"][1]
    assert pullback["timeframe"] == "H1"
    assert pullback["pairs"] == ["BTCUSDT_SPOT", "ETHUSDT_SPOT", "SOLUSDT_SPOT"]


def write_specs(root: Path, overrides: dict[str, str]) -> Path:
    """A strategies folder with a valid file for every catalogue entry, except the overrides."""
    crypto = root / "crypto"
    crypto.mkdir(parents=True)
    for spec in (*TESTNET_SPECS, *SPOT_SPECS):
        suffix = "_SPOT" if spec.startswith("spot_") else ""
        body = overrides.get(
            spec, f"name: {spec.removesuffix('.yaml')}\npairs: [BTCUSDT{suffix}]\n"
        )
        (crypto / spec).write_text(body, encoding="utf-8")
    return root


def test_an_unreadable_spec_only_marks_its_own_catalogue_entry(tmp_path: Path) -> None:
    root = write_specs(tmp_path / "strategies", {"crypto_range_1h.yaml": "pairs: [unclosed\n: :"})
    client, _ = make(tmp_path, strategies_root=root)
    response = client.get(f"{BASE}/catalogue")
    assert response.status_code == 200
    body = response.json()
    broken = body["testnet"][1]
    assert broken["spec"] == "crypto_range_1h.yaml" and broken["error"]
    assert broken["pairs"] == [] and broken["timeframe"] == "H1"
    good = body["testnet"][0]
    assert good["error"] is None and good["pairs"] == ["BTCUSDT"]
    assert all(entry["error"] is None for entry in body["spot_paper"])


def test_a_spec_file_that_is_not_a_mapping_is_reported_on_its_entry(tmp_path: Path) -> None:
    root = write_specs(tmp_path / "strategies", {"spot_pullback_zone_1h.yaml": "- a\n- b\n"})
    client, _ = make(tmp_path, strategies_root=root)
    response = client.get(f"{BASE}/catalogue")
    assert response.status_code == 200
    entry = response.json()["spot_paper"][1]
    assert "not a strategy file" in entry["error"]
    assert entry["name"] == "spot_pullback_zone_1h"


def test_a_spec_without_a_name_falls_back_to_its_file_name(tmp_path: Path) -> None:
    root = write_specs(tmp_path / "strategies", {"crypto_trend_4h.yaml": "pairs: [ETHUSDT]\n"})
    client, _ = make(tmp_path, strategies_root=root)
    entry = client.get(f"{BASE}/catalogue").json()["testnet"][0]
    assert entry["name"] == "crypto_trend_4h" and entry["error"] is None
    assert entry["pairs"] == ["ETHUSDT"]


def test_an_unknown_desk_is_refused(tmp_path: Path) -> None:
    client, _ = make(tmp_path)
    assert client.post(f"{BASE}/futures/start", json={}).status_code in (404, 422)
    assert client.post(f"{BASE}/futures/stop").status_code in (404, 422)


def test_start_with_no_strategy_unknown_or_other_desk_is_422(tmp_path: Path) -> None:
    client, _ = make(tmp_path)
    for desk, picked in (
        ("testnet", []),
        ("testnet", ["nope.yaml"]),
        ("testnet", ["spot_pullback_zone_1h.yaml"]),
        ("spot_paper", ["crypto_trend_4h.yaml"]),
        ("spot_paper", ["spot_pullback_zone_1h.yaml", "crypto_range_1h.yaml"]),
    ):
        r = client.post(f"{BASE}/{desk}/start", json={"strategies": picked})
        assert r.status_code == 422, (desk, picked)
        assert desk_status(client, desk)["state"] == "stopped"


def test_start_while_killed_is_409_and_points_to_the_dashboard(tmp_path: Path) -> None:
    client, _ = make(tmp_path)
    flag = tmp_path / "runtime" / "KILL_CRYPTO"
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text("")
    for desk in ("testnet", "spot_paper"):
        r = client.post(f"{BASE}/{desk}/start", json={})
        assert r.status_code == 409
        assert "Safety → Resume" in r.json()["detail"]
        assert desk_status(client, desk)["state"] == "stopped"
    assert flag.exists()


def test_the_global_kill_flag_also_refuses(tmp_path: Path) -> None:
    client, _ = make(tmp_path)
    flag = tmp_path / "runtime" / "KILL"
    flag.parent.mkdir(parents=True, exist_ok=True)
    flag.write_text("")
    assert client.post(f"{BASE}/spot_paper/start", json={}).status_code == 409


def test_a_failed_testnet_preflight_is_422_with_the_check_details(tmp_path: Path) -> None:
    client, runner = make(tmp_path, keys=False)
    r = client.post(f"{BASE}/testnet/start", json={})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert "GATE_TESTNET_API_KEY" in detail and "credentials" in detail
    assert desk_status(client, "testnet")["state"] == "stopped"
    assert runner.run_steps == 0


def test_a_live_crypto_policy_is_refused_on_both_desks(tmp_path: Path) -> None:
    client, _ = make(tmp_path, mode="live")
    for desk in ("testnet", "spot_paper"):
        r = client.post(f"{BASE}/{desk}/start", json={})
        assert r.status_code == 422 and "live" in r.json()["detail"]


def test_an_omitted_or_null_strategy_list_means_all_of_the_desks_strategies(
    tmp_path: Path,
) -> None:
    client, runner = make(tmp_path)
    with client:
        try:
            assert client.post(f"{BASE}/spot_paper/start").status_code == 200
            body = wait_cycles(client, "spot_paper")
            assert body["config"]["strategies"] == SPOT_SPECS and len(body["lanes"]) == 12
            assert client.post(f"{BASE}/spot_paper/stop").json()["state"] == "stopped"
            r = client.post(f"{BASE}/spot_paper/start", json={"strategies": None})
            assert r.status_code == 200 and r.json()["config"]["strategies"] == SPOT_SPECS
        finally:
            stop_both(client)
    assert runner.run_steps >= 12


def test_the_desks_start_and_stop_independently(tmp_path: Path) -> None:
    client, runner = make(tmp_path)
    with client:
        try:
            started = client.post(f"{BASE}/testnet/start", json={})
            assert started.status_code == 200
            assert started.json()["state"] in ("starting", "running")
            body = wait_cycles(client, "testnet")
            assert len(body["lanes"]) == 4  # no SOLUSDT testnet lanes
            assert desk_status(client, "spot_paper")["state"] == "stopped"
            assert client.post(f"{BASE}/testnet/start", json={}).status_code == 409

            assert client.post(f"{BASE}/spot_paper/start", json={}).status_code == 200
            assert len(wait_cycles(client, "spot_paper")["lanes"]) == 12

            stopped = client.post(f"{BASE}/testnet/stop")
            assert stopped.status_code == 200 and stopped.json()["state"] == "stopped"
            assert desk_status(client, "spot_paper")["state"] == "running"
            again = client.post(f"{BASE}/testnet/start", json={"strategies": TESTNET_SPECS[1:]})
            assert again.status_code == 200
            assert wait_cycles(client, "testnet")["config"]["strategies"] == TESTNET_SPECS[1:]
        finally:
            stop_both(client)
    assert runner.run_steps == 16 + 2


def test_app_shutdown_joins_both_worker_threads(tmp_path: Path) -> None:
    client, _ = make(tmp_path)
    with client:
        client.post(f"{BASE}/spot_paper/start", json={})
        client.post(f"{BASE}/testnet/start", json={})
        wait_cycles(client, "spot_paper")
        wait_cycles(client, "testnet")
        autopilots = client.app.state.autopilots  # type: ignore[attr-defined]
        assert all(a.thread_alive for a in autopilots.values())
    assert not any(a.thread_alive for a in autopilots.values())


def test_start_and_stop_need_the_session_when_sign_in_is_on(tmp_path: Path) -> None:
    client, _ = make(tmp_path, require_sign_in=True)
    assert client.post(f"{BASE}/testnet/start", json={}).status_code in (401, 403)
    assert client.post(f"{BASE}/spot_paper/stop").status_code in (401, 403)
    assert client.get(BASE).status_code == 200
    assert client.get(f"{BASE}/catalogue").status_code == 200


def test_the_autopilot_routes_are_in_the_schema(tmp_path: Path) -> None:
    client, _ = make(tmp_path)
    paths = client.get("/openapi.json").json()["paths"]
    assert {
        BASE,
        f"{BASE}/catalogue",
        f"{BASE}/{{desk}}/start",
        f"{BASE}/{{desk}}/stop",
    } <= set(paths)


def test_lanes_follow_the_pairs_in_the_real_strategy_files(tmp_path: Path) -> None:
    client, runner = make(tmp_path)
    try:
        assert client.post(f"{BASE}/testnet/start", json={}).status_code == 200
        assert client.post(f"{BASE}/spot_paper/start", json={}).status_code == 200
        lanes = [
            (s["lane"]["spec"], s["lane"]["symbol"])
            for desk in ("testnet", "spot_paper")
            for s in wait_cycles(client, desk)["lanes"]
        ]
        assert ("crypto_trend_4h.yaml", "SOLUSDT") not in lanes  # the spec lists BTC and ETH
        assert ("crypto_range_1h.yaml", "BTCUSDT") in lanes
        assert ("spot_pullback_zone_1h.yaml", "SOLUSDT_SPOT") in lanes
        assert len(lanes) == 16
        assert runner.run_steps == 16
        for desk in ("testnet", "spot_paper"):
            assert desk_status(client, desk)["consecutive_errors"] == 0
    finally:
        stop_both(client)


def test_testnet_in_paper_mode_is_refused_but_the_spot_desk_starts(tmp_path: Path) -> None:
    client, _ = make(tmp_path, mode="paper")
    refused = client.post(f"{BASE}/testnet/start", json={})
    assert refused.status_code == 422
    assert "Gate.io Testnet desk" in refused.json()["detail"]
    try:
        assert client.post(f"{BASE}/spot_paper/start", json={}).status_code == 200
    finally:
        stop_both(client)
