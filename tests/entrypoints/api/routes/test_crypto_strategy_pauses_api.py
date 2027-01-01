"""/api/crypto/strategies/pauses and the owner-only resume, plus the scorecard's pause status."""

import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient

from desk.operations.domain.crypto_autopilot import AutopilotDesk
from desk.operations.domain.strategy_pause import paused_entry
from desk.operations.infrastructure.strategy_pause_store import JsonStrategyPauseStore
from desk.trading.infrastructure.spot_paper_broker import SpotPaperBroker
from tests.entrypoints.api.routes.test_crypto import (
    NOW,
    _make_client,
    _spot_policy,
)

STRAT = "spot_pullback_zone_1h"
GOOD = {"confirm": "RESUME", "reason": "reviewed the losing trades, the feed was bad"}


def store(tmp_path: Path) -> JsonStrategyPauseStore:
    return JsonStrategyPauseStore(tmp_path / "runtime" / "crypto_strategy_pauses.json")


def pause(tmp_path: Path, desk: AutopilotDesk = "spot_paper", strategy: str = STRAT) -> None:
    store(tmp_path).save(
        paused_entry(None, desk=desk, strategy=strategy, reason="drawdown 10.20R", now=NOW)
    )


def client_for(tmp_path: Path, **kwargs: object) -> TestClient:
    return _make_client(tmp_path, crypto_policy_loader=lambda: _spot_policy(), **kwargs)  # type: ignore[arg-type]


def stop_out_one_trade(tmp_path: Path) -> None:
    broker = SpotPaperBroker(tmp_path / "runtime" / "spot_paper_state.json")
    broker.open_long(
        symbol="BTCUSDT_SPOT",
        strategy=STRAT,
        qty=Decimal("0.0002"),
        price=Decimal("60000"),
        stop_loss=Decimal("59000"),
        take_profit=Decimal("63000"),
        now=NOW - timedelta(hours=6),
    )
    broker.mark_to_market(
        {"BTCUSDT_SPOT": Decimal("58900")}, now=NOW - timedelta(hours=1), fee_rate=Decimal("0.002")
    )


def test_pauses_lists_state_numbers_and_thresholds(tmp_path: Path) -> None:
    stop_out_one_trade(tmp_path)
    pause(tmp_path)
    body = client_for(tmp_path).get("/api/crypto/strategies/pauses").json()
    assert body["max_drawdown_r"] == 10.0 and body["min_trades_for_expectancy"] == 40
    (row,) = [r for r in body["rows"] if r["desk"] == "spot_paper" and r["strategy"] == STRAT]
    assert row["paused"] is True and row["reason"] == "drawdown 10.20R"
    assert row["paused_at"] is not None and row["resumed_at"] is None
    assert row["evaluated"] is True and row["trades_since_resume"] == 1
    assert row["cumulative_r"] < 0 and row["drawdown_r"] > 0
    assert row["expectancy_r"] == row["cumulative_r"]


def test_pauses_reports_the_policy_thresholds(tmp_path: Path) -> None:
    from desk.risk.domain.crypto_policy import CryptoAutoPause

    policy = _spot_policy().model_copy(
        update={
            "auto_pause": CryptoAutoPause(max_drawdown_r=Decimal("6"), min_trades_for_expectancy=25)
        }
    )
    client = _make_client(tmp_path, crypto_policy_loader=lambda: policy)
    body = client.get("/api/crypto/strategies/pauses").json()
    assert body["max_drawdown_r"] == 6.0 and body["min_trades_for_expectancy"] == 25


def test_reading_pauses_never_writes_state(tmp_path: Path) -> None:
    stop_out_one_trade(tmp_path)
    client_for(tmp_path).get("/api/crypto/strategies/pauses")
    assert not (tmp_path / "runtime" / "crypto_strategy_pauses.json").exists()


