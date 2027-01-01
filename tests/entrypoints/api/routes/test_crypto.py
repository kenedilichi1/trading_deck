"""Offline API tests for /api/crypto/*, crypto_fetch job, and split kill switches."""

import json
import math
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from desk.entrypoints.api.app import AppConfig, create_app
from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.funding import FundingRate
from desk.market_data.infrastructure.funding_store import ParquetFundingStore
from desk.market_data.infrastructure.gateio_public import (
    CryptoTick,
    GateCategory,
    GateMarketDataError,
    GatePublicMarketData,
)
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.operations.application.crypto_executor import (
    CryptoDecisionEntry,
    CryptoDecisionOutcome,
)
from desk.operations.infrastructure.crypto_journal import JsonlCryptoDecisionJournal
from desk.risk.domain.crypto_policy import (
    CryptoExposure,
    CryptoKillSwitch,
    CryptoLeverage,
    CryptoLossLimits,
    CryptoPerTrade,
    CryptoRiskPolicy,
)
from desk.risk.infrastructure.crypto_policy_file import (
    CryptoRiskPolicyError,
    load_crypto_risk_policy,
)
from desk.shared.domain.primitives import Side
from desk.trading.infrastructure.gateio_broker import (
    GateBroker,
    GateBrokerError,
    GateCredentials,
)
from tests.risk.risk_fixtures import policy

NOW = datetime(2026, 3, 20, 12, 0, tzinfo=UTC)


def _make_fake_gateio(calls: list[tuple[str, dict[str, str | int]]]) -> GatePublicMarketData:
    def fake_get(url: str, params: dict[str, str | int]) -> Any:
        calls.append((url, dict(params)))
        if url.endswith("/futures/usdt/candlesticks"):
            start_s = int(params.get("from", 0))
            end_s = int(params.get("to", 0))
            bar1_t = NOW - timedelta(hours=8)
            bar2_t = NOW - timedelta(hours=4)
            rows = []
            for dt, price in ((bar1_t, "70000"), (bar2_t, "70500")):
                ts = int(dt.timestamp())
                if start_s <= ts <= end_s:
                    rows.append(
                        {
                            "t": ts,
                            "v": 12,
                            "o": price,
                            "h": "71000",
                            "l": "69500",
                            "c": price,
                        }
                    )
            return rows

        if url.endswith("/spot/candlesticks"):
            start_s = int(params.get("from", 0))
            end_s = int(params.get("to", 0))
            bar2_t = NOW - timedelta(hours=4)
            ts = int(bar2_t.timestamp())
            if start_s <= ts <= end_s:
                return [[str(ts), "881250", "70500", "71000", "69500", "70500", "12.5", "true"]]
            return []

        if url.endswith("/futures/usdt/funding_rate"):
            start_s = int(params.get("from", 0))
            end_s = int(params.get("to", 0))
            f1_t = NOW - timedelta(hours=16)
            f2_t = NOW - timedelta(hours=8)
            items = []
            for dt, rate in ((f2_t, "0.00015"), (f1_t, "0.00010")):
                ts = int(dt.timestamp())
                if start_s <= ts <= end_s:
                    items.append({"t": ts, "r": rate})
            return items

        raise AssertionError(f"unexpected URL {url}")

    return GatePublicMarketData(http_get=fake_get)


def _make_client(
    tmp_path: Path,
    *,
    strategies_root: Path | None = None,
    gateio_factory: Any = None,
    crypto_stream_factory: Any = None,
    crypto_policy_loader: Any = None,
    gateio_preflight_factory: Any = None,
    env_path: Path | None = None,
    require_sign_in: bool = False,
    session_token: str | None = None,
    clock: Any = None,
    alert_sink: Any = None,
) -> TestClient:
    kwargs: dict[str, Any] = {
        "runtime_dir": tmp_path / "runtime",
        "data_root": tmp_path / "data",
        "policy_loader": lambda: policy(),
        "frontend_dir": None,
        "clock": clock or (lambda: NOW),
        "require_sign_in": require_sign_in,
        "session_token": session_token,
        "gateio_factory": gateio_factory,
    }
    if crypto_stream_factory is not None:
        kwargs["crypto_stream_factory"] = crypto_stream_factory
    if strategies_root is not None:
        kwargs["strategies_root"] = strategies_root
    if crypto_policy_loader is not None:
        kwargs["crypto_policy_loader"] = crypto_policy_loader
    if gateio_preflight_factory is not None:
        kwargs["gateio_preflight_factory"] = gateio_preflight_factory
    if env_path is not None:
        kwargs["env_path"] = env_path
    if alert_sink is not None:
        kwargs["alert_sink"] = alert_sink
    app = create_app(AppConfig(**kwargs))
    return TestClient(app, base_url="http://127.0.0.1:8765")


