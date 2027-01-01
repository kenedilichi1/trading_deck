"""Auto-pause and sleeves through the real crypto run-step job (testnet and spot paper)."""

from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi.testclient import TestClient

from desk.market_data.domain.bar import Timeframe
from desk.market_data.infrastructure.gateio_public import GateMarketDataError
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.operations.domain.strategy_pause import paused_entry
from desk.operations.infrastructure.crypto_journal import JsonlCryptoDecisionJournal
from desk.operations.infrastructure.strategy_pause_store import JsonStrategyPauseStore
from desk.risk.domain.crypto_policy import CryptoRiskPolicy, CryptoStrategySleeves
from desk.trading.infrastructure.gateio_broker import GateBroker
from tests.entrypoints.api.routes.test_crypto import (
    NOW,
    _breakout_bars,
    _breakout_spot_bars,
    _crypto_policy,
    _make_client,
    _spot_policy,
    _write_breakout_strategy,
    _write_spot_breakout_spec,
    _write_testnet_env,
)
from tests.entrypoints.api.routes.test_crypto_position_ownership import (
    RUN_STRATEGY,
    Exchange,
    exit_bars,
    journal,
    run_step,
    seed,
)

REASON = "drawdown 10.20R from peak >= 10R"
SPOT_STRATEGY = "spot_test_breakout"


def pause(tmp_path: Path, desk: str, strategy: str) -> None:
    JsonStrategyPauseStore(tmp_path / "runtime" / "crypto_strategy_pauses.json").save(
        paused_entry(None, desk=desk, strategy=strategy, reason=REASON, now=NOW)  # type: ignore[arg-type]
    )


def with_sleeve(policy: CryptoRiskPolicy, pct: str) -> CryptoRiskPolicy:
    return policy.model_copy(
        update={"strategy_sleeves": CryptoStrategySleeves(max_open_risk_pct=Decimal(pct))}
    )


def tn_client(
    tmp_path: Path, exchange: Exchange, bars: pd.DataFrame, policy: CryptoRiskPolicy | None = None
) -> TestClient:
    client = _make_client(
        tmp_path,
        strategies_root=_write_breakout_strategy(tmp_path),
        crypto_policy_loader=lambda: policy or _crypto_policy("testnet"),
        env_path=_write_testnet_env(tmp_path),
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=exchange,
            kill_switch_check=lambda: False,
            clock=lambda: NOW,
        ),
    )
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, bars)
    return client


def entry_bars() -> pd.DataFrame:
    return _breakout_bars(last_bar_open=NOW - timedelta(hours=4), count=25)


def order_writes(exchange: Exchange) -> list[str]:
    return [u for m, u in exchange.writes if m == "POST" and u.endswith("/futures/usdt/orders")]


def test_testnet_unpaused_strategy_enters(tmp_path: Path) -> None:
    exchange = Exchange(open_long=False)
    res = run_step(tn_client(tmp_path, exchange, entry_bars()))
    assert res["outcome"] == "filled"
    assert len(order_writes(exchange)) == 1


def test_testnet_paused_strategy_opens_nothing_and_journals_the_rejection_once(
    tmp_path: Path,
) -> None:
    pause(tmp_path, "testnet", RUN_STRATEGY)
    exchange = Exchange(open_long=False)
    client = tn_client(tmp_path, exchange, entry_bars())
    res = run_step(client)
    assert res["signal_found"] is True and res["outcome"] == "rejected"
    assert res["reasons"][0] == f"strategy_paused: {REASON}"
    assert order_writes(exchange) == []
    run_step(client)  # the same bar again adds no row
    (row,) = journal(client)
    assert row["outcome"] == "rejected" and row["qty"] == "0"
    assert row["reasons"][0] == f"strategy_paused: {REASON}"
    assert Decimal(row["entry_price"]) > 0 and Decimal(row["stop_loss"]) > 0


