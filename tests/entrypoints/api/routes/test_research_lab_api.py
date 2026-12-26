"""Tests for GET /api/research/stress."""

from pathlib import Path

from fastapi.testclient import TestClient

from desk.entrypoints.api.app import AppConfig, create_app
from desk.market_data.domain.bar import Timeframe
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from tests.bar_fixtures import random_walk_bars


def _make_client(tmp_path: Path) -> tuple[TestClient, ParquetBarStore]:
    data_root = tmp_path / "data"
    store = ParquetBarStore(data_root)
    app = create_app(
        AppConfig(
            runtime_dir=tmp_path / "runtime",
            data_root=data_root,
            frontend_dir=None,
        )
    )
    return TestClient(app, base_url="http://127.0.0.1:8765"), store


def test_research_stress_warns_when_no_bars_stored(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    resp = client.get("/api/research/stress?symbol=EURUSD&strategy=london_breakout")
    assert resp.status_code == 200
    body = resp.json()
    assert body["bars_used"] == 0
    assert body["scenarios"] == []
    assert body["monte_carlo"] is None
    assert body["warnings"]
    assert "Market data" in body["warnings"][0]
    assert "EURUSD" in body["available_pairs"]
    assert any(s["name"] == "london_breakout" for s in body["available_strategies"])


def test_research_stress_returns_scenarios_and_monte_carlo(tmp_path: Path) -> None:
    client, store = _make_client(tmp_path)
    bars = random_walk_bars(400, seed=7, volatility=0.0008, freq="15min")
    store.write("EURUSD", Timeframe.M15, bars)

    resp = client.get("/api/research/stress?symbol=EURUSD&strategy=london_breakout&limit=400")
    assert resp.status_code == 200
    body = resp.json()
    assert body["symbol"] == "EURUSD"
    assert body["strategy"] == "london_breakout"
    assert body["timeframe"] == "M15"
    assert body["bars_used"] == 400
    assert len(body["scenarios"]) == 3
    names = [s["name"] for s in body["scenarios"]]
    assert names == ["baseline", "elevated_costs", "news_rollover_shock"]
    mc = body["monte_carlo"]
    assert mc is not None
    assert (
        mc["median_max_drawdown_pct"] <= mc["p95_max_drawdown_pct"] <= mc["worst_max_drawdown_pct"]
    )
    regimes = body["regimes"]
    assert len(regimes) == 8
    assert {r["dimension"] for r in regimes} == {"trend", "volatility", "session"}


def test_research_stress_handles_unknown_pair_and_strategy(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    bad_pair = client.get("/api/research/stress?symbol=NOPE&strategy=london_breakout").json()
    assert bad_pair["scenarios"] == []
    assert bad_pair["warnings"]

    bad_strat = client.get("/api/research/stress?symbol=EURUSD&strategy=missing_strat").json()
    assert bad_strat["scenarios"] == []
    assert bad_strat["warnings"]