def _wait_job(client: TestClient, job_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 5.0
    job: dict[str, Any] = client.get(f"/api/jobs/{job_id}").json()
    while job["status"] in ("queued", "running") and time.monotonic() < deadline:
        time.sleep(0.02)
        job = client.get(f"/api/jobs/{job_id}").json()
    return job


# --- GET /api/crypto/status ----------------------------------------------------------------


def test_crypto_status_empty_store_and_discovers_repo_strategies(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    resp = client.get("/api/crypto/status")
    assert resp.status_code == 200
    body = resp.json()

    assert body["mode"] == "testnet"
    assert body["policy"] is not None
    assert body["policy"]["account_mode"] == "testnet"
    assert body["policy_error"] is None
    assert body["kill_switch"] == {"engaged": False, "reason": None}
    assert body["global_kill_switch"] == {"engaged": False, "reason": None}
    assert body["effective_killed"] is False

    by_sym = {inst["symbol"]: inst for inst in body["instruments"]}
    assert set(by_sym) == {
        "BTCUSDT",
        "ETHUSDT",
        "SOLUSDT",
        "BTCUSDT_SPOT",
        "ETHUSDT_SPOT",
        "SOLUSDT_SPOT",
    }
    btc = by_sym["BTCUSDT"]
    assert btc["base"] == "BTC"
    assert btc["quote"] == "USDT"
    assert btc["market_kind"] == "crypto_perp"
    assert btc["min_qty"] == "0.0001"
    assert btc["qty_step"] == "0.0001"
    assert btc["funding_interval_hours"] == 8
    assert btc["latest_funding_rate_pct"] is None
    assert btc["latest_annualized_pct"] is None
    assert btc["latest_funding_time"] is None
    assert btc["funding_count"] == 0

    strat_by_name = {s["name"]: s for s in body["strategies"]}
    assert {"crypto_trend_4h", "crypto_range_1h"} <= set(strat_by_name)
    for name in ("crypto_trend_4h", "crypto_range_1h"):
        s = strat_by_name[name]
        assert s["ok"] is True
        assert s["errors"] == []
        assert s["pairs"] == ["BTCUSDT", "ETHUSDT"]
        assert s["tunable_count"] == 3
        assert s["source"]


def test_crypto_status_populated_funding_and_broken_strategy_fails_gracefully(
    tmp_path: Path,
) -> None:
    store = ParquetFundingStore(tmp_path / "data")
    t1 = NOW - timedelta(hours=16)
    t2 = NOW - timedelta(hours=8)
    store.write(
        "BTCUSDT",
        [
            FundingRate(symbol="BTCUSDT", funding_time=t1, rate=Decimal("0.0001")),
            FundingRate(symbol="BTCUSDT", funding_time=t2, rate=Decimal("0.0002")),
        ],
    )

    strat_root = tmp_path / "strategies"
    crypto_dir = strat_root / "crypto"
    crypto_dir.mkdir(parents=True)
    (crypto_dir / "broken.yaml").write_text("::: not valid yaml :::\n", encoding="utf-8")

    client = _make_client(tmp_path, strategies_root=strat_root)
    resp = client.get("/api/crypto/status")
    assert resp.status_code == 200
    body = resp.json()

    btc = next(i for i in body["instruments"] if i["symbol"] == "BTCUSDT")
    assert btc["funding_count"] == 2
    assert abs(btc["latest_funding_rate_pct"] - 0.02) < 1e-9
    assert abs(btc["latest_annualized_pct"] - 21.9) < 1e-9
    assert btc["latest_funding_time"] == t2.isoformat().replace("+00:00", "Z")

    assert len(body["strategies"]) == 1
    broken = body["strategies"][0]
    assert broken["ok"] is False
    assert broken["errors"]
    assert broken["name"] == "broken"


# --- GET /api/crypto/funding ---------------------------------------------------------------


def test_crypto_funding_ordering_limit_summary_and_validation(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # FX / unknown symbol rejected with 422
    bad = client.get("/api/crypto/funding?symbol=EURUSD")
    assert bad.status_code == 422

    # Empty store returns empty summary
    empty = client.get("/api/crypto/funding?symbol=BTCUSDT")
    assert empty.status_code == 200
    assert empty.json() == {
        "symbol": "BTCUSDT",
        "count": 0,
        "latest_rate_pct": None,
        "latest_annualized_pct": None,
        "avg_annualized_pct": None,
        "items": [],
    }

    store = ParquetFundingStore(tmp_path / "data")
    t1 = NOW - timedelta(hours=24)
    t2 = NOW - timedelta(hours=16)
    t3 = NOW - timedelta(hours=8)
    store.write(
        "BTCUSDT",
        [
            FundingRate(symbol="BTCUSDT", funding_time=t1, rate=Decimal("0.0001")),
            FundingRate(symbol="BTCUSDT", funding_time=t2, rate=Decimal("0.0002")),
            FundingRate(symbol="BTCUSDT", funding_time=t3, rate=Decimal("0.0003")),
        ],
    )

    resp = client.get("/api/crypto/funding?symbol=BTCUSDT&limit=2")
    assert resp.status_code == 200
    body = resp.json()
    assert body["symbol"] == "BTCUSDT"
    assert body["count"] == 3
    assert abs(body["latest_rate_pct"] - 0.03) < 1e-9
    assert abs(body["latest_annualized_pct"] - 32.85) < 1e-9
    assert abs(body["avg_annualized_pct"] - 21.9) < 1e-9

    items = body["items"]
    assert len(items) == 2
    assert items[0]["rate"] == "0.0003"
    assert items[1]["rate"] == "0.0002"
    assert items[0]["funding_time"] > items[1]["funding_time"]
    assert abs(items[0]["rate_pct"] - 0.03) < 1e-9
    assert abs(items[0]["annualized_pct"] - 32.85) < 1e-9


# --- POST /api/crypto/fetch ----------------------------------------------------------------


def test_crypto_fetch_job_persists_perp_funding_and_handles_spot(tmp_path: Path) -> None:
    calls: list[tuple[str, dict[str, str | int]]] = []
    client = _make_client(tmp_path, gateio_factory=lambda: _make_fake_gateio(calls))

    # Unknown FX symbol rejected
    bad = client.post("/api/crypto/fetch", json={"symbol": "EURUSD"})
    assert bad.status_code == 422

    # Perp fetch: klines + funding persisted
    resp = client.post(
        "/api/crypto/fetch",
        json={"symbol": "BTCUSDT", "timeframe": "H4", "days": 7},
    )
    assert resp.status_code == 200
    job = resp.json()
    assert job["kind"] == "crypto_fetch"

    done = _wait_job(client, job["id"])
    assert done["status"] == "done", done
    result = done["result"]
    assert result["symbol"] == "BTCUSDT"
    assert result["timeframe"] == "H4"
    assert result["bars_fetched"] == 2
    assert result["funding_fetched"] == 2

    # Funding is now readable via GET /api/crypto/funding and bars are persisted in ParquetBarStore
    funding = client.get("/api/crypto/funding?symbol=BTCUSDT").json()
    assert funding["count"] == 2
    assert funding["items"][0]["rate"] == "0.00015"
    stored_perp = ParquetBarStore(tmp_path / "data").read("BTCUSDT", Timeframe.H4)
    assert len(stored_perp) == 2

    # Spot fetch: uses category="spot", persists bars, does not fetch funding
    calls.clear()
    spot_resp = client.post(
        "/api/crypto/fetch",
        json={"symbol": "BTCUSDT_SPOT", "timeframe": "H1", "days": 3},
    )
    assert spot_resp.status_code == 200
    spot_done = _wait_job(client, spot_resp.json()["id"])
    assert spot_done["status"] == "done", spot_done
    assert spot_done["result"]["bars_fetched"] == 1
    assert spot_done["result"]["funding_fetched"] == 0
    stored_spot = ParquetBarStore(tmp_path / "data").read("BTCUSDT_SPOT", Timeframe.H1)
    assert len(stored_spot) == 1
    assert any(
        url.endswith("/spot/candlesticks") and p.get("currency_pair") == "BTC_USDT"
        for url, p in calls
    )
    assert not any(url.endswith("/futures/usdt/funding_rate") for url, _ in calls)


def test_forex_crypto_and_global_kill_switches_strict_three_way_isolation(tmp_path: Path) -> None:
    """KILL_FOREX, KILL_CRYPTO, and global KILL are strictly separate files; clearing Forex or
    Crypto never clears Kill All."""
    client = _make_client(tmp_path)
    runtime = tmp_path / "runtime"

    # Engage Forex ONLY -> does NOT touch KILL or KILL_CRYPTO
    r_fx = client.post("/api/forex/kill-switch", json={"reason": "fx pause"})
    assert r_fx.status_code == 200
    assert r_fx.json()["engaged"] is True
    assert (runtime / "KILL_FOREX").exists()
    assert not (runtime / "KILL_CRYPTO").exists()
    assert not (runtime / "KILL").exists()

    st = client.get("/api/crypto/status").json()
    assert st["forex_kill_switch"]["engaged"] is True
    assert st["kill_switch"]["engaged"] is False
    assert st["global_kill_switch"]["engaged"] is False
    assert st["effective_killed"] is False

    # Engage Kill All -> global KILL is engaged; clearing Forex does NOT clear global KILL
    assert client.post("/api/kill-switch/global", json={"reason": "emergency"}).status_code == 200
    assert (runtime / "KILL").exists()

    r_fx_clear = client.post(
        "/api/forex/kill-switch/clear",
        json={"confirmation": "CLEAR", "reason": "fx ready"},
    )
    assert r_fx_clear.status_code == 200
    assert r_fx_clear.json()["engaged"] is False
    assert not (runtime / "KILL_FOREX").exists()
    assert (runtime / "KILL").exists()  # Kill All MUST remain engaged!

    st2 = client.get("/api/crypto/status").json()
    assert st2["forex_kill_switch"]["engaged"] is False
    assert st2["global_kill_switch"]["engaged"] is True
    assert st2["effective_killed"] is True


# --- Split kill switches -------------------------------------------------------------------


def test_split_kill_switches_isolation_validation_and_audit(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    runtime = tmp_path / "runtime"
    audit_log = runtime / "audit.log"

    # 1. Engage crypto kill switch ONLY (no desk.db exists)
    r_eng = client.post("/api/crypto/kill-switch", json={"reason": "funding spike"})
    assert r_eng.status_code == 200
    assert r_eng.json()["engaged"] is True
    assert (runtime / "KILL_CRYPTO").exists()
    assert not (runtime / "KILL").exists()

    status = client.get("/api/crypto/status").json()
    assert status["kill_switch"]["engaged"] is True
    assert status["global_kill_switch"]["engaged"] is False
    assert status["effective_killed"] is True

    # Idempotent re-engage
    r_eng2 = client.post("/api/crypto/kill-switch", json={"reason": "second call"})
    assert r_eng2.status_code == 200
    assert "funding spike" in (r_eng2.json()["reason"] or "")

    # 2. Clear crypto kill switch: rejects bad confirmation / empty reason
    assert (
        client.post(
            "/api/crypto/kill-switch/clear",
            json={"confirmation": "clear", "reason": "ok"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/crypto/kill-switch/clear",
            json={"confirmation": "CLEAR", "reason": "   "},
        ).status_code
        == 422
    )

    r_clr = client.post(
        "/api/crypto/kill-switch/clear",
        json={"confirmation": "CLEAR", "reason": "funding normalized"},
    )
    assert r_clr.status_code == 200
    assert r_clr.json() == {"engaged": False, "reason": None}
    assert not (runtime / "KILL_CRYPTO").exists()

    # 3. Engage global kill switch (works with no desk.db!)
    assert not (runtime / "desk.db").exists()
    r_glob = client.post("/api/kill-switch/global", json={"reason": "emergency halt"})
    assert r_glob.status_code == 200
    assert r_glob.json()["engaged"] is True
    assert (runtime / "KILL").exists()

    status2 = client.get("/api/crypto/status").json()
    assert status2["global_kill_switch"]["engaged"] is True
    assert status2["kill_switch"]["engaged"] is False
    assert status2["effective_killed"] is True

    # 4. Engage crypto switch too, then clear crypto switch -> effective_killed stays True!
    assert client.post("/api/crypto/kill-switch").status_code == 200
    assert (
        client.post(
            "/api/crypto/kill-switch/clear",
            json={"confirmation": "CLEAR", "reason": "crypto ready"},
        ).status_code
        == 200
    )
    assert not (runtime / "KILL_CRYPTO").exists()
    assert (runtime / "KILL").exists()
    status3 = client.get("/api/crypto/status").json()
    assert status3["kill_switch"]["engaged"] is False
    assert status3["global_kill_switch"]["engaged"] is True
    assert status3["effective_killed"] is True

    # 5. Clear global kill switch: validation + audit
    assert (
        client.post(
            "/api/kill-switch/global/clear",
            json={"confirmation": "NOPE", "reason": "ok"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/kill-switch/global/clear",
            json={"confirmation": "CLEAR", "reason": ""},
        ).status_code
        == 422
    )
    r_gclr = client.post(
        "/api/kill-switch/global/clear",
        json={"confirmation": "CLEAR", "reason": "all clear"},
    )
    assert r_gclr.status_code == 200
    assert r_gclr.json() == {"engaged": False, "reason": None}
    assert not (runtime / "KILL").exists()

    status4 = client.get("/api/crypto/status").json()
    assert status4["effective_killed"] is False

    # Verify audit log events
    events = [json.loads(line)["event"] for line in audit_log.read_text().splitlines()]
    assert events == [
        "crypto_kill_switch_engaged",
        "crypto_kill_switch_cleared",
        "global_kill_switch_engaged",
        "crypto_kill_switch_engaged",
        "crypto_kill_switch_cleared",
        "global_kill_switch_cleared",
    ]


def test_split_kill_switches_and_fetch_respect_sign_in_gate(tmp_path: Path) -> None:
    client = _make_client(
        tmp_path,
        require_sign_in=True,
        session_token="test-secret-token",
    )

    # Engaging kill switches is ALWAYS one-click (no session needed)
    assert client.post("/api/crypto/kill-switch").status_code == 200
    assert client.post("/api/kill-switch/global").status_code == 200

    # Clearing kill switches and starting fetch require session/CSRF
    assert client.post(
        "/api/crypto/kill-switch/clear",
        json={"confirmation": "CLEAR", "reason": "test"},
    ).status_code in (401, 403)
    assert client.post(
        "/api/kill-switch/global/clear",
        json={"confirmation": "CLEAR", "reason": "test"},
    ).status_code in (401, 403)
    assert client.post(
        "/api/crypto/fetch",
        json={"symbol": "BTCUSDT"},
    ).status_code in (401, 403)

    # With valid session + CSRF header, clearing succeeds
    sess = client.post("/api/session", json={"token": "test-secret-token"})
    assert sess.status_code == 200
    csrf = sess.json()["csrf"]
    headers = {"X-Desk-CSRF": csrf}

    assert (
        client.post(
            "/api/crypto/kill-switch/clear",
            json={"confirmation": "CLEAR", "reason": "owner cleared"},
            headers=headers,
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/kill-switch/global/clear",
            json={"confirmation": "CLEAR", "reason": "owner cleared"},
            headers=headers,
        ).status_code
        == 200
    )


# --- Adversarial edge-case tests -----------------------------------------------------------


def test_kill_switch_reengage_is_idempotent_preserves_timestamp_and_audit(
    tmp_path: Path,
) -> None:
    t1 = NOW
    t2 = NOW + timedelta(minutes=15)
    current = [t1]
    client = _make_client(tmp_path, clock=lambda: current[0])
    runtime = tmp_path / "runtime"
    audit_log = runtime / "audit.log"

    # Crypto kill switch: first engage at t1, re-engage at t2
    r1 = client.post("/api/crypto/kill-switch", json={"reason": "first crypto reason"})
    assert r1.status_code == 200
    original_crypto_text = (runtime / "KILL_CRYPTO").read_text(encoding="utf-8")
    assert t1.isoformat() in original_crypto_text
    assert "first crypto reason" in original_crypto_text

    current[0] = t2
    r2 = client.post("/api/crypto/kill-switch", json={"reason": "overwrite attempt"})
    assert r2.status_code == 200
    assert (runtime / "KILL_CRYPTO").read_text(encoding="utf-8") == original_crypto_text
    assert r2.json()["engaged"] is True
    assert t1.isoformat() in (r2.json()["reason"] or "")
    assert "first crypto reason" in (r2.json()["reason"] or "")
    assert "overwrite attempt" not in (r2.json()["reason"] or "")

    # Global kill switch: first engage at t1, re-engage at t2
    current[0] = t1
    g1 = client.post("/api/kill-switch/global", json={"reason": "first global reason"})
    assert g1.status_code == 200
    original_global_text = (runtime / "KILL").read_text(encoding="utf-8")
    assert t1.isoformat() in original_global_text
    assert "first global reason" in original_global_text

    current[0] = t2
    g2 = client.post("/api/kill-switch/global", json={"reason": "second global attempt"})
    assert g2.status_code == 200
    assert (runtime / "KILL").read_text(encoding="utf-8") == original_global_text
    assert g2.json()["engaged"] is True
    assert t1.isoformat() in (g2.json()["reason"] or "")
    assert "first global reason" in (g2.json()["reason"] or "")
    assert "second global attempt" not in (g2.json()["reason"] or "")

    # Audit log has exactly 2 entries (one per switch), no duplicates from re-engage
    entries = [json.loads(line) for line in audit_log.read_text(encoding="utf-8").splitlines()]
    assert [e["event"] for e in entries] == [
        "crypto_kill_switch_engaged",
        "global_kill_switch_engaged",
    ]


def test_clear_non_engaged_kill_switches_is_idempotent_and_writes_no_audit(
    tmp_path: Path,
) -> None:
    client = _make_client(tmp_path)
    audit_log = tmp_path / "runtime" / "audit.log"

    # Clearing when not engaged succeeds and writes NO audit entry
    for endpoint in ("/api/crypto/kill-switch/clear", "/api/kill-switch/global/clear"):
        resp = client.post(
            endpoint,
            json={"confirmation": "CLEAR", "reason": "nothing to clear"},
        )
        assert resp.status_code == 200
        assert resp.json() == {"engaged": False, "reason": None}
    assert not audit_log.exists()

    # Engage, clear once, then clear again -> still only 2 audit entries
    assert client.post("/api/crypto/kill-switch", json={"reason": "test"}).status_code == 200
    assert (
        client.post(
            "/api/crypto/kill-switch/clear",
            json={"confirmation": "CLEAR", "reason": "resolved"},
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/crypto/kill-switch/clear",
            json={"confirmation": "CLEAR", "reason": "duplicate clear"},
        ).status_code
        == 200
    )
    entries = [json.loads(line) for line in audit_log.read_text(encoding="utf-8").splitlines()]
    assert [e["event"] for e in entries] == [
        "crypto_kill_switch_engaged",
        "crypto_kill_switch_cleared",
    ]


def test_kill_switch_validation_rejects_bad_confirmation_whitespace_and_long_reason(
    tmp_path: Path,
) -> None:
    client = _make_client(tmp_path)

    # Clear validation on both crypto and global endpoints
    for clear_ep in ("/api/crypto/kill-switch/clear", "/api/kill-switch/global/clear"):
        for payload in (
            {"confirmation": "clear", "reason": "valid reason"},
            {"confirmation": "CLEAR ", "reason": "valid reason"},
            {"confirmation": "CLEAR", "reason": ""},
            {"confirmation": "CLEAR", "reason": "   \t\n  "},
            {"confirmation": "CLEAR", "reason": "x" * 501},
        ):
            resp = client.post(clear_ep, json=payload)
            assert resp.status_code == 422, f"{clear_ep} accepted {payload!r}"

    # Engage validation on both crypto and global endpoints
    for engage_ep in ("/api/crypto/kill-switch", "/api/kill-switch/global"):
        too_long = client.post(engage_ep, json={"reason": "x" * 501})
        assert too_long.status_code == 422

    # Boundary: 500-char reason accepted on crypto engage
    ok_500 = client.post("/api/crypto/kill-switch", json={"reason": "x" * 500})
    assert ok_500.status_code == 200
    assert ok_500.json()["engaged"] is True

    # Whitespace-only reason on global engage falls back to default reason
    ws_eng = client.post("/api/kill-switch/global", json={"reason": "   \t  "})
    assert ws_eng.status_code == 200
    assert "engaged from the dashboard" in (ws_eng.json()["reason"] or "")


def test_crypto_funding_limit_boundaries_path_traversal_and_spot_symbols(
    tmp_path: Path,
) -> None:
    client = _make_client(tmp_path)

    # Limit out-of-range rejected with 422
    for bad_limit in (0, -1, 501):
        resp = client.get(f"/api/crypto/funding?symbol=BTCUSDT&limit={bad_limit}")
        assert resp.status_code == 422, f"limit={bad_limit} was not rejected"

    # Boundary limits 1 and 500 accepted
    for ok_limit in (1, 500):
        resp = client.get(f"/api/crypto/funding?symbol=BTCUSDT&limit={ok_limit}")
        assert resp.status_code == 200

    # Path traversal and unknown symbols rejected with 422
    for bad_symbol in ("../BTCUSDT", "../../etc/passwd", "BTCUSDT/..", "EURUSD", ""):
        resp = client.get("/api/crypto/funding", params={"symbol": bad_symbol})
        assert resp.status_code == 422, f"symbol={bad_symbol!r} was not rejected"

    # Case/whitespace normalization works for known crypto symbol
    norm = client.get("/api/crypto/funding", params={"symbol": "  btcusdt  "})
    assert norm.status_code == 200
    assert norm.json()["symbol"] == "BTCUSDT"

    # Spot symbols return empty funding summary without crashing
    for spot_symbol in ("BTCUSDT_SPOT", "ETHUSDT_SPOT"):
        resp = client.get("/api/crypto/funding", params={"symbol": spot_symbol})
        assert resp.status_code == 200
        assert resp.json() == {
            "symbol": spot_symbol,
            "count": 0,
            "latest_rate_pct": None,
            "latest_annualized_pct": None,
            "avg_annualized_pct": None,
            "items": [],
        }


def test_crypto_status_handles_malformed_empty_non_mapping_and_symlink_yamls(
    tmp_path: Path,
) -> None:
    strat_root = tmp_path / "strategies"
    crypto_dir = strat_root / "crypto"
    crypto_dir.mkdir(parents=True)

    # 1. Malformed YAML syntax
    (crypto_dir / "malformed.yaml").write_text("::: [unclosed\n", encoding="utf-8")
    # 2. Empty file (parses to None)
    (crypto_dir / "empty.yaml").write_text("", encoding="utf-8")
    # 3. YAML list instead of mapping
    (crypto_dir / "list_not_map.yaml").write_text("- one\n- two\n", encoding="utf-8")
    # 4. Invalid UTF-8 bytes
    (crypto_dir / "non_utf8.yaml").write_bytes(b"\xff\xfe\x00invalid")
    # 5. Valid YAML mapping but invalid crypto spec (uses FX pair)
    (crypto_dir / "fx_only.yaml").write_text(
        "name: fx_only_strat\npairs: [EURUSD]\n", encoding="utf-8"
    )
    # 6. Symlink escaping strategies_root should be ignored
    outside = tmp_path / "outside.yaml"
    outside.write_text("name: secret_outside\n", encoding="utf-8")
    (crypto_dir / "escaped.yaml").symlink_to(outside)

    client = _make_client(tmp_path, strategies_root=strat_root)
    resp = client.get("/api/crypto/status")
    assert resp.status_code == 200
    body = resp.json()

    by_name = {s["name"]: s for s in body["strategies"]}
    assert "secret_outside" not in by_name
    assert "escaped" not in by_name
    assert set(by_name) == {"malformed", "empty", "list_not_map", "non_utf8", "fx_only_strat"}
    for name, view in by_name.items():
        assert view["ok"] is False, f"{name} unexpectedly marked ok=True"
        assert view["errors"], f"{name} missing errors"


def test_crypto_status_missing_strategies_dir_returns_empty_list(tmp_path: Path) -> None:
    empty_strat_root = tmp_path / "empty_strategies"
    empty_strat_root.mkdir()
    client = _make_client(tmp_path, strategies_root=empty_strat_root)
    resp = client.get("/api/crypto/status")
    assert resp.status_code == 200
    assert resp.json()["strategies"] == []


def test_crypto_fetch_rejects_invalid_timeframe_days_and_symbols(tmp_path: Path) -> None:
    calls: list[tuple[str, dict[str, str | int]]] = []
    client = _make_client(tmp_path, gateio_factory=lambda: _make_fake_gateio(calls))

    invalid_payloads: list[dict[str, Any]] = [
        {"symbol": "BTCUSDT", "timeframe": "M1", "days": 7},
        {"symbol": "BTCUSDT", "timeframe": "M5", "days": 7},
        {"symbol": "BTCUSDT", "timeframe": "H4", "days": 0},
        {"symbol": "BTCUSDT", "timeframe": "H4", "days": -5},
        {"symbol": "BTCUSDT", "timeframe": "H4", "days": 366},
        {"symbol": "EURUSD", "timeframe": "H4", "days": 7},
        {"symbol": "../BTCUSDT", "timeframe": "H4", "days": 7},
    ]
    for payload in invalid_payloads:
        resp = client.post("/api/crypto/fetch", json=payload)
        assert resp.status_code == 422, f"payload {payload!r} was not rejected"

    # Valid boundary values: days=1 with M15, days=365 with D1
    for ok_payload in (
        {"symbol": "BTCUSDT", "timeframe": "M15", "days": 1},
        {"symbol": "ETHUSDT", "timeframe": "D1", "days": 365},
    ):
        resp = client.post("/api/crypto/fetch", json=ok_payload)
        assert resp.status_code == 200
        done = _wait_job(client, resp.json()["id"])
        assert done["status"] == "done", done


def test_crypto_fetch_handles_gateio_outage_as_failed_job(tmp_path: Path) -> None:
    def failing_get(url: str, params: dict[str, str | int]) -> Any:
        raise RuntimeError("gateio 503 service unavailable")

    client = _make_client(
        tmp_path,
        gateio_factory=lambda: GatePublicMarketData(http_get=failing_get),
    )
    resp = client.post(
        "/api/crypto/fetch",
        json={"symbol": "BTCUSDT", "timeframe": "H4", "days": 3},
    )
    assert resp.status_code == 200
    done = _wait_job(client, resp.json()["id"])
    assert done["status"] == "failed"
    assert "503" in (done["error"] or "")


# --- M9e: policy status, crypto backtest, funding capture, testnet preflight ---------------


def _crypto_policy(mode: Literal["paper", "testnet", "live"] = "testnet") -> CryptoRiskPolicy:
    return CryptoRiskPolicy(
        account_mode=mode,
        allowed_pairs=("BTCUSDT", "ETHUSDT"),
        per_trade=CryptoPerTrade(
            risk_pct=Decimal("0.5"),
            max_risk_pct=Decimal("1.0"),
            min_stop_pct=Decimal("0.1"),
        ),
        leverage=CryptoLeverage(
            default_leverage=Decimal("1"),
            max_leverage=Decimal("2"),
        ),
        loss_limits=CryptoLossLimits(
            daily_loss_pct=Decimal("3.0"),
            weekly_loss_pct=Decimal("6.0"),
            max_drawdown_pct=Decimal("15.0"),
        ),
        exposure=CryptoExposure(
            max_open_positions=2,
            max_group_risk_pct=Decimal("1.5"),
            correlated_groups={"btc_eth": ("BTCUSDT", "ETHUSDT")},
        ),
        kill_switch=CryptoKillSwitch(
            flag_file=Path("runtime/KILL_CRYPTO"),
            global_flag_file=Path("runtime/KILL"),
        ),
    )


def _synthetic_h4_bars(count: int, *, start_price: float = 60_000.0) -> pd.DataFrame:
    start = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    times = [start + timedelta(hours=4 * i) for i in range(count)]
    rows: list[dict[str, float]] = []
    for i in range(count):
        # Gentle uptrend with sine oscillation so MA cross fires after SMA200 warmup
        mid = start_price + i * 35.0 + math.sin(i / 8.0) * 1800.0
        spread = 10.0
        bid_o = mid - spread / 2
        bid_c = mid + 15.0 - spread / 2
        bid_h = max(bid_o, bid_c) + 250.0
        bid_l = min(bid_o, bid_c) - 250.0
        rows.append(
            {
                "bid_open": bid_o,
                "bid_high": bid_h,
                "bid_low": bid_l,
                "bid_close": bid_c,
                "ask_open": bid_o + spread,
                "ask_high": bid_h + spread,
                "ask_low": bid_l + spread,
                "ask_close": bid_c + spread,
                "volume": 100.0,
            }
        )
    idx = pd.DatetimeIndex(times, name="time", tz="UTC")
    return pd.DataFrame(rows, index=idx)


def _synthetic_funding(
    symbol: str, count: int, rate: Decimal = Decimal("0.0002")
) -> list[FundingRate]:
    start = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
    return [
        FundingRate(
            symbol=symbol,
            funding_time=start + timedelta(hours=8 * i),
            rate=rate,
        )
        for i in range(count)
    ]


def test_crypto_status_surfaces_policy_and_fails_closed_on_policy_error(tmp_path: Path) -> None:
    client = _make_client(tmp_path, crypto_policy_loader=lambda: _crypto_policy("testnet"))
    resp = client.get("/api/crypto/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["mode"] == "testnet"
    assert body["policy_error"] is None
    assert body["policy"] == {
        "account_mode": "testnet",
        "allowed_pairs": ["BTCUSDT", "ETHUSDT"],
        "risk_pct": 0.5,
        "max_risk_pct": 1.0,
        "default_leverage": 1.0,
        "max_leverage": 2.0,
        "daily_loss_pct": 3.0,
        "weekly_loss_pct": 6.0,
        "max_drawdown_pct": 15.0,
        "max_open_positions": 2,
        "max_group_risk_pct": 1.5,
        "micro_mode_enabled": False,
        "micro_equity_threshold_usdt": 100.0,
        "micro_capital_cap_usdt": None,
        "micro_base_risk_pct": 1.5,
        "micro_max_risk_pct": 3.0,
        "micro_daily_loss_pct": 6.0,
        "micro_weekly_loss_pct": 12.0,
        "micro_max_drawdown_pct": 30.0,
        "micro_max_group_risk_pct": 4.0,
        "micro_anti_martingale_dd_pct": 10.0,
        "micro_min_fee_multiple": 8.0,
        "micro_min_reward_risk": 1.5,
    }

    def broken_loader() -> CryptoRiskPolicy:
        raise CryptoRiskPolicyError("config/crypto_risk.yaml: invalid YAML")

    fail_client = _make_client(tmp_path / "fail", crypto_policy_loader=broken_loader)
    fail_resp = fail_client.get("/api/crypto/status")
    assert fail_resp.status_code == 200
    fail_body = fail_resp.json()
    assert fail_body["mode"] == "paper"
    assert fail_body["policy"] is None
    assert "invalid YAML" in (fail_body["policy_error"] or "")


def test_crypto_backtest_job_runs_strategy_a_and_handles_missing_bars_and_bad_spec(
    tmp_path: Path,
) -> None:
    data_root = tmp_path / "data"
    bars = _synthetic_h4_bars(260)
    ParquetBarStore(data_root).write("BTCUSDT", Timeframe.H4, bars)
    ParquetFundingStore(data_root).write("BTCUSDT", _synthetic_funding("BTCUSDT", 120))

    client = _make_client(tmp_path)

    # Run with relative "crypto/crypto_trend_4h.yaml"
    resp = client.post(
        "/api/crypto/backtest",
        json={
            "spec": "crypto/crypto_trend_4h.yaml",
            "symbol": "BTCUSDT",
            "start_equity": 10_000.0,
            "risk_pct": 0.5,
            "max_leverage": 1.0,
        },
    )
    assert resp.status_code == 200, resp.text
    job = resp.json()
    assert job["kind"] == "crypto_backtest"
    done = _wait_job(client, job["id"])
    assert done["status"] == "done", done
    result = done["result"]
    assert result["kind"] == "crypto_backtest"
    assert result["strategy"] == "crypto_trend_4h"
    assert result["symbol"] == "BTCUSDT"
    assert result["timeframe"] == "H4"
    assert result["bars_count"] == 260
    assert result["funding_count"] == 120
    assert isinstance(result["benchmark_return_pct"], float)
    assert isinstance(result["benchmark_sharpe"], float)
    assert isinstance(result["benchmark_max_drawdown_pct"], float)
    assert isinstance(result["beats_benchmark"], bool)

    # Also accepts bare filename under strategies/crypto/
    resp2 = client.post(
        "/api/crypto/backtest",
        json={"spec": "crypto_trend_4h.yaml", "symbol": "BTCUSDT"},
    )
    assert resp2.status_code == 200, resp2.text
    done2 = _wait_job(client, resp2.json()["id"])
    assert done2["status"] == "done", done2

    # Missing bars for ETHUSDT -> job fails with clear dashboard instruction
    resp_missing = client.post(
        "/api/crypto/backtest",
        json={"spec": "crypto/crypto_trend_4h.yaml", "symbol": "ETHUSDT"},
    )
    assert resp_missing.status_code == 200
    done_missing = _wait_job(client, resp_missing.json()["id"])
    assert done_missing["status"] == "failed"
    assert "Fetch Gate.io data" in (done_missing["error"] or "")

    # Spec escaping strategies/crypto/ rejected with 422
    for bad_spec in ("../baselines/ma_cross.yaml", "baselines/ma_cross.yaml", "/etc/passwd"):
        bad = client.post(
            "/api/crypto/backtest",
            json={"spec": bad_spec, "symbol": "BTCUSDT"},
        )
        assert bad.status_code == 422, f"{bad_spec!r} was not rejected"

    # Unknown FX symbol rejected with 422
    assert (
        client.post(
            "/api/crypto/backtest",
            json={"spec": "crypto/crypto_trend_4h.yaml", "symbol": "EURUSD"},
        ).status_code
        == 422
    )


def test_crypto_funding_capture_job_runs_strategy_b_and_handles_missing_bars(
    tmp_path: Path,
) -> None:
    data_root = tmp_path / "data"
    bars = _synthetic_h4_bars(60)
    ParquetBarStore(data_root).write("BTCUSDT", Timeframe.H4, bars)
    ParquetBarStore(data_root).write("BTCUSDT_SPOT", Timeframe.H4, bars)
    # 0.0003 per 8h = 32.85% annualized -> above 15% entry threshold
    ParquetFundingStore(data_root).write(
        "BTCUSDT", _synthetic_funding("BTCUSDT", 25, rate=Decimal("0.0003"))
    )

    client = _make_client(tmp_path)

    # Validation: exit_annualized_pct >= entry_annualized_pct rejected with 422
    bad = client.post(
        "/api/crypto/funding-capture",
        json={"perp_symbol": "BTCUSDT", "entry_annualized_pct": 10.0, "exit_annualized_pct": 10.0},
    )
    assert bad.status_code == 422

    resp = client.post(
        "/api/crypto/funding-capture",
        json={
            "perp_symbol": "BTCUSDT",
            "timeframe": "H4",
            "start_equity": 10_000.0,
            "allocation_pct": 80.0,
            "entry_annualized_pct": 15.0,
            "exit_annualized_pct": 0.0,
        },
    )
    assert resp.status_code == 200, resp.text
    job = resp.json()
    assert job["kind"] == "crypto_funding_capture"
    done = _wait_job(client, job["id"])
    assert done["status"] == "done", done
    result = done["result"]
    assert result["kind"] == "crypto_funding_capture"
    assert result["perp_symbol"] == "BTCUSDT"
    assert result["spot_symbol"] == "BTCUSDT_SPOT"
    assert result["timeframe"] == "H4"
    assert result["trades"] >= 1
    assert result["total_funding_pnl"] > 0.0
    assert isinstance(result["benchmark_return_pct"], float)
    assert isinstance(result["beats_benchmark"], bool)

    # Missing bars for ETHUSDT -> fails cleanly pointing to Crypto -> Fetch Gate.io data
    resp_missing = client.post(
        "/api/crypto/funding-capture",
        json={"perp_symbol": "ETHUSDT", "timeframe": "H4"},
    )
    assert resp_missing.status_code == 200
    done_missing = _wait_job(client, resp_missing.json()["id"])
    assert done_missing["status"] == "failed"
    assert "Fetch Gate.io data" in (done_missing["error"] or "")


def test_crypto_preflight_unconfigured_valid_withdrawal_and_live_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GATE_TESTNET_API_KEY", raising=False)
    monkeypatch.delenv("GATE_TESTNET_API_SECRET", raising=False)
    empty_env = tmp_path / "empty.env"
    empty_env.write_text("# no keys yet\n", encoding="utf-8")

    # 1. Unconfigured keys -> ok=False, configured=False
    client_empty = _make_client(
        tmp_path / "empty",
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=empty_env,
    )
    r_empty = client_empty.post("/api/crypto/preflight")
    assert r_empty.status_code == 200
    b_empty = r_empty.json()
    assert b_empty["ok"] is False
    assert b_empty["configured"] is False
    assert b_empty["account_mode"] == "testnet"
    assert any("GATE_TESTNET_API_KEY" in c["detail"] for c in b_empty["checks"])

    # 2. Valid testnet trade-only key -> ok=True, configured=True
    secret_value = "SUPER_SECRET_TESTNET_VALUE_987654"
    keyed_env = tmp_path / "keyed.env"
    keyed_env.write_text(
        f"GATE_TESTNET_API_KEY=testnet_key_123\nGATE_TESTNET_API_SECRET={secret_value}\n",
        encoding="utf-8",
    )

    def ok_http(
        method: str,
        url: str,
        headers: dict[str, str],
        data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        assert url.startswith("https://api-testnet.gateapi.io/api/v4")
        return {
            "user": 123456,
            "currency": "USDT",
            "total": "10000.0",
            "permissions": {
                "spot": ["SpotTrade"],
                "wallet": [],
            },
        }

    client_ok = _make_client(
        tmp_path / "ok",
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=keyed_env,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet", credentials=creds, http_request=ok_http
        ),
    )
    r_ok = client_ok.post("/api/crypto/preflight")
    assert r_ok.status_code == 200
    b_ok = r_ok.json()
    assert b_ok["ok"] is True
    assert b_ok["configured"] is True
    assert b_ok["has_contract_trade"] is True
    assert b_ok["has_spot_trade"] is True
    assert b_ok["has_withdrawal_permission"] is False
    assert b_ok["error"] is None
    assert secret_value not in r_ok.text

    # 3. Key with withdrawal permission -> ok=False, configured=True, secret NEVER leaked
    def withdrawal_http(
        method: str,
        url: str,
        headers: dict[str, str],
        data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        return {
            "user": 123456,
            "currency": "USDT",
            "total": "10000.0",
            "permissions": {
                "wallet": ["withdraw"],
            },
        }

    client_wd = _make_client(
        tmp_path / "wd",
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=keyed_env,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet", credentials=creds, http_request=withdrawal_http
        ),
    )
    r_wd = client_wd.post("/api/crypto/preflight")
    assert r_wd.status_code == 200
    b_wd = r_wd.json()
    assert b_wd["ok"] is False
    assert b_wd["configured"] is True
    assert b_wd["has_withdrawal_permission"] is True
    assert "withdrawal" in (b_wd["error"] or "").lower()
    assert secret_value not in r_wd.text

    # 4. Policy in "live" mode -> refused without calling broker
    called = False

    def fail_if_called(creds: GateCredentials) -> GateBroker:
        nonlocal called
        called = True
        raise AssertionError("broker must not be called in live mode")

    client_live = _make_client(
        tmp_path / "live",
        crypto_policy_loader=lambda: _crypto_policy("live"),
        env_path=keyed_env,
        gateio_preflight_factory=fail_if_called,
    )
    r_live = client_live.post("/api/crypto/preflight")
    assert r_live.status_code == 200
    b_live = r_live.json()
    assert b_live["ok"] is False
    assert b_live["account_mode"] == "live"
    assert "live" in (b_live["error"] or "").lower()
    assert called is False
    assert secret_value not in r_live.text


def test_m9e_write_endpoints_respect_sign_in_gate(tmp_path: Path) -> None:
    client = _make_client(
        tmp_path,
        require_sign_in=True,
        session_token="test-secret-token",
    )
    assert client.post(
        "/api/crypto/backtest",
        json={"spec": "crypto/crypto_trend_4h.yaml", "symbol": "BTCUSDT"},
    ).status_code in (401, 403)
    assert client.post(
        "/api/crypto/funding-capture",
        json={"perp_symbol": "BTCUSDT"},
    ).status_code in (401, 403)
    assert client.post("/api/crypto/preflight").status_code in (401, 403)


# --- M9e adversarial edge-case tests -------------------------------------------------------


def test_crypto_backtest_adversarial_traversal_limits_and_fx_symbols_fail_closed(
    tmp_path: Path,
) -> None:
    """Path traversal, FX baselines (even via symlink or absolute path), out-of-bounds risk/
    leverage/equity, and FX symbols must all fail closed with 422."""
    strat_root = tmp_path / "strategies"
    crypto_dir = strat_root / "crypto"
    baselines_dir = strat_root / "baselines"
    crypto_dir.mkdir(parents=True)
    baselines_dir.mkdir(parents=True)

    fx_baseline = baselines_dir / "ema_crossover.yaml"
    fx_baseline.write_text("name: ema_crossover\npairs: [EURUSD]\n", encoding="utf-8")
    symlink_escape = crypto_dir / "sneaky_link.yaml"
    symlink_escape.symlink_to(fx_baseline)

    client = _make_client(tmp_path, strategies_root=strat_root)

    # 1. Path traversal & FX baseline access attempts -> 422 (never read FX baselines)
    bad_specs = [
        "../baselines/ema_crossover.yaml",
        "baselines/ema_crossover.yaml",
        "strategies/baselines/ema_crossover.yaml",
        "/etc/passwd",
        str(fx_baseline.resolve()),
        "crypto/sneaky_link.yaml",
        "sneaky_link.yaml",
        "crypto/crypto_trend_4h.yaml\x00.txt",
        "",
        "   ",
        "crypto",
    ]
    for bad_spec in bad_specs:
        resp = client.post(
            "/api/crypto/backtest",
            json={"spec": bad_spec, "symbol": "BTCUSDT"},
        )
        assert resp.status_code == 422, f"spec={bad_spec!r} returned {resp.status_code}"

    # 2. Risk, leverage, equity bounds & FX symbols -> 422
    repo_client = _make_client(tmp_path / "repo")
    invalid_payloads: list[dict[str, Any]] = [
        {"spec": "crypto/crypto_trend_4h.yaml", "symbol": "BTCUSDT", "risk_pct": 1.01},
        {"spec": "crypto/crypto_trend_4h.yaml", "symbol": "BTCUSDT", "risk_pct": 5.0},
        {"spec": "crypto/crypto_trend_4h.yaml", "symbol": "BTCUSDT", "risk_pct": 0.0},
        {"spec": "crypto/crypto_trend_4h.yaml", "symbol": "BTCUSDT", "risk_pct": -0.5},
        {"spec": "crypto/crypto_trend_4h.yaml", "symbol": "BTCUSDT", "max_leverage": 2.01},
        {"spec": "crypto/crypto_trend_4h.yaml", "symbol": "BTCUSDT", "max_leverage": 10.0},
        {"spec": "crypto/crypto_trend_4h.yaml", "symbol": "BTCUSDT", "max_leverage": 0.0},
        {"spec": "crypto/crypto_trend_4h.yaml", "symbol": "BTCUSDT", "max_leverage": -1.0},
        {"spec": "crypto/crypto_trend_4h.yaml", "symbol": "BTCUSDT", "start_equity": 0.0},
        {"spec": "crypto/crypto_trend_4h.yaml", "symbol": "BTCUSDT", "start_equity": -1000.0},
        {"spec": "crypto/crypto_trend_4h.yaml", "symbol": "EURUSD"},
        {"spec": "crypto/crypto_trend_4h.yaml", "symbol": "USDJPY"},
        {"spec": "crypto/crypto_trend_4h.yaml", "symbol": ""},
        {"spec": "../baselines/ema_crossover.yaml", "symbol": "BTCUSDT"},
    ]
    for payload in invalid_payloads:
        resp = repo_client.post("/api/crypto/backtest", json=payload)
        assert resp.status_code == 422, f"payload={payload!r} returned {resp.status_code}"


def test_crypto_funding_capture_adversarial_validation_and_missing_data_modes(
    tmp_path: Path,
) -> None:
    """Rejects exit >= entry, non-perp/FX symbols, invalid timeframes, and invalid bounds;
    fails cleanly when spot bars or funding rates are missing."""
    data_root = tmp_path / "data"
    client = _make_client(tmp_path)

    invalid_payloads: list[dict[str, Any]] = [
        # exit_annualized_pct >= entry_annualized_pct
        {"perp_symbol": "BTCUSDT", "entry_annualized_pct": 15.0, "exit_annualized_pct": 15.0},
        {"perp_symbol": "BTCUSDT", "entry_annualized_pct": 15.0, "exit_annualized_pct": 20.0},
        {"perp_symbol": "BTCUSDT", "entry_annualized_pct": 0.0, "exit_annualized_pct": 0.0},
        {"perp_symbol": "BTCUSDT", "entry_annualized_pct": -1.0, "exit_annualized_pct": -5.0},
        # invalid perp_symbol (spot / FX / empty)
        {"perp_symbol": "BTCUSDT_SPOT", "timeframe": "H4"},
        {"perp_symbol": "ETHUSDT_SPOT", "timeframe": "H4"},
        {"perp_symbol": "EURUSD", "timeframe": "H4"},
        {"perp_symbol": "", "timeframe": "H4"},
        # invalid timeframe
        {"perp_symbol": "BTCUSDT", "timeframe": "D1"},
        {"perp_symbol": "BTCUSDT", "timeframe": "M15"},
        {"perp_symbol": "BTCUSDT", "timeframe": "M1"},
        # invalid equity / allocation
        {"perp_symbol": "BTCUSDT", "start_equity": 0.0},
        {"perp_symbol": "BTCUSDT", "start_equity": -500.0},
        {"perp_symbol": "BTCUSDT", "allocation_pct": 0.0},
        {"perp_symbol": "BTCUSDT", "allocation_pct": 100.1},
    ]
    for payload in invalid_payloads:
        resp = client.post("/api/crypto/funding-capture", json=payload)
        assert resp.status_code == 422, f"payload={payload!r} returned {resp.status_code}"

    # Perp bars present, spot bars missing -> fails cleanly with dashboard instruction
    bars = _synthetic_h4_bars(30)
    ParquetBarStore(data_root).write("BTCUSDT", Timeframe.H4, bars)
    r_no_spot = client.post(
        "/api/crypto/funding-capture",
        json={"perp_symbol": "BTCUSDT", "timeframe": "H4"},
    )
    assert r_no_spot.status_code == 200
    done_no_spot = _wait_job(client, r_no_spot.json()["id"])
    assert done_no_spot["status"] == "failed"
    assert "BTCUSDT_SPOT" in (done_no_spot["error"] or "")

    # Both perp + spot bars present, funding missing -> fails cleanly
    ParquetBarStore(data_root).write("BTCUSDT_SPOT", Timeframe.H4, bars)
    r_no_funding = client.post(
        "/api/crypto/funding-capture",
        json={"perp_symbol": "BTCUSDT", "timeframe": "H4"},
    )
    assert r_no_funding.status_code == 200
    done_no_funding = _wait_job(client, r_no_funding.json()["id"])
    assert done_no_funding["status"] == "failed"
    assert "funding rates" in (done_no_funding["error"] or "").lower()


def test_crypto_preflight_redacts_echoed_secret_handles_quoted_and_blank_dotenv(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Secret echoed back by Gate.io (permission or broker error) is scrubbed with [REDACTED],
    quoted .env values are stripped cleanly, blank .env values count as unconfigured, and live
    mode refuses without calling Gate.io."""
    monkeypatch.delenv("GATE_TESTNET_API_KEY", raising=False)
    monkeypatch.delenv("GATE_TESTNET_API_SECRET", raising=False)

    # 1. Quoted values in .env parsed cleanly (quotes stripped before constructing GateCredentials)
    secret_val = "ECHOED_TOP_SECRET_42_XYZ"
    quoted_env = tmp_path / "quoted.env"
    quoted_env.write_text(
        f"GATE_TESTNET_API_KEY=\"quoted_key_abc\"\nGATE_TESTNET_API_SECRET='{secret_val}'\n",
        encoding="utf-8",
    )

    seen_creds: list[GateCredentials] = []

    def echo_label_http(
        method: str,
        url: str,
        headers: dict[str, str],
        data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        return {
            "label": "INVALID_SIGNATURE",
            "message": f"Invalid signature for secret={secret_val}",
        }

    def capture_and_echo_perm(creds: GateCredentials) -> GateBroker:
        seen_creds.append(creds)
        return GateBroker(account_mode="testnet", credentials=creds, http_request=echo_label_http)

    client_echo_perm = _make_client(
        tmp_path / "echo_perm",
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=quoted_env,
        gateio_preflight_factory=capture_and_echo_perm,
    )
    r_perm = client_echo_perm.post("/api/crypto/preflight")
    assert r_perm.status_code == 200
    assert len(seen_creds) == 1
    assert seen_creds[0].api_key == "quoted_key_abc"
    assert seen_creds[0].api_secret == secret_val
    b_perm = r_perm.json()
    assert b_perm["ok"] is False
    assert b_perm["configured"] is True
    assert secret_val not in r_perm.text
    assert "[REDACTED]" in (b_perm["error"] or "")
    assert any("[REDACTED]" in c["detail"] for c in b_perm["checks"])

    # 2. GateBrokerError echoing secret back -> also scrubbed with [REDACTED]
    def echo_broker_err_http(
        method: str,
        url: str,
        headers: dict[str, str],
        data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        raise GateBrokerError(f"upstream failed with secret={secret_val}")

    client_echo_broker = _make_client(
        tmp_path / "echo_broker",
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=quoted_env,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet", credentials=creds, http_request=echo_broker_err_http
        ),
    )
    r_broker = client_echo_broker.post("/api/crypto/preflight")
    assert r_broker.status_code == 200
    b_broker = r_broker.json()
    assert b_broker["ok"] is False
    assert b_broker["configured"] is True
    assert secret_val not in r_broker.text
    assert "[REDACTED]" in (b_broker["error"] or "")

    # 3. Blank / whitespace-only / half-configured .env values -> unconfigured without calling Gate
    blank_cases = [
        "GATE_TESTNET_API_KEY=\nGATE_TESTNET_API_SECRET=\n",
        'GATE_TESTNET_API_KEY=""\nGATE_TESTNET_API_SECRET="   "\n',
        "GATE_TESTNET_API_KEY='only_key'\nGATE_TESTNET_API_SECRET=\n",
        "GATE_TESTNET_API_KEY=\nGATE_TESTNET_API_SECRET='only_secret'\n",
    ]
    for idx, content in enumerate(blank_cases):
        env_file = tmp_path / f"blank_{idx}.env"
        env_file.write_text(content, encoding="utf-8")

        def must_not_call(creds: GateCredentials) -> GateBroker:
            raise AssertionError("Gate.io must not be called when credentials are blank")

        c = _make_client(
            tmp_path / f"blank_{idx}",
            crypto_policy_loader=lambda: _crypto_policy("testnet"),
            env_path=env_file,
            gateio_preflight_factory=must_not_call,
        )
        r = c.post("/api/crypto/preflight")
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is False
        assert body["configured"] is False
        assert body["account_mode"] == "testnet"

    # 4. Live account_mode refused without calling Gate.io (even with valid quoted .env)
    live_called = False

    def refuse_live_call(creds: GateCredentials) -> GateBroker:
        nonlocal live_called
        live_called = True
        raise AssertionError("Gate.io must never be called in live mode")

    client_live = _make_client(
        tmp_path / "live_refused",
        crypto_policy_loader=lambda: _crypto_policy("live"),
        env_path=quoted_env,
        gateio_preflight_factory=refuse_live_call,
    )
    r_live = client_live.post("/api/crypto/preflight")
    assert r_live.status_code == 200
    assert live_called is False
    assert r_live.json()["ok"] is False
    assert r_live.json()["account_mode"] == "live"
    assert secret_val not in r_live.text


# --- M9g: GET /api/crypto/bars & GET /api/crypto/journal -----------------------------------


def _decision_entry(
    idx: int,
    *,
    symbol: str = "BTCUSDT",
    outcome: CryptoDecisionOutcome = "filled",
    side: Side = Side.BUY,
) -> CryptoDecisionEntry:
    return CryptoDecisionEntry(
        time=NOW - timedelta(hours=20) + timedelta(minutes=idx * 5),
        strategy="crypto_trend_4h",
        symbol=symbol,
        side=side,
        client_order_id=f"cid-{idx}",
        outcome=outcome,
        qty=Decimal("0.025"),
        entry_price=Decimal("70123.45"),
        stop_loss=Decimal("69000.00"),
        bull_case=f"bull-{idx}",
        bear_case=f"bear-{idx}",
        reasons=(f"reason-{idx}",) if outcome != "filled" else (),
        kill_switch_triggered=(outcome == "emergency_closed"),
    )


def _seed_owner(root: Path, strategy: str) -> None:
    """Journal the opening fill that makes `strategy` the owner of the open BTCUSDT long."""
    JsonlCryptoDecisionJournal(root / "runtime" / "crypto_journal.jsonl").record(
        CryptoDecisionEntry(
            time=NOW - timedelta(hours=20),
            strategy=strategy,
            symbol="BTCUSDT",
            side=Side.BUY,
            client_order_id=f"seed-{strategy}",
            outcome="filled",
            qty=Decimal("0.01"),
            entry_price=Decimal("70000.00"),
            stop_loss=Decimal("68000.00"),
            bull_case="seeded owner",
            bear_case="seeded stop",
            reasons=(),
        )
    )


def _bars_frame(
    count: int,
    *,
    step_hours: int = 4,
    base_price: float = 70_000.125,
    volume: float = 42.6,
) -> pd.DataFrame:
    start = datetime(2026, 3, 1, 0, 0, tzinfo=UTC)
    times = [start + timedelta(hours=step_hours * i) for i in range(count)]
    rows = []
    for i in range(count):
        o = base_price + i * 10.0
        c = o + 5.25
        h = c + 12.0
        low = o - 8.5
        rows.append(
            {
                "bid_open": o,
                "bid_high": h,
                "bid_low": low,
                "bid_close": c,
                "ask_open": o + 1.0,
                "ask_high": h + 1.0,
                "ask_low": low + 1.0,
                "ask_close": c + 1.0,
                "volume": volume + i,
            }
        )
    idx = pd.DatetimeIndex(times, name="time", tz="UTC")
    return pd.DataFrame(rows, index=idx)


def test_crypto_bars_empty_store_returns_empty_list(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    resp = client.get("/api/crypto/bars")
    assert resp.status_code == 200
    assert resp.json() == {
        "symbol": "BTCUSDT",
        "timeframe": "H4",
        "digits": 2,
        "source": "stored",
        "warning": None,
        "count": 0,
        "bars": [],
    }


def test_crypto_bars_returns_ascending_formatted_bars_and_respects_limit_and_symbols(
    tmp_path: Path,
) -> None:
    store = ParquetBarStore(tmp_path / "data")
    btc_bars = _bars_frame(6, step_hours=4, base_price=70_000.124, volume=10.6)
    eth_bars = _bars_frame(4, step_hours=1, base_price=2_500.5, volume=50.4)
    spot_bars = _bars_frame(3, step_hours=24, base_price=69_950.0, volume=7.2)

    store.write("BTCUSDT", Timeframe.H4, btc_bars)
    store.write("ETHUSDT", Timeframe.H1, eth_bars)
    store.write("BTCUSDT_SPOT", Timeframe.D1, spot_bars)

    client = _make_client(tmp_path)

    # Limit slices newest 3 bars while preserving ascending UTC open time order
    resp = client.get(
        "/api/crypto/bars", params={"symbol": "  btcusdt ", "timeframe": "H4", "limit": 3}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["symbol"] == "BTCUSDT"
    assert body["timeframe"] == "H4"
    assert body["digits"] == 2
    assert body["count"] == 3
    bars = body["bars"]
    assert len(bars) == 3

    expected_times = [
        ts.to_pydatetime().isoformat().replace("+00:00", "Z") for ts in btc_bars.index[-3:]
    ]
    assert [b["time"] for b in bars] == expected_times
    assert bars[0]["time"] < bars[1]["time"] < bars[2]["time"]

    # Formatted to digits=2 and rounded integer volume
    assert bars[0]["open"] == "70030.12"
    assert bars[0]["close"] == "70035.37"
    assert bars[0]["high"] == "70047.37"
    assert bars[0]["low"] == "70021.62"
    assert bars[0]["volume"] == 14  # round(10.6 + 3) = 14
    assert isinstance(bars[0]["volume"], int)

    # Works for ETHUSDT (H1) and BTCUSDT_SPOT (D1)
    eth_resp = client.get("/api/crypto/bars", params={"symbol": "ETHUSDT", "timeframe": "H1"})
    assert eth_resp.status_code == 200
    eth_body = eth_resp.json()
    assert eth_body["symbol"] == "ETHUSDT"
    assert eth_body["timeframe"] == "H1"
    assert eth_body["digits"] == 2
    assert eth_body["count"] == 4
    assert eth_body["bars"][0]["open"] == "2500.50"
    assert eth_body["bars"][0]["volume"] == 50  # round(50.4) = 50

    spot_resp = client.get("/api/crypto/bars", params={"symbol": "BTCUSDT_SPOT", "timeframe": "D1"})
    assert spot_resp.status_code == 200
    spot_body = spot_resp.json()
    assert spot_body["symbol"] == "BTCUSDT_SPOT"
    assert spot_body["timeframe"] == "D1"
    assert spot_body["digits"] == 2
    assert spot_body["count"] == 3


def test_crypto_bars_validation_rejects_fx_traversal_bad_timeframe_and_limits(
    tmp_path: Path,
) -> None:
    client = _make_client(tmp_path)

    for bad_symbol in ("EURUSD", "USDJPY", "../BTCUSDT", "../../etc/passwd", "BTCUSDT/..", ""):
        resp = client.get("/api/crypto/bars", params={"symbol": bad_symbol})
        assert resp.status_code == 422, f"symbol={bad_symbol!r} was not rejected"

    for bad_tf in ("M1", "M5", "W1", "INVALID"):
        resp = client.get("/api/crypto/bars", params={"symbol": "BTCUSDT", "timeframe": bad_tf})
        assert resp.status_code == 422, f"timeframe={bad_tf!r} was not rejected"

    for bad_limit in (0, -1, 2001):
        resp = client.get("/api/crypto/bars", params={"symbol": "BTCUSDT", "limit": bad_limit})
        assert resp.status_code == 422, f"limit={bad_limit} was not rejected"

    # Boundary limits and M15 accepted
    for ok_limit in (1, 2000):
        resp = client.get(
            "/api/crypto/bars",
            params={"symbol": "BTCUSDT", "timeframe": "M15", "limit": ok_limit},
        )
        assert resp.status_code == 200

    # Invalid source rejected with 422
    bad_source = client.get("/api/crypto/bars", params={"symbol": "BTCUSDT", "source": "invalid"})
    assert bad_source.status_code == 422


class _RecordingGatePublicMarketData(GatePublicMarketData):
    """Test double recording fetch_klines calls while delegating to real parsing."""

    def __init__(
        self,
        *,
        recorded: list[tuple[str, Timeframe, int, GateCategory]],
        http_get: Any,
    ) -> None:
        super().__init__(http_get=http_get)
        self._recorded = recorded

    def fetch_klines(
        self,
        symbol: str,
        timeframe: Timeframe,
        *,
        limit: int = 200,
        category: GateCategory = "linear",
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> pd.DataFrame:
        self._recorded.append((symbol, timeframe, limit, category))
        return super().fetch_klines(
            symbol,
            timeframe,
            limit=limit,
            category=category,
            start=start,
            end=end,
        )


def _live_kline_http_get(url: str, params: dict[str, str | int]) -> Any:
    t1 = int((NOW - timedelta(minutes=30)).timestamp())
    t2 = int((NOW - timedelta(minutes=15)).timestamp())
    if url.endswith("/futures/usdt/candlesticks"):
        return [
            {"t": t1, "v": 15.6, "o": "70100.125", "h": "70200.5", "l": "70050.0", "c": "70180.0"},
            {"t": t2, "v": 22.4, "o": "70180.0", "h": "70300.0", "l": "70150.25", "c": "70250.75"},
        ]
    if url.endswith("/spot/candlesticks"):
        return [
            [str(t1), "700000", "70120.0", "70190.0", "70010.0", "70080.0", "9.6", "true"],
            [str(t2), "850000", "70240.5", "70290.0", "70110.0", "70120.0", "12.2", "true"],
        ]
    raise AssertionError(f"unexpected URL {url}")


def test_crypto_bars_live_perp_fetches_linear_m15_from_gateio(tmp_path: Path) -> None:
    recorded: list[tuple[str, Timeframe, int, GateCategory]] = []
    client = _make_client(
        tmp_path,
        gateio_factory=lambda: _RecordingGatePublicMarketData(
            recorded=recorded, http_get=_live_kline_http_get
        ),
    )

    resp = client.get(
        "/api/crypto/bars",
        params={"symbol": "BTCUSDT", "timeframe": "M15", "source": "live"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["symbol"] == "BTCUSDT"
    assert body["timeframe"] == "M15"
    assert body["digits"] == 2
    assert body["source"] == "live"
    assert body["warning"] is None
    assert body["count"] == 2
    assert len(body["bars"]) == 2
    assert body["bars"][0]["open"] == "70100.12"
    assert body["bars"][0]["close"] == "70180.00"
    assert body["bars"][0]["volume"] == 16
    assert body["bars"][1]["close"] == "70250.75"
    assert body["bars"][1]["volume"] == 22

    assert recorded == [("BTCUSDT", Timeframe.M15, 500, "linear")]


def test_crypto_bars_live_spot_uses_spot_category(tmp_path: Path) -> None:
    recorded: list[tuple[str, Timeframe, int, GateCategory]] = []
    client = _make_client(
        tmp_path,
        gateio_factory=lambda: _RecordingGatePublicMarketData(
            recorded=recorded, http_get=_live_kline_http_get
        ),
    )

    resp = client.get(
        "/api/crypto/bars",
        params={"symbol": "BTCUSDT_SPOT", "timeframe": "M15", "source": "live"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["symbol"] == "BTCUSDT_SPOT"
    assert body["timeframe"] == "M15"
    assert body["source"] == "live"
    assert body["warning"] is None
    assert body["count"] == 2
    assert body["bars"][0]["open"] == "70080.00"
    assert body["bars"][0]["volume"] == 10

    assert recorded == [("BTCUSDT_SPOT", Timeframe.M15, 500, "spot")]


def test_crypto_bars_live_clamps_limit_to_1000(tmp_path: Path) -> None:
    recorded: list[tuple[str, Timeframe, int, GateCategory]] = []
    client = _make_client(
        tmp_path,
        gateio_factory=lambda: _RecordingGatePublicMarketData(
            recorded=recorded, http_get=_live_kline_http_get
        ),
    )

    resp = client.get(
        "/api/crypto/bars",
        params={"symbol": "BTCUSDT", "timeframe": "M15", "source": "live", "limit": 2000},
    )
    assert resp.status_code == 200
    assert resp.json()["source"] == "live"
    assert recorded == [("BTCUSDT", Timeframe.M15, 1000, "linear")]


def test_crypto_bars_live_empty_response_returns_live_without_warning(tmp_path: Path) -> None:
    def empty_http_get(url: str, params: dict[str, str | int]) -> Any:
        return []

    client = _make_client(
        tmp_path,
        gateio_factory=lambda: GatePublicMarketData(http_get=empty_http_get),
    )

    resp = client.get(
        "/api/crypto/bars",
        params={"symbol": "BTCUSDT", "timeframe": "M15", "source": "live"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "live"
    assert body["warning"] is None
    assert body["count"] == 0
    assert body["bars"] == []


def test_crypto_bars_live_falls_back_to_stored_bars_on_gate_error(tmp_path: Path) -> None:
    store = ParquetBarStore(tmp_path / "data")
    stored_bars = _bars_frame(5, step_hours=1, base_price=69_000.0, volume=20.0)
    store.write("BTCUSDT", Timeframe.M15, stored_bars)

    def failing_http_get(url: str, params: dict[str, str | int]) -> Any:
        raise GateMarketDataError("upstream 503 timeout")

    client = _make_client(
        tmp_path,
        gateio_factory=lambda: GatePublicMarketData(http_get=failing_http_get),
    )

    resp = client.get(
        "/api/crypto/bars",
        params={"symbol": "BTCUSDT", "timeframe": "M15", "source": "live", "limit": 3},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "stored"
    assert body["count"] == 3
    assert len(body["bars"]) == 3
    assert body["warning"] is not None
    assert "upstream 503 timeout" in body["warning"]
    assert "showing stored bars" in body["warning"]


def test_crypto_bars_live_returns_empty_with_warning_when_gate_and_store_unavailable(
    tmp_path: Path,
) -> None:
    def failing_http_get(url: str, params: dict[str, str | int]) -> Any:
        raise GateMarketDataError("network unreachable")

    client = _make_client(
        tmp_path,
        gateio_factory=lambda: GatePublicMarketData(http_get=failing_http_get),
    )

    resp = client.get(
        "/api/crypto/bars",
        params={"symbol": "BTCUSDT", "timeframe": "M15", "source": "live"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "stored"
    assert body["count"] == 0
    assert body["bars"] == []
    assert body["warning"] is not None
    assert "network unreachable" in body["warning"]
    assert "showing stored bars" not in body["warning"]


def test_crypto_bars_default_source_reads_stored_and_never_calls_gateio(tmp_path: Path) -> None:
    store = ParquetBarStore(tmp_path / "data")
    store.write("BTCUSDT", Timeframe.H4, _bars_frame(2, step_hours=4))

    called = False

    def fail_if_called() -> GatePublicMarketData:
        nonlocal called
        called = True
        raise AssertionError("gateio_factory must not be called when source is omitted/stored")

    client = _make_client(tmp_path, gateio_factory=fail_if_called)

    resp = client.get("/api/crypto/bars", params={"symbol": "BTCUSDT", "timeframe": "H4"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "stored"
    assert body["warning"] is None
    assert body["count"] == 2
    assert called is False


def test_crypto_journal_missing_file_returns_empty(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    resp = client.get("/api/crypto/journal")
    assert resp.status_code == 200
    assert resp.json() == {"count": 0, "items": []}


def test_crypto_journal_returns_newest_first_and_filters_before_slicing_limit(
    tmp_path: Path,
) -> None:
    journal_path = tmp_path / "runtime" / "crypto_journal.jsonl"
    journal = JsonlCryptoDecisionJournal(journal_path)

    # Older 3 entries match (outcome="rejected", symbol="ETHUSDT");
    # Newer 5 entries are (outcome="filled", symbol="BTCUSDT") + 1 emergency_closed ETHUSDT.
    entries = [
        _decision_entry(0, symbol="ETHUSDT", outcome="rejected", side=Side.SELL),
        _decision_entry(1, symbol="ETHUSDT", outcome="rejected", side=Side.BUY),
        _decision_entry(2, symbol="ETHUSDT", outcome="rejected", side=Side.SELL),
        _decision_entry(3, symbol="BTCUSDT", outcome="filled", side=Side.BUY),
        _decision_entry(4, symbol="BTCUSDT", outcome="filled", side=Side.BUY),
        _decision_entry(5, symbol="BTCUSDT", outcome="dry_run", side=Side.SELL),
        _decision_entry(6, symbol="BTCUSDT", outcome="filled", side=Side.BUY),
        _decision_entry(7, symbol="ETHUSDT", outcome="emergency_closed", side=Side.SELL),
    ]
    for e in entries:
        journal.record(e)

    client = _make_client(tmp_path)

    # Unfiltered: newest-first, all 8 items, full field schema check
    r_all = client.get("/api/crypto/journal")
    assert r_all.status_code == 200
    b_all = r_all.json()
    assert b_all["count"] == 8
    assert len(b_all["items"]) == 8
    assert [it["client_order_id"] for it in b_all["items"]] == [
        f"cid-{i}" for i in range(7, -1, -1)
    ]
    newest = b_all["items"][0]
    assert newest == {
        "time": entries[7].time.isoformat().replace("+00:00", "Z"),
        "strategy": "crypto_trend_4h",
        "symbol": "ETHUSDT",
        "side": "sell",
        "client_order_id": "cid-7",
        "outcome": "emergency_closed",
        "qty": "0.025",
        "entry_price": "70123.45",
        "stop_loss": "69000.00",
        "bull_case": "bull-7",
        "bear_case": "bear-7",
        "reasons": ["reason-7"],
        "kill_switch_triggered": True,
    }

    # Filter by outcome + symbol BEFORE slicing limit (matching entries are older than limit=2!)
    r_filt = client.get(
        "/api/crypto/journal",
        params={"limit": 2, "outcome": "rejected", "symbol": "  ethusdt  "},
    )
    assert r_filt.status_code == 200
    b_filt = r_filt.json()
    assert b_filt["count"] == 3
    assert [it["client_order_id"] for it in b_filt["items"]] == ["cid-2", "cid-1"]

    # Filter by outcome only
    r_out = client.get("/api/crypto/journal", params={"outcome": "filled", "limit": 2})
    assert r_out.status_code == 200
    b_out = r_out.json()
    assert b_out["count"] == 3
    assert [it["client_order_id"] for it in b_out["items"]] == ["cid-6", "cid-4"]

    # Filter by symbol only
    r_sym = client.get("/api/crypto/journal", params={"symbol": "ETHUSDT", "limit": 2})
    assert r_sym.status_code == 200
    b_sym = r_sym.json()
    assert b_sym["count"] == 4
    assert [it["client_order_id"] for it in b_sym["items"]] == ["cid-7", "cid-2"]

    # Empty symbol param treated as no filter
    r_empty_sym = client.get("/api/crypto/journal", params={"symbol": ""})
    assert r_empty_sym.status_code == 200
    assert r_empty_sym.json()["count"] == 8


def test_crypto_journal_validation_rejects_bad_outcome_symbol_and_limit(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    for bad_outcome in ("pending", "FILLED", "cancelled"):
        resp = client.get("/api/crypto/journal", params={"outcome": bad_outcome})
        assert resp.status_code == 422, f"outcome={bad_outcome!r} was not rejected"

    for bad_symbol in ("EURUSD", "USDJPY", "../BTCUSDT"):
        resp = client.get("/api/crypto/journal", params={"symbol": bad_symbol})
        assert resp.status_code == 422, f"symbol={bad_symbol!r} was not rejected"

    for bad_limit in (0, -1, 501):
        resp = client.get("/api/crypto/journal", params={"limit": bad_limit})
        assert resp.status_code == 422, f"limit={bad_limit} was not rejected"

    # Boundary limits accepted
    for ok_limit in (1, 500):
        resp = client.get("/api/crypto/journal", params={"limit": ok_limit})
        assert resp.status_code == 200


# --- GET /api/crypto/stream (SSE) ----------------------------------------------------------


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in raw.strip().split("\n\n"):
        if not block.strip():
            continue
        event_name = ""
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event_name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data_lines.append(line.split(":", 1)[1].strip())
        events.append((event_name, json.loads("\n".join(data_lines))))
    return events


def test_crypto_stream_perp_emits_connected_status_and_formatted_ticks(tmp_path: Path) -> None:
    calls: list[tuple[str, GateCategory]] = []

    async def fake_stream(
        symbol: str,
        category: GateCategory,
        is_disconnected: Callable[[], Awaitable[bool]],
    ) -> AsyncIterator[CryptoTick | GateMarketDataError]:
        del is_disconnected
        calls.append((symbol, category))
        yield CryptoTick(
            time=NOW,
            last=Decimal("95123.456"),
            bid=Decimal("95123.4"),
            ask=Decimal("95123.5"),
        )
        yield CryptoTick(
            time=NOW + timedelta(seconds=1),
            last=Decimal("95124"),
            bid=None,
            ask=None,
        )

    client = _make_client(tmp_path, crypto_stream_factory=fake_stream)
    resp = client.get("/api/crypto/stream", params={"symbol": "BTCUSDT"})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert resp.headers["cache-control"] == "no-cache"
    assert resp.headers["x-accel-buffering"] == "no"
    assert calls == [("BTCUSDT", "linear")]

    events = _parse_sse(resp.text)
    assert events == [
        ("status", {"state": "connected", "symbol": "BTCUSDT"}),
        (
            "tick",
            {
                "time": "2026-03-20T12:00:00Z",
                "last": "95123.46",
                "bid": "95123.40",
                "ask": "95123.50",
            },
        ),
        (
            "tick",
            {
                "time": "2026-03-20T12:00:01Z",
                "last": "95124.00",
                "bid": None,
                "ask": None,
            },
        ),
    ]


def test_crypto_stream_spot_uses_spot_category_and_digits(tmp_path: Path) -> None:
    calls: list[tuple[str, GateCategory]] = []

    async def fake_stream(
        symbol: str,
        category: GateCategory,
        is_disconnected: Callable[[], Awaitable[bool]],
    ) -> AsyncIterator[CryptoTick | GateMarketDataError]:
        del is_disconnected
        calls.append((symbol, category))
        yield CryptoTick(
            time=NOW,
            last=Decimal("2500.123"),
            bid=Decimal("2500.1"),
            ask=Decimal("2500.15"),
        )

    client = _make_client(tmp_path, crypto_stream_factory=fake_stream)
    resp = client.get("/api/crypto/stream", params={"symbol": "  ethusdt_spot  "})
    assert resp.status_code == 200
    assert calls == [("ETHUSDT_SPOT", "spot")]

    events = _parse_sse(resp.text)
    assert events == [
        ("status", {"state": "connected", "symbol": "ETHUSDT_SPOT"}),
        (
            "tick",
            {
                "time": "2026-03-20T12:00:00Z",
                "last": "2500.12",
                "bid": "2500.10",
                "ask": "2500.15",
            },
        ),
    ]


def test_crypto_stream_unknown_symbol_emits_error_status_without_calling_factory(
    tmp_path: Path,
) -> None:
    called = False

    async def fail_stream(
        symbol: str,
        category: GateCategory,
        is_disconnected: Callable[[], Awaitable[bool]],
    ) -> AsyncIterator[CryptoTick | GateMarketDataError]:
        nonlocal called
        del symbol, category, is_disconnected
        called = True
        if False:
            yield GateMarketDataError("unreachable")

    client = _make_client(tmp_path, crypto_stream_factory=fail_stream)
    resp = client.get("/api/crypto/stream", params={"symbol": "EURUSD"})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert called is False

    events = _parse_sse(resp.text)
    assert len(events) == 1
    assert events[0][0] == "status"
    assert "error" in events[0][1]
    assert "EURUSD" in events[0][1]["error"]


def test_crypto_stream_transient_error_emits_retrying_then_reconnects_on_next_tick(
    tmp_path: Path,
) -> None:
    async def fake_stream(
        symbol: str,
        category: GateCategory,
        is_disconnected: Callable[[], Awaitable[bool]],
    ) -> AsyncIterator[CryptoTick | GateMarketDataError]:
        del symbol, category, is_disconnected
        yield CryptoTick(
            time=NOW,
            last=Decimal("95000.00"),
            bid=Decimal("94999.90"),
            ask=Decimal("95000.10"),
        )
        yield GateMarketDataError("Gate.io 503 Service Unavailable")
        yield GateMarketDataError("Gate.io timeout")
        yield CryptoTick(
            time=NOW + timedelta(seconds=3),
            last=Decimal("95005.50"),
            bid=Decimal("95005.40"),
            ask=Decimal("95005.60"),
        )

    client = _make_client(tmp_path, crypto_stream_factory=fake_stream)
    resp = client.get("/api/crypto/stream", params={"symbol": "BTCUSDT"})
    assert resp.status_code == 200

    events = _parse_sse(resp.text)
    assert events == [
        ("status", {"state": "connected", "symbol": "BTCUSDT"}),
        (
            "tick",
            {
                "time": "2026-03-20T12:00:00Z",
                "last": "95000.00",
                "bid": "94999.90",
                "ask": "95000.10",
            },
        ),
        ("status", {"state": "retrying", "error": "Gate.io 503 Service Unavailable"}),
        ("status", {"state": "retrying", "error": "Gate.io timeout"}),
        ("status", {"state": "connected", "symbol": "BTCUSDT"}),
        (
            "tick",
            {
                "time": "2026-03-20T12:00:03Z",
                "last": "95005.50",
                "bid": "95005.40",
                "ask": "95005.60",
            },
        ),
    ]


def test_crypto_stream_closes_underlying_generator_on_disconnect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from starlette.requests import Request as StarletteRequest

    closed = False
    checks = 0

    async def fake_is_disconnected(self: StarletteRequest) -> bool:
        nonlocal checks
        del self
        checks += 1
        # Disconnect right after the first yielded item reaches the route loop
        return checks >= 2

    monkeypatch.setattr(StarletteRequest, "is_disconnected", fake_is_disconnected)

    async def infinite_stream(
        symbol: str,
        category: GateCategory,
        is_disconnected: Callable[[], Awaitable[bool]],
    ) -> AsyncIterator[CryptoTick | GateMarketDataError]:
        nonlocal closed
        del symbol, category, is_disconnected
        try:
            yield CryptoTick(
                time=NOW,
                last=Decimal("95000.00"),
                bid=Decimal("94999.90"),
                ask=Decimal("95000.10"),
            )
            yield CryptoTick(
                time=NOW + timedelta(seconds=1),
                last=Decimal("95001.00"),
                bid=Decimal("95000.90"),
                ask=Decimal("95001.10"),
            )
            yield CryptoTick(
                time=NOW + timedelta(seconds=2),
                last=Decimal("95002.00"),
                bid=Decimal("95001.90"),
                ask=Decimal("95002.10"),
            )
        finally:
            closed = True

    client = _make_client(tmp_path, crypto_stream_factory=infinite_stream)
    resp = client.get("/api/crypto/stream", params={"symbol": "BTCUSDT"})
    assert resp.status_code == 200
    events = _parse_sse(resp.text)
    assert events[0] == ("status", {"state": "connected", "symbol": "BTCUSDT"})
    assert len(events) == 2
    assert closed is True


def test_crypto_stream_defaults_to_gateio_websocket_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import desk.entrypoints.api.routes.crypto as crypto_routes

    calls: list[tuple[str, GateCategory]] = []

    async def fake_ws_stream(
        symbol: str,
        *,
        category: GateCategory = "linear",
        is_disconnected: Callable[[], Awaitable[bool]] | None = None,
    ) -> AsyncIterator[CryptoTick | GateMarketDataError]:
        del is_disconnected
        calls.append((symbol, category))
        yield CryptoTick(
            time=NOW,
            last=Decimal("48886.3"),
            bid=Decimal("48886.3"),
            ask=Decimal("48886.4"),
        )

    monkeypatch.setattr(crypto_routes, "stream_gate_ws_ticks", fake_ws_stream)

    client = _make_client(tmp_path)
    resp_perp = client.get("/api/crypto/stream", params={"symbol": "BTCUSDT"})
    assert resp_perp.status_code == 200
    resp_spot = client.get("/api/crypto/stream", params={"symbol": "ETHUSDT_SPOT"})
    assert resp_spot.status_code == 200

    assert calls == [("BTCUSDT", "linear"), ("ETHUSDT_SPOT", "spot")]
    assert _parse_sse(resp_perp.text) == [
        ("status", {"state": "connected", "symbol": "BTCUSDT"}),
        (
            "tick",
            {
                "time": "2026-03-20T12:00:00Z",
                "last": "48886.30",
                "bid": "48886.30",
                "ask": "48886.40",
            },
        ),
    ]


# --- M9h: GET /api/crypto/account & POST /api/crypto/run-step ------------------------------


_FAST_BREAKOUT_SPEC = """
name: crypto_fast_breakout
version: 1
source: "Test deterministic 4H channel breakout"
pairs: [BTCUSDT, ETHUSDT]
timeframe: H4
direction: both
entry:
  block: channel_breakout
  params: {lookback: 5}
filters: []
stop:
  block: channel_opposite
  params: {}
exits:
  - block: opposite_signal
    params: {}
tunable:
  entry.params.lookback: [3, 10]
missing_blocks: []
"""


def _write_breakout_strategy(tmp_path: Path) -> Path:
    strat_root = tmp_path / "strategies"
    crypto_dir = strat_root / "crypto"
    crypto_dir.mkdir(parents=True, exist_ok=True)
    (crypto_dir / "crypto_fast_breakout.yaml").write_text(_FAST_BREAKOUT_SPEC, encoding="utf-8")
    return strat_root


def _breakout_bars(
    *,
    last_bar_open: datetime,
    count: int = 25,
    trigger_breakout_on_last: bool = True,
    step_hours: int = 4,
) -> pd.DataFrame:
    """Build `count` H4 bars ending at `last_bar_open`. If `trigger_breakout_on_last` is True,
    bar `count - 1` breaks cleanly above the previous 5-bar high (70_500 -> 72_000)."""
    times = [last_bar_open - timedelta(hours=step_hours * (count - 1 - i)) for i in range(count)]
    rows: list[dict[str, float]] = []
    for i in range(count):
        if trigger_breakout_on_last and i == count - 1:
            o, h, low, c = 70_200.0, 72_300.0, 70_100.0, 72_000.0
        else:
            o, h, low, c = 70_000.0, 70_500.0, 69_500.0, 70_000.0
        rows.append(
            {
                "bid_open": o,
                "bid_high": h,
                "bid_low": low,
                "bid_close": c,
                "ask_open": o + 10.0,
                "ask_high": h + 10.0,
                "ask_low": low + 10.0,
                "ask_close": c + 10.0,
                "volume": 50.0,
            }
        )
    idx = pd.DatetimeIndex(times, name="time", tz="UTC")
    return pd.DataFrame(rows, index=idx)


def _gateio_klines_from_frame(frame: pd.DataFrame) -> GatePublicMarketData:
    def fake_get(url: str, params: dict[str, str | int]) -> Any:
        del params
        if url.endswith("/futures/usdt/candlesticks"):
            rows = []
            times = pd.DatetimeIndex(frame.index)
            for i, (_, row) in enumerate(frame.iterrows()):
                ts_dt = times[i].to_pydatetime()
                rows.append(
                    {
                        "t": int(ts_dt.timestamp()),
                        "v": int(row["volume"]),
                        "o": str(row["bid_open"]),
                        "h": str(row["bid_high"]),
                        "l": str(row["bid_low"]),
                        "c": str(row["bid_close"]),
                    }
                )
            return rows
        raise AssertionError(f"unexpected url {url}")

    return GatePublicMarketData(http_get=fake_get)


def _write_testnet_env(tmp_path: Path, secret: str = "super-secret-value-999") -> Path:
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"GATE_TESTNET_API_KEY=test-key-abc\nGATE_TESTNET_API_SECRET={secret}\n",
        encoding="utf-8",
    )
    return env_file


def test_crypto_account_refuses_live_mode(tmp_path: Path) -> None:
    client = _make_client(
        tmp_path,
        crypto_policy_loader=lambda: _crypto_policy("live"),
        env_path=_write_testnet_env(tmp_path),
    )
    resp = client.get("/api/crypto/account")
    assert resp.status_code == 200
    body = resp.json()
    assert body["connected"] is False
    assert body["configured"] is False
    assert body["account_mode"] == "live"
    assert "refuses live mode" in (body["error"] or "").lower()


def test_crypto_account_unconfigured_when_env_missing(tmp_path: Path) -> None:
    client = _make_client(
        tmp_path,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=tmp_path / "missing.env",
    )
    resp = client.get("/api/crypto/account")
    assert resp.status_code == 200
    body = resp.json()
    assert body["connected"] is False
    assert body["configured"] is False
    assert body["account_mode"] == "testnet"
    assert "GATE_TESTNET_API_KEY" in (body["error"] or "")


def test_crypto_account_returns_balances_and_open_positions_with_stop_verification(
    tmp_path: Path,
) -> None:
    env_file = _write_testnet_env(tmp_path)

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del method, headers, data
        if url.endswith("/futures/usdt/accounts"):
            return {
                "currency": "USDT",
                "total": "10000.00",
                "available": "9200.50",
                "unrealised_pnl": "125.25",
                "position_margin": "750.00",
                "order_margin": "49.50",
                "in_dual_mode": False,
            }
        if url.endswith("/futures/usdt/positions"):
            return [
                {
                    "contract": "BTC_USDT",
                    "size": 100,  # 0.0100 BTC
                    "entry_price": "70000.0",
                    "unrealised_pnl": "125.25",
                },
                {
                    "contract": "ETH_USDT",
                    "size": -10,  # 0.10 ETH
                    "entry_price": "3000.0",
                    "unrealised_pnl": "0",
                },
            ]
        if url.endswith("/futures/usdt/price_orders"):
            return [
                {
                    "id": 42,
                    "initial": {"contract": "BTC_USDT", "reduce_only": True, "close": True},
                    "trigger": {"price": "69000.0", "rule": 2},
                }
            ]
        raise AssertionError(f"unexpected url {url}")

    client = _make_client(
        tmp_path,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=fake_http,
            kill_switch_check=lambda: False,
        ),
    )
    resp = client.get("/api/crypto/account")
    assert resp.status_code == 200
    body = resp.json()
    assert body["connected"] is True
    assert body["configured"] is True
    assert body["account_mode"] == "testnet"
    assert body["currency"] == "USDT"
    assert body["total"] == "10000.00"
    assert body["available"] == "9200.50"
    assert body["unrealised_pnl"] == "125.25"
    assert body["equity"] == "10125.25"
    assert body["position_margin"] == "750.00"
    assert body["order_margin"] == "49.50"
    assert body["in_dual_mode"] is False
    assert body["error"] is None
    assert body["open_positions"] == [
        {
            "symbol": "BTCUSDT",
            "side": "buy",
            "qty": "0.0100",
            "avg_price": "70000.0",
            "stop_loss": "69000.0",
            "unrealised_pnl": "125.25",
            "stop_loss_verified": True,
        },
        {
            "symbol": "ETHUSDT",
            "side": "sell",
            "qty": "0.10",
            "avg_price": "3000.0",
            "stop_loss": None,
            "unrealised_pnl": "0",
            "stop_loss_verified": False,
        },
    ]


def test_crypto_account_scrubs_secret_on_gate_error_and_returns_200(tmp_path: Path) -> None:
    secret = "ultra-secret-gate-token-777"
    env_file = _write_testnet_env(tmp_path, secret=secret)

    def failing_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del method, url, headers, data
        raise GateBrokerError(f"upstream rejected signature for {secret}")

    client = _make_client(
        tmp_path,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=failing_http,
            kill_switch_check=lambda: False,
        ),
    )
    resp = client.get("/api/crypto/account")
    assert resp.status_code == 200
    body = resp.json()
    assert body["connected"] is False
    assert body["configured"] is True
    assert secret not in (body["error"] or "")
    assert "[REDACTED]" in (body["error"] or "")


def test_crypto_run_step_rejects_live_execution_mode_with_422(tmp_path: Path) -> None:
    strat_root = _write_breakout_strategy(tmp_path)
    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
    )
    resp = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "live",
            "bars_source": "stored",
        },
    )
    assert resp.status_code == 422


def test_crypto_run_step_dry_run_with_signal_journals_dry_run_decision(tmp_path: Path) -> None:
    strat_root = _write_breakout_strategy(tmp_path)
    # Last bar opened 4h ago -> closed exactly at NOW
    bars = _breakout_bars(last_bar_open=NOW - timedelta(hours=4), trigger_breakout_on_last=True)
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, bars)

    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=tmp_path / "missing.env",
    )
    resp = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "dry_run",
            "bars_source": "stored",
        },
    )
    assert resp.status_code == 200
    done = _wait_job(client, resp.json()["id"])
    assert done["status"] == "done", done
    res = done["result"]
    assert res["kind"] == "crypto_run_step"
    assert res["strategy"] == "crypto_fast_breakout"
    assert res["symbol"] == "BTCUSDT"
    assert res["timeframe"] == "H4"
    assert res["execution_mode"] == "dry_run"
    assert res["bars_source"] == "stored"
    assert res["bars_evaluated"] == 25
    assert res["halted"] is False
    assert res["warming_up"] is False
    assert res["signal_found"] is True
    assert res["signal_side"] == "buy"
    assert res["outcome"] == "dry_run"
    assert Decimal(res["qty"]) > 0
    assert Decimal(res["entry_price"]) == Decimal("72000.00")
    assert Decimal(res["stop_loss"]) < Decimal(res["entry_price"])
    assert res["client_order_id"] is not None
    assert res["kill_switch_triggered"] is False

    # Verify written to crypto_journal.jsonl and readable via GET /api/crypto/journal
    journal = client.get("/api/crypto/journal").json()
    assert journal["count"] == 1
    assert journal["items"][0]["outcome"] == "dry_run"
    assert journal["items"][0]["symbol"] == "BTCUSDT"
    assert journal["items"][0]["client_order_id"] == res["client_order_id"]


def test_crypto_run_step_dry_run_with_no_signal_returns_signal_found_false(tmp_path: Path) -> None:
    strat_root = _write_breakout_strategy(tmp_path)
    bars = _breakout_bars(last_bar_open=NOW - timedelta(hours=4), trigger_breakout_on_last=False)
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, bars)

    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=tmp_path / "missing.env",
    )
    resp = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "dry_run",
            "bars_source": "stored",
        },
    )
    assert resp.status_code == 200
    done = _wait_job(client, resp.json()["id"])
    assert done["status"] == "done", done
    res = done["result"]
    assert res["signal_found"] is False
    assert res["signal_side"] is None
    assert res["outcome"] is None
    assert res["qty"] == "0"
    assert res["halted"] is False
    assert client.get("/api/crypto/journal").json()["count"] == 0


def test_crypto_run_step_drops_forming_bar_for_zero_lookahead(tmp_path: Path) -> None:
    """Bar 25 (the breakout bar) opened 1h ago for an H4 strategy -> still forming at NOW!
    It MUST be dropped so bars_evaluated == 25 and signal_found == False."""
    strat_root = _write_breakout_strategy(tmp_path)
    # 25 closed flat bars + 1 forming breakout bar opening at NOW - 1h (closes at NOW + 3h)
    closed_flat = _breakout_bars(
        last_bar_open=NOW - timedelta(hours=5), count=25, trigger_breakout_on_last=False
    )
    forming_breakout = pd.DataFrame(
        [
            {
                "bid_open": 70_200.0,
                "bid_high": 72_500.0,
                "bid_low": 70_100.0,
                "bid_close": 72_000.0,
                "ask_open": 70_210.0,
                "ask_high": 72_510.0,
                "ask_low": 70_110.0,
                "ask_close": 72_010.0,
                "volume": 90.0,
            }
        ],
        index=pd.DatetimeIndex([NOW - timedelta(hours=1)], name="time", tz="UTC"),
    )
    combined = pd.concat([closed_flat, forming_breakout])

    current_time = [NOW]
    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        gateio_factory=lambda: _gateio_klines_from_frame(combined),
        env_path=tmp_path / "missing.env",
        clock=lambda: current_time[0],
    )

    # At NOW: forming breakout bar is dropped -> 25 closed bars -> no signal
    r1 = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "dry_run",
            "bars_source": "live",
        },
    )
    assert r1.status_code == 200
    d1 = _wait_job(client, r1.json()["id"])
    assert d1["status"] == "done", d1
    assert d1["result"]["bars_evaluated"] == 25
    assert d1["result"]["signal_found"] is False

    # Advance clock past forming bar's close (NOW + 3h): now all 26 bars are closed -> BUY signal!
    current_time[0] = NOW + timedelta(hours=3)
    r2 = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "dry_run",
            "bars_source": "live",
        },
    )
    assert r2.status_code == 200
    d2 = _wait_job(client, r2.json()["id"])
    assert d2["status"] == "done", d2
    assert d2["result"]["bars_evaluated"] == 26
    assert d2["result"]["signal_found"] is True
    assert d2["result"]["outcome"] == "dry_run"


def test_crypto_run_step_halts_when_kill_switch_engaged(tmp_path: Path) -> None:
    strat_root = _write_breakout_strategy(tmp_path)
    bars = _breakout_bars(last_bar_open=NOW - timedelta(hours=4), trigger_breakout_on_last=True)
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, bars)

    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=tmp_path / "missing.env",
    )

    # 1. Crypto kill switch engaged
    assert client.post("/api/crypto/kill-switch", json={"reason": "manual halt"}).status_code == 200
    r1 = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "dry_run",
            "bars_source": "stored",
        },
    )
    assert r1.status_code == 200
    d1 = _wait_job(client, r1.json()["id"])
    assert d1["status"] == "done", d1
    assert d1["result"]["halted"] is True
    assert d1["result"]["halt_reason"] == "crypto_kill_switch"
    assert d1["result"]["outcome"] is None
    assert d1["result"]["qty"] == "0"
    j1 = client.get("/api/crypto/journal").json()
    assert j1["count"] == 1
    assert j1["items"][0]["outcome"] == "rejected"
    assert j1["items"][0]["kill_switch_triggered"] is True
    assert any("crypto_kill_switch" in r for r in j1["items"][0]["reasons"])

    # 2. Clear crypto switch, engage global switch -> still halted
    assert (
        client.post(
            "/api/crypto/kill-switch/clear",
            json={"confirmation": "CLEAR", "reason": "testing global switch"},
        ).status_code
        == 200
    )
    assert client.post("/api/kill-switch/global", json={"reason": "global halt"}).status_code == 200
    r2 = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "dry_run",
            "bars_source": "stored",
        },
    )
    assert r2.status_code == 200
    d2 = _wait_job(client, r2.json()["id"])
    assert d2["status"] == "done", d2
    assert d2["result"]["halted"] is True
    assert d2["result"]["halt_reason"] == "global_kill_switch"
    assert d2["result"]["outcome"] is None
    j2 = client.get("/api/crypto/journal").json()
    assert j2["count"] == 2
    assert j2["items"][0]["outcome"] == "rejected"
    assert j2["items"][0]["kill_switch_triggered"] is True
    assert any("global_kill_switch" in r for r in j2["items"][0]["reasons"])


def test_crypto_run_step_refuses_live_policy_mode(tmp_path: Path) -> None:
    strat_root = _write_breakout_strategy(tmp_path)
    bars = _breakout_bars(last_bar_open=NOW - timedelta(hours=4), trigger_breakout_on_last=True)
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, bars)

    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("live"),
        env_path=tmp_path / "missing.env",
    )
    resp = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "dry_run",
            "bars_source": "stored",
        },
    )
    assert resp.status_code == 200
    done = _wait_job(client, resp.json()["id"])
    assert done["status"] == "failed"
    assert "refuses live mode" in (done["error"] or "").lower()


def test_crypto_run_step_testnet_fails_when_credentials_missing(tmp_path: Path) -> None:
    strat_root = _write_breakout_strategy(tmp_path)
    bars = _breakout_bars(last_bar_open=NOW - timedelta(hours=4), trigger_breakout_on_last=True)
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, bars)

    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=tmp_path / "missing.env",
    )
    resp = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "testnet",
            "bars_source": "stored",
        },
    )
    assert resp.status_code == 200
    done = _wait_job(client, resp.json()["id"])
    assert done["status"] == "failed"
    assert "GATE_TESTNET_API_KEY" in (done["error"] or "")


def test_crypto_run_step_testnet_refuses_dual_mode_account(tmp_path: Path) -> None:
    strat_root = _write_breakout_strategy(tmp_path)
    bars = _breakout_bars(last_bar_open=NOW - timedelta(hours=4), trigger_breakout_on_last=True)
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, bars)
    env_file = _write_testnet_env(tmp_path)

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del method, headers, data
        if url.endswith("/futures/usdt/accounts"):
            return {
                "user": 1,
                "currency": "USDT",
                "total": "10000",
                "available": "10000",
                "in_dual_mode": True,
            }
        if url.endswith("/futures/usdt/positions"):
            return []
        if url.endswith("/futures/usdt/price_orders"):
            return []
        raise AssertionError(f"unexpected call {url}")

    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=fake_http,
            kill_switch_check=lambda: False,
        ),
    )
    resp = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "testnet",
            "bars_source": "stored",
        },
    )
    assert resp.status_code == 200
    done = _wait_job(client, resp.json()["id"])
    assert done["status"] == "failed"
    assert "dual/hedge" in (done["error"] or "").lower()


def test_crypto_run_step_testnet_executes_verifies_stop_and_journals_filled(
    tmp_path: Path,
) -> None:
    strat_root = _write_breakout_strategy(tmp_path)
    bars = _breakout_bars(last_bar_open=NOW - timedelta(hours=4), trigger_breakout_on_last=True)
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, bars)
    env_file = _write_testnet_env(tmp_path)

    state: dict[str, Any] = {"order_placed": False, "sl_price": None, "contracts": 0}
    http_calls: list[tuple[str, str]] = []

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers
        http_calls.append((method, url))
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return {
                "user": 1,
                "currency": "USDT",
                "total": "10000",
                "available": "10000",
                "unrealised_pnl": "0",
                "in_dual_mode": False,
            }
        if method == "POST" and url.endswith("/futures/usdt/orders"):
            assert data is not None
            state["order_placed"] = True
            state["contracts"] = int(data["size"])
            return {"id": "gate-ord-777", "status": "finished"}
        if method == "POST" and url.endswith("/futures/usdt/price_orders"):
            assert data is not None
            state["sl_price"] = data["trigger"]["price"]
            return {"id": "gate-sl-888"}
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            if not state["order_placed"]:
                return []
            return [
                {
                    "contract": "BTC_USDT",
                    "size": state["contracts"],
                    "entry_price": "72000.00",
                    "unrealised_pnl": "0",
                }
            ]
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            if state["sl_price"] is None:
                return []
            return [
                {
                    "id": "gate-sl-888",
                    "initial": {"contract": "BTC_USDT", "reduce_only": True, "close": True},
                    "trigger": {"price": state["sl_price"], "rule": 2},
                }
            ]
        raise AssertionError(f"unexpected call {method} {url}")

    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=fake_http,
            kill_switch_check=lambda: False,
            clock=lambda: NOW,
        ),
    )
    resp = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "testnet",
            "bars_source": "stored",
        },
    )
    assert resp.status_code == 200
    done = _wait_job(client, resp.json()["id"])
    assert done["status"] == "done", done
    res = done["result"]
    assert res["execution_mode"] == "testnet"
    assert res["halted"] is False
    assert res["signal_found"] is True
    assert res["signal_side"] == "buy"
    assert res["outcome"] == "filled"
    assert Decimal(res["qty"]) > 0
    assert res["kill_switch_triggered"] is False
    assert state["order_placed"] is True
    assert state["sl_price"] is not None

    # Verify filled entry was persisted in crypto_journal.jsonl
    journal = client.get("/api/crypto/journal").json()
    assert journal["count"] == 1
    assert journal["items"][0]["outcome"] == "filled"
    assert journal["items"][0]["symbol"] == "BTCUSDT"
    assert journal["items"][0]["client_order_id"] == res["client_order_id"]


# --- Risk-officer audit fixes (M9h hardening) ----------------------------------------------


def test_crypto_run_step_persists_risk_book_drawdown_and_engages_kill_switch(
    tmp_path: Path,
) -> None:
    res2 = _drawdown_run_step(tmp_path)
    assert res2["kill_engage_failed"] is False
    assert (tmp_path / "runtime" / "KILL_CRYPTO").is_file()


def test_a_kill_flag_write_failure_is_reported_on_the_run_step_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def cannot_write(path: Path, reason: str, now: datetime) -> bool:
        raise OSError("disk full")

    monkeypatch.setattr("desk.entrypoints.api.jobs.runner.write_flag", cannot_write)
    res2 = _drawdown_run_step(tmp_path)
    assert res2["kill_engage_failed"] is True and res2["kill_switch_triggered"] is True
    assert not (tmp_path / "runtime" / "KILL_CRYPTO").exists()


def _drawdown_run_step(tmp_path: Path) -> dict[str, Any]:
    """Blocking #1: peak equity persists across runs; 10,000 -> 8,000 breaches 15% max drawdown,
    blocks order, and engages runtime/KILL_CRYPTO."""
    strat_root = _write_breakout_strategy(tmp_path)
    bar_store = ParquetBarStore(tmp_path / "data")
    # Bar 1: no breakout -> establishes peak_equity=10,000 in durable risk book
    bars_1 = _breakout_bars(last_bar_open=NOW - timedelta(hours=4), trigger_breakout_on_last=False)
    bar_store.write("BTCUSDT", Timeframe.H4, bars_1)
    env_file = _write_testnet_env(tmp_path)

    equity_box = ["10000"]
    orders_placed: list[dict[str, Any]] = []
    current_time = [NOW]

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return {
                "user": 1,
                "currency": "USDT",
                "total": equity_box[0],
                "available": equity_box[0],
                "unrealised_pnl": "0",
                "in_dual_mode": False,
            }
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            return []
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            return []
        if method == "POST" and url.endswith("/futures/usdt/orders"):
            orders_placed.append(data or {})
            return {"id": "unexpected-order"}
        raise AssertionError(f"unexpected call {method} {url}")

    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        clock=lambda: current_time[0],
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=fake_http,
            kill_switch_check=lambda: False,
            clock=lambda: current_time[0],
        ),
    )

    # Run 1 at equity 10,000 -> saves peak_equity=10,000
    r1 = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "testnet",
            "bars_source": "stored",
        },
    )
    assert r1.status_code == 200
    d1 = _wait_job(client, r1.json()["id"])
    assert d1["status"] == "done", d1
    assert (tmp_path / "runtime" / "crypto_risk_book_testnet.json").is_file()

    # Run 2: new closed breakout bar + equity dropped to 8,000 (20% drawdown >= 15% limit)
    current_time[0] = NOW + timedelta(hours=4)
    bars_2 = _breakout_bars(last_bar_open=NOW, trigger_breakout_on_last=True)
    bar_store.write("BTCUSDT", Timeframe.H4, bars_2)
    equity_box[0] = "8000"

    r2 = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "testnet",
            "bars_source": "stored",
        },
    )
    assert r2.status_code == 200
    d2 = _wait_job(client, r2.json()["id"])
    assert d2["status"] == "done", d2
    res2 = d2["result"]
    assert res2["outcome"] == "rejected"
    assert res2["kill_switch_triggered"] is True
    assert any("max_drawdown" in r for r in res2["reasons"])
    assert orders_placed == []
    result: dict[str, Any] = res2
    return result


def test_crypto_run_step_blocks_new_entry_when_same_symbol_position_already_open(
    tmp_path: Path,
) -> None:
    """Blocking #2a: existing open position on same symbol blocks new entry."""
    strat_root = _write_breakout_strategy(tmp_path)
    bars = _breakout_bars(last_bar_open=NOW - timedelta(hours=4), trigger_breakout_on_last=True)
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, bars)
    env_file = _write_testnet_env(tmp_path)
    _seed_owner(tmp_path, "crypto_fast_breakout")
    orders_placed: list[dict[str, Any]] = []

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return {
                "user": 1,
                "currency": "USDT",
                "total": "10000",
                "available": "9500",
                "unrealised_pnl": "0",
                "in_dual_mode": False,
            }
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            return [
                {
                    "contract": "BTC_USDT",
                    "size": 100,
                    "entry_price": "70000.0",
                    "unrealised_pnl": "50.0",
                }
            ]
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            return [
                {
                    "id": 99,
                    "initial": {"contract": "BTC_USDT", "reduce_only": True, "close": True},
                    "trigger": {"price": "69000.0", "rule": 2},
                }
            ]
        if method == "POST":
            orders_placed.append(data or {})
            return {"id": "should-not-place"}
        raise AssertionError(f"unexpected call {method} {url}")

    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=fake_http,
            kill_switch_check=lambda: False,
            clock=lambda: NOW,
        ),
    )

    resp = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "testnet",
            "bars_source": "stored",
        },
    )
    assert resp.status_code == 200
    done = _wait_job(client, resp.json()["id"])
    assert done["status"] == "done", done
    res = done["result"]
    assert res["signal_found"] is False
    assert "open_position_already_exists" in res["reasons"]
    assert orders_placed == []


def test_crypto_run_step_same_bar_idempotency_prevents_duplicate_trade(tmp_path: Path) -> None:
    """Blocking #2b: re-running on the exact same closed bar skips with bar_already_processed."""
    strat_root = _write_breakout_strategy(tmp_path)
    bars = _breakout_bars(last_bar_open=NOW - timedelta(hours=4), trigger_breakout_on_last=True)
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, bars)

    current_time = [NOW]
    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=tmp_path / "missing.env",
        clock=lambda: current_time[0],
    )

    # First run executes dry_run on the bar
    r1 = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "dry_run",
            "bars_source": "stored",
        },
    )
    assert r1.status_code == 200
    d1 = _wait_job(client, r1.json()["id"])
    assert d1["status"] == "done", d1
    assert d1["result"]["signal_found"] is True
    assert d1["result"]["outcome"] == "dry_run"

    # Second run 5 minutes later (still same closed bar!) must NOT trade again
    current_time[0] = NOW + timedelta(minutes=5)
    r2 = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "dry_run",
            "bars_source": "stored",
        },
    )
    assert r2.status_code == 200
    d2 = _wait_job(client, r2.json()["id"])
    assert d2["status"] == "done", d2
    assert d2["result"]["signal_found"] is False
    assert "bar_already_processed" in d2["result"]["reasons"]
    assert client.get("/api/crypto/journal").json()["count"] == 1


