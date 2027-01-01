"""GET /api/research/honesty, and the runs that feed the trial registry."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from desk.entrypoints.api.app import AppConfig, create_app
from desk.entrypoints.api.jobs import runner as runner_module
from desk.market_data.domain.bar import Timeframe
from desk.market_data.infrastructure.funding_store import ParquetFundingStore
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.research.domain import crypto_validation
from desk.research.domain.trial import make_trial
from desk.research.infrastructure.trial_store import JsonlTrialStore
from desk.strategies.domain.consistency import ConsistencyCheck
from tests.entrypoints.api.routes.test_crypto import (
    _make_client,
    _synthetic_funding,
    _synthetic_h4_bars,
    _wait_job,
    _write_breakout_strategy,
)

NOW = datetime(2025, 1, 1, tzinfo=UTC)

_SPOT_FILTERED_SPEC = """
name: spot_val_test
version: 1
source: test
pairs: [BTCUSDT_SPOT]
timeframe: H4
direction: long
entry:
  block: ma_cross
  params: {fast: 5, slow: 15, ma_type: ema}
filters:
  - block: trend_filter
    params: {period: 30, ma_type: sma, timeframe: same}
stop:
  block: atr_stop
  params: {period: 14, multiple: 2.0}
exits:
  - block: atr_trailing
    params: {period: 14, multiple: 3.0}
tunable:
  entry.params.fast: [3, 12]
