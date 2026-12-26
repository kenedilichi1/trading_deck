"""Tests for high-impact news blackout markers on GET /api/charts/bars."""

import logging
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from desk.entrypoints.api.app import AppConfig, create_app
from desk.entrypoints.api.routes.charts import _build_news_markers
from desk.intelligence.domain.calendar import CalendarEvent
from desk.intelligence.infrastructure.sqlite_store import SqliteIntelligenceStore
from desk.market_data.domain.bar import Timeframe
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.shared.infrastructure.database import connect, migrate
from tests.bar_fixtures import random_walk_bars


def test_charts_api_includes_high_impact_news_markers_for_pair(tmp_path: Path) -> None:
    runtime_dir = tmp_path / "runtime"
    data_root = tmp_path / "data"
    runtime_dir.mkdir(parents=True, exist_ok=True)
    store = ParquetBarStore(data_root)
    bars = random_walk_bars(100, seed=5, volatility=0.0008, freq="1h")
    store.write("EURUSD", Timeframe.H1, bars)

    mid_ts = bars.index[50].to_pydatetime().astimezone(UTC)
    conn = connect(runtime_dir / "desk.db")
    try:
        migrate(conn)
        intel = SqliteIntelligenceStore(conn)
        intel.save_calendar_events(
            [
                CalendarEvent(
                    event_id="ev-usd-cpi",
                    source="manual",
                    currency="USD",
                    title="CPI Release",
                    impact="high",
                    scheduled_at=mid_ts,
                ),
                CalendarEvent(
                    event_id="ev-jpy-low",
                    source="manual",
                    currency="JPY",
                    title="Ignored Other Currency",
                    impact="high",
                    scheduled_at=datetime(2026, 1, 1, 12, 0, tzinfo=UTC),
                ),
            ]
        )
    finally:
        conn.close()

    app = create_app(AppConfig(runtime_dir=runtime_dir, data_root=data_root, frontend_dir=None))
    client = TestClient(app, base_url="http://127.0.0.1:8765")

    resp = client.get("/api/charts/bars?symbol=EURUSD&timeframe=H1&limit=100")
    assert resp.status_code == 200
    markers = resp.json()["markers"]
    assert any("NEWS USD: CPI Release" in m["text"] for m in markers)
    assert not any("JPY" in m["text"] for m in markers)


def test_an_unreadable_intelligence_db_gives_no_markers_and_a_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    broken = tmp_path / "desk.db"
    broken.write_bytes(b"this is not a sqlite database" * 50)
    index = pd.date_range("2026-01-05", periods=10, freq="h", tz="UTC")
    with caplog.at_level(logging.WARNING):
        markers = _build_news_markers(intelligence_db=broken, symbol="EURUSD", visible_index=index)
    assert markers == ()
    assert any("news markers" in r.getMessage() for r in caplog.records)