def test_crypto_account_and_preflight_scrub_both_api_secret_and_api_key(tmp_path: Path) -> None:
    """Blocking #3: GET /api/crypto/account and POST /api/crypto/preflight scrub both key+secret."""
    api_key = "leak-api-key-123456"
    api_secret = "leak-api-secret-987654"
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"GATE_TESTNET_API_KEY={api_key}\nGATE_TESTNET_API_SECRET={api_secret}\n",
        encoding="utf-8",
    )

    def failing_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del method, url, headers, data
        raise GateBrokerError(f"auth error for key={api_key} secret={api_secret}")

    client = _make_client(
        tmp_path,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=failing_http,
            kill_switch_check=lambda: False,
        ),
    )

    acct = client.get("/api/crypto/account").json()
    assert acct["connected"] is False
    assert api_key not in (acct["error"] or "")
    assert api_secret not in (acct["error"] or "")
    assert "[REDACTED]" in (acct["error"] or "")

    pf = client.post("/api/crypto/preflight").json()
    assert pf["ok"] is False
    assert api_key not in (pf["error"] or "")
    assert api_secret not in (pf["error"] or "")
    assert "[REDACTED]" in (pf["error"] or "")


def test_crypto_run_step_scrubs_api_key_and_secret_from_journal_kill_flag_and_job_error(
    tmp_path: Path,
) -> None:
    """Blocking #3: api_key AND api_secret are scrubbed from journal, KILL_CRYPTO, and job JSON."""
    strat_root = _write_breakout_strategy(tmp_path)
    bars = _breakout_bars(last_bar_open=NOW - timedelta(hours=4), trigger_breakout_on_last=True)
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, bars)

    api_key = "super-sensitive-key-xyz"
    api_secret = "super-sensitive-secret-789"
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"GATE_TESTNET_API_KEY={api_key}\nGATE_TESTNET_API_SECRET={api_secret}\n",
        encoding="utf-8",
    )

    # Case A: SL + rollback failure leaks credentials -> scrubbed from journal & KILL_CRYPTO
    calls_a = [0]
    orders_a: list[int] = []

    def leaky_sl_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers, data
        calls_a[0] += 1
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return {
                "user": 1,
                "currency": "USDT",
                "total": "10000",
                "available": "10000",
                "unrealised_pnl": "0",
                "in_dual_mode": False,
            }
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            return []
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            return []
        if method == "POST" and url.endswith("/futures/usdt/orders") and not orders_a:
            orders_a.append(1)  # only the first order succeeds; the rollback then fails
            return {"id": "ord-1"}
        if method == "POST" and url.endswith("/futures/usdt/price_orders"):
            raise GateBrokerError(f"SL rejected key={api_key} secret={api_secret}")
        if method == "POST" and url.endswith("/futures/usdt/orders"):
            raise GateBrokerError(f"rollback failed key={api_key} secret={api_secret}")
        if method == "DELETE":
            return []
        raise AssertionError(f"unexpected {method} {url}")

    client_a = _make_client(
        tmp_path / "case_a",
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=leaky_sl_http,
            kill_switch_check=lambda: False,
            clock=lambda: NOW,
        ),
    )
    ParquetBarStore(tmp_path / "case_a" / "data").write("BTCUSDT", Timeframe.H4, bars)
    ra = client_a.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "testnet",
            "bars_source": "stored",
        },
    )
    assert ra.status_code == 200
    da = _wait_job(client_a, ra.json()["id"])
    assert da["status"] == "done", da
    assert da["result"]["outcome"] == "emergency_closed"
    assert da["result"]["kill_switch_triggered"] is True

    journal_text = (tmp_path / "case_a" / "runtime" / "crypto_journal.jsonl").read_text("utf-8")
    assert api_key not in journal_text
    assert api_secret not in journal_text
    assert "[REDACTED]" in journal_text

    kill_text = (tmp_path / "case_a" / "runtime" / "KILL_CRYPTO").read_text("utf-8")
    assert api_key not in kill_text
    assert api_secret not in kill_text
    assert "[REDACTED]" in kill_text

    # Case B: unexpected raw RuntimeError leaks key + secret -> scrubbed from runtime/jobs/<id>.json
    def crashing_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del method, url, headers, data
        raise RuntimeError(f"unexpected crash key={api_key} secret={api_secret}")

    client_b = _make_client(
        tmp_path / "case_b",
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=crashing_http,
            kill_switch_check=lambda: False,
            clock=lambda: NOW,
        ),
    )
    ParquetBarStore(tmp_path / "case_b" / "data").write("BTCUSDT", Timeframe.H4, bars)
    rb = client_b.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "testnet",
            "bars_source": "stored",
        },
    )
    assert rb.status_code == 200
    job_id_b = rb.json()["id"]
    db = _wait_job(client_b, job_id_b)
    assert db["status"] == "failed"
    assert api_key not in (db["error"] or "")
    assert api_secret not in (db["error"] or "")
    assert "[REDACTED]" in (db["error"] or "")

    job_file_text = (tmp_path / "case_b" / "runtime" / "jobs" / f"{job_id_b}.json").read_text(
        "utf-8"
    )
    assert api_key not in job_file_text
    assert api_secret not in job_file_text


