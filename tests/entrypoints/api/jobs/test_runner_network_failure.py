"""A run step that cannot reach Gate.io fails with a network kind; other failures don't."""

from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from desk.market_data.infrastructure.gateio_public import GateMarketDataError, GatePublicMarketData
from tests.entrypoints.api.jobs.test_runner_strategy_pause import _rules_http, spot_client  # noqa: F401
from tests.entrypoints.api.routes.test_crypto import (
    _make_client,
    _spot_policy,
    _wait_job,
    _write_spot_breakout_spec,
)

SPOT = {
    "spec": "spot_test_breakout.yaml",
    "symbol": "BTCUSDT_SPOT",
    "execution_mode": "spot_paper",
    "bars_source": "live",
}


def live_step(tmp_path: Path, http_get: Any) -> dict[str, Any]:
    root = tmp_path / "strategies"
    _write_spot_breakout_spec(root, atr_multiple=1.0)
    client: TestClient = _make_client(
        tmp_path,
        strategies_root=root,
        crypto_policy_loader=lambda: _spot_policy(),
        env_path=tmp_path / "missing.env",
        gateio_factory=lambda: GatePublicMarketData(http_get=http_get),
    )
    assert (
        client.post("/api/crypto/paper/reset", json={"start_equity_usdt": "50"}).status_code == 200
    )
    r = client.post("/api/crypto/run-step", json=SPOT)
    assert r.status_code == 200
    job: dict[str, Any] = _wait_job(client, r.json()["id"])
    return job


@pytest.mark.parametrize(
    "error",
    [
        "dns",
        "timeout",
        "peer_closed",
    ],
)
def test_an_unreachable_exchange_is_a_network_failure(tmp_path: Path, error: str) -> None:
    from desk.market_data.infrastructure.gateio_public import GateNetworkError

    def offline(url: str, params: dict[str, str | int]) -> Any:
        raise GateNetworkError(f"Gate.io request failed for {url}: {error}")

    job = live_step(tmp_path, offline)
    assert job["status"] == "failed" and job["failure_kind"] == "network"
    assert "Live Gate.io bars unavailable" in job["error"]


def test_a_raw_transport_error_from_the_market_data_client_is_a_network_failure(
    tmp_path: Path,
) -> None:
    def offline(url: str, params: dict[str, str | int]) -> Any:
        raise httpx.ConnectError("nodename nor servname provided, or not known")

    job = live_step(tmp_path, offline)
    assert job["status"] == "failed" and job["failure_kind"] == "network"


def test_a_malformed_payload_is_an_ordinary_failure(tmp_path: Path) -> None:
    def garbage(url: str, params: dict[str, str | int]) -> Any:
        raise GateMarketDataError("payload must be a JSON list")

    job = live_step(tmp_path, garbage)
    assert job["status"] == "failed" and job["failure_kind"] == "error"
