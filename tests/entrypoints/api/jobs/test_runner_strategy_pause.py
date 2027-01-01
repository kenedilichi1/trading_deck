"""Auto-pause and sleeves through the real crypto run-step job (testnet and spot paper)."""

from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from desk.entrypoints.runners.crypto_ledger import CryptoLedgerService
from desk.market_data.domain.bar import Timeframe
from desk.market_data.infrastructure.gateio_public import GateMarketDataError, GatePublicMarketData
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.operations.domain.crypto_autopilot import AutopilotDesk
from desk.operations.domain.strategy_pause import paused_entry, unjudged_entry
from desk.operations.infrastructure.crypto_journal import JsonlCryptoDecisionJournal
from desk.operations.infrastructure.strategy_pause_store import JsonStrategyPauseStore
from desk.risk.domain.crypto_policy import CryptoAutoPause, CryptoRiskPolicy, CryptoStrategySleeves
from desk.trading.infrastructure.gateio_broker import GateBroker
from desk.trading.infrastructure.spot_paper_broker import SpotPaperBroker
from tests.entrypoints.api.routes.test_crypto import (
    _TRAIL_STOP_SPEC,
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

REASON = "fell 10.2R below its peak (limit 10R)"
SPOT_STRATEGY = "spot_test_breakout"


def pause(tmp_path: Path, desk: AutopilotDesk, strategy: str) -> None:
    JsonStrategyPauseStore(tmp_path / "runtime" / "crypto_strategy_pauses.json").save(
        paused_entry(None, desk=desk, strategy=strategy, reason=REASON, now=NOW)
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
    assert "Crypto \u2192 Auto-pause \u2192 Resume" in row["bear_case"]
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
        env_path=tmp_path / "missing.env",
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


# ---- sleeve ownership: only the positions the strategy itself owns count -----------------


def eth_entry_bars() -> pd.DataFrame:
    return _breakout_bars(last_bar_open=NOW - timedelta(hours=4), count=25)


def eth_client(tmp_path: Path, exchange: Exchange, cap: str) -> TestClient:
    client = tn_client(
        tmp_path, exchange, entry_bars(), with_sleeve(_crypto_policy("testnet"), cap)
    )
    ParquetBarStore(tmp_path / "data").write("ETHUSDT", Timeframe.H4, eth_entry_bars())
    return client


def test_testnet_sleeve_counts_the_open_risk_of_the_strategys_own_position(
    tmp_path: Path,
) -> None:
    exchange = Exchange()  # one BTC long (0.01 BTC, stop 2000 below: about 0.2% of equity)
    client = eth_client(tmp_path, exchange, "0.25")
    seed(tmp_path / "runtime", RUN_STRATEGY, 20)  # this strategy opened the BTC position
    res = run_step(client, symbol="ETHUSDT")
    assert res["outcome"] == "rejected"
    assert res["reasons"][0].startswith("strategy_sleeve: open risk 0.2")
    assert order_writes(exchange) == []


def test_testnet_sleeve_ignores_a_position_owned_by_another_strategy(tmp_path: Path) -> None:
    exchange = Exchange()
    client = eth_client(tmp_path, exchange, "0.25")
    seed(tmp_path / "runtime", "crypto_some_other_strategy", 20)
    res = run_step(client, symbol="ETHUSDT")
    assert res["outcome"] == "rejected"  # the new trade (about 0.26%) alone is over a 0.25% sleeve
    assert res["reasons"][0].startswith("strategy_sleeve: open risk 0.00% + new ")


def _spot_pair_client(tmp_path: Path, cap: str) -> TestClient:
    strat_root = tmp_path / "strategies"
    _write_spot_breakout_spec(strat_root, atr_multiple=1.0)  # spot_test_breakout on BTC
    _write_spot_breakout_spec(
        strat_root, filename="spot_other.yaml", name="spot_other_breakout", atr_multiple=1.0
    )
    _write_spot_breakout_spec(strat_root, filename="spot_eth.yaml", atr_multiple=1.0)
    eth = strat_root / "crypto" / "spot_eth.yaml"
    eth.write_text(eth.read_text().replace("[BTCUSDT_SPOT]", "[ETHUSDT_SPOT]"), encoding="utf-8")
    store = ParquetBarStore(tmp_path / "data")
    for symbol in ("BTCUSDT_SPOT", "ETHUSDT_SPOT"):
        store.write(
            symbol,
            Timeframe.H4,
            _breakout_spot_bars(base_price=100.0, range_half=2.0, breakout_jump=5.0),
        )
    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: with_sleeve(_spot_policy(), cap),
        gateio_factory=lambda: GatePublicMarketData(http_get=_rules_http),
        env_path=tmp_path / "missing.env",
    )
    assert (
        client.post("/api/crypto/paper/reset", json={"start_equity_usdt": "50"}).status_code == 200
    )
    return client


def test_spot_sleeve_counts_the_strategys_own_position_on_another_symbol(tmp_path: Path) -> None:
    client = _spot_pair_client(tmp_path, "2.0")
    assert spot_step(client)["outcome"] == "filled"  # spot_test_breakout on BTC
    res = run_step(client, "spot_eth.yaml", "spot_paper", "ETHUSDT_SPOT")  # same strategy, ETH
    assert res["outcome"] == "rejected"
    assert res["reasons"][0].startswith("strategy_sleeve: open risk 1.")


def test_spot_sleeve_ignores_a_position_owned_by_another_strategy(tmp_path: Path) -> None:
    client = _spot_pair_client(tmp_path, "2.0")
    other = run_step(client, "spot_other.yaml", "spot_paper", "BTCUSDT_SPOT")
    assert other["outcome"] == "filled"  # spot_other_breakout holds BTC
    res = run_step(client, "spot_eth.yaml", "spot_paper", "ETHUSDT_SPOT")
    assert res["outcome"] == "filled"  # its position does not count against spot_test_breakout


# ---- a dry run is not a desk: a paused strategy is not gated there -----------------------


def test_a_dry_run_is_not_gated_by_a_pause(tmp_path: Path) -> None:
    pause(tmp_path, "testnet", RUN_STRATEGY)
    pause(tmp_path, "spot_paper", RUN_STRATEGY)
    client = tn_client(tmp_path, Exchange(open_long=False), entry_bars())
    res = run_step(client, mode="dry_run")
    assert res["outcome"] == "dry_run"
    assert not any(r.startswith("strategy_paused") for r in res["reasons"])


# ---- N1: the check sees this step's own closes, from a fresh read --------------------------


def test_a_stop_out_in_this_step_pauses_before_the_new_entry(tmp_path: Path) -> None:
    policy = _spot_policy().model_copy(
        update={
            "auto_pause": CryptoAutoPause(max_drawdown_r=Decimal(1), min_trades_for_expectancy=40)
        }
    )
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
        crypto_policy_loader=lambda: policy,
        gateio_factory=lambda: GatePublicMarketData(http_get=_rules_http),
        env_path=tmp_path / "missing.env",
    )
    assert (
        client.post("/api/crypto/paper/reset", json={"start_equity_usdt": "50"}).status_code == 200
    )
    # An old long bought high; this step's close (about 105) is far under its 190 stop.
    SpotPaperBroker(tmp_path / "runtime" / "spot_paper_state.json").open_long(
        symbol="BTCUSDT_SPOT",
        strategy=SPOT_STRATEGY,
        qty=Decimal("0.1"),
        price=Decimal("200"),
        stop_loss=Decimal("190"),
        take_profit=Decimal("300"),
        now=NOW - timedelta(hours=40),
    )
    res = spot_step(client)
    paper = client.get("/api/crypto/paper").json()
    assert paper["trade_count"] == 1  # the stop-out happened in this step
    assert res["outcome"] == "rejected"
    assert res["reasons"][0].startswith("strategy_paused: ")
    assert paper["positions"] == []