def test_crypto_run_step_paper_policy_rejects_testnet_execution_mode(tmp_path: Path) -> None:
    """Blocking #4: policy.account_mode='paper' must reject execution_mode='testnet'."""
    strat_root = _write_breakout_strategy(tmp_path)
    bars = _breakout_bars(last_bar_open=NOW - timedelta(hours=4), trigger_breakout_on_last=True)
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, bars)

    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("paper"),
        env_path=_write_testnet_env(tmp_path),
    )
    resp = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "testnet",
            "bars_source": "stored",
        },
    )
    assert resp.status_code == 200
    done = _wait_job(client, resp.json()["id"])
    assert done["status"] == "failed"
    assert "account_mode=testnet" in (done["error"] or "")


def test_crypto_run_step_fails_closed_on_malformed_open_position_non_positive_price(
    tmp_path: Path,
) -> None:
    """Medium #2: open position without valid stop AND avg_price <= 0 must fail closed."""
    strat_root = _write_breakout_strategy(tmp_path)
    bars = _breakout_bars(last_bar_open=NOW - timedelta(hours=4), trigger_breakout_on_last=True)
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, bars)
    env_file = _write_testnet_env(tmp_path)

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del method, headers, data
        if url.endswith("/futures/usdt/accounts"):
            return {
                "user": 1,
                "currency": "USDT",
                "total": "10000",
                "available": "10000",
                "unrealised_pnl": "0",
                "in_dual_mode": False,
            }
        if url.endswith("/futures/usdt/positions"):
            return [
                {
                    "contract": "ETH_USDT",
                    "size": 10,
                    "entry_price": "0",
                    "unrealised_pnl": "0",
                }
            ]
        if url.endswith("/futures/usdt/price_orders"):
            return []
        raise AssertionError(f"unexpected call {url}")

    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=fake_http,
            kill_switch_check=lambda: False,
            clock=lambda: NOW,
        ),
    )
    resp = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "testnet",
            "bars_source": "stored",
        },
    )
    assert resp.status_code == 200
    done = _wait_job(client, resp.json()["id"])
    assert done["status"] == "failed"
    assert "malformed open position" in (done["error"] or "").lower()


