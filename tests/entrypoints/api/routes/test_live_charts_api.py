"""GET /api/charts/live: every way it can answer, with the broker feed faked."""

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from desk.entrypoints.api.routes import live_charts
from desk.entrypoints.api.routes.live_charts import live_charts_router
from desk.trading.infrastructure.ctrader.config import CTraderConfigError
from desk.trading.infrastructure.ctrader.market_feed import MarketFeedError, TrendBar
from tests.risk.risk_fixtures import policy


@dataclass(frozen=True)
class _Config:
    account_mode: str = "demo"


def _client(tmp_path: Path) -> TestClient:
    app = FastAPI()
    app.include_router(live_charts_router(policy, tmp_path / ".env", tmp_path))
    return TestClient(app)


@pytest.fixture
def configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(live_charts, "load_ctrader_config", lambda env, account_mode: _Config())


def _bar(minute: int) -> TrendBar:
    return TrendBar(
        time=datetime(2026, 1, 5, 10, minute, tzinfo=UTC),
        open=Decimal("1.10000"),
        high=Decimal("1.10100"),
        low=Decimal("1.09900"),
        close=Decimal("1.10050"),
        volume=7,
    )


def _assert_empty(body: dict[str, Any], warning: str) -> None:
    assert body["bars"] == []
    assert body["overlays"] == []
    assert body["oldest_time"] is None
    assert body["newest_time"] is None
    assert body["source"] == "ctrader"
    assert body["strategy"] is None
    assert "EURUSD" in body["available_pairs"]
    assert len(body["warnings"]) == 1
    assert body["warnings"][0].startswith(warning)


def test_an_unknown_pair_answers_empty_with_a_warning(tmp_path: Path) -> None:
    body = _client(tmp_path).get("/api/charts/live", params={"symbol": "xyzabc"}).json()
    _assert_empty(body, "Unknown pair XYZABC")
    assert body["symbol"] == "XYZABC"
    assert body["precision"] == 5


def test_a_broker_config_error_answers_empty_with_a_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(env: object, account_mode: object) -> None:
        raise CTraderConfigError("CTRADER_ACCOUNT_ID is missing")

    monkeypatch.setattr(live_charts, "load_ctrader_config", refuse)
    body = _client(tmp_path).get("/api/charts/live").json()
    _assert_empty(body, "cTrader not ready: CTRADER_ACCOUNT_ID is missing")


def test_an_unparseable_before_answers_empty_with_a_warning(
    tmp_path: Path, configured: None
) -> None:
    body = _client(tmp_path).get("/api/charts/live", params={"before": "yesterday"}).json()
    _assert_empty(body, "Invalid `before` timestamp: 'yesterday'")


def test_a_feed_failure_answers_empty_with_a_warning(
    tmp_path: Path, configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(**kwargs: object) -> tuple[TrendBar, ...]:
        raise MarketFeedError("timeout")

    monkeypatch.setattr(live_charts, "fetch_trendbars", fail)
    body = _client(tmp_path).get("/api/charts/live").json()
    _assert_empty(body, "Could not fetch live cTrader bars: timeout")


def test_bars_come_back_formatted_with_the_account_mode_as_source(
    tmp_path: Path, configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live_charts, "fetch_trendbars", lambda **kwargs: (_bar(0), _bar(15)))
    body = _client(tmp_path).get("/api/charts/live").json()
    assert body["source"] == "ctrader_demo"
    assert [b["time"] for b in body["bars"]] == ["2026-01-05T10:00:00Z", "2026-01-05T10:15:00Z"]
    assert body["bars"][0]["open"] == "1.10000"
    assert body["oldest_time"] == "2026-01-05T10:00:00Z"
    assert body["newest_time"] == "2026-01-05T10:15:00Z"
    assert body["warnings"] == []


def test_an_unknown_strategy_keeps_the_bars_and_warns(
    tmp_path: Path, configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(live_charts, "fetch_trendbars", lambda **kwargs: (_bar(0),))
    body = _client(tmp_path).get("/api/charts/live", params={"strategy": "nope"}).json()
    assert len(body["bars"]) == 1
    assert body["strategy"] is None
    assert body["warnings"] == ["Strategy 'nope' not found."]