def test_resume_clears_the_pause_and_is_audited(tmp_path: Path) -> None:
    pause(tmp_path)
    client = client_for(tmp_path)
    resp = client.post(f"/api/crypto/strategies/spot_paper/{STRAT}/resume", json=GOOD)
    assert resp.status_code == 200, resp.text
    assert resp.json()["paused"] is False
    saved = store(tmp_path).get("spot_paper", STRAT)
    assert saved is not None and saved.paused is False
    assert saved.resumed_at == NOW and saved.since == NOW
    assert saved.resume_reason == GOOD["reason"]
    lines = (tmp_path / "runtime" / "audit.log").read_text().splitlines()
    entry = json.loads(lines[-1])
    assert entry["event"] == "strategy_resumed"
    assert entry["desk"] == "spot_paper" and entry["strategy"] == STRAT
    assert entry["reason"] == GOOD["reason"] and entry["time"]


def test_a_wrong_word_or_empty_reason_is_422_and_changes_nothing(tmp_path: Path) -> None:
    pause(tmp_path)
    client = client_for(tmp_path)
    url = f"/api/crypto/strategies/spot_paper/{STRAT}/resume"
    for body in (
        {"confirm": "resume", "reason": "ok"},
        {"confirm": "RESUME ", "reason": "ok"},
        {"confirm": "", "reason": "ok"},
        {"confirm": "RESUME", "reason": "   "},
        {"confirm": "RESUME"},
        {"reason": "ok"},
    ):
        assert client.post(url, json=body).status_code == 422, body
    assert client.post(url).status_code == 422
    saved = store(tmp_path).get("spot_paper", STRAT)
    assert saved is not None and saved.paused is True
    assert not (tmp_path / "runtime" / "audit.log").exists()


def test_resuming_a_strategy_that_is_not_paused_is_409(tmp_path: Path) -> None:
    client = client_for(tmp_path)
    resp = client.post(f"/api/crypto/strategies/spot_paper/{STRAT}/resume", json=GOOD)
    assert resp.status_code == 409
    pause(tmp_path)
    assert (
        client.post(f"/api/crypto/strategies/spot_paper/{STRAT}/resume", json=GOOD).status_code
        == 200
    )
    assert (
        client.post(f"/api/crypto/strategies/spot_paper/{STRAT}/resume", json=GOOD).status_code
        == 409
    )


def test_an_unknown_desk_is_422(tmp_path: Path) -> None:
    resp = client_for(tmp_path).post(f"/api/crypto/strategies/live/{STRAT}/resume", json=GOOD)
    assert resp.status_code == 422


def test_resume_needs_the_session_when_sign_in_is_on(tmp_path: Path) -> None:
    pause(tmp_path)
    client = client_for(tmp_path, require_sign_in=True, session_token="test-secret-token")
    resp = client.post(f"/api/crypto/strategies/spot_paper/{STRAT}/resume", json=GOOD)
    assert resp.status_code in (401, 403)
    saved = store(tmp_path).get("spot_paper", STRAT)
    assert saved is not None and saved.paused is True


def test_resuming_one_strategy_leaves_the_others_paused(tmp_path: Path) -> None:
    pause(tmp_path)
    pause(tmp_path, "testnet", "crypto_trend_4h")
    client_for(tmp_path).post(f"/api/crypto/strategies/spot_paper/{STRAT}/resume", json=GOOD)
    other = store(tmp_path).get("testnet", "crypto_trend_4h")
    assert other is not None and other.paused is True


def test_the_scorecard_rows_carry_the_pause_status(tmp_path: Path) -> None:
    stop_out_one_trade(tmp_path)
    client = client_for(tmp_path)
    (row,) = client.get("/api/crypto/scorecard").json()["rows"]
    assert row["paused"] is False and row["pause_reason"] is None and row["paused_at"] is None
    pause(tmp_path)
    (row,) = client.get("/api/crypto/scorecard").json()["rows"]
    assert row["paused"] is True and row["pause_reason"] == "drawdown 10.20R"
    assert row["paused_at"] is not None