def test_crypto_run_step_live_bars_limit_covers_strategy_warmup_bars(tmp_path: Path) -> None:
    """Medium #3: crypto_trend_4h must fetch >= warmup_bars + 50 live bars instead of 500."""
    requested_limits: list[int] = []
    bars = _breakout_bars(
        last_bar_open=NOW - timedelta(hours=4),
        count=803,
        trigger_breakout_on_last=False,
    )

    def fake_get(url: str, params: dict[str, str | int]) -> Any:
        if url.endswith("/futures/usdt/candlesticks"):
            req_limit = int(params.get("limit", 0))
            requested_limits.append(req_limit)
            subset = bars.tail(req_limit)
            rows = []
            times = pd.DatetimeIndex(subset.index)
            for i, (_, row) in enumerate(subset.iterrows()):
                ts_dt = times[i].to_pydatetime()
                rows.append(
                    {
                        "t": int(ts_dt.timestamp()),
                        "v": int(row["volume"]),
                        "o": str(row["bid_open"]),
                        "h": str(row["bid_high"]),
                        "l": str(row["bid_low"]),
                        "c": str(row["bid_close"]),
                    }
                )
            return rows
        raise AssertionError(f"unexpected url {url}")

    client = _make_client(
        tmp_path,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        gateio_factory=lambda: GatePublicMarketData(http_get=fake_get),
        env_path=tmp_path / "missing.env",
    )
    resp = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_trend_4h.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "dry_run",
            "bars_source": "live",
        },
    )
    assert resp.status_code == 200
    done = _wait_job(client, resp.json()["id"])
    assert done["status"] == "done", done
    assert len(requested_limits) == 1
    assert requested_limits[0] >= 650
    assert requested_limits[0] == 803
    assert done["result"]["warming_up"] is False
    assert done["result"]["bars_evaluated"] == 803


