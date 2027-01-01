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
    kwargs.setdefault("env_path", tmp_path / "missing.env")  # no credentials: hermetic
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


def corrupt(tmp_path: Path) -> None:
    path = tmp_path / "runtime" / "crypto_strategy_pauses.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken", encoding="utf-8")


def test_the_pauses_response_says_how_many_active_strategies_it_could_not_judge(
    tmp_path: Path,
) -> None:
    # No testnet credentials in this client, so the testnet trade history is incomplete.
    body = client_for(tmp_path).get("/api/crypto/strategies/pauses").json()
    assert body["unevaluated"] >= 1
    assert "Auto-pause can't judge" in body["attention"]
    assert (
        "keep trading unjudged" in body["attention"]
        or "keeps trading unjudged" in body["attention"]
    )
    assert all(r["evaluated"] is False for r in body["rows"] if r["desk"] == "testnet")


def test_resumable_is_true_only_for_a_paused_row(tmp_path: Path) -> None:
    stop_out_one_trade(tmp_path)
    client = client_for(tmp_path)
    rows = client.get("/api/crypto/strategies/pauses").json()["rows"]
    assert rows and all(r["resumable"] is False for r in rows)
    pause(tmp_path)
    rows = client.get("/api/crypto/strategies/pauses").json()["rows"]
    mine = [r for r in rows if r["strategy"] == STRAT and r["desk"] == "spot_paper"]
    assert mine[0]["paused"] is True and mine[0]["resumable"] is True


def test_an_unreadable_pause_file_marks_every_row_held_and_not_resumable(tmp_path: Path) -> None:
    stop_out_one_trade(tmp_path)
    corrupt(tmp_path)
    body = client_for(tmp_path).get("/api/crypto/strategies/pauses").json()
    assert body["rows"] and all(r["paused"] and not r["resumable"] for r in body["rows"])
    assert all("developer" in r["reason"] for r in body["rows"])
    assert any("Pause records can't be read" in w or "unreadable" in w for w in body["warnings"])


def test_the_scorecard_shows_every_row_paused_when_the_pause_file_is_unreadable(
    tmp_path: Path,
) -> None:
    stop_out_one_trade(tmp_path)
    corrupt(tmp_path)
    body = client_for(tmp_path).get("/api/crypto/scorecard").json()
    assert body["rows"]
    for row in body["rows"]:
        assert row["paused"] is True
        assert row["pause_reason"].startswith("Pause records can't be read")
    assert any("Pause records can't be read" in w for w in body["warnings"])


def test_resume_with_an_unreadable_pause_file_is_503_and_leaves_it_alone(tmp_path: Path) -> None:
    corrupt(tmp_path)
    resp = client_for(tmp_path).post(f"/api/crypto/strategies/spot_paper/{STRAT}/resume", json=GOOD)
    assert resp.status_code == 503
    assert (tmp_path / "runtime" / "crypto_strategy_pauses.json").read_text() == "{broken"
    assert not (tmp_path / "runtime" / "audit.log").exists()


def test_resume_is_503_and_changes_nothing_when_the_audit_log_cannot_be_written(
    tmp_path: Path,
) -> None:
    pause(tmp_path)
    audit = tmp_path / "runtime" / "audit.log"
    audit.mkdir()  # a folder where the log file should be
    resp = client_for(tmp_path).post(f"/api/crypto/strategies/spot_paper/{STRAT}/resume", json=GOOD)
    assert resp.status_code == 503
    assert "audit" in resp.json()["detail"]
    saved = store(tmp_path).get("spot_paper", STRAT)
    assert saved is not None and saved.paused is True


def test_rows_carry_the_data_hold_and_assumed_loss_fields(tmp_path: Path) -> None:
    from desk.operations.domain.strategy_pause import unjudged_entry

    entry = None
    for i in range(6):
        entry, _ = unjudged_entry(
            entry,
            desk="testnet",
            strategy="crypto_trend_4h",
            now=NOW + timedelta(hours=i),
            bar=timedelta(hours=1),
        )
    assert entry is not None
    store(tmp_path).save(entry)
    body = client_for(tmp_path).get("/api/crypto/strategies/pauses").json()
    (held,) = [
        r for r in body["rows"] if r["desk"] == "testnet" and r["strategy"] == "crypto_trend_4h"
    ]
    assert held["data_hold"] is True and held["paused"] is False and held["resumable"] is False
    assert held["failed_checks"] == 6 and held["unjudged_since"] is not None
    assert body["data_holds"] == 1
    assert "on a data hold" in body["attention"]
    plain = [r for r in body["rows"] if r is not held]
    assert plain and all(r["data_hold"] is False and r["failed_checks"] == 0 for r in plain)


def test_assumed_loss_trades_are_reported_per_row(tmp_path: Path) -> None:
    stop_out_one_trade(tmp_path)
    rows = client_for(tmp_path).get("/api/crypto/strategies/pauses").json()["rows"]
    (row,) = [r for r in rows if r["desk"] == "spot_paper" and r["strategy"] == STRAT]
    assert row["assumed_loss_trades"] == 0  # a priced trade assumes nothing
