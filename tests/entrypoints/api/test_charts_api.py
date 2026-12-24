"""Tests for GET /api/charts/bars."""

from pathlib import Path

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from desk.entrypoints.api.app import AppConfig, create_app
from desk.market_data.domain.bar import Timeframe
from desk.market_data.infrastructure.parquet_store import ParquetBarStore


def _make_client(tmp_path: Path, *, with_bars: bool = True) -> TestClient:
    data_root = tmp_path / "data"
    store = ParquetBarStore(data_root)
    if with_bars:
        idx = pd.date_range("2026-01-01", periods=260, freq="h", tz="UTC", name="time")
        base = 1.10 + np.cumsum(np.sin(np.linspace(0, 10, 260)) * 0.0005)
        frame = pd.DataFrame(
            {
                "bid_open": base,
                "bid_high": base + 0.0008,
                "bid_low": base - 0.0008,
                "bid_close": base + 0.0002,
                "ask_open": base + 0.0001,
                "ask_high": base + 0.0009,
                "ask_low": base - 0.0007,
                "ask_close": base + 0.0003,
                "volume": np.full(260, 100),
            },
            index=idx,
        )
        store.write("EURUSD", Timeframe.H1, frame)

    strategies_root = Path(__file__).resolve().parents[3] / "strategies"
    app = create_app(
        AppConfig(
            runtime_dir=tmp_path / "runtime",
            data_root=data_root,
            strategies_root=strategies_root,
            frontend_dir=None,
        )
    )
    return TestClient(app, base_url="http://127.0.0.1:8765")


def test_charts_bars_returns_empty_with_friendly_warning_when_no_data(tmp_path: Path) -> None:
    client = _make_client(tmp_path, with_bars=False)
    res = client.get("/api/charts/bars?symbol=EURUSD&timeframe=H1")
    assert res.status_code == 200
    body = res.json()
    assert body["bars"] == []
    assert body["overlays"] == []
    assert any("Market data" in w for w in body["warnings"])
    assert len(body["available_strategies"]) >= 5


def test_charts_bars_returns_candles_and_strategy_overlays(tmp_path: Path) -> None:
    client = _make_client(tmp_path, with_bars=True)
    res = client.get(
        "/api/charts/bars?symbol=EURUSD&timeframe=H1&limit=100&strategy=bollinger_reversion"
    )
    assert res.status_code == 200
    body = res.json()
    assert body["symbol"] == "EURUSD"
    assert body["precision"] == 5
    assert body["strategy"] == "bollinger_reversion"
    assert len(body["bars"]) == 100
    assert isinstance(body["markers"], list)
    ids = {o["id"] for o in body["overlays"]}
    assert {"bb_upper_20", "bb_mid_20", "bb_lower_20"}.issubset(ids)