def test_crypto_run_step_journals_rejected_for_invalid_stop_distance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Medium #1: Rule 10 journaling when signal fires but stop distance is invalid."""
    from desk.strategies.domain.session import EntryIntent

    strat_root = _write_breakout_strategy(tmp_path)
    bars = _breakout_bars(last_bar_open=NOW - timedelta(hours=4), trigger_breakout_on_last=True)
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, bars)
    monkeypatch.setattr(EntryIntent, "stop_for", lambda self, fill: float("nan"))

    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=tmp_path / "missing.env",
    )
    resp = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "dry_run",
            "bars_source": "stored",
        },
    )
    assert resp.status_code == 200
    done = _wait_job(client, resp.json()["id"])
    assert done["status"] == "done", done
    assert done["result"]["signal_found"] is False
    assert "invalid_stop_distance" in done["result"]["reasons"]

    journal = client.get("/api/crypto/journal").json()
    assert journal["count"] == 1
    assert journal["items"][0]["outcome"] == "rejected"
    assert "invalid_stop_distance" in journal["items"][0]["reasons"]


# --- M9i: POST /api/crypto/validate, manual close/flatten, and open-position exits ---------


def test_crypto_validate_job_returns_walk_forward_stress_and_handles_missing_or_short_bars(
    tmp_path: Path,
) -> None:
    strat_root = _write_breakout_strategy(tmp_path)
    data_root = tmp_path / "data"
    # Fast breakout has warmup_bars = 15 (lookback 5 * 3); 180 bars easily covers 3 folds
    bars = _synthetic_h4_bars(180)
    ParquetBarStore(data_root).write("BTCUSDT", Timeframe.H4, bars)
    ParquetFundingStore(data_root).write("BTCUSDT", _synthetic_funding("BTCUSDT", 90))

    client = _make_client(tmp_path, strategies_root=strat_root)

    # 1. Valid walk-forward + stress test job
    resp = client.post(
        "/api/crypto/validate",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "start_equity": 10_000.0,
            "risk_pct": 0.5,
            "max_leverage": 1.0,
            "n_folds": 3,
        },
    )
    assert resp.status_code == 200, resp.text
    job = resp.json()
    assert job["kind"] == "crypto_validate"
    done = _wait_job(client, job["id"])
    assert done["status"] == "done", done
    res = done["result"]
    assert res["kind"] == "crypto_validate"
    assert res["strategy"] == "crypto_fast_breakout"
    assert res["symbol"] == "BTCUSDT"
    assert res["timeframe"] == "H4"
    assert res["bars_count"] == 180
    assert res["funding_count"] == 90
    assert len(res["walk_forward"]["folds"]) == 3
    assert "monte_carlo" in res["walk_forward"]
    assert len(res["stress_scenarios"]) == 3
    assert isinstance(res["promotion_gate_passed"], bool)
    assert isinstance(res["gate_reasons"], list) and len(res["gate_reasons"]) >= 1

    # 2. Missing bars (ETHUSDT) -> clean failed job pointing to Crypto -> Fetch Gate.io data
    r_missing = client.post(
        "/api/crypto/validate",
        json={"spec": "crypto_fast_breakout.yaml", "symbol": "ETHUSDT", "n_folds": 3},
    )
    assert r_missing.status_code == 200
    d_missing = _wait_job(client, r_missing.json()["id"])
    assert d_missing["status"] == "failed"
    assert "Fetch Gate.io data" in (d_missing["error"] or "")

    # 3. Insufficient bars for n_folds -> clean failed job pointing to Fetch Gate.io data
    ParquetBarStore(data_root).write("ETHUSDT", Timeframe.H4, _synthetic_h4_bars(20))
    r_short = client.post(
        "/api/crypto/validate",
        json={"spec": "crypto_fast_breakout.yaml", "symbol": "ETHUSDT", "n_folds": 4},
    )
    assert r_short.status_code == 200
    d_short = _wait_job(client, r_short.json()["id"])
    assert d_short["status"] == "failed"
    assert "Fetch Gate.io data" in (d_short["error"] or "")

    # 4. Bad symbol / path traversal -> 422
    assert (
        client.post(
            "/api/crypto/validate",
            json={"spec": "crypto_fast_breakout.yaml", "symbol": "EURUSD"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/crypto/validate",
            json={"spec": "../baselines/ma_cross.yaml", "symbol": "BTCUSDT"},
        ).status_code
        == 422
    )


def test_crypto_manual_close_position_safety_audit_and_scrubbing(tmp_path: Path) -> None:
    api_key = "close-route-key-123"
    api_secret = "close-route-secret-999"
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"GATE_TESTNET_API_KEY={api_key}\nGATE_TESTNET_API_SECRET={api_secret}\n",
        encoding="utf-8",
    )

    # 1. Refuses live and paper modes with 403
    for mode in ("live", "paper"):
        c_blocked = _make_client(
            tmp_path / f"close_{mode}",
            crypto_policy_loader=lambda m=mode: _crypto_policy(m),
            env_path=env_file,
        )
        r_blk = c_blocked.post("/api/crypto/positions/BTCUSDT/close")
        assert r_blk.status_code == 403

    # 2. Rejects unknown / FX / spot symbols with 422
    c_val = _make_client(
        tmp_path / "close_val",
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
    )
    for bad_sym in ("EURUSD", "DOGEUSDT", "BTCUSDT_SPOT"):
        assert c_val.post(f"/api/crypto/positions/{bad_sym}/close").status_code == 422

    # 3. Closes testnet position, cancels open orders + trigger orders, writes audit log
    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def ok_http(method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None) -> Any:
        del headers
        calls.append((method, url, data))
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return {"user": 1, "currency": "USDT", "total": "10000", "available": "10000"}
        if method == "DELETE":
            return []
        if method == "POST" and url.endswith("/futures/usdt/orders"):
            return {"id": "closed-ord-1"}
        raise AssertionError(f"unexpected {method} {url}")

    c_ok = _make_client(
        tmp_path / "close_ok",
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=ok_http,
            kill_switch_check=lambda: True,  # must still close when kill switch engaged!
            clock=lambda: NOW,
        ),
    )
    r_ok = c_ok.post("/api/crypto/positions/btcusdt/close")
    assert r_ok.status_code == 200
    body_ok = r_ok.json()
    assert body_ok["ok"] is True
    assert body_ok["symbol"] == "BTCUSDT"
    assert body_ok["error"] is None

    audit_lines = (tmp_path / "close_ok" / "runtime" / "audit.log").read_text("utf-8").splitlines()
    audit_events = [json.loads(line) for line in audit_lines]
    assert any(
        e["event"] == "crypto_position_closed" and e["symbol"] == "BTCUSDT" for e in audit_events
    )

    # 4. Broker error scrubs BOTH api_secret AND api_key
    def leaky_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del method, url, headers, data
        raise GateBrokerError(f"close rejected key={api_key} secret={api_secret}")

    c_err = _make_client(
        tmp_path / "close_err",
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=leaky_http,
            kill_switch_check=lambda: False,
        ),
    )
    r_err = c_err.post("/api/crypto/positions/BTCUSDT/close")
    assert r_err.status_code == 200
    body_err = r_err.json()
    assert body_err["ok"] is False
    assert api_key not in r_err.text
    assert api_secret not in r_err.text
    assert "[REDACTED]" in (body_err["error"] or "")


def test_crypto_flatten_positions_safety_audit_and_scrubbing(tmp_path: Path) -> None:
    api_key = "flatten-route-key-123"
    api_secret = "flatten-route-secret-999"
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"GATE_TESTNET_API_KEY={api_key}\nGATE_TESTNET_API_SECRET={api_secret}\n",
        encoding="utf-8",
    )

    # 1. Refuses live and paper modes with 403
    for mode in ("live", "paper"):
        c_blocked = _make_client(
            tmp_path / f"flat_{mode}",
            crypto_policy_loader=lambda m=mode: _crypto_policy(m),
            env_path=env_file,
        )
        assert c_blocked.post("/api/crypto/positions/flatten").status_code == 403

    # 2. Cancels + closes all testnet positions and writes audit log
    def ok_http(method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None) -> Any:
        del headers, data
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return {"user": 1, "currency": "USDT", "total": "10000", "available": "10000"}
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            return [
                {"contract": "BTC_USDT", "size": 100, "entry_price": "70000"},
                {"contract": "ETH_USDT", "size": -10, "entry_price": "3000"},
            ]
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            return []
        if method == "DELETE":
            return []
        if method == "POST" and url.endswith("/futures/usdt/orders"):
            return {"id": "flat-close-1"}
        raise AssertionError(f"unexpected {method} {url}")

    c_ok = _make_client(
        tmp_path / "flat_ok",
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=ok_http,
            kill_switch_check=lambda: True,
            clock=lambda: NOW,
        ),
    )
    r_ok = c_ok.post("/api/crypto/positions/flatten")
    assert r_ok.status_code == 200
    body_ok = r_ok.json()
    assert body_ok["ok"] is True
    assert body_ok["cancelled_orders"] is True
    assert body_ok["closed_positions"] == ["BTCUSDT", "ETHUSDT"]
    assert body_ok["errors"] == []

    audit_lines = (tmp_path / "flat_ok" / "runtime" / "audit.log").read_text("utf-8").splitlines()
    audit_events = [json.loads(line) for line in audit_lines]
    assert any(
        e["event"] == "crypto_positions_flattened" and e["closed"] == "BTCUSDT,ETHUSDT"
        for e in audit_events
    )

    # 3. Scrubs both api_key and api_secret on error
    def leaky_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers, data
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return {"user": 1, "currency": "USDT", "total": "10000", "available": "10000"}
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            return [{"contract": "BTC_USDT", "size": 100, "entry_price": "70000"}]
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            return []
        if method == "DELETE":
            return []
        if method == "POST" and url.endswith("/futures/usdt/orders"):
            raise GateBrokerError(f"flatten fail key={api_key} secret={api_secret}")
        raise AssertionError(f"unexpected {method} {url}")

    c_err = _make_client(
        tmp_path / "flat_err",
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=leaky_http,
            kill_switch_check=lambda: False,
        ),
    )
    r_err = c_err.post("/api/crypto/positions/flatten")
    assert r_err.status_code == 200
    body_err = r_err.json()
    assert body_err["ok"] is False
    assert api_key not in r_err.text
    assert api_secret not in r_err.text
    assert any("[REDACTED]" in e for e in body_err["errors"])


_TRAIL_STOP_SPEC = """
name: crypto_fast_trail
version: 1
source: "Test deterministic 4H breakout with ATR trailing stop"
pairs: [BTCUSDT, ETHUSDT]
timeframe: H4
direction: both
entry:
  block: channel_breakout
  params: {lookback: 5}
filters: []
stop:
  block: channel_opposite
  params: {}
exits:
  - block: atr_trailing
    params: {period: 5, multiple: 1.0}
tunable:
  entry.params.lookback: [3, 10]
missing_blocks: []
"""


def test_crypto_run_step_manages_open_position_exit_tighter_stop_and_hold(tmp_path: Path) -> None:
    strat_root = _write_breakout_strategy(tmp_path)
    (strat_root / "crypto" / "crypto_fast_trail.yaml").write_text(
        _TRAIL_STOP_SPEC, encoding="utf-8"
    )
    env_file = _write_testnet_env(tmp_path)

    # --- Case 1: Opposite signal triggers exit -> closes open LONG in testnet & dry_run ---
    # 24 flat bars around 70_000, last bar breaks below 69_500 -> short signal -> opposite_signal.
    exit_bars = _breakout_bars(
        last_bar_open=NOW - timedelta(hours=4), count=25, trigger_breakout_on_last=False
    )
    exit_bars.iloc[-1] = {
        "bid_open": 69_800.0,
        "bid_high": 69_900.0,
        "bid_low": 67_500.0,
        "bid_close": 68_000.0,
        "ask_open": 69_810.0,
        "ask_high": 69_910.0,
        "ask_low": 67_510.0,
        "ask_close": 68_010.0,
        "volume": 80.0,
    }

    testnet_calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def exit_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers
        testnet_calls.append((method, url, data))
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return {
                "user": 1,
                "currency": "USDT",
                "total": "10000",
                "available": "9500",
                "in_dual_mode": False,
            }
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            return [{"contract": "BTC_USDT", "size": 100, "entry_price": "70000.0"}]
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            return [
                {
                    "id": 501,
                    "initial": {"contract": "BTC_USDT", "reduce_only": True, "close": True},
                    "trigger": {"price": "67000.0", "rule": 2},
                }
            ]
        if method == "DELETE":
            return []
        if method == "POST" and url.endswith("/futures/usdt/orders"):
            return {"id": "close-pos-1"}
        raise AssertionError(f"unexpected {method} {url}")

    # Testnet exit
    c_exit_tn = _make_client(
        tmp_path / "exit_tn",
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=exit_http,
            kill_switch_check=lambda: False,
            clock=lambda: NOW,
        ),
    )
    ParquetBarStore(tmp_path / "exit_tn" / "data").write("BTCUSDT", Timeframe.H4, exit_bars)
    _seed_owner(tmp_path / "exit_tn", "crypto_fast_breakout")
    r_ex = c_exit_tn.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "testnet",
            "bars_source": "stored",
        },
    )
    assert r_ex.status_code == 200
    d_ex = _wait_job(c_exit_tn, r_ex.json()["id"])
    assert d_ex["status"] == "done", d_ex
    res_ex = d_ex["result"]
    assert res_ex["position_action"] == "closed"
    assert res_ex["outcome"] == "filled"
    assert res_ex["qty"] == "0.0100"
    assert any("position_closed" in r for r in res_ex["reasons"])
    assert any(
        m == "POST" and u.endswith("/futures/usdt/orders") and (d or {}).get("close") is True
        for m, u, d in testnet_calls
    )
    j_ex = c_exit_tn.get("/api/crypto/journal").json()
    assert j_ex["count"] == 2  # the seeded owner fill and the close
    assert j_ex["items"][0]["outcome"] == "filled"

    # Dry-run exit: zero exchange writes!
    dry_writes: list[tuple[str, str]] = []

    def dry_exit_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        if method in ("POST", "DELETE"):
            dry_writes.append((method, url))
        return exit_http(method, url, headers, data)

    c_exit_dry = _make_client(
        tmp_path / "exit_dry",
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=dry_exit_http,
            kill_switch_check=lambda: False,
            clock=lambda: NOW,
        ),
    )
    ParquetBarStore(tmp_path / "exit_dry" / "data").write("BTCUSDT", Timeframe.H4, exit_bars)
    _seed_owner(tmp_path / "exit_dry", "crypto_fast_breakout")
    r_ex_dry = c_exit_dry.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "dry_run",
            "bars_source": "stored",
        },
    )
    assert r_ex_dry.status_code == 200
    d_ex_dry = _wait_job(c_exit_dry, r_ex_dry.json()["id"])
    assert d_ex_dry["status"] == "done", d_ex_dry
    assert d_ex_dry["result"]["position_action"] == "dry_run_close"
    assert d_ex_dry["result"]["outcome"] == "dry_run"
    assert dry_writes == []
    assert c_exit_dry.get("/api/crypto/journal").json()["count"] == 2

    # --- Case 2: ATR trailing proposes strictly tighter stop -> updates stop & journals ---
    # Last bar rises to high=74_000, close=73_800 -> trailing stop ~73_000 > existing 68_000.
    trail_bars = _breakout_bars(
        last_bar_open=NOW - timedelta(hours=4), count=150, trigger_breakout_on_last=False
    )
    trail_bars.iloc[-1] = {
        "bid_open": 73_200.0,
        "bid_high": 74_000.0,
        "bid_low": 73_000.0,
        "bid_close": 73_800.0,
        "ask_open": 73_210.0,
        "ask_high": 74_010.0,
        "ask_low": 73_010.0,
        "ask_close": 73_810.0,
        "volume": 80.0,
    }
    sl_calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def trail_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers
        sl_calls.append((method, url, data))
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return {
                "user": 1,
                "currency": "USDT",
                "total": "10000",
                "available": "9500",
                "in_dual_mode": False,
            }
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            return [{"contract": "BTC_USDT", "size": 100, "entry_price": "70000.0"}]
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            return [
                {
                    "id": 601,
                    "initial": {"contract": "BTC_USDT", "reduce_only": True, "close": True},
                    "trigger": {"price": "68000.0", "rule": 2},
                }
            ]
        if method == "POST" and url.endswith("/futures/usdt/price_orders"):
            return {"id": 602}
        if method == "DELETE" and url.endswith("/futures/usdt/price_orders/601"):
            return {"id": 601}
        raise AssertionError(f"unexpected {method} {url}")

    c_trail = _make_client(
        tmp_path / "trail_tn",
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=trail_http,
            kill_switch_check=lambda: False,
            clock=lambda: NOW,
        ),
    )
    ParquetBarStore(tmp_path / "trail_tn" / "data").write("BTCUSDT", Timeframe.H4, trail_bars)
    _seed_owner(tmp_path / "trail_tn", "crypto_fast_trail")
    r_tr = c_trail.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_trail.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "testnet",
            "bars_source": "stored",
        },
    )
    assert r_tr.status_code == 200
    d_tr = _wait_job(c_trail, r_tr.json()["id"])
    assert d_tr["status"] == "done", d_tr
    res_tr = d_tr["result"]
    assert res_tr["position_action"] == "stop_tightened"
    assert res_tr["outcome"] == "filled"
    assert res_tr["stop_loss"] is not None
    assert Decimal(res_tr["stop_loss"]) > Decimal("68000.0")
    assert Decimal(res_tr["stop_loss"]) < Decimal("73800.0")
    assert any("stop_tightened" in r for r in res_tr["reasons"])
    # Verify place-NEW-before-cancel-OLD
    post_i = next(i for i, (m, u, _) in enumerate(sl_calls) if m == "POST")
    del_i = next(i for i, (m, u, _) in enumerate(sl_calls) if m == "DELETE")
    assert post_i < del_i
    assert c_trail.get("/api/crypto/journal").json()["count"] == 2

    # Dry-run stop tighten: zero writes!
    dry_sl_writes: list[tuple[str, str]] = []

    def dry_trail_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        if method in ("POST", "DELETE"):
            dry_sl_writes.append((method, url))
        return trail_http(method, url, headers, data)

    c_trail_dry = _make_client(
        tmp_path / "trail_dry",
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=dry_trail_http,
            kill_switch_check=lambda: False,
            clock=lambda: NOW,
        ),
    )
    ParquetBarStore(tmp_path / "trail_dry" / "data").write("BTCUSDT", Timeframe.H4, trail_bars)
    _seed_owner(tmp_path / "trail_dry", "crypto_fast_trail")
    r_tr_dry = c_trail_dry.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_trail.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "dry_run",
            "bars_source": "stored",
        },
    )
    assert r_tr_dry.status_code == 200
    d_tr_dry = _wait_job(c_trail_dry, r_tr_dry.json()["id"])
    assert d_tr_dry["status"] == "done", d_tr_dry
    assert d_tr_dry["result"]["position_action"] == "dry_run_stop_tightened"
    assert d_tr_dry["result"]["outcome"] == "dry_run"
    assert dry_sl_writes == []
    assert c_trail_dry.get("/api/crypto/journal").json()["count"] == 2

    # --- Case 3: Hold keeps position (position_action="hold", zero writes) ---
    hold_bars = _breakout_bars(
        last_bar_open=NOW - timedelta(hours=4), count=25, trigger_breakout_on_last=False
    )
    hold_writes: list[tuple[str, str]] = []

    def hold_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        if method in ("POST", "DELETE"):
            hold_writes.append((method, url))
        return exit_http(method, url, headers, data)

    c_hold = _make_client(
        tmp_path / "hold_tn",
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=hold_http,
            kill_switch_check=lambda: False,
            clock=lambda: NOW,
        ),
    )
    ParquetBarStore(tmp_path / "hold_tn" / "data").write("BTCUSDT", Timeframe.H4, hold_bars)
    _seed_owner(tmp_path / "hold_tn", "crypto_fast_breakout")
    r_hold = c_hold.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "testnet",
            "bars_source": "stored",
        },
    )
    assert r_hold.status_code == 200
    d_hold = _wait_job(c_hold, r_hold.json()["id"])
    assert d_hold["status"] == "done", d_hold
    assert d_hold["result"]["position_action"] == "hold"
    assert d_hold["result"]["signal_found"] is False
    assert "open_position_already_exists" in d_hold["result"]["reasons"]
    assert hold_writes == []


