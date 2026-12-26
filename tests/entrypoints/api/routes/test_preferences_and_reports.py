"""GET/POST /api/preferences and GET /api/reports endpoints."""

import json
from pathlib import Path

from tests.entrypoints.api.api_fixtures import Runtime, make_client, open_session


def _write_report(reports_dir: Path, name: str, *, net_pnl: float = 4.1, trades: int = 2) -> Path:
    reports_dir.mkdir(parents=True, exist_ok=True)
    path = reports_dir / f"{name}.json"
    path.write_text(
        json.dumps(
            {
                "strategy": {
                    "name": "london_breakout",
                    "version": 1,
                    "source": "Morning breakout",
                },
                "pair": "EURUSD",
                "timeframe": "M15",
                "period": {
                    "first_bar": "2024-01-02T00:00:00+00:00",
                    "last_bar": "2024-03-29T21:00:00+00:00",
                    "bars": 500,
                },
                "missing_trade_days": ["2024-01-10"],
                "data_source": "dukascopy",
                "metrics": {
                    "net_pnl": net_pnl,
                    "return_pct": 4.1,
                    "cagr_pct": 16.0,
                    "max_drawdown_pct": 2.0,
                    "sharpe": 1.2,
                    "profit_factor": 1.5,
                    "win_rate_pct": 55.0,
                    "trades": trades,
                    "average_r": 0.4,
                    "exposure_pct": 12.0,
                },
                "baseline_comparison": {
                    "candidate": "london_breakout",
                    "pair": "EURUSD",
                    "timeframe": "M15",
                    "currency": "USD",
                    "candidate_net_pnl": net_pnl,
                    "baseline": "ema_crossover",
                    "baseline_net_pnl": 1.0,
                    "beats": True,
                    "verdict": "beats ema_crossover",
                },
                "skipped": {"risk_too_large": 3},
                "limit_warning": "daily stop approached",
                "limit_breaches": [],
                "trades": [
                    {
                        "side": "buy",
                        "entry_time": "2024-01-03T09:15:00+00:00",
                        "exit_time": "2024-01-03T12:00:00+00:00",
                        "entry_price": 1.1,
                        "exit_price": 1.102,
                        "stop_price": 1.099,
                        "units": 1000,
                        "pnl": 2.0,
                        "exit_reason": "target",
                    }
                ],
                "equity_daily": [
                    {"trade_date": None, "time": "2024-01-02T00:00:00+00:00", "equity": 100.0},
                    {
                        "trade_date": "2024-01-03",
                        "time": "2024-01-03T22:00:00+00:00",
                        "equity": 102.0,
                    },
                    {
                        "trade_date": "2024-01-04",
                        "time": "2024-01-04T22:00:00+00:00",
                        "equity": 104.1,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


def test_preferences_default_and_persist(runtime: Runtime) -> None:
    client = make_client(runtime)
    csrf = open_session(client)
    initial = client.get("/api/preferences")
    assert initial.status_code == 200
    assert initial.json() == {
        "account_balance": "100",
        "wizard_completed": False,
        "account_path": "demo",
    }

    saved = client.post(
        "/api/preferences",
        headers=csrf,
        json={"account_balance": "250.50", "wizard_completed": True, "account_path": "percent"},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json() == {
        "account_balance": "250.50",
        "wizard_completed": True,
        "account_path": "percent",
    }
    assert client.get("/api/preferences").json()["account_balance"] == "250.50"


def test_preferences_reject_invalid_balance(runtime: Runtime) -> None:
    client = make_client(runtime)
    csrf = open_session(client)
    for bad in ("0", "-50", "abc", "NaN", "1000000000"):
        resp = client.post(
            "/api/preferences",
            headers=csrf,
            json={"account_balance": bad, "wizard_completed": False, "account_path": "demo"},
        )
        assert resp.status_code == 422, f"expected 422 for {bad!r}, got {resp.status_code}"


def test_preferences_corrupt_file_falls_back_to_defaults(runtime: Runtime) -> None:
    (runtime.root / "preferences.json").write_text("{broken json", encoding="utf-8")
    resp = make_client(runtime).get("/api/preferences")
    assert resp.status_code == 200
    assert resp.json()["account_balance"] == "100"


def test_reports_list_and_detail(runtime: Runtime) -> None:
    reports_dir = runtime.root / "reports"
    _write_report(reports_dir, "london_breakout-EURUSD-20240101T000000Z", net_pnl=1.0)
    _write_report(reports_dir, "london_breakout-EURUSD-20240401T000000Z", net_pnl=4.1)
    client = make_client(runtime, reports_dir=reports_dir)
    listed = client.get("/api/reports")
    assert listed.status_code == 200
    items = listed.json()
    assert [r["id"] for r in items] == [
        "london_breakout-EURUSD-20240401T000000Z",
        "london_breakout-EURUSD-20240101T000000Z",
    ]
    assert items[0]["strategy"] == "london_breakout"
    assert items[0]["metrics"]["net_pnl"] == 4.1
    assert items[0]["beats_baseline"] is True

    detail = client.get("/api/reports/london_breakout-EURUSD-20240401T000000Z")
    assert detail.status_code == 200
    body = detail.json()
    assert len(body["equity_daily"]) == 3
    assert len(body["trades"]) == 1
    assert body["skipped"] == {"risk_too_large": 3}
    assert body["missing_trade_days_count"] == 1
    assert body["limit_warning"] == "daily stop approached"


def test_reports_detail_rejects_traversal_and_missing(runtime: Runtime) -> None:
    reports_dir = runtime.root / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    secret = runtime.root / "secret.json"
    secret.write_text('{"secret": true}', encoding="utf-8")
    client = make_client(runtime, reports_dir=reports_dir)

    assert client.get("/api/reports/missing").status_code == 404
    assert client.get("/api/reports/..%2Fsecret").status_code == 404
    assert client.get("/api/reports/sub/report").status_code == 404
