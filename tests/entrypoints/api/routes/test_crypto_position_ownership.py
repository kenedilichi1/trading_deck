"""One owner per open position, through the real crypto run-step job (testnet and spot paper)."""

from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi.testclient import TestClient

from desk.market_data.domain.bar import Timeframe
from desk.market_data.infrastructure.gateio_public import GateMarketDataError, GatePublicMarketData
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.operations.application.crypto_executor import CryptoDecisionEntry, CryptoDecisionOutcome
from desk.operations.infrastructure.crypto_journal import JsonlCryptoDecisionJournal
from desk.shared.domain.primitives import Side
from desk.trading.infrastructure.gateio_broker import GateBroker
from tests.entrypoints.api.routes.test_crypto import (
    _TIME_STOP_SPEC,
    NOW,
    _bars_frame,
    _breakout_bars,
    _breakout_spot_bars,
    _crypto_policy,
    _make_client,
    _spot_policy,
    _wait_job,
    _write_breakout_strategy,
    _write_spot_breakout_spec,
    _write_testnet_env,
)

RUN_STRATEGY = "crypto_fast_breakout"  # the strategy the run-step below runs
OTHER_OWNER = "crypto_fast_trail"  # a different strategy that the journal seeds as the owner


def seed(
    runtime_dir: Path,
    strategy: str,
    hours_ago: float,
    *,
    outcome: CryptoDecisionOutcome = "filled",
    reasons: tuple[str, ...] = (),
    side: Side = Side.BUY,
) -> None:
    JsonlCryptoDecisionJournal(runtime_dir / "crypto_journal.jsonl").record(
        CryptoDecisionEntry(
            time=NOW - timedelta(hours=hours_ago),
            strategy=strategy,
            symbol="BTCUSDT",
            side=side,
            client_order_id=f"seed-{strategy}-{hours_ago}",
            outcome=outcome,
            qty=Decimal("0.01"),
            entry_price=Decimal("70000.00"),
            stop_loss=Decimal("68000.00"),
            bull_case="seeded entry",
            bear_case="seeded stop",
            reasons=reasons,
        )
    )