def test_the_run_step_reads_the_ledger_fresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[bool] = []
    original = CryptoLedgerService.closed_trades

    def spy(
        self: CryptoLedgerService, desk: Any, policy: Any, warnings: Any, *, fresh: bool = False
    ) -> Any:
        seen.append(fresh)
        return original(self, desk, policy, warnings, fresh=fresh)

    monkeypatch.setattr(CryptoLedgerService, "closed_trades", spy)
    exchange = Exchange(open_long=False)
    run_step(tn_client(tmp_path, exchange, entry_bars()))
    assert seen and all(seen)
    seen.clear()
    client = _make_client(
        tmp_path,
        crypto_policy_loader=lambda: _spot_policy(),
        env_path=tmp_path / "missing.env",
    )
    client.get("/api/crypto/strategies/pauses")
    assert seen and not any(seen)  # a dashboard read keeps the cache


# ---- data hold: a strategy whose trade history cannot be read -----------------------------


def streak(tmp_path: Path, desk: AutopilotDesk, strategy: str, failed: int) -> None:
    """A saved streak of `failed` unjudged H4 bars, the last one four hours ago."""
    entry = None
    for i in range(failed):
        entry, _ = unjudged_entry(
            entry,
            desk=desk,
            strategy=strategy,
            now=NOW - timedelta(hours=4 * (failed - i)),
            bar=timedelta(hours=4),
        )
    assert entry is not None
    JsonStrategyPauseStore(tmp_path / "runtime" / "crypto_strategy_pauses.json").save(entry)


