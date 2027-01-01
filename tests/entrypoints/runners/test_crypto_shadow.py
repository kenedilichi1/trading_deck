"""/api/crypto/shadow and /api/crypto/shadow/summary, offline (stored bars, stubbed Gate.io)."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi.testclient import TestClient

from desk.market_data.domain.bar import Timeframe
from desk.market_data.infrastructure.gateio_public import GateMarketDataError, GatePublicMarketData
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.operations.application.crypto_executor import CryptoDecisionEntry
from desk.operations.infrastructure.crypto_journal import JsonlCryptoDecisionJournal
from desk.shared.domain.primitives import Side
from tests.entrypoints.api.routes.test_crypto import NOW, _crypto_policy, _make_client

STRAT = "spot_range_reversion_1h"
BAR = datetime(2026, 3, 19, 8, 0, tzinfo=UTC)  # signal bar open; well before NOW


def cid(bar: datetime) -> str:
    return f"d-btcusd-{bar:%Y%m%dT%H%M}-abc123"


def seed(
    runtime_dir: Path,
    *,
    bar: datetime = BAR,
    symbol: str = "BTCUSDT_SPOT",
    strategy: str = STRAT,
    reasons: tuple[str, ...] = (
        "fee_gate_failed: expected move 0.86% < 8x round-trip fee (3.20%)",
    ),
    entry: str = "100",
    stop: str = "99",
    take_profit: str | None = "102",
    outcome: str = "rejected",
    at: datetime | None = None,
) -> None:
    JsonlCryptoDecisionJournal(runtime_dir / "crypto_journal.jsonl").record(
        CryptoDecisionEntry(
            time=at or bar + timedelta(hours=1, minutes=1),
            strategy=strategy,
            symbol=symbol,
            side=Side.BUY,
            client_order_id=cid(bar),
            outcome=outcome,
            qty=Decimal(0),
            entry_price=Decimal(entry),
            stop_loss=Decimal(stop),
            bull_case="b",
            bear_case="r",
            reasons=reasons,
            take_profit=None if take_profit is None else Decimal(take_profit),
        )
    )


def write_spec(tmp_path: Path, *, time_stop: int | None = 3) -> Path:
    root = tmp_path / "strategies"
    (root / "crypto").mkdir(parents=True, exist_ok=True)
    exits = (
        f"exits:\n  - block: time_stop\n    params: {{bars: {time_stop}}}\n" if time_stop else ""
    )
    (root / "crypto" / f"{STRAT}.yaml").write_text(
        f"name: {STRAT}\nversion: 1\npairs: [BTCUSDT_SPOT]\ntimeframe: H1\n{exits}",
        encoding="utf-8",
    )
    return root


def store_bars(tmp_path: Path, rows: list[tuple[int, str, str, str]], base: datetime = BAR) -> None:
    """Bars k hours after the signal bar: (k, high, low, close)."""
    idx = pd.DatetimeIndex([base + timedelta(hours=k) for k, *_ in rows], name="time", tz="UTC")
    frame = pd.DataFrame(
        {
            "bid_open": [float(c) for *_, c in rows],
            "bid_high": [float(h) for _, h, _, _ in rows],
            "bid_low": [float(lo) for _, _, lo, _ in rows],
            "bid_close": [float(c) for *_, c in rows],
            "ask_open": [float(c) for *_, c in rows],
            "ask_high": [float(h) for _, h, _, _ in rows],
            "ask_low": [float(lo) for _, _, lo, _ in rows],
            "ask_close": [float(c) for *_, c in rows],
            "volume": [1.0] * len(rows),
        },
        index=idx,
    )
    ParquetBarStore(tmp_path / "data").write("BTCUSDT_SPOT", Timeframe.H1, frame)


class Gate:
    def __init__(self, klines: list[list[str]] | None = None) -> None:
        self.kline_calls = 0
        self.kline_params: list[dict[str, Any]] = []
        self.klines = klines

    def get(self, url: str, params: dict[str, Any]) -> Any:
        if url.endswith("/spot/currency_pairs/BTC_USDT"):
            return {
                "id": "BTC_USDT",
                "fee": "0.2",
                "min_base_amount": "0.000001",
                "min_quote_amount": "3",
                "amount_precision": 6,
                "precision": 2,
                "trade_status": "tradable",
            }
        if url.endswith("/spot/candlesticks"):
            self.kline_calls += 1
            self.kline_params.append(dict(params))
            if self.klines is None:
                raise GateMarketDataError("public api down")
            lo, hi = int(params.get("from", 0)), int(params.get("to", 2**62))
            return [row for row in self.klines if lo <= int(row[0]) <= hi]
        raise GateMarketDataError(f"no stub for {url}")


def client_for(
    tmp_path: Path, gate: Gate | None = None, *, time_stop: int | None = 3, clock: Any = None
) -> TestClient:
    the_gate = gate or Gate()
    return _make_client(
        tmp_path,
        strategies_root=write_spec(tmp_path, time_stop=time_stop),
        crypto_policy_loader=lambda: _crypto_policy(),
        gateio_factory=lambda: GatePublicMarketData(http_get=the_gate.get),
        clock=clock,
    )


def runtime(tmp_path: Path) -> Path:
    return tmp_path / "runtime"


def test_a_blocked_signal_that_hit_its_target_is_listed_with_its_net_r(tmp_path: Path) -> None:
    seed(runtime(tmp_path))
    store_bars(tmp_path, [(1, "100.5", "99.5", "100.2"), (2, "102.5", "100", "102")])
    body = client_for(tmp_path).get("/api/crypto/shadow").json()
    assert body["count"] == 1
    sig = body["signals"][0]
    assert (sig["strategy"], sig["desk"], sig["reason"]) == (STRAT, "spot_paper", "fee_gate")
    assert sig["status"] == "resolved" and sig["exit_reason"] == "target"
    assert sig["gross_r"] == 2.0
    # 0.4% fee + 10 bps slippage on a price of 100 with R = 1 is 0.5R
    assert sig["net_r"] == 1.5 and sig["cost_r"] == 0.5
    assert sig["take_profit"] == "102"


def test_a_signal_without_enough_bars_is_pending(tmp_path: Path) -> None:
    seed(runtime(tmp_path))
    store_bars(tmp_path, [(1, "100.5", "99.5", "100.2")])
    sig = client_for(tmp_path).get("/api/crypto/shadow").json()["signals"][0]
    assert sig["status"] == "pending" and sig["net_r"] is None


def test_the_same_bar_journaled_twice_is_one_signal(tmp_path: Path) -> None:
    seed(runtime(tmp_path))
    seed(runtime(tmp_path), at=BAR + timedelta(hours=2, minutes=58))  # after a restart
    store_bars(tmp_path, [(1, "100.5", "98.5", "99")])
    assert client_for(tmp_path).get("/api/crypto/shadow").json()["count"] == 1


def test_filters_narrow_the_list_and_limit_caps_it(tmp_path: Path) -> None:
    seed(runtime(tmp_path))
    seed(runtime(tmp_path), bar=BAR + timedelta(hours=5), reasons=("position_held_by:x",))
    seed(runtime(tmp_path), bar=BAR + timedelta(hours=6), symbol="BTCUSDT")
    store_bars(tmp_path, [(1, "100.5", "98.5", "99")])
    client = client_for(tmp_path)
    assert client.get("/api/crypto/shadow").json()["count"] == 3
    assert client.get("/api/crypto/shadow", params={"desk": "spot_paper"}).json()["count"] == 2
    assert client.get("/api/crypto/shadow", params={"desk": "testnet"}).json()["count"] == 1
    assert client.get("/api/crypto/shadow", params={"reason": "held_by_owner"}).json()["count"] == 1
    assert client.get("/api/crypto/shadow", params={"strategy": "nope"}).json()["count"] == 0
    shown = client.get("/api/crypto/shadow", params={"limit": 1}).json()
    assert shown["count"] == 3 and len(shown["signals"]) == 1


def test_taken_trades_are_not_shadow_signals(tmp_path: Path) -> None:
    seed(runtime(tmp_path), outcome="filled", reasons=("risk_approved",))
    assert client_for(tmp_path).get("/api/crypto/shadow").json()["count"] == 0


def test_the_summary_attributes_each_blocker(tmp_path: Path) -> None:
    for k, reason in enumerate(["fee_gate_failed: x", "fee_gate_failed: x", "position_held_by:y"]):
        seed(runtime(tmp_path), bar=BAR + timedelta(hours=k * 10), reasons=(reason,))
    idx = [BAR + timedelta(hours=k * 10 + j) for k in range(3) for j in (1, 2, 3, 4)]
    frame_rows = [(int((t - BAR).total_seconds() // 3600), "100.3", "98.5", "99") for t in idx]
    store_bars(tmp_path, frame_rows)
    body = client_for(tmp_path).get("/api/crypto/shadow/summary").json()
    (strategy,) = body["strategies"]
    assert (strategy["signals"], strategy["resolved"], strategy["pending"]) == (3, 3, 0)
    assert strategy["expectancy_net_r"] < 0 and strategy["win_rate"] == 0.0
    fee = next(r for r in body["reasons"] if r["reason"] == "fee_gate")
    assert (fee["blocked"], fee["resolved"], fee["blocked_losers"]) == (2, 2, 2)
    assert "blocked 2 signals" in fee["text"] and "saved you money" in fee["text"]
    assert {r["reason"] for r in body["reasons"]} == {"fee_gate", "held_by_owner"}


def test_the_summary_can_be_narrowed_to_one_desk(tmp_path: Path) -> None:
    seed(runtime(tmp_path))
    seed(runtime(tmp_path), symbol="BTCUSDT")
    store_bars(tmp_path, [(1, "100.5", "98.5", "99")])
    body = client_for(tmp_path).get("/api/crypto/shadow/summary", params={"desk": "testnet"}).json()
    assert [r["desk"] for r in body["strategies"]] == ["testnet"]


def test_stored_bars_that_stop_short_are_topped_up_from_gate_klines(tmp_path: Path) -> None:
    seed(runtime(tmp_path))
    store_bars(tmp_path, [(1, "100.5", "99.5", "100.2")])  # long before NOW: stale
    # Gate spot candlestick rows: [t, quote volume, close, high, low, open, base volume, closed]
    t2 = int((BAR + timedelta(hours=2)).timestamp())
    gate = Gate(klines=[[str(t2), "1000", "98", "100", "97.5", "99.9", "10", "true"]])
    sig = client_for(tmp_path, gate).get("/api/crypto/shadow").json()["signals"][0]
    assert sig["status"] == "resolved" and sig["exit_reason"] == "stop"
    assert gate.kline_calls >= 1


def test_gate_being_down_leaves_the_signal_pending_with_a_warning(tmp_path: Path) -> None:
    seed(runtime(tmp_path))
    store_bars(tmp_path, [(1, "100.5", "99.5", "100.2")])
    body = client_for(tmp_path, Gate(klines=None)).get("/api/crypto/shadow").json()
    assert body["signals"][0]["status"] == "pending"
    assert any("Gate.io klines are unavailable" in w for w in body["warnings"])


def test_resolved_results_are_cached_in_runtime_once(tmp_path: Path) -> None:
    seed(runtime(tmp_path))
    store_bars(tmp_path, [(1, "100.5", "98.5", "99")])
    client = client_for(tmp_path)
    first = client.get("/api/crypto/shadow").json()
    client.get("/api/crypto/shadow")
    cache = runtime(tmp_path) / "crypto_shadow_cache.jsonl"
    assert len(cache.read_text().splitlines()) == 1
    # a restart, with the stored bars gone, still serves the same result
    for f in (tmp_path / "data").rglob("*.parquet"):
        f.unlink()
    again = client_for(tmp_path).get("/api/crypto/shadow").json()
    assert again["signals"] == first["signals"]


def test_a_strategy_spec_without_a_time_stop_uses_24_bars(tmp_path: Path) -> None:
    seed(runtime(tmp_path), take_profit=None)
    store_bars(tmp_path, [(k, "100.4", "99.6", "100.2") for k in range(1, 26)])
    sig = client_for(tmp_path, time_stop=None).get("/api/crypto/shadow").json()["signals"][0]
    assert sig["exit_reason"] == "time"
    assert sig["exit_time"].startswith("2026-03-20T08:00")


def test_a_corrupt_cache_line_is_ignored(tmp_path: Path) -> None:
    seed(runtime(tmp_path))
    store_bars(tmp_path, [(1, "100.5", "98.5", "99")])
    runtime(tmp_path).mkdir(parents=True, exist_ok=True)
    (runtime(tmp_path) / "crypto_shadow_cache.jsonl").write_text(
        "garbage\n" + json.dumps({}) + "\n"
    )
    assert (
        client_for(tmp_path).get("/api/crypto/shadow").json()["signals"][0]["status"] == "resolved"
    )


LATE = NOW - timedelta(hours=2)  # a signal bar that closed two hours ago: its window is still open


def test_an_unclosed_stored_bar_never_resolves_a_signal_and_nothing_is_cached(
    tmp_path: Path,
) -> None:
    seed(runtime(tmp_path), bar=LATE, at=NOW - timedelta(hours=1))
    # bar 1 (11:00) is closed; bar 2 (12:00, the deadline) is still forming and shows the stop
    store_bars(tmp_path, [(1, "100.4", "99.6", "100.2"), (2, "100.5", "98.5", "99")], base=LATE)
    client = client_for(tmp_path, time_stop=2)
    sig = client.get("/api/crypto/shadow").json()["signals"][0]
    assert sig["status"] == "pending"
    assert not (runtime(tmp_path) / "crypto_shadow_cache.jsonl").exists()


def test_an_unclosed_gate_bar_never_resolves_a_signal_and_nothing_is_cached(tmp_path: Path) -> None:
    seed(runtime(tmp_path), bar=LATE, at=NOW - timedelta(hours=1))
    store_bars(tmp_path, [(1, "100.4", "99.6", "100.2")], base=LATE - timedelta(hours=8))
    t_open = int((LATE + timedelta(hours=2)).timestamp())  # the forming bar at NOW
    gate = Gate(klines=[[str(t_open), "1000", "98", "100", "97.5", "99.9", "10", "false"]])
    client = client_for(tmp_path, gate, time_stop=2, clock=lambda: NOW + timedelta(minutes=30))
    assert client.get("/api/crypto/shadow").json()["signals"][0]["status"] == "pending"
    assert not (runtime(tmp_path) / "crypto_shadow_cache.jsonl").exists()


def test_the_gate_top_up_starts_at_the_newest_stored_bar(tmp_path: Path) -> None:
    seed(runtime(tmp_path))
    store_bars(tmp_path, [(1, "100.5", "99.5", "100.2"), (2, "100.4", "99.6", "100.1")])
    gate = Gate(klines=[])
    client_for(tmp_path, gate).get("/api/crypto/shadow")
    newest = int((BAR + timedelta(hours=2)).timestamp())
    assert gate.kline_params and min(int(p["from"]) for p in gate.kline_params) >= newest


def test_a_corrupt_stored_bar_file_warns_and_falls_back_to_gate(tmp_path: Path) -> None:
    seed(runtime(tmp_path))
    store_bars(tmp_path, [(1, "100.5", "99.5", "100.2")])
    for f in (tmp_path / "data").rglob("*.parquet"):
        f.write_bytes(b"not parquet")
    t2 = int((BAR + timedelta(hours=2)).timestamp())
    gate = Gate(klines=[[str(t2), "1000", "98", "100", "97.5", "99.9", "10", "true"]])
    body = client_for(tmp_path, gate).get("/api/crypto/shadow").json()
    assert any("stored bars" in w and "could not be read" in w for w in body["warnings"])
    assert gate.kline_calls >= 1


def test_a_hole_in_the_stored_bars_is_warned_about(tmp_path: Path) -> None:
    seed(runtime(tmp_path))
    store_bars(tmp_path, [(1, "100.4", "99.6", "100.2"), (3, "100.5", "98.5", "99")])
    body = client_for(tmp_path).get("/api/crypto/shadow").json()
    assert any("missing" in w for w in body["warnings"])


def test_safety_stops_are_counted_but_never_judged_in_the_summary(tmp_path: Path) -> None:
    seed(runtime(tmp_path), reasons=("daily_loss limit (3.0%) hit: equity 95 vs day start 100",))
    seed(runtime(tmp_path), bar=BAR + timedelta(hours=10))
    store_bars(
        tmp_path,
        [(k, "100.3", "98.5", "99") for k in (1, 2, 3, 11, 12, 13)],
    )
    body = client_for(tmp_path).get("/api/crypto/shadow/summary").json()
    (strategy,) = body["strategies"]
    assert strategy["signals"] == 2 and strategy["safety_stop_signals"] == 1
    assert strategy["resolved"] == 1
    loss = next(r for r in body["reasons"] if r["reason"] == "loss_limit")
    assert loss["label"] == "Loss limits (safety stop)"
    assert loss["blocked"] == 1 and loss["resolved"] == 1
    assert loss["avg_net_r"] is None
    assert loss["blocked_winners"] is None and loss["blocked_losers"] is None