_TIME_STOP_SPEC = """
name: crypto_fast_time_stop
version: 1
source: "Test deterministic 1H strategy with 5-bar time stop"
pairs: [BTCUSDT]
timeframe: H1
direction: both
entry:
  block: channel_breakout
  params: {lookback: 5}
filters: []
stop:
  block: channel_opposite
  params: {}
exits:
  - block: time_stop
    params: {bars: 5}
tunable:
  entry.params.lookback: [3, 10]
missing_blocks: []
"""


def test_crypto_run_step_triggers_time_stop_from_journaled_entry_time(tmp_path: Path) -> None:
    strat_root = _write_breakout_strategy(tmp_path)
    (strat_root / "crypto" / "crypto_fast_time_stop.yaml").write_text(
        _TIME_STOP_SPEC, encoding="utf-8"
    )
    env_file = _write_testnet_env(tmp_path)

    # 30 hourly closed bars ending at NOW - 1h; journal records entry 8 hours ago (>= 5 max_bars).
    bars = _bars_frame(30, step_hours=1, base_price=70_000.0, volume=20.0)
    # Shift bars so last bar closes exactly at NOW
    shift = (NOW - timedelta(hours=1)) - bars.index[-1].to_pydatetime()
    bars.index = bars.index + shift

    runtime_dir = tmp_path / "ts_run" / "runtime"
    journal = JsonlCryptoDecisionJournal(runtime_dir / "crypto_journal.jsonl")
    journal.record(
        CryptoDecisionEntry(
            time=NOW - timedelta(hours=8),
            strategy="crypto_fast_time_stop",
            symbol="BTCUSDT",
            side=Side.BUY,
            client_order_id="cid-entry-ts-1",
            outcome="filled",
            qty=Decimal("0.01"),
            entry_price=Decimal("70000.00"),
            stop_loss=Decimal("68000.00"),
            bull_case="initial entry",
            bear_case="initial stop",
            reasons=(),
        )
    )

    closed_called = False

    def ts_http(method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None) -> Any:
        nonlocal closed_called
        del headers
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return {
                "user": 1,
                "currency": "USDT",
                "total": "10000",
                "available": "9500",
                "in_dual_mode": False,
            }
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            return [{"contract": "BTC_USDT", "size": 100, "entry_price": "70000.0"}]
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            return [
                {
                    "id": 901,
                    "initial": {"contract": "BTC_USDT", "reduce_only": True, "close": True},
                    "trigger": {"price": "68000.0", "rule": 2},
                }
            ]
        if method == "DELETE":
            return []
        if method == "POST" and url.endswith("/futures/usdt/orders") and (data or {}).get("close"):
            closed_called = True
            return {"id": "ts-close-1"}
        raise AssertionError(f"unexpected {method} {url}")

    client = _make_client(
        tmp_path / "ts_run",
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=ts_http,
            kill_switch_check=lambda: False,
            clock=lambda: NOW,
        ),
    )
    ParquetBarStore(tmp_path / "ts_run" / "data").write("BTCUSDT", Timeframe.H1, bars)

    r = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_time_stop.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "testnet",
            "bars_source": "stored",
        },
    )
    assert r.status_code == 200
    done = _wait_job(client, r.json()["id"])
    assert done["status"] == "done", done
    assert done["result"]["position_action"] == "closed"
    assert any("time_stop" in reason for reason in done["result"]["reasons"])
    assert closed_called is True


# --- Phase 1: Spot Rules, Spot Paper Broker, Deposits/TWR, SOLUSDT & Capital Cap ----------


def test_crypto_status_exposes_micro_mode_policy_summary(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    resp = client.get("/api/crypto/status")
    assert resp.status_code == 200
    pol = resp.json()["policy"]
    # The summary mirrors whatever the committed policy says (the owner tunes the numbers).
    micro = load_crypto_risk_policy().micro_mode
    assert pol["micro_mode_enabled"] is micro.enabled
    assert pol["micro_equity_threshold_usdt"] == float(micro.equity_threshold_usdt)
    assert pol["micro_capital_cap_usdt"] == float(micro.capital_cap_usdt or 0)
    assert pol["micro_base_risk_pct"] == float(micro.base_risk_pct)
    assert pol["micro_max_risk_pct"] == float(micro.max_risk_pct)
    assert pol["micro_daily_loss_pct"] == float(micro.daily_loss_pct)
    assert pol["micro_weekly_loss_pct"] == float(micro.weekly_loss_pct)
    assert pol["micro_max_drawdown_pct"] == float(micro.max_drawdown_pct)


def test_crypto_spot_rules_live_and_offline_fallback(tmp_path: Path) -> None:
    def live_get(url: str, params: dict[str, str | int]) -> Any:
        del params
        pair = url.rsplit("/", 1)[-1]
        table = {
            "BTC_USDT": {
                "id": "BTC_USDT",
                "fee": "0.2",
                "min_base_amount": "0.000001",
                "min_quote_amount": "3",
                "amount_precision": 6,
                "precision": 1,
                "trade_status": "tradable",
            },
            "ETH_USDT": {
                "id": "ETH_USDT",
                "fee": "0.2",
                "min_base_amount": "0.001",
                "min_quote_amount": "3",
                "amount_precision": 4,
                "precision": 2,
                "trade_status": "tradable",
            },
            "SOL_USDT": {
                "id": "SOL_USDT",
                "fee": "0.2",
                "min_base_amount": "0.001",
                "min_quote_amount": "3",
                "amount_precision": 3,
                "precision": 2,
                "trade_status": "tradable",
            },
        }
        return table[pair]

    c_live = _make_client(
        tmp_path / "live",
        gateio_factory=lambda: GatePublicMarketData(http_get=live_get),
    )
    r_live = c_live.get("/api/crypto/spot-rules")
    assert r_live.status_code == 200
    body = r_live.json()
    assert body["source"] == "live"
    assert body["warning"] is None
    by_sym = {r["symbol"]: r for r in body["rules"]}
    assert set(by_sym) == {"BTCUSDT_SPOT", "ETHUSDT_SPOT", "SOLUSDT_SPOT"}
    assert by_sym["BTCUSDT_SPOT"]["fee_rate"] == "0.002"
    assert by_sym["SOLUSDT_SPOT"]["min_quote_amount"] == "3"
    assert by_sym["SOLUSDT_SPOT"]["tradable"] is True

    # Offline fallback: must return HTTP 200 with conservative defaults and a warning
    def offline_get(url: str, params: dict[str, str | int]) -> Any:
        del url, params
        raise GateMarketDataError("network down")

    c_off = _make_client(
        tmp_path / "off",
        gateio_factory=lambda: GatePublicMarketData(http_get=offline_get),
    )
    r_off = c_off.get("/api/crypto/spot-rules")
    assert r_off.status_code == 200
    off_body = r_off.json()
    assert off_body["source"] == "fallback"
    assert off_body["warning"]
    assert len(off_body["rules"]) == 3
    for rule in off_body["rules"]:
        assert rule["fee_rate"] == "0.002"
        assert rule["min_quote_amount"] == "3"
        assert rule["tradable"] is True


def test_crypto_paper_get_live_mark_offline_fallback_and_reset(tmp_path: Path) -> None:
    from desk.trading.infrastructure.spot_paper_broker import SpotPaperBroker

    def ticker_get(url: str, params: dict[str, str | int]) -> Any:
        if url.endswith("/spot/tickers") and params.get("currency_pair") == "SOL_USDT":
            return [{"currency_pair": "SOL_USDT", "last": "110.00"}]
        raise GateMarketDataError("unexpected")

    client = _make_client(
        tmp_path,
        gateio_factory=lambda: GatePublicMarketData(http_get=ticker_get),
    )

    # Fresh paper account defaults to $20 with active micro-mode limits
    r0 = client.get("/api/crypto/paper")
    assert r0.status_code == 200
    b0 = r0.json()
    assert b0["start_equity_usdt"] == "20.00"
    assert b0["cash_usdt"] == "20.00"
    assert b0["equity_usdt"] == "20.00"
    assert b0["positions"] == []
    assert b0["closed_trades"] == []
    assert b0["win_rate_pct"] is None
    assert b0["avg_r"] is None
    assert b0["effective_limits"]["is_micro_active"] is True
    assert b0["effective_limits"]["risk_pct"] == "1.5"

    # Open a spot position on disk; GET /api/crypto/paper marks it at live ticker $110
    broker = SpotPaperBroker(
        tmp_path / "runtime" / "spot_paper_state.json",
        kill_switch_check=lambda: False,
    )
    broker.open_long(
        symbol="SOLUSDT_SPOT",
        strategy="spot_trend_4h",
        qty=Decimal("0.1"),
        price=Decimal("100"),
        stop_loss=Decimal("95"),
        take_profit=Decimal("120"),
        fee_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
        now=NOW,
    )

    r1 = client.get("/api/crypto/paper")
    assert r1.status_code == 200
    b1 = r1.json()
    assert len(b1["positions"]) == 1
    assert Decimal(b1["unrealised_pnl_usdt"]) == Decimal("1.0")
    assert Decimal(b1["equity_usdt"]) == Decimal("21.0")

    # Reset endpoint validates bounds and resets state
    assert (
        client.post("/api/crypto/paper/reset", json={"start_equity_usdt": "2"}).status_code == 422
    )
    r_reset = client.post("/api/crypto/paper/reset", json={"start_equity_usdt": "35"})
    assert r_reset.status_code == 200
    b_reset = r_reset.json()
    assert b_reset["start_equity_usdt"] == "35"
    assert b_reset["cash_usdt"] == "35"
    assert b_reset["positions"] == []


def test_crypto_deposits_record_and_twr_summary(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # Empty deposits initially
    r0 = client.get("/api/crypto/deposits")
    assert r0.status_code == 200
    assert r0.json()["count"] == 0
    assert r0.json()["summary"]["twr_pct"] == "0.00"

    # Record a $10 deposit paid in 16,500 NGN -> auto-computes 1650.00 NGN/USDT and equity_before=20
    r_post = client.post(
        "/api/crypto/deposits",
        json={
            "kind": "deposit",
            "amount_usdt": "10",
            "ngn_amount": "16500",
            "note": "Binance P2P",
        },
    )
    assert r_post.status_code == 200
    created = r_post.json()
    assert created["entry"]["equity_before_usdt"] == "20.00"
    assert created["entry"]["effective_ngn_rate"] == "1650.00"

    # Querying TWR with current_equity_usdt=30 (no trading PnL, only the $10 top-up) -> 0.00% TWR!
    r_get = client.get("/api/crypto/deposits", params={"current_equity_usdt": "30"})
    assert r_get.status_code == 200
    body = r_get.json()
    assert body["count"] == 1
    assert body["summary"]["total_deposited_usdt"] == "10"
    assert body["summary"]["trading_pnl_usdt"] == "0.00"
    assert body["summary"]["twr_pct"] == "0.00"
    assert body["summary"]["avg_ngn_rate"] == "1650.00"


def test_crypto_solusdt_bars_and_funding_supported(tmp_path: Path) -> None:
    store = ParquetBarStore(tmp_path / "data")
    bars = _bars_frame(5, step_hours=4, base_price=150.0, volume=100.0)
    store.write("SOLUSDT", Timeframe.H4, bars)
    store.write("SOLUSDT_SPOT", Timeframe.H1, bars)
    ParquetFundingStore(tmp_path / "data").write(
        "SOLUSDT",
        [
            FundingRate(
                symbol="SOLUSDT", funding_time=NOW - timedelta(hours=8), rate=Decimal("0.0001")
            )
        ],
    )

    client = _make_client(tmp_path)
    r_bars = client.get("/api/crypto/bars", params={"symbol": "SOLUSDT", "timeframe": "H4"})
    assert r_bars.status_code == 200
    assert r_bars.json()["count"] == 5

    r_spot = client.get("/api/crypto/bars", params={"symbol": "SOLUSDT_SPOT", "timeframe": "H1"})
    assert r_spot.status_code == 200
    assert r_spot.json()["count"] == 5

    r_fund = client.get("/api/crypto/funding", params={"symbol": "SOLUSDT"})
    assert r_fund.status_code == 200
    assert r_fund.json()["count"] == 1


def test_crypto_run_step_caps_equity_with_micro_mode_capital_cap_usdt(tmp_path: Path) -> None:
    from desk.risk.domain.crypto_policy import CryptoMicroMode

    strat_root = _write_breakout_strategy(tmp_path)
    env_file = _write_testnet_env(tmp_path)
    bars = _bars_frame(30, step_hours=4, base_price=70_000.0, volume=20.0)
    shift = (NOW - timedelta(hours=4)) - bars.index[-1].to_pydatetime()
    bars.index = bars.index + shift

    capped_policy = _crypto_policy("testnet").model_copy(
        update={
            "micro_mode": CryptoMicroMode(
                enabled=True,
                equity_threshold_usdt=Decimal("100"),
                capital_cap_usdt=Decimal("20"),
            )
        }
    )

    def cap_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers, data
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return {
                "user": 1,
                "currency": "USDT",
                "total": "1000",
                "available": "1000",
                "in_dual_mode": False,
            }
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            return []
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            return []
        raise AssertionError(f"unexpected {method} {url}")

    client = _make_client(
        tmp_path / "cap_run",
        strategies_root=strat_root,
        crypto_policy_loader=lambda: capped_policy,
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=cap_http,
            kill_switch_check=lambda: False,
            clock=lambda: NOW,
        ),
    )
    ParquetBarStore(tmp_path / "cap_run" / "data").write("BTCUSDT", Timeframe.H4, bars)

    r = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "dry_run",
            "bars_source": "stored",
        },
    )
    assert r.status_code == 200
    done = _wait_job(client, r.json()["id"])
    assert done["status"] == "done", done
    assert done["result"]["equity_usdt"] == "20"


def test_crypto_run_step_capital_cap_tracks_real_drawdown_and_engages_kill_switch(
    tmp_path: Path,
) -> None:
    """Multi-cycle capital_cap_usdt=$20 on $1000 -> $994 exchange balance:
    Cycle 1 sees virtual equity=$20 (offset=$980); Cycle 2 ($994) sees virtual equity=$14
    (30% drawdown vs $20 peak), rejects the breakout trade, and engages KILL_CRYPTO."""
    from desk.risk.domain.crypto_policy import CryptoMicroMode

    strat_root = _write_breakout_strategy(tmp_path)
    env_file = _write_testnet_env(tmp_path)
    bars_cycle1 = _breakout_bars(
        last_bar_open=NOW - timedelta(hours=4), count=25, trigger_breakout_on_last=False
    )
    bars_cycle2 = _breakout_bars(last_bar_open=NOW, count=25, trigger_breakout_on_last=True)

    capped_policy = _crypto_policy("testnet").model_copy(
        update={
            "micro_mode": CryptoMicroMode(
                enabled=True,
                equity_threshold_usdt=Decimal("100"),
                capital_cap_usdt=Decimal("20"),
            )
        }
    )

    exchange_balance = ["1000"]
    current_time = [NOW]

    def multi_cycle_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers, data
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return {
                "user": 1,
                "currency": "USDT",
                "total": exchange_balance[0],
                "available": exchange_balance[0],
                "in_dual_mode": False,
            }
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            return []
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            return []
        raise AssertionError(f"unexpected {method} {url}")

    run_root = tmp_path / "cap_multi"
    client = _make_client(
        run_root,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: capped_policy,
        env_path=env_file,
        clock=lambda: current_time[0],
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=multi_cycle_http,
            kill_switch_check=lambda: False,
            clock=lambda: current_time[0],
        ),
    )
    store = ParquetBarStore(run_root / "data")
    store.write("BTCUSDT", Timeframe.H4, bars_cycle1)

    # Cycle 1: exchange balance = $1000 -> virtual equity anchored at $20
    r1 = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "dry_run",
            "bars_source": "stored",
        },
    )
    assert r1.status_code == 200
    d1 = _wait_job(client, r1.json()["id"])
    assert d1["status"] == "done", d1
    assert d1["result"]["equity_usdt"] == "20"
    assert not (run_root / "runtime" / "KILL_CRYPTO").exists()

    # Cycle 2: 4h later, exchange balance dropped $6 to $994 -> virtual equity is $14 (30% DD!)
    exchange_balance[0] = "994"
    current_time[0] = NOW + timedelta(hours=4)
    store.write("BTCUSDT", Timeframe.H4, bars_cycle2)

    r2 = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "dry_run",
            "bars_source": "stored",
        },
    )
    assert r2.status_code == 200
    d2 = _wait_job(client, r2.json()["id"])
    assert d2["status"] == "done", d2
    res2 = d2["result"]
    assert res2["equity_usdt"] == "14"
    assert res2["outcome"] == "rejected"
    assert res2["kill_switch_triggered"] is True
    assert (run_root / "runtime" / "KILL_CRYPTO").exists()


def test_crypto_deposits_syncs_paper_broker_cash_and_reset_clears_history(
    tmp_path: Path,
) -> None:
    """POST /api/crypto/deposits updates SpotPaperBroker cash immediately so BOTH POST and GET
    see equity=30, trading_pnl=0.00, twr_pct=0.00; reset clears deposit history."""
    client = _make_client(tmp_path)

    # Deposit $10 on fresh $20 paper account
    r_post = client.post(
        "/api/crypto/deposits",
        json={
            "kind": "deposit",
            "amount_usdt": "10",
            "ngn_amount": "16500",
            "note": "top-up",
        },
    )
    assert r_post.status_code == 200
    post_body = r_post.json()
    assert post_body["entry"]["equity_before_usdt"] == "20.00"
    assert Decimal(post_body["summary"]["current_equity_usdt"]) == Decimal("30")
    assert Decimal(post_body["summary"]["trading_pnl_usdt"]) == Decimal("0")
    assert post_body["summary"]["twr_pct"] == "0.00"

    # Immediate GET /api/crypto/deposits (no override param!) MUST agree: equity=30, pnl=0, twr=0
    r_get = client.get("/api/crypto/deposits")
    assert r_get.status_code == 200
    get_body = r_get.json()
    assert get_body["count"] == 1
    assert Decimal(get_body["summary"]["current_equity_usdt"]) == Decimal("30")
    assert Decimal(get_body["summary"]["trading_pnl_usdt"]) == Decimal("0")
    assert get_body["summary"]["twr_pct"] == "0.00"

    # GET /api/crypto/paper also shows $30 cash & equity
    r_paper = client.get("/api/crypto/paper")
    assert r_paper.status_code == 200
    assert Decimal(r_paper.json()["equity_usdt"]) == Decimal("30")
    assert Decimal(r_paper.json()["cash_usdt"]) == Decimal("30")

    # Withdrawal exceeding available cash returns 422
    r_over = client.post(
        "/api/crypto/deposits",
        json={"kind": "withdrawal", "amount_usdt": "35", "note": "too much"},
    )
    assert r_over.status_code == 422

    # Paper reset clears deposit ledger cleanly
    r_reset = client.post("/api/crypto/paper/reset", json={"start_equity_usdt": "25"})
    assert r_reset.status_code == 200
    r_after_reset = client.get("/api/crypto/deposits")
    assert r_after_reset.status_code == 200
    assert r_after_reset.json()["count"] == 0
    assert r_after_reset.json()["items"] == []
    assert r_after_reset.json()["summary"]["twr_pct"] == "0.00"


def test_crypto_run_step_virtual_capital_exhaustion_engages_kill_switch_and_fails_closed(
    tmp_path: Path,
) -> None:
    """When exchange_equity <= stored exchange_offset_usdt (virtual equity <= 0),
    runner immediately engages KILL_CRYPTO and fails closed."""
    from desk.risk.domain.crypto_policy import CryptoMicroMode

    strat_root = _write_breakout_strategy(tmp_path)
    env_file = _write_testnet_env(tmp_path)
    bars = _breakout_bars(
        last_bar_open=NOW - timedelta(hours=4), count=25, trigger_breakout_on_last=False
    )
    capped_policy = _crypto_policy("testnet").model_copy(
        update={
            "micro_mode": CryptoMicroMode(
                enabled=True,
                equity_threshold_usdt=Decimal("100"),
                capital_cap_usdt=Decimal("20"),
            )
        }
    )

    exchange_balance = ["1000"]

    def exhaust_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers, data
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return {
                "user": 1,
                "currency": "USDT",
                "total": exchange_balance[0],
                "available": exchange_balance[0],
                "in_dual_mode": False,
            }
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            return []
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            return []
        raise AssertionError(f"unexpected {method} {url}")

    run_root = tmp_path / "cap_exhaust"
    client = _make_client(
        run_root,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: capped_policy,
        env_path=env_file,
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=exhaust_http,
            kill_switch_check=lambda: False,
            clock=lambda: NOW,
        ),
    )
    ParquetBarStore(run_root / "data").write("BTCUSDT", Timeframe.H4, bars)

    # Cycle 1 anchors offset = 980
    r1 = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "dry_run",
            "bars_source": "stored",
        },
    )
    assert _wait_job(client, r1.json()["id"])["status"] == "done"

    # Cycle 2: exchange drops to $980 (virtual equity = $0) -> KILL_CRYPTO engaged & fails closed
    exchange_balance[0] = "980"
    r2 = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_fast_breakout.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "dry_run",
            "bars_source": "stored",
        },
    )
    d2 = _wait_job(client, r2.json()["id"])
    assert d2["status"] == "failed"
    assert "exhausted" in (d2["error"] or "").lower()
    assert (run_root / "runtime" / "KILL_CRYPTO").exists()


def test_crypto_paper_effective_limits_uses_persisted_peak_equity(tmp_path: Path) -> None:
    """GET /api/crypto/paper uses persisted peak_equity_usdt (not max(start, eq)), so a $20->$30
    gain followed by a drop to $26 triggers anti-martingale halving (13.3% DD >= 10%)."""
    from desk.trading.infrastructure.spot_paper_broker import SpotPaperBroker

    client = _make_client(tmp_path)
    broker = SpotPaperBroker(
        tmp_path / "runtime" / "spot_paper_state.json",
        kill_switch_check=lambda: False,
    )
    broker.open_long(
        symbol="SOLUSDT_SPOT",
        strategy="spot_trend_4h",
        qty=Decimal("0.1"),
        price=Decimal("100"),
        stop_loss=Decimal("80"),
        take_profit=None,
        fee_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
        now=NOW,
    )
    # Mark high at $200 -> equity=$30, peak=$30
    broker.mark_to_market(
        {"SOLUSDT_SPOT": Decimal("200")},
        now=NOW + timedelta(hours=1),
        fee_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
    )
    # Close at $160 -> equity=$26, peak stays $30 -> 13.33% drawdown from peak (>= 10%!)
    broker.close_position(
        "SOLUSDT_SPOT",
        exit_price=Decimal("160"),
        now=NOW + timedelta(hours=2),
        fee_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
    )

    resp = client.get("/api/crypto/paper")
    assert resp.status_code == 200
    limits = resp.json()["effective_limits"]
    assert limits["is_micro_active"] is True
    assert limits["anti_martingale_halved"] is True
    assert limits["risk_pct"] == "0.75"