def saved(tmp_path: Path, desk: AutopilotDesk, strategy: str) -> Any:
    return JsonStrategyPauseStore(tmp_path / "runtime" / "crypto_strategy_pauses.json").get(
        desk, strategy
    )


def ledger_down(monkeypatch: pytest.MonkeyPatch) -> None:
    def down(self: CryptoLedgerService, desk: Any, policy: Any, warnings: Any, **kw: Any) -> Any:
        warnings.append("Exchange close history could not be fetched")
        return None

    monkeypatch.setattr(CryptoLedgerService, "closed_trades", down)


def test_testnet_the_sixth_unjudged_check_holds_the_entry_and_journals_it_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger_down(monkeypatch)
    streak(tmp_path, "testnet", RUN_STRATEGY, 5)
    exchange = Exchange(open_long=False)
    client = tn_client(tmp_path, exchange, entry_bars())
    res = run_step(client)
    assert res["outcome"] == "rejected" and res["signal_found"] is True
    assert res["reasons"][0].startswith("data_hold: trade history unavailable since ")
    assert order_writes(exchange) == []
    run_step(client)  # the same bar again adds no row
    (row,) = journal(client)
    assert row["outcome"] == "rejected" and row["qty"] == "0"
    assert row["reasons"][0].startswith("data_hold: trade history unavailable since ")
    assert "lifts by itself" in row["bear_case"] and "Resume" not in row["bear_case"]
    assert Decimal(row["entry_price"]) > 0 and Decimal(row["stop_loss"]) > 0
    held = saved(tmp_path, "testnet", RUN_STRATEGY)
    assert held.data_hold is True and held.paused is False


def test_testnet_five_unjudged_checks_still_trade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger_down(monkeypatch)
    streak(tmp_path, "testnet", RUN_STRATEGY, 4)
    exchange = Exchange(open_long=False)
    res = run_step(tn_client(tmp_path, exchange, entry_bars()))  # this is the fifth
    assert res["outcome"] == "filled"
    assert saved(tmp_path, "testnet", RUN_STRATEGY).failed_checks == 5


