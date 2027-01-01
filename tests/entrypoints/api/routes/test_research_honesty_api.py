"""GET /api/research/honesty, and the runs that feed the trial registry."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from desk.entrypoints.api.app import AppConfig, create_app
from desk.market_data.domain.bar import Timeframe
from desk.market_data.infrastructure.funding_store import ParquetFundingStore
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.research.domain.trial import make_trial
from desk.research.infrastructure.trial_store import JsonlTrialStore
from tests.entrypoints.api.routes.test_crypto import (
    _make_client,
    _synthetic_funding,
    _synthetic_h4_bars,
    _wait_job,
    _write_breakout_strategy,
)

NOW = datetime(2025, 1, 1, tzinfo=UTC)


def _client(tmp_path: Path) -> TestClient:
    app = create_app(
        AppConfig(runtime_dir=tmp_path / "runtime", data_root=tmp_path / "data", frontend_dir=None)
    )
    return TestClient(app, base_url="http://127.0.0.1:8765")


def _seed(tmp_path: Path, strategy: str, seeds: range) -> JsonlTrialStore:
    store = JsonlTrialStore(tmp_path / "runtime" / "research_trials.jsonl")
    for seed in seeds:
        returns = np.random.default_rng(seed).normal(0.0004, 0.01, 400)
        store.record(
            make_trial(
                strategy=strategy,
                spec_hash="h",
                symbol="EURUSD",
                timeframe="H1",
                kind="variant",
                recorded_at=NOW,
                data_hash="d",
                params={"variant": seed},
                returns=pd.Series(returns, index=pd.date_range("2022-01-01", periods=400)),
                periods_per_year=252.0,
            )
        )
    return store


def test_honesty_is_empty_before_any_run(tmp_path: Path) -> None:
    body = _client(tmp_path).get("/api/research/honesty").json()
    assert body["families"] == [] and body["trials_recorded"] == 0
    assert body["note"]


def test_honesty_reports_each_family_and_can_pick_one(tmp_path: Path) -> None:
    _seed(tmp_path, "alpha", range(14))
    _seed(tmp_path, "beta", range(2))
    client = _client(tmp_path)
    everything = client.get("/api/research/honesty").json()
    assert [f["strategy"] for f in everything["families"]] == ["alpha", "beta"]
    assert everything["trials_recorded"] == 16
    one = client.get("/api/research/honesty?strategy=alpha").json()
    (alpha,) = one["families"]
    assert alpha["trials"] == 14 and alpha["usable_trials"] == 14
    assert alpha["best_sharpe"] is not None and 0.0 <= alpha["dsr"] <= 1.0
    assert alpha["pbo"] is not None and alpha["pbo_variants"] == 14
    assert alpha["verdict"].startswith("After 14 tries, the best Sharpe")
    assert client.get("/api/research/honesty?strategy=nope").json()["families"] == []


def test_a_crypto_backtest_job_records_one_trial_however_often_it_is_rerun(
    tmp_path: Path,
) -> None:
    strat_root = _write_breakout_strategy(tmp_path)
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, _synthetic_h4_bars(400))
    ParquetFundingStore(tmp_path / "data").write("BTCUSDT", _synthetic_funding("BTCUSDT", 100))
    client = _make_client(tmp_path, strategies_root=strat_root)
    body: dict[str, Any] = {"spec": "crypto_fast_breakout.yaml", "symbol": "BTCUSDT"}
    for _ in range(2):
        resp = client.post("/api/crypto/backtest", json=body)
        assert resp.status_code == 200, resp.text
        assert _wait_job(client, resp.json()["id"])["status"] == "done"
    lines = (tmp_path / "runtime" / "research_trials.jsonl").read_text().splitlines()
    assert len(lines) == 1
    trial = json.loads(lines[0])
    assert trial["strategy"] == "crypto_fast_breakout" and trial["kind"] == "backtest"
    assert trial["symbol"] == "BTCUSDT" and trial["periods_per_year"] == 365.0
    assert trial["data_hash"] and trial["n_obs"] is not None
    honesty = client.get("/api/research/honesty?strategy=crypto_fast_breakout").json()
    assert honesty["families"][0]["trials"] == 1


def test_a_crypto_validate_job_records_its_runs_and_reports_the_consistency_checks(
    tmp_path: Path,
) -> None:
    strat_root = _write_breakout_strategy(tmp_path)
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, _synthetic_h4_bars(400))
    ParquetFundingStore(tmp_path / "data").write("BTCUSDT", _synthetic_funding("BTCUSDT", 100))
    client = _make_client(tmp_path, strategies_root=strat_root)
    resp = client.post(
        "/api/crypto/validate",
        json={"spec": "crypto_fast_breakout.yaml", "symbol": "BTCUSDT", "n_folds": 3},
    )
    done = _wait_job(client, resp.json()["id"])
    assert done["status"] == "done", done
    result = done["result"]
    assert [c["name"] for c in result["consistency"]] == ["lookahead", "warmup"]
    assert result["consistency"][0]["status"] in ("pass", "skipped")
    kinds = [
        json.loads(line)["kind"]
        for line in (tmp_path / "runtime" / "research_trials.jsonl").read_text().splitlines()
    ]
    assert kinds.count("backtest") == 1 and kinds.count("walk_forward") == 1
    assert kinds.count("ablation") == len(result["ablation"])


def test_a_funding_capture_job_records_a_trial_named_for_the_strategy(tmp_path: Path) -> None:
    bars = _synthetic_h4_bars(60)
    for symbol in ("BTCUSDT", "BTCUSDT_SPOT"):
        ParquetBarStore(tmp_path / "data").write(symbol, Timeframe.H4, bars)
    ParquetFundingStore(tmp_path / "data").write(
        "BTCUSDT", _synthetic_funding("BTCUSDT", 25, rate=Decimal("0.0003"))
    )
    client = _make_client(tmp_path)
    resp = client.post(
        "/api/crypto/funding-capture",
        json={"perp_symbol": "BTCUSDT", "timeframe": "H4", "entry_annualized_pct": 15.0},
    )
    assert _wait_job(client, resp.json()["id"])["status"] == "done"
    (line,) = (tmp_path / "runtime" / "research_trials.jsonl").read_text().splitlines()
    trial = json.loads(line)
    assert trial["strategy"] == "funding_capture" and trial["kind"] == "funding_capture"
    assert trial["symbol"] == "BTCUSDT" and trial["params"]["entry_annualized_pct"] == 15.0