def test_post_crypto_deposit_rejects_tiny_ngn_rate_without_mutating_paper_broker(
    tmp_path: Path,
) -> None:
    """POST /api/crypto/deposits validates effective_ngn_rate BEFORE mutating SpotPaperBroker."""
    client = _make_client(tmp_path)

    before = client.get("/api/crypto/paper")
    assert before.status_code == 200
    assert Decimal(before.json()["equity_usdt"]) == Decimal("20")

    resp = client.post(
        "/api/crypto/deposits",
        json={"kind": "deposit", "amount_usdt": "100", "ngn_amount": "0.1", "note": "bad rate"},
    )
    assert resp.status_code == 422

    # Paper broker equity and cash must be completely untouched
    after = client.get("/api/crypto/paper")
    assert after.status_code == 200
    assert Decimal(after.json()["equity_usdt"]) == Decimal("20")
    assert Decimal(after.json()["cash_usdt"]) == Decimal("20")

    # Deposits ledger must also remain empty
    deposits = client.get("/api/crypto/deposits")
    assert deposits.status_code == 200
    assert deposits.json()["count"] == 0


def test_get_crypto_deposits_rejects_non_finite_current_equity_query(
    tmp_path: Path,
) -> None:
    """GET /api/crypto/deposits?current_equity_usdt=Infinity returns 422 instead of 500."""
    client = _make_client(tmp_path)

    resp = client.get("/api/crypto/deposits", params={"current_equity_usdt": "Infinity"})
    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# Phase 2 Task 3: MarketMap route, Spot Paper + Fee/RR gate, Validate ablation
# ---------------------------------------------------------------------------


def _spot_policy(
    *,
    mode: Literal["paper", "testnet", "live"] = "testnet",
    micro_enabled: bool = True,
) -> CryptoRiskPolicy:
    from desk.risk.domain.crypto_policy import CryptoMicroMode

    return CryptoRiskPolicy(
        account_mode=mode,
        allowed_pairs=(
            "BTCUSDT",
            "ETHUSDT",
            "SOLUSDT",
            "BTCUSDT_SPOT",
            "ETHUSDT_SPOT",
            "SOLUSDT_SPOT",
        ),
        per_trade=CryptoPerTrade(
            risk_pct=Decimal("0.5"),
            max_risk_pct=Decimal("1.0"),
            min_stop_pct=Decimal("0.1"),
        ),
        leverage=CryptoLeverage(
            default_leverage=Decimal("1"),
            max_leverage=Decimal("2"),
        ),
        loss_limits=CryptoLossLimits(
            daily_loss_pct=Decimal("3.0"),
            weekly_loss_pct=Decimal("6.0"),
            max_drawdown_pct=Decimal("15.0"),
        ),
        exposure=CryptoExposure(
            max_open_positions=2,
            max_group_risk_pct=Decimal("1.5"),
            correlated_groups={
                "all": (
                    "BTCUSDT",
                    "ETHUSDT",
                    "SOLUSDT",
                    "BTCUSDT_SPOT",
                    "ETHUSDT_SPOT",
                    "SOLUSDT_SPOT",
                )
            },
        ),
        kill_switch=CryptoKillSwitch(
            flag_file=Path("runtime/KILL_CRYPTO"),
            global_flag_file=Path("runtime/KILL"),
        ),
        micro_mode=CryptoMicroMode(
            enabled=micro_enabled,
            equity_threshold_usdt=Decimal("100"),
            base_risk_pct=Decimal("1.5"),
            max_risk_pct=Decimal("3.0"),
            min_fee_multiple=Decimal("8"),
            min_reward_risk=Decimal("1.5"),
        ),
    )


def _synthetic_tf_bars(
    count: int,
    *,
    step: timedelta,
    start: datetime = datetime(2026, 1, 1, 0, 0, tzinfo=UTC),
    start_price: float = 60_000.0,
    drift: float = 35.0,
    amp: float = 1200.0,
) -> pd.DataFrame:
    times = [start + step * i for i in range(count)]
    rows: list[dict[str, float]] = []
    for i in range(count):
        mid = start_price + i * drift + math.sin(i / 6.0) * amp
        spread = 10.0
        bid_o = mid - spread / 2
        bid_c = mid + 15.0 - spread / 2
        bid_h = max(bid_o, bid_c) + 250.0
        bid_l = min(bid_o, bid_c) - 250.0
        rows.append(
            {
                "bid_open": bid_o,
                "bid_high": bid_h,
                "bid_low": bid_l,
                "bid_close": bid_c,
                "ask_open": bid_o + spread,
                "ask_high": bid_h + spread,
                "ask_low": bid_l + spread,
                "ask_close": bid_c + spread,
                "volume": 100.0 + (i % 7) * 25.0,
            }
        )
    idx = pd.DatetimeIndex(times, name="time", tz="UTC")
    return pd.DataFrame(rows, index=idx)


def test_market_map_stored_spot_and_mtf(tmp_path: Path) -> None:
    """GET /api/crypto/market-map computes causal MarketMap and optional MTF alignment."""
    store = ParquetBarStore(tmp_path / "data")
    base = datetime(2025, 11, 1, 0, 0, tzinfo=UTC)
    store.write(
        "BTCUSDT_SPOT",
        Timeframe.D1,
        _synthetic_tf_bars(60, step=timedelta(days=1), start=base, drift=120.0, amp=600.0),
    )
    store.write(
        "BTCUSDT_SPOT",
        Timeframe.H4,
        _synthetic_tf_bars(
            120, step=timedelta(hours=4), start=base + timedelta(days=30), drift=25.0
        ),
    )
    store.write(
        "BTCUSDT_SPOT",
        Timeframe.H1,
        _synthetic_tf_bars(
            120, step=timedelta(hours=1), start=base + timedelta(days=45), drift=8.0
        ),
    )

    client = _make_client(tmp_path)
    resp = client.get(
        "/api/crypto/market-map",
        params={
            "symbol": "BTCUSDT_SPOT",
            "timeframe": "H4",
            "source": "stored",
            "limit": 100,
            "include_mtf": "true",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["symbol"] == "BTCUSDT_SPOT"
    assert body["timeframe"] == "H4"
    assert body["source"] == "stored"
    assert body["as_of_time"] is not None
    assert body["close"] is not None
    assert body["trend"] in ("up", "down", "range")
    assert isinstance(body["swings"], list)
    assert isinstance(body["breaks"], list)
    assert isinstance(body["zones"], list)
    assert "ratio" in body["volume"]
    assert "poc" in body["volume"]
    assert "high_volume_nodes" in body["volume"]
    assert "funding_rate" in body["positioning"]
    assert "crowded_longs" in body["positioning"]
    assert "leveraged_squeeze_risk" in body["positioning"]
    assert "regime" in body["momentum"]
    assert "adx" in body["momentum"]
    assert body["mtf"] is not None
    assert body["mtf"]["d1_trend"] in ("up", "down", "range")
    assert body["mtf"]["h4_trend"] in ("up", "down", "range")
    assert body["mtf"]["h1_trend"] in ("up", "down", "range")
    assert isinstance(body["mtf"]["aligned_long"], bool)
    assert isinstance(body["mtf"]["pullback_long_setup"], bool)
    assert isinstance(body["mtf"]["reason"], str)


def test_market_map_live_with_funding_oi_and_nonfatal_warning(tmp_path: Path) -> None:
    """Live MarketMap fetches spot klines + perp funding/OI; degrades cleanly on fetch error."""
    calls: list[str] = []
    fail_positioning = [False]

    def fake_http(url: str, params: dict[str, str | int]) -> Any:
        calls.append(url)
        if url.endswith("/spot/candlesticks"):
            base = int((NOW - timedelta(hours=4 * 60)).timestamp())
            return [
                [
                    str(base + i * 14400),
                    "100000",
                    str(70000 + i * 50),
                    str(70200 + i * 50),
                    str(69800 + i * 50),
                    str(69950 + i * 50),
                    "12.5",
                    "true",
                ]
                for i in range(60)
            ]
        if url.endswith("/futures/usdt/funding_rate"):
            if fail_positioning[0]:
                raise GateMarketDataError("funding upstream timeout")
            ts = int((NOW - timedelta(hours=4)).timestamp())
            return [{"t": ts, "r": "0.0007"}]
        if url.endswith("/futures/usdt/contract_stats"):
            if fail_positioning[0]:
                raise GateMarketDataError("oi upstream timeout")
            t0 = int((NOW - timedelta(hours=4 * 30)).timestamp())
            t1 = int((NOW - timedelta(hours=4)).timestamp())
            return [
                {"time": t0, "open_interest": "1000", "open_interest_usd": "70000000"},
                {"time": t1, "open_interest": "1200", "open_interest_usd": "85000000"},
            ]
        raise AssertionError(f"unexpected url {url}")

    client = _make_client(
        tmp_path,
        gateio_factory=lambda: GatePublicMarketData(http_get=fake_http),
    )

    resp = client.get(
        "/api/crypto/market-map",
        params={"symbol": "BTCUSDT_SPOT", "timeframe": "H4", "source": "live", "limit": 60},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["warning"] is None
    assert body["positioning"]["funding_rate"] == "0.0007"
    assert body["positioning"]["crowded_longs"] is True
    assert any(u.endswith("/futures/usdt/funding_rate") for u in calls)
    assert any(u.endswith("/futures/usdt/contract_stats") for u in calls)

    # Now simulate funding & OI failure: response must remain 200 with non-fatal warning
    fail_positioning[0] = True
    resp2 = client.get(
        "/api/crypto/market-map",
        params={"symbol": "BTCUSDT_SPOT", "timeframe": "H4", "source": "live", "limit": 60},
    )
    assert resp2.status_code == 200
    body2 = resp2.json()
    assert body2["warning"] is not None
    assert body2["positioning"]["funding_rate"] is None


def test_market_map_rejects_invalid_symbol_and_limit(tmp_path: Path) -> None:
    """GET /api/crypto/market-map validates symbol and limit bounds."""
    client = _make_client(tmp_path)
    assert client.get("/api/crypto/market-map", params={"symbol": "EURUSD"}).status_code == 422
    assert client.get("/api/crypto/market-map", params={"limit": 10}).status_code == 422


def test_run_step_rejects_mismatched_execution_mode_and_symbol(tmp_path: Path) -> None:
    """Fail-closed: testnet rejects *_SPOT; spot_paper rejects non-spot symbols."""
    client = _make_client(tmp_path, crypto_policy_loader=lambda: _spot_policy())

    r_testnet_spot = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "spot_trend_continuation_4h.yaml",
            "symbol": "BTCUSDT_SPOT",
            "execution_mode": "testnet",
            "bars_source": "stored",
        },
    )
    assert r_testnet_spot.status_code == 422

    r_paper_perp = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "crypto_trend_4h.yaml",
            "symbol": "BTCUSDT",
            "execution_mode": "spot_paper",
            "bars_source": "stored",
        },
    )
    assert r_paper_perp.status_code == 422


def _write_spot_breakout_spec(
    strategies_root: Path,
    *,
    filename: str = "spot_test_breakout.yaml",
    name: str = "spot_test_breakout",
    direction: Literal["long", "short", "both"] = "long",
    atr_multiple: float = 2.0,
) -> None:
    crypto_dir = strategies_root / "crypto"
    crypto_dir.mkdir(parents=True, exist_ok=True)
    (crypto_dir / filename).write_text(
        f"""
name: {name}
version: 1
source: test
pairs: [BTCUSDT_SPOT]
timeframe: H4
direction: {direction}
entry:
  block: channel_breakout
  params:
    lookback: 5
filters: []
stop:
  block: atr_stop
  params:
    period: 5
    multiple: {atr_multiple}
exits:
  - block: atr_trailing
    params:
      period: 5
      multiple: 3.0
tunable:
  entry.params.lookback: [3, 20]
missing_blocks: []
""".strip()
        + "\n",
        encoding="utf-8",
    )


def _breakout_spot_bars(
    *,
    count: int = 160,
    base_price: float = 100.0,
    range_half: float = 2.0,
    breakout_jump: float = 5.0,
    end_time: datetime = NOW,
) -> pd.DataFrame:
    """Create bars where the last closed bar breaks strictly above/below the prior 5-bar range."""
    times = [end_time - timedelta(hours=4 * (count - i)) for i in range(count)]
    rows: list[dict[str, float]] = []
    for i in range(count):
        if i == count - 1:
            o = base_price
            c = base_price + breakout_jump
            h = max(o, c) + range_half * 0.2
            l_px = min(o, c) - range_half * 0.2
        else:
            o = base_price
            c = base_price
            h = base_price + range_half
            l_px = base_price - range_half
        rows.append(
            {
                "bid_open": o,
                "bid_high": h,
                "bid_low": l_px,
                "bid_close": c,
                "ask_open": o,
                "ask_high": h,
                "ask_low": l_px,
                "ask_close": c,
                "volume": 100.0,
            }
        )
    return pd.DataFrame(rows, index=pd.DatetimeIndex(times, name="time", tz="UTC"))


def test_run_step_spot_fee_gate_rejects_tight_stop_in_dry_run_and_spot_paper(
    tmp_path: Path,
) -> None:
    """passes_fee_and_rr_gate rejects spot entries whose target < 8x round-trip fee."""
    strat_root = tmp_path / "strategies"
    # Tiny range -> tiny ATR -> tiny stop distance -> 2R target < 3.2% (8 * 0.4% round-trip fee)
    _write_spot_breakout_spec(strat_root, atr_multiple=0.5)
    store = ParquetBarStore(tmp_path / "data")
    store.write(
        "BTCUSDT_SPOT",
        Timeframe.H4,
        _breakout_spot_bars(base_price=100.0, range_half=0.2, breakout_jump=0.3),
    )

    def offline_http(url: str, params: dict[str, str | int]) -> Any:
        raise GateMarketDataError("offline")

    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _spot_policy(),
        gateio_factory=lambda: GatePublicMarketData(http_get=offline_http),
    )

    for mode in ("dry_run", "spot_paper"):
        resp = client.post(
            "/api/crypto/run-step",
            json={
                "spec": "spot_test_breakout.yaml",
                "symbol": "BTCUSDT_SPOT",
                "execution_mode": mode,
                "bars_source": "stored",
            },
        )
        assert resp.status_code == 200
        job = _wait_job(client, resp.json()["id"])
        assert job["status"] == "done", job.get("error")
        res = job["result"]
        assert res["signal_found"] is True
        assert res["outcome"] == "rejected"
        assert any("fee_gate_failed" in r for r in res["reasons"])

    # Paper broker must still have zero open positions
    paper = client.get("/api/crypto/paper").json()
    assert paper["positions"] == []
    # Journal must record the rejections
    journal = client.get("/api/crypto/journal", params={"symbol": "BTCUSDT_SPOT"}).json()
    # dry_run and spot_paper reject the same bar for the same reason: one row, not two
    assert journal["count"] == 1
    assert all(item["outcome"] == "rejected" for item in journal["items"])


def test_run_step_spot_paper_opens_long_respects_kill_switch_and_marks_to_market(
    tmp_path: Path,
) -> None:
    """spot_paper mode respects KILL_CRYPTO, opens long via SpotPaperBroker, and marks-to-market."""
    strat_root = tmp_path / "strategies"
    # Wide range -> ~4% stop -> 2R target = ~8% >> 3.2% fee gate
    _write_spot_breakout_spec(strat_root, atr_multiple=1.0)
    store = ParquetBarStore(tmp_path / "data")
    store.write(
        "BTCUSDT_SPOT",
        Timeframe.H4,
        _breakout_spot_bars(base_price=100.0, range_half=2.0, breakout_jump=5.0),
    )

    def rules_http(url: str, params: dict[str, str | int]) -> Any:
        if "/spot/currency_pairs/" in url:
            return {
                "id": "BTC_USDT",
                "fee": "0.2",
                "min_base_amount": "0.000001",
                "min_quote_amount": "3",
                "amount_precision": 6,
                "precision": 1,
                "trade_status": "tradable",
            }
        raise GateMarketDataError("offline")

    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _spot_policy(),
        gateio_factory=lambda: GatePublicMarketData(http_get=rules_http),
    )
    # Give SpotPaperBroker $50 so 1.5% risk ($0.75) on ~4% stop -> ~$18 notional (> $3 min_quote)
    reset_resp = client.post("/api/crypto/paper/reset", json={"start_equity_usdt": "50"})
    assert reset_resp.status_code == 200

    # 1. Engage KILL_CRYPTO -> must halt and open 0 positions
    client.post("/api/crypto/kill-switch", json={"reason": "test halt"})
    r_killed = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "spot_test_breakout.yaml",
            "symbol": "BTCUSDT_SPOT",
            "execution_mode": "spot_paper",
            "bars_source": "stored",
        },
    )
    j_killed = _wait_job(client, r_killed.json()["id"])
    assert j_killed["status"] == "done", j_killed.get("error")
    assert j_killed["result"]["halted"] is True
    assert client.get("/api/crypto/paper").json()["positions"] == []

    # 2. Clear KILL_CRYPTO -> opens long position in SpotPaperBroker
    client.post(
        "/api/crypto/kill-switch/clear",
        json={"confirmation": "CLEAR", "reason": "resume test"},
    )
    r_open = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "spot_test_breakout.yaml",
            "symbol": "BTCUSDT_SPOT",
            "execution_mode": "spot_paper",
            "bars_source": "stored",
        },
    )
    j_open = _wait_job(client, r_open.json()["id"])
    assert j_open["status"] == "done", j_open.get("error")
    res = j_open["result"]
    assert res["execution_mode"] == "spot_paper"
    assert res["signal_found"] is True
    assert res["outcome"] == "filled"
    assert Decimal(res["qty"]) > 0
    assert Decimal(res["stop_loss"]) < Decimal(res["entry_price"])

    paper = client.get("/api/crypto/paper").json()
    assert len(paper["positions"]) == 1
    assert paper["positions"][0]["symbol"] == "BTCUSDT_SPOT"

    # 3. Append a bar that plunges below stop_loss -> next cycle marks-to-market & auto-closes SL
    bars_after = _breakout_spot_bars(
        base_price=100.0, range_half=2.0, breakout_jump=5.0, end_time=NOW
    )
    crash_ts = pd.Timestamp(NOW)
    crash_row = pd.DataFrame(
        [
            {
                "bid_open": 100.0,
                "bid_high": 100.0,
                "bid_low": 80.0,
                "bid_close": 85.0,
                "ask_open": 100.0,
                "ask_high": 100.0,
                "ask_low": 80.0,
                "ask_close": 85.0,
                "volume": 200.0,
            }
        ],
        index=pd.DatetimeIndex([crash_ts], name="time", tz="UTC"),
    )
    store.write("BTCUSDT_SPOT", Timeframe.H4, pd.concat([bars_after, crash_row]))

    # Advance clock by 4h so crash_row is closed
    client2 = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _spot_policy(),
        gateio_factory=lambda: GatePublicMarketData(http_get=rules_http),
        clock=lambda: NOW + timedelta(hours=4),
    )
    r_mtm = client2.post(
        "/api/crypto/run-step",
        json={
            "spec": "spot_test_breakout.yaml",
            "symbol": "BTCUSDT_SPOT",
            "execution_mode": "spot_paper",
            "bars_source": "stored",
        },
    )
    j_mtm = _wait_job(client2, r_mtm.json()["id"])
    assert j_mtm["status"] == "done", j_mtm.get("error")
    paper_after = client2.get("/api/crypto/paper").json()
    assert paper_after["positions"] == []
    assert paper_after["trade_count"] == 1
    assert paper_after["closed_trades"][0]["exit_reason"] == "stop_loss"


def test_run_step_spot_paper_rejects_short_signal(tmp_path: Path) -> None:
    """Spot paper mode is long-only and rejects short signals cleanly."""
    strat_root = tmp_path / "strategies"
    _write_spot_breakout_spec(strat_root, direction="short", atr_multiple=1.0)
    store = ParquetBarStore(tmp_path / "data")
    # Negative breakout_jump triggers a short donchian breakout
    store.write(
        "BTCUSDT_SPOT",
        Timeframe.H4,
        _breakout_spot_bars(base_price=100.0, range_half=2.0, breakout_jump=-5.0),
    )
    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _spot_policy(),
    )
    resp = client.post(
        "/api/crypto/run-step",
        json={
            "spec": "spot_test_breakout.yaml",
            "symbol": "BTCUSDT_SPOT",
            "execution_mode": "spot_paper",
            "bars_source": "stored",
        },
    )
    assert resp.status_code == 200
    job = _wait_job(client, resp.json()["id"])
    assert job["status"] == "done", job.get("error")
    assert job["result"]["outcome"] == "rejected"
    assert "spot_long_only" in job["result"]["reasons"]
    assert client.get("/api/crypto/paper").json()["positions"] == []


def test_crypto_validate_spot_returns_random_entry_and_ablation(tmp_path: Path) -> None:
    """POST /api/crypto/validate accepts *_SPOT and returns random_entry & ablation results."""
    store = ParquetBarStore(tmp_path / "data")
    store.write("BTCUSDT_SPOT", Timeframe.H4, _synthetic_h4_bars(420))

    strat_root = tmp_path / "strategies"
    crypto_dir = strat_root / "crypto"
    crypto_dir.mkdir(parents=True, exist_ok=True)
    (crypto_dir / "spot_val_test.yaml").write_text(
        """
name: spot_val_test
version: 1
source: test
pairs: [BTCUSDT_SPOT]
timeframe: H4
direction: long
entry:
  block: ma_cross
  params:
    fast: 5
    slow: 15
    ma_type: ema
filters:
  - block: trend_filter
    params:
      period: 30
      ma_type: sma
      timeframe: same
stop:
  block: atr_stop
  params:
    period: 14
    multiple: 2.0
exits:
  - block: atr_trailing
    params:
      period: 14
      multiple: 3.0
tunable:
  entry.params.fast: [3, 12]
missing_blocks: []
""".strip()
        + "\n",
        encoding="utf-8",
    )

    client = _make_client(tmp_path, strategies_root=strat_root)
    resp = client.post(
        "/api/crypto/validate",
        json={
            "spec": "spot_val_test.yaml",
            "symbol": "BTCUSDT_SPOT",
            "start_equity": 1000.0,
            "risk_pct": 0.5,
            "max_leverage": 1.0,
            "n_folds": 2,
        },
    )
    assert resp.status_code == 200
    job = _wait_job(client, resp.json()["id"])
    assert job["status"] == "done", job.get("error")
    res = job["result"]
    assert res["symbol"] == "BTCUSDT_SPOT"
    assert res["random_entry"]["trials"] == 20
    assert isinstance(res["random_entry"]["beats_random_median"], bool)
    assert isinstance(res["random_entry"]["beats_random_p90"], bool)
    assert len(res["ablation"]) == 1
    assert res["ablation"][0]["block_name"] == "trend_filter"
    assert isinstance(res["ablation"][0]["helped"], bool)
    assert isinstance(res["ablation"][0]["reason"], str)


def test_crypto_backtest_accepts_spot_symbol(tmp_path: Path) -> None:
    """POST /api/crypto/backtest accepts *_SPOT symbols seamlessly."""
    store = ParquetBarStore(tmp_path / "data")
    store.write("BTCUSDT_SPOT", Timeframe.H4, _synthetic_h4_bars(300))

    strat_root = tmp_path / "strategies"
    _write_spot_breakout_spec(strat_root, filename="spot_bt_test.yaml", name="spot_bt_test")

    client = _make_client(tmp_path, strategies_root=strat_root)
    resp = client.post(
        "/api/crypto/backtest",
        json={
            "spec": "spot_bt_test.yaml",
            "symbol": "BTCUSDT_SPOT",
            "start_equity": 1000.0,
            "risk_pct": 0.5,
            "max_leverage": 1.0,
        },
    )
    assert resp.status_code == 200
    job = _wait_job(client, resp.json()["id"])
    assert job["status"] == "done", job.get("error")
    assert job["result"]["symbol"] == "BTCUSDT_SPOT"