def test_testnet_a_held_strategy_still_manages_and_exits_its_open_position(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger_down(monkeypatch)
    streak(tmp_path, "testnet", RUN_STRATEGY, 6)
    exchange = Exchange()
    client = tn_client(tmp_path, exchange, exit_bars())
    seed(tmp_path / "runtime", RUN_STRATEGY, 20)
    res = run_step(client)
    assert res["position_action"] == "closed"
    assert len(order_writes(exchange)) == 1


def test_a_dry_run_is_not_held(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ledger_down(monkeypatch)
    streak(tmp_path, "testnet", RUN_STRATEGY, 6)
    client = tn_client(tmp_path, Exchange(open_long=False), entry_bars())
    res = run_step(client, mode="dry_run")
    assert res["outcome"] == "dry_run"
    assert saved(tmp_path, "testnet", RUN_STRATEGY).failed_checks == 6  # no check was made


def test_spot_the_sixth_unjudged_check_holds_the_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger_down(monkeypatch)
    streak(tmp_path, "spot_paper", SPOT_STRATEGY, 5)
    client = spot_client(tmp_path)
    res = spot_step(client)
    assert res["outcome"] == "rejected"
    assert res["reasons"][0].startswith("data_hold: trade history unavailable since ")
    assert client.get("/api/crypto/paper").json()["positions"] == []
    assert saved(tmp_path, "spot_paper", SPOT_STRATEGY).data_hold is True


def test_spot_the_hold_lifts_by_itself_when_the_history_is_readable(tmp_path: Path) -> None:
    streak(tmp_path, "spot_paper", SPOT_STRATEGY, 6)
    held = saved(tmp_path, "spot_paper", SPOT_STRATEGY)
    assert held.data_hold is True
    client = spot_client(tmp_path)
    res = spot_step(client)  # the spot ledger reads fine: no owner action, the normal rule applies
    assert res["outcome"] == "filled"
    cleared = saved(tmp_path, "spot_paper", SPOT_STRATEGY)
    assert cleared.data_hold is False and cleared.failed_checks == 0


# ---- a paused or held strategy still manages and exits what it holds ----------------------

_SPOT_EXIT_SPEC = """
name: spot_exit_breakout
version: 1
source: test
pairs: [BTCUSDT_SPOT]
timeframe: H4
direction: both
entry:
  block: channel_breakout
  params:
    lookback: 5
filters: []
stop:
  block: atr_stop
  params:
    period: 5
    multiple: 1.0
exits:
  - block: opposite_signal
    params: {}
tunable:
  entry.params.lookback: [3, 20]
missing_blocks: []
"""
SPOT_EXIT = "spot_exit_breakout"


def spot_holder(tmp_path: Path) -> TestClient:
    """A spot paper long held by `spot_exit_breakout`, and a last bar that breaks down: the
    strategy's own opposite-signal exit."""
    strat_root = tmp_path / "strategies"
    crypto_dir = strat_root / "crypto"
    crypto_dir.mkdir(parents=True, exist_ok=True)
    (crypto_dir / "spot_exit.yaml").write_text(_SPOT_EXIT_SPEC.strip() + "\n", encoding="utf-8")
    ParquetBarStore(tmp_path / "data").write(
        "BTCUSDT_SPOT",
        Timeframe.H4,
        _breakout_spot_bars(base_price=100.0, range_half=2.0, breakout_jump=-5.0),
    )
    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _spot_policy(),
        gateio_factory=lambda: GatePublicMarketData(http_get=_rules_http),
        env_path=tmp_path / "missing.env",
    )
    assert (
        client.post("/api/crypto/paper/reset", json={"start_equity_usdt": "50"}).status_code == 200
    )
    SpotPaperBroker(tmp_path / "runtime" / "spot_paper_state.json").open_long(
        symbol="BTCUSDT_SPOT",
        strategy=SPOT_EXIT,
        qty=Decimal("0.1"),
        price=Decimal("100"),
        stop_loss=Decimal("50"),
        take_profit=Decimal("300"),
        now=NOW - timedelta(hours=40),
    )
    return client


def spot_exit_step(client: TestClient) -> dict[str, Any]:
    return run_step(client, "spot_exit.yaml", "spot_paper", "BTCUSDT_SPOT")


def test_spot_an_unblocked_strategy_exits_on_its_opposite_signal(tmp_path: Path) -> None:
    res = spot_exit_step(spot_holder(tmp_path))
    assert res["position_action"] == "closed"


def test_spot_a_paused_strategy_still_exits_its_open_position(tmp_path: Path) -> None:
    pause(tmp_path, "spot_paper", SPOT_EXIT)
    client = spot_holder(tmp_path)
    res = spot_exit_step(client)
    assert res["position_action"] == "closed" and res["outcome"] == "filled"
    assert client.get("/api/crypto/paper").json()["positions"] == []


def test_spot_a_data_held_strategy_still_exits_its_open_position(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger_down(monkeypatch)
    streak(tmp_path, "spot_paper", SPOT_EXIT, 6)
    client = spot_holder(tmp_path)
    res = spot_exit_step(client)
    assert res["position_action"] == "closed" and res["outcome"] == "filled"
    assert client.get("/api/crypto/paper").json()["positions"] == []
    assert saved(tmp_path, "spot_paper", SPOT_EXIT).data_hold is True  # still held for entries


# Stop tightening exists on the testnet path only: the spot paper path manages a position by
# its fixed stop and target plus the strategy's exit, and never moves a stop.

TRAIL = "crypto_fast_trail"


def trail_client(tmp_path: Path, exchange: Exchange) -> TestClient:
    client = tn_client(tmp_path, exchange, entry_bars())
    (tmp_path / "strategies" / "crypto" / "crypto_fast_trail.yaml").write_text(
        _TRAIL_STOP_SPEC, encoding="utf-8"
    )
    bars = _breakout_bars(
        last_bar_open=NOW - timedelta(hours=4), count=150, trigger_breakout_on_last=False
    )
    bars.iloc[-1] = {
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
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H4, bars)
    seed(tmp_path / "runtime", TRAIL, 20)
    return client


def tighten_step(client: TestClient) -> dict[str, Any]:
    return run_step(client, "crypto_fast_trail.yaml")


def test_testnet_an_unblocked_strategy_tightens_its_stop(tmp_path: Path) -> None:
    res = tighten_step(trail_client(tmp_path, Exchange()))
    assert res["position_action"] == "stop_tightened"


def test_testnet_a_paused_strategy_still_tightens_its_stop(tmp_path: Path) -> None:
    pause(tmp_path, "testnet", TRAIL)
    exchange = Exchange()
    res = tighten_step(trail_client(tmp_path, exchange))
    assert res["position_action"] == "stop_tightened"
    assert ("POST", "/futures/usdt/price_orders") in [
        (m, u.split("/api/v4")[-1]) for m, u in exchange.writes
    ]


def test_testnet_a_data_held_strategy_still_tightens_its_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger_down(monkeypatch)
    streak(tmp_path, "testnet", TRAIL, 6)
    exchange = Exchange()
    res = tighten_step(trail_client(tmp_path, exchange))
    assert res["position_action"] == "stop_tightened"
    assert ("POST", "/futures/usdt/price_orders") in [
        (m, u.split("/api/v4")[-1]) for m, u in exchange.writes
    ]
    assert saved(tmp_path, "testnet", TRAIL).data_hold is True