def test_testnet_pause_of_another_strategy_does_not_block(tmp_path: Path) -> None:
    pause(tmp_path, "testnet", "some_other_strategy")
    pause(tmp_path, "spot_paper", RUN_STRATEGY)  # same name on the other desk
    exchange = Exchange(open_long=False)
    assert run_step(tn_client(tmp_path, exchange, entry_bars()))["outcome"] == "filled"


def test_testnet_paused_strategy_still_manages_and_exits_its_open_position(
    tmp_path: Path,
) -> None:
    pause(tmp_path, "testnet", RUN_STRATEGY)
    exchange = Exchange()
    client = tn_client(tmp_path, exchange, exit_bars())
    seed(tmp_path / "runtime", RUN_STRATEGY, 20)
    res = run_step(client)
    assert res["position_action"] == "closed"
    assert len(order_writes(exchange)) == 1


def test_testnet_sleeve_refuses_an_entry_over_the_cap(tmp_path: Path) -> None:
    exchange = Exchange(open_long=False)
    policy = with_sleeve(_crypto_policy("testnet"), "0.01")
    res = run_step(tn_client(tmp_path, exchange, entry_bars(), policy))
    assert res["outcome"] == "rejected"
    assert res["reasons"][0].startswith("strategy_sleeve: open risk 0.00% + new ")
    assert order_writes(exchange) == []


def test_testnet_sleeve_lets_an_entry_inside_the_cap_through(tmp_path: Path) -> None:
    exchange = Exchange(open_long=False)
    policy = with_sleeve(_crypto_policy("testnet"), "5")
    assert run_step(tn_client(tmp_path, exchange, entry_bars(), policy))["outcome"] == "filled"


def _rules_http(url: str, params: dict[str, str | int]) -> Any:
    del params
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


def spot_client(tmp_path: Path, policy: CryptoRiskPolicy | None = None) -> TestClient:
    strat_root = tmp_path / "strategies"
    _write_spot_breakout_spec(strat_root, atr_multiple=1.0)
    ParquetBarStore(tmp_path / "data").write(
        "BTCUSDT_SPOT",
        Timeframe.H4,
        _breakout_spot_bars(base_price=100.0, range_half=2.0, breakout_jump=5.0),
    )
    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: policy or _spot_policy(),
    )
    assert (
        client.post("/api/crypto/paper/reset", json={"start_equity_usdt": "50"}).status_code == 200
    )
    return client


def spot_step(client: TestClient) -> dict[str, Any]:
    return run_step(client, "spot_test_breakout.yaml", "spot_paper", "BTCUSDT_SPOT")


def test_spot_unpaused_strategy_enters(tmp_path: Path) -> None:
    client = spot_client(tmp_path)
    assert spot_step(client)["outcome"] == "filled"


def test_spot_paused_strategy_opens_nothing_and_journals_the_rejection(tmp_path: Path) -> None:
    pause(tmp_path, "spot_paper", SPOT_STRATEGY)
    client = spot_client(tmp_path)
    res = spot_step(client)
    assert res["outcome"] == "rejected"
    assert res["reasons"][0] == f"strategy_paused: {REASON}"
    assert client.get("/api/crypto/paper").json()["positions"] == []
    spot_step(client)
    (row,) = journal(client)
    assert row["outcome"] == "rejected"
    (stored,) = JsonlCryptoDecisionJournal(tmp_path / "runtime" / "crypto_journal.jsonl").read_all()
    assert stored.take_profit is not None and stored.take_profit > stored.entry_price


def test_spot_sleeve_refuses_an_entry_over_the_cap(tmp_path: Path) -> None:
    client = spot_client(tmp_path, with_sleeve(_spot_policy(), "0.001"))
    res = spot_step(client)
    assert res["outcome"] == "rejected"
    assert res["reasons"][0].startswith("strategy_sleeve:")
    assert client.get("/api/crypto/paper").json()["positions"] == []


def test_spot_sleeve_lets_an_entry_inside_the_cap_through(tmp_path: Path) -> None:
    client = spot_client(tmp_path, with_sleeve(_spot_policy(), "5"))
    assert spot_step(client)["outcome"] == "filled"