missing_blocks: []
"""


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
    assert everything["trials_recorded"] == 16 and "Every backtest" in everything["note"]
    one = client.get("/api/research/honesty?strategy=alpha").json()
    (alpha,) = one["families"]
    assert alpha["trials"] == 14 and alpha["usable_trials"] == 14
    assert alpha["best_sharpe"] is not None and 0.0 <= alpha["dsr"] <= 1.0
    assert alpha["pbo"] is not None and alpha["pbo_variants"] == 14
    assert alpha["verdict"].startswith("After 14 tries, the best Sharpe")
    assert one["trials_recorded"] == 14  # the filter's own count
    nothing = client.get("/api/research/honesty?strategy=nope").json()
    assert nothing["families"] == [] and nothing["trials_recorded"] == 0
    assert "nope" in nothing["note"] and "No runs recorded yet" not in nothing["note"]


def test_honesty_says_apart_no_runs_for_this_strategy_and_no_runs_at_all(tmp_path: Path) -> None:
    client = _client(tmp_path)
    empty = client.get("/api/research/honesty?strategy=alpha").json()
    assert "No runs recorded yet" in empty["note"]
    _seed(tmp_path, "beta", range(2))
    other = client.get("/api/research/honesty?strategy=alpha").json()
    assert "No runs recorded for 'alpha'" in other["note"] and other["trials_recorded"] == 0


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
    assert trial["strategy"] == "crypto_fast_breakout" and trial["kinds"] == ["backtest"]
    assert trial["params"] == {} and trial["settings"]["risk_pct"] == 0.5
    assert "start_equity" in trial["settings"]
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
    lines = (tmp_path / "runtime" / "research_trials.jsonl").read_text().splitlines()
    trials = [json.loads(line) for line in lines]
    # Walk-forward here tunes nothing, so it is not a try of its own; the spec has no filters,
    # so there is no ablation: one Validate is one try.
    assert [t["kinds"] for t in trials] == [["backtest"]]
    honesty = client.get("/api/research/honesty?strategy=crypto_fast_breakout").json()
    (family,) = honesty["families"]
    assert family["trials"] == 1 and family["verdict"].startswith("Only 1 try so far")


def test_a_rerun_after_more_data_updates_the_try_instead_of_adding_one(tmp_path: Path) -> None:
    strat_root = _write_breakout_strategy(tmp_path)
    store = ParquetBarStore(tmp_path / "data")
    store.write("BTCUSDT", Timeframe.H4, _synthetic_h4_bars(400))
    ParquetFundingStore(tmp_path / "data").write("BTCUSDT", _synthetic_funding("BTCUSDT", 100))
    client = _make_client(tmp_path, strategies_root=strat_root)
    body: dict[str, Any] = {"spec": "crypto_fast_breakout.yaml", "symbol": "BTCUSDT"}
    assert _wait_job(client, client.post("/api/crypto/backtest", json=body).json()["id"])
    store.write("BTCUSDT", Timeframe.H4, _synthetic_h4_bars(520))
    assert _wait_job(client, client.post("/api/crypto/backtest", json=body).json()["id"])
    honesty = client.get("/api/research/honesty").json()
    (family,) = honesty["families"]
    assert family["trials"] == 1 and honesty["trials_recorded"] == 1
    lines = (tmp_path / "runtime" / "research_trials.jsonl").read_text().splitlines()
    assert len(lines) == 2  # append-only: the older result stays in the file
    assert json.loads(lines[-1])["n_obs"] > json.loads(lines[0])["n_obs"]  # the latest is current


def test_ablation_variants_are_tries_with_their_own_returns(tmp_path: Path) -> None:
    ParquetBarStore(tmp_path / "data").write("BTCUSDT_SPOT", Timeframe.H4, _synthetic_h4_bars(420))
    crypto_dir = tmp_path / "strategies" / "crypto"
    crypto_dir.mkdir(parents=True)
    (crypto_dir / "spot_val_test.yaml").write_text(_SPOT_FILTERED_SPEC, encoding="utf-8")
    client = _make_client(tmp_path, strategies_root=tmp_path / "strategies")
    resp = client.post(
        "/api/crypto/validate",
        json={"spec": "spot_val_test.yaml", "symbol": "BTCUSDT_SPOT", "n_folds": 2},
    )
    done = _wait_job(client, resp.json()["id"])
    assert done["status"] == "done", done
    lines = (tmp_path / "runtime" / "research_trials.jsonl").read_text().splitlines()
    trials = [json.loads(line) for line in lines]
    ablations = [t for t in trials if t["kinds"] == ["ablation"]]
    assert len(ablations) == len(done["result"]["ablation"]) == 1
    assert ablations[0]["params"] == {"without": "trend_filter"}
    assert ablations[0]["n_obs"] is not None and ablations[0]["returns"]
    honesty = client.get("/api/research/honesty?strategy=spot_val_test").json()
    assert honesty["families"][0]["trials"] == 2  # the full strategy and the variant


def test_every_family_is_listed_without_a_filter_funding_capture_included(tmp_path: Path) -> None:
    strat_root = _write_breakout_strategy(tmp_path)
    bars = _synthetic_h4_bars(400)
    for symbol in ("BTCUSDT", "BTCUSDT_SPOT"):
        ParquetBarStore(tmp_path / "data").write(symbol, Timeframe.H4, bars)
    ParquetFundingStore(tmp_path / "data").write("BTCUSDT", _synthetic_funding("BTCUSDT", 100))
    client = _make_client(tmp_path, strategies_root=strat_root)
    resp = client.post(
        "/api/crypto/backtest", json={"spec": "crypto_fast_breakout.yaml", "symbol": "BTCUSDT"}
    )
    assert _wait_job(client, resp.json()["id"])["status"] == "done"
    resp = client.post("/api/crypto/funding-capture", json={"perp_symbol": "BTCUSDT"})
    assert _wait_job(client, resp.json()["id"])["status"] == "done"
    names = [f["strategy"] for f in client.get("/api/research/honesty").json()["families"]]
    assert names == ["crypto_fast_breakout", "funding_capture"]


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
    assert trial["strategy"] == "funding_capture" and trial["kinds"] == ["funding_capture"]
    assert trial["symbol"] == "BTCUSDT" and trial["params"]["entry_annualized_pct"] == 15.0
    assert "allocation_pct" in trial["settings"]


def _validate_with_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *checks: ConsistencyCheck
) -> dict[str, Any]:
    # The crypto engine always builds its session from the real block catalogue, so a leaky
    # test block cannot run through it; the checks themselves are tested in the strategies
    # context. Here the wiring of their verdict into the gate is what counts.
    monkeypatch.setattr(
        runner_module,
        "consistency_on_bars",
        lambda *a, **k: (tuple(checks), "BTCUSDT H4, 400 bars"),
    )
    real = crypto_validation.run_crypto_validation

    def gate_open(*args: Any, **kwargs: Any) -> Any:
        return real(*args, **kwargs).model_copy(
            update={"promotion_gate_passed": True, "gate_reasons": ("all gates passed",)}
        )

    monkeypatch.setattr(runner_module, "run_crypto_validation", gate_open, raising=True)
    strat_root = _write_breakout_strategy(tmp_path)
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, _synthetic_h4_bars(400))
    ParquetFundingStore(tmp_path / "data").write("BTCUSDT", _synthetic_funding("BTCUSDT", 100))
    client = _make_client(tmp_path, strategies_root=strat_root)
    resp = client.post(
        "/api/crypto/validate",
        json={"spec": "crypto_fast_breakout.yaml", "symbol": "BTCUSDT", "n_folds": 3},
    )
    done = _wait_job(client, resp.json()["id"])
    assert done["status"] == "done", done.get("error")
    result: dict[str, Any] = done["result"]
    return result


def test_a_failed_lookahead_check_fails_the_crypto_promotion_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    result = _validate_with_checks(
        tmp_path,
        monkeypatch,
        ConsistencyCheck("lookahead", "fail", "Uses future data: 3 of 60 bars"),
        ConsistencyCheck("warmup", "pass", "fine"),
    )
    assert result["promotion_gate_passed"] is False
    assert "lookahead check failed: Uses future data: 3 of 60 bars" in result["gate_reasons"]


def test_a_failed_warmup_check_fails_the_gate_but_a_warning_does_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    failed = _validate_with_checks(
        tmp_path,
        monkeypatch,
        ConsistencyCheck("lookahead", "pass", "fine"),
        ConsistencyCheck("warmup", "fail", "Signals depend on how much history is loaded"),
    )
    assert failed["promotion_gate_passed"] is False
    assert any(r.startswith("warmup check failed") for r in failed["gate_reasons"])


def test_a_warmup_warning_leaves_the_gate_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    warned = _validate_with_checks(
        tmp_path / "w",
        monkeypatch,
        ConsistencyCheck("lookahead", "pass", "fine"),
        ConsistencyCheck("warmup", "warn", "a few bars differ"),
    )
    assert warned["promotion_gate_passed"] is True
    assert warned["gate_reasons"] == ["all gates passed"]
