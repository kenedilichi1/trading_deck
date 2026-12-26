"""Tests for GET /api/day-review."""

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
        base = 1.10 + np.cumsum(np.sin(np.linspace(0, 12, 260)) * 0.0006)
        frame = pd.DataFrame(
            {
                "bid_open": base,
                "bid_high": base + 0.0009,
                "bid_low": base - 0.0009,
                "bid_close": base + 0.0002,
                "ask_open": base + 0.0001,
                "ask_high": base + 0.0010,
                "ask_low": base - 0.0008,
                "ask_close": base + 0.0003,
                "volume": np.full(260, 100),
            },
            index=idx,
        )
        store.write("EURUSD", Timeframe.H1, frame)

    strategies_root = Path(__file__).resolve().parents[4] / "strategies"
    app = create_app(
        AppConfig(
            runtime_dir=tmp_path / "runtime",
            data_root=data_root,
            strategies_root=strategies_root,
            frontend_dir=None,
        )
    )
    return TestClient(app, base_url="http://127.0.0.1:8765")


def test_day_review_warns_when_no_data(tmp_path: Path) -> None:
    client = _make_client(tmp_path, with_bars=False)
    res = client.get("/api/day-review?symbol=EURUSD")
    assert res.status_code == 200
    body = res.json()
    assert body["review_date"] is None
    assert body["strategies"] == []
    assert any("Market data" in w for w in body["warnings"])


def test_day_review_evaluates_all_strategies_for_latest_date(tmp_path: Path) -> None:
    client = _make_client(tmp_path, with_bars=True)
    res = client.get("/api/day-review?symbol=EURUSD")
    assert res.status_code == 200
    body = res.json()
    assert body["symbol"] == "EURUSD"
    assert body["review_date"] == "2026-01-11"
    names = {s["name"] for s in body["strategies"]}
    assert "bollinger_reversion" in names
    assert "asian_sweep" in names
    assert "turtle_soup" in names
    assert "consensus" in body
    assert isinstance(body["consensus"]["conflict"], bool)
