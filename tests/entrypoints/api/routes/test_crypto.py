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
from desk.risk.infrastructure.crypto_policy_file import CryptoRiskPolicyError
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
    assert set(by_sym) == {"BTCUSDT", "ETHUSDT", "BTCUSDT_SPOT", "ETHUSDT_SPOT"}
    btc = by_sym["BTCUSDT"]
    assert btc["base"] == "BTC"
    assert btc["quote"] == "USDT"
    assert btc["market_kind"] == "crypto_perp"
    assert btc["min_qty"] == "0.001"
    assert btc["qty_step"] == "0.001"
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