class Exchange:
    """A fake Gate.io testnet with one open BTC long and its stop order; records the writes."""

    def __init__(self, *, open_long: bool = True, with_stop: bool = True) -> None:
        self.open_long = open_long
        self.with_stop = with_stop
        self.writes: list[tuple[str, str]] = []
        self.opened: dict[str, Any] = {}  # a long this exchange opened itself: size, stop

    def __call__(
        self, method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers
        if method in ("POST", "DELETE"):
            self.writes.append((method, url))
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return {
                "user": 1,
                "currency": "USDT",
                "total": "10000",
                "available": "9500",
                "in_dual_mode": False,
            }
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            if not self.open_long:
                if not self.opened:
                    return []
                return [
                    {"contract": "BTC_USDT", "size": self.opened["size"], "entry_price": "72000.0"}
                ]
            return [{"contract": "BTC_USDT", "size": 100, "entry_price": "70000.0"}]
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            if self.opened.get("stop"):
                return [
                    {
                        "id": 502,
                        "initial": {"contract": "BTC_USDT", "reduce_only": True, "close": True},
                        "trigger": {"price": self.opened["stop"], "rule": 2},
                    }
                ]
            if not self.with_stop or not self.open_long:
                return []
            return [
                {
                    "id": 501,
                    "initial": {"contract": "BTC_USDT", "reduce_only": True, "close": True},
                    "trigger": {"price": "68000.0", "rule": 2},
                }
            ]
        if method == "DELETE":
            return []
        if method == "POST" and url.endswith("/futures/usdt/price_orders"):
            assert data is not None
            self.opened["stop"] = data["trigger"]["price"]
            return {"id": 502}
        if method == "POST" and url.endswith("/futures/usdt/orders"):
            assert data is not None
            if not self.open_long:
                self.opened["size"] = int(data["size"])
            return {"id": "close-1", "status": "finished"}
        raise AssertionError(f"unexpected {method} {url}")


def exit_bars() -> pd.DataFrame:
    """Flat bars, then a last bar breaking down: the opposite-signal exit of a long."""
    bars = _breakout_bars(
        last_bar_open=NOW - timedelta(hours=4), count=25, trigger_breakout_on_last=False
    )
    bars.iloc[-1] = {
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
    return bars


def tn_client(
    tmp_path: Path, exchange: Exchange, *, bars: pd.DataFrame | None = None
) -> TestClient:
    strat_root = _write_breakout_strategy(tmp_path)
    (strat_root / "crypto" / "crypto_fast_time_stop.yaml").write_text(
        _TIME_STOP_SPEC, encoding="utf-8"
    )
    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _crypto_policy("testnet"),
        env_path=_write_testnet_env(tmp_path),
        gateio_preflight_factory=lambda creds: GateBroker(
            account_mode="testnet",
            credentials=creds,
            http_request=exchange,
            kill_switch_check=lambda: False,
            clock=lambda: NOW,
        ),
    )
    ParquetBarStore(tmp_path / "data").write(
        "BTCUSDT", Timeframe.H4, exit_bars() if bars is None else bars
    )
    return client


def run_step(
    client: TestClient,
    spec: str = "crypto_fast_breakout.yaml",
    mode: str = "testnet",
    symbol: str = "BTCUSDT",
) -> dict[str, Any]:
    r = client.post(
        "/api/crypto/run-step",
        json={"spec": spec, "symbol": symbol, "execution_mode": mode, "bars_source": "stored"},
    )
    assert r.status_code == 200
    done = _wait_job(client, r.json()["id"])
    assert done["status"] == "done", done
    result: dict[str, Any] = done["result"]
    return result


def journal(client: TestClient) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = client.get("/api/crypto/journal").json()["items"]
    return items


# --- testnet futures ------------------------------------------------------------------------


def test_testnet_owner_manages_its_own_position(tmp_path: Path) -> None:
    exchange = Exchange()
    client = tn_client(tmp_path, exchange)
    seed(tmp_path / "runtime", RUN_STRATEGY, 20)
    res = run_step(client)
    assert res["position_action"] == "closed"
    assert any("position_closed" in r for r in res["reasons"])
    assert ("POST", "/futures/usdt/orders") in [
        (m, u.split("/api/v4")[-1]) for m, u in exchange.writes
    ]


def breakout_entry_bars() -> pd.DataFrame:
    """Flat bars, then a clean breakout on the last closed bar: RUN_STRATEGY's entry signal."""
    return _breakout_bars(last_bar_open=NOW - timedelta(hours=4), count=25)


def test_testnet_non_owner_leaves_the_position_alone_and_journals_the_would_be_entry(
    tmp_path: Path,
) -> None:
    exchange = Exchange()
    client = tn_client(tmp_path, exchange, bars=breakout_entry_bars())
    seed(tmp_path / "runtime", OTHER_OWNER, 20)
    res = run_step(client)
    assert res["position_action"] == "none"
    assert res["reasons"] == [f"position_held_by:{OTHER_OWNER}"]
    assert res["signal_found"] is False and res["halted"] is False
    assert res["outcome"] is None
    assert exchange.writes == []
    items = journal(client)
    assert len(items) == 2  # the seeded entry and one skip
    skip = items[0]
    assert skip["strategy"] == RUN_STRATEGY and skip["outcome"] == "rejected"
    assert skip["reasons"] == [f"position_held_by:{OTHER_OWNER}"]
    assert skip["side"] == "buy"  # the proposed entry, not the held position's side
    assert Decimal(skip["entry_price"]) == Decimal("72000.00")
    assert Decimal(skip["stop_loss"]) > 0 and Decimal(skip["stop_loss"]) < Decimal("72000")
    assert Decimal(skip["qty"]) == 0
    assert RUN_STRATEGY in skip["bull_case"] and "signal" in skip["bull_case"]
    assert OTHER_OWNER in skip["bear_case"]


def test_testnet_non_owner_without_an_entry_signal_journals_nothing(tmp_path: Path) -> None:
    exchange = Exchange()
    flat = _breakout_bars(
        last_bar_open=NOW - timedelta(hours=4), count=25, trigger_breakout_on_last=False
    )
    client = tn_client(tmp_path, exchange, bars=flat)  # no entry signal on the last bar
    seed(tmp_path / "runtime", OTHER_OWNER, 20)
    res = run_step(client)
    assert res["position_action"] == "none"
    assert res["reasons"] == [f"position_held_by:{OTHER_OWNER}"]
    assert exchange.writes == []
    assert len(journal(client)) == 1  # only the seeded entry


def test_testnet_the_same_bar_twice_journals_one_skip_even_if_a_halt_appears(
    tmp_path: Path,
) -> None:
    exchange = Exchange()
    client = tn_client(tmp_path, exchange, bars=breakout_entry_bars())
    seed(tmp_path / "runtime", OTHER_OWNER, 20)
    run_step(client)
    run_step(client)
    assert len(journal(client)) == 2
    (tmp_path / "runtime" / "KILL_CRYPTO").write_text("owner stop", encoding="utf-8")
    halted = run_step(client)  # a halt reason must not defeat the one-row-per-bar rule
    assert halted["halted"] is True
    assert len(journal(client)) == 2
    assert exchange.writes == []


def test_testnet_newest_opening_fill_decides_the_owner(tmp_path: Path) -> None:
    exchange = Exchange()
    client = tn_client(tmp_path, exchange)
    seed(tmp_path / "runtime", RUN_STRATEGY, 40)
    seed(tmp_path / "runtime", RUN_STRATEGY, 30, reasons=("position_closed: strategy_exit",))
    seed(tmp_path / "runtime", OTHER_OWNER, 20)
    res = run_step(client)
    assert res["position_action"] == "none"
    assert res["reasons"] == [f"position_held_by:{OTHER_OWNER}"]
    assert exchange.writes == []


def test_testnet_unknown_owner_is_left_alone_with_its_stop_in_place(tmp_path: Path) -> None:
    exchange = Exchange()
    client = tn_client(tmp_path, exchange, bars=breakout_entry_bars())  # no journal fill at all
    res = run_step(client)
    assert res["position_action"] == "none"
    assert res["reasons"] == ["position_owner_unknown"]
    assert exchange.writes == []
    skip = journal(client)[0]
    assert skip["outcome"] == "rejected" and skip["reasons"] == ["position_owner_unknown"]
    assert "unknown" in skip["bear_case"] and "signal" in skip["bull_case"]


def test_testnet_unowned_position_without_a_stop_engages_the_crypto_kill_switch(
    tmp_path: Path,
) -> None:
    exchange = Exchange(with_stop=False)  # e.g. the app died between the fill and the stop
    client = tn_client(tmp_path, exchange)
    res = run_step(client)
    assert res["halted"] is True and res["kill_switch_triggered"] is True
    assert res["position_action"] == "none"
    assert "position_stop_missing" in res["reasons"]
    assert exchange.writes == []  # it never trades; the owner flattens from Safety
    flag = tmp_path / "runtime" / "KILL_CRYPTO"
    assert flag.exists()
    assert "stop-loss" in flag.read_text(encoding="utf-8")


def test_testnet_non_owner_seeing_a_position_without_a_stop_engages_the_kill_switch(
    tmp_path: Path,
) -> None:
    exchange = Exchange(with_stop=False)
    client = tn_client(tmp_path, exchange)
    seed(tmp_path / "runtime", OTHER_OWNER, 20)  # owned by a strategy that may not be running
    res = run_step(client)
    assert res["kill_switch_triggered"] is True
    assert (tmp_path / "runtime" / "KILL_CRYPTO").exists()
    assert exchange.writes == []


def test_testnet_the_missing_stop_kill_fires_even_when_there_is_an_entry_signal(
    tmp_path: Path,
) -> None:
    exchange = Exchange(with_stop=False)
    client = tn_client(tmp_path, exchange, bars=breakout_entry_bars())
    seed(tmp_path / "runtime", OTHER_OWNER, 20)
    res = run_step(client)
    assert res["kill_switch_triggered"] is True and "position_stop_missing" in res["reasons"]
    assert (tmp_path / "runtime" / "KILL_CRYPTO").exists()
    assert exchange.writes == []


def test_testnet_a_kill_engaged_before_the_skip_still_wins(tmp_path: Path) -> None:
    exchange = Exchange()
    client = tn_client(tmp_path, exchange)
    seed(tmp_path / "runtime", OTHER_OWNER, 20)
    (tmp_path / "runtime").mkdir(exist_ok=True)
    (tmp_path / "runtime" / "KILL_CRYPTO").write_text("owner stop", encoding="utf-8")
    res = run_step(client)
    assert res["halted"] is True
    assert res["reasons"][-1] == f"position_held_by:{OTHER_OWNER}"
    assert exchange.writes == []


def test_testnet_a_rejected_entry_does_not_make_an_owner(tmp_path: Path) -> None:
    exchange = Exchange()
    client = tn_client(tmp_path, exchange)
    seed(tmp_path / "runtime", RUN_STRATEGY, 20, outcome="rejected", reasons=("fee_gate",))
    assert run_step(client)["reasons"] == ["position_owner_unknown"]
    assert exchange.writes == []


def test_testnet_the_owner_trails_from_its_latest_entry_not_the_oldest(tmp_path: Path) -> None:
    exchange = Exchange()
    client = tn_client(tmp_path, exchange)
    bars = _bars_frame(30, step_hours=1, base_price=70_000.0, volume=20.0)
    shift = (NOW - timedelta(hours=1)) - bars.index[-1].to_pydatetime()
    bars.index = bars.index + shift
    ParquetBarStore(tmp_path / "data").write("BTCUSDT", Timeframe.H1, bars)
    name = "crypto_fast_time_stop"
    seed(tmp_path / "runtime", name, 30)  # an old trade, long closed ...
    seed(tmp_path / "runtime", name, 29, reasons=("position_closed: time_stop",))
    seed(tmp_path / "runtime", name, 2)  # ... and the position open now: 2 bars old, < 5
    res = run_step(client, spec="crypto_fast_time_stop.yaml")
    assert res["position_action"] == "hold"
    assert "open_position_already_exists" in res["reasons"]
    assert exchange.writes == []


def test_testnet_another_strategy_may_enter_once_the_position_is_closed(tmp_path: Path) -> None:
    exchange = Exchange(open_long=False)
    client = tn_client(tmp_path, exchange, bars=breakout_entry_bars())
    seed(tmp_path / "runtime", OTHER_OWNER, 20)  # it owned a position that has since closed
    res = run_step(client)
    assert res["signal_found"] is True
    assert res["outcome"] == "filled", res["reasons"]
    assert not any(r.startswith("position_") for r in res["reasons"])
    assert ("POST", "/futures/usdt/orders") in [
        (m, u.split("/api/v4")[-1]) for m, u in exchange.writes
    ]


def test_dry_run_applies_the_same_rule(tmp_path: Path) -> None:
    exchange = Exchange()
    client = tn_client(tmp_path, exchange, bars=breakout_entry_bars())
    seed(tmp_path / "runtime", OTHER_OWNER, 20)
    res = run_step(client, mode="dry_run")
    assert res["position_action"] == "none"
    assert res["reasons"] == [f"position_held_by:{OTHER_OWNER}"]
    assert exchange.writes == []
    dry_owner = Exchange()
    own = tn_client(tmp_path / "own", dry_owner)
    seed(tmp_path / "own" / "runtime", RUN_STRATEGY, 20, outcome="dry_run")
    closed = run_step(own, mode="dry_run")
    assert closed["position_action"] == "dry_run_close"
    assert dry_owner.writes == []


# --- spot paper -----------------------------------------------------------------------------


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


SPOT_A = "spot_test_breakout"
SPOT_B = "spot_other_breakout"


def spot_client(tmp_path: Path, *, clock: Any = None) -> TestClient:
    strat_root = tmp_path / "strategies"
    _write_spot_breakout_spec(strat_root, atr_multiple=1.0)
    _write_spot_breakout_spec(strat_root, filename=f"{SPOT_B}.yaml", name=SPOT_B, atr_multiple=1.0)
    ParquetBarStore(tmp_path / "data").write(
        "BTCUSDT_SPOT", Timeframe.H4, _breakout_spot_bars(base_price=100.0)
    )
    client = _make_client(
        tmp_path,
        strategies_root=strat_root,
        crypto_policy_loader=lambda: _spot_policy(),
        gateio_factory=lambda: GatePublicMarketData(http_get=rules_http),
        clock=clock,
    )
    assert (
        client.post("/api/crypto/paper/reset", json={"start_equity_usdt": "50"}).status_code == 200
    )
    return client


def spot_step(client: TestClient, spec: str) -> dict[str, Any]:
    return run_step(client, spec=f"{spec}.yaml", mode="spot_paper", symbol="BTCUSDT_SPOT")


def test_spot_owner_manages_and_a_non_owner_skips_and_journals(tmp_path: Path) -> None:
    client = spot_client(tmp_path)
    opened = spot_step(client, SPOT_A)
    assert opened["outcome"] == "filled"
    assert client.get("/api/crypto/paper").json()["positions"][0]["strategy"] == SPOT_A

    held = spot_step(client, SPOT_A)  # the owner keeps managing it
    assert held["position_action"] == "hold"
    assert "open_position_already_exists" in held["reasons"]

    skipped = spot_step(client, SPOT_B)
    assert skipped["position_action"] == "none"
    assert skipped["reasons"] == [f"position_held_by:{SPOT_A}"]
    assert skipped["signal_found"] is False and skipped["outcome"] is None
    assert len(client.get("/api/crypto/paper").json()["positions"]) == 1
    skip = journal(client)[0]
    assert skip["strategy"] == SPOT_B and skip["outcome"] == "rejected"
    assert skip["reasons"] == [f"position_held_by:{SPOT_A}"]
    assert skip["side"] == "buy" and Decimal(skip["qty"]) == 0
    assert Decimal(skip["entry_price"]) > 0 and Decimal(skip["stop_loss"]) > 0
    assert SPOT_B in skip["bull_case"] and SPOT_A in skip["bear_case"]
    count = len(journal(client))
    spot_step(client, SPOT_B)  # the same bar again adds no second row
    assert len(journal(client)) == count


def spot_client_at(tmp_path: Path, now: Any) -> TestClient:
    return _make_client(
        tmp_path,
        strategies_root=tmp_path / "strategies",
        crypto_policy_loader=lambda: _spot_policy(),
        gateio_factory=lambda: GatePublicMarketData(http_get=rules_http),
        clock=lambda: now,
    )


def test_spot_another_strategy_may_enter_after_the_position_closes(tmp_path: Path) -> None:
    client = spot_client(tmp_path)
    assert spot_step(client, SPOT_A)["outcome"] == "filled"
    crash = pd.DataFrame(
        [
            {
                "bid_open": 105.0,
                "bid_high": 105.0,
                "bid_low": 95.0,
                "bid_close": 96.0,
                "ask_open": 105.0,
                "ask_high": 105.0,
                "ask_low": 95.0,
                "ask_close": 96.0,
                "volume": 200.0,
            }
        ],
        index=pd.DatetimeIndex([pd.Timestamp(NOW)], name="time", tz="UTC"),
    )
    store = ParquetBarStore(tmp_path / "data")
    store.write(
        "BTCUSDT_SPOT", Timeframe.H4, pd.concat([_breakout_spot_bars(base_price=100.0), crash])
    )
    spot_step(spot_client_at(tmp_path, NOW + timedelta(hours=4)), SPOT_A)  # the stop is hit
    assert client.get("/api/crypto/paper").json()["positions"] == []

    later = NOW + timedelta(hours=8)
    store.write("BTCUSDT_SPOT", Timeframe.H4, _breakout_spot_bars(base_price=100.0, end_time=later))
    entered = spot_step(spot_client_at(tmp_path, later), SPOT_B)
    assert entered["outcome"] == "filled", entered["reasons"]
    assert client.get("/api/crypto/paper").json()["positions"][0]["strategy"] == SPOT_B
    assert Decimal(entered["qty"]) > 0
