"""Tests for high-impact news blackout markers on GET /api/charts/bars."""

from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from desk.entrypoints.api.app import AppConfig, create_app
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
