"""/api/crypto/ledger and /api/crypto/scorecard, offline (stubbed Gate.io and spot paper state)."""

import json
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from desk.market_data.infrastructure.gateio_public import GateMarketDataError, GatePublicMarketData
from desk.operations.application.crypto_executor import CryptoDecisionEntry, CryptoDecisionOutcome
from desk.operations.infrastructure.crypto_journal import JsonlCryptoDecisionJournal
from desk.shared.domain.primitives import Side
from desk.trading.infrastructure.gateio_broker import GateBroker, GateBrokerError, GateCredentials
from desk.trading.infrastructure.spot_paper_broker import SpotPaperBroker
from tests.entrypoints.api.routes.test_crypto import (
    NOW,
    _crypto_policy,
    _make_client,
    _write_testnet_env,
)

STRAT = "crypto_trend_4h"


def seed(
    runtime_dir: Path,
    hours_ago: float,
    *,
    strategy: str = STRAT,
    symbol: str = "BTCUSDT",
    outcome: CryptoDecisionOutcome = "filled",
    reasons: tuple[str, ...] = (),
    price: str = "70000",
    stop: str = "68000",
    side: Side = Side.BUY,
) -> None:
    JsonlCryptoDecisionJournal(runtime_dir / "crypto_journal.jsonl").record(
        CryptoDecisionEntry(
            time=NOW - timedelta(hours=hours_ago),
            strategy=strategy,
            symbol=symbol,
            side=side,
            client_order_id=f"cid-{strategy}-{symbol}-{hours_ago}-{outcome}",
            outcome=outcome,
            qty=Decimal("0.01"),
            entry_price=Decimal(price),
            stop_loss=Decimal(stop),
            bull_case="bull",
            bear_case="bear",
            reasons=reasons,
        )
    )


def close_row(hours_ago: float, *, exit_price: str = "71000", pnl: str = "9.4") -> dict[str, Any]:
    return {
        "time": int((NOW - timedelta(hours=hours_ago)).timestamp()),
        "contract": "BTC_USDT",
        "side": "long",
        "pnl": pnl,
        "pnl_pnl": str((Decimal(exit_price) - Decimal(70000)) * Decimal("0.01")),
        "pnl_fund": "0",
        "pnl_fee": "-0.6",
        "text": "api",
        "max_size": "100",
        "accum_size": "100",
        "first_open_time": int((NOW - timedelta(hours=8)).timestamp()),
        "long_price": "70000",
        "short_price": exit_price,
    }


class Exchange:
    """Gate.io testnet stub: only the read-only position-close history."""

    def __init__(self, rows: list[dict[str, Any]] | None = None, *, fail: bool = False) -> None:
        self.rows = rows or []
        self.fail = fail
        self.calls: list[tuple[str, str]] = []

    def factory(self, creds: GateCredentials) -> GateBroker:
        def http(
            method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
        ) -> Any:
            del headers
            self.calls.append((method, url))
            if method != "GET" or not url.endswith("/futures/usdt/position_close"):
                raise AssertionError(f"unexpected {method} {url}")
            if self.fail:
                raise GateBrokerError("gate exploded")
            assert data is not None
            return self.rows if data["offset"] == 0 else []

        return GateBroker(account_mode="testnet", credentials=creds, http_request=http)


def public_gate(*, fail: bool = False, taker: str | None = None) -> GatePublicMarketData:
    def get(url: str, params: dict[str, Any]) -> Any:
        del params
        if fail:
            raise GateMarketDataError("public api down")
        if url.endswith("/futures/usdt/contracts/BTC_USDT"):
            spec: dict[str, Any] = {
                "name": "BTC_USDT",
                "quanto_multiplier": "0.0001",
                "order_size_min": 1,
            }
            if taker is not None:
                spec["taker_fee_rate"] = taker
            return spec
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
        raise GateMarketDataError(f"no stub for {url}")

    return GatePublicMarketData(http_get=get)


def client_for(
    tmp_path: Path, exchange: Exchange, *, with_env: bool = True, mode: str = "testnet"
) -> TestClient:
    env = _write_testnet_env(tmp_path) if with_env else tmp_path / "missing.env"
    return _make_client(
        tmp_path,
        gateio_factory=lambda: public_gate(),
        gateio_preflight_factory=exchange.factory,
        env_path=env,
        crypto_policy_loader=lambda: _crypto_policy(mode),  # type: ignore[arg-type]
    )


def runtime(tmp_path: Path) -> Path:
    return tmp_path / "runtime"


def test_a_testnet_trade_is_rebuilt_from_the_journal_and_the_exchange_history(
    tmp_path: Path,
) -> None:
    seed(runtime(tmp_path), 8)
    seed(runtime(tmp_path), 4, reasons=("position_closed: opposite_signal",), price="71000")
    client = client_for(tmp_path, Exchange([close_row(4)]))

    body = client.get("/api/crypto/ledger").json()

    assert body["count"] == 1
    assert body["unresolved"] == 0
    assert body["open_trades"] == []
    (trade,) = body["trades"]
    assert trade["desk"] == "testnet"
    assert trade["strategy"] == STRAT
    assert trade["symbol"] == "BTCUSDT"
    assert trade["side"] == "buy"
    assert trade["exit_reason"] == "strategy_exit"
    assert trade["source"] == "exchange"
    assert Decimal(trade["pnl_usdt"]) == Decimal("9.4")
    assert Decimal(trade["fees_usdt"]) == Decimal("0.6")
    assert trade["r_multiple"] == 0.47  # 9.4 over a 2000 * 0.01 = 20 USDT risk
    assert trade["regime"] is None
    reality = trade["reality"]
    assert reality["capital_usdt"] == 20.0
    assert reality["placeable"] is True
    assert reality["qty"] == "0.0001"  # the 0.30 USDT budget floors to the 0.0001 BTC minimum
    assert reality["fee_gate_passes"] is True
    assert reality["r_multiple"] is not None


def test_reading_again_or_after_a_restart_does_not_double_count(tmp_path: Path) -> None:
    seed(runtime(tmp_path), 8)
    exchange = Exchange([close_row(4)])
    first = client_for(tmp_path, exchange).get("/api/crypto/ledger").json()
    second = client_for(tmp_path, exchange).get("/api/crypto/ledger").json()
    third = client_for(tmp_path, exchange).get("/api/crypto/ledger").json()

    assert first["trades"] == second["trades"] == third["trades"]
    assert first["count"] == 1
    stored = (runtime(tmp_path) / "gate_position_closes.jsonl").read_text().splitlines()
    assert len(stored) == 1


def test_a_stop_out_with_no_journal_row_is_found_from_the_exchange(tmp_path: Path) -> None:
    seed(runtime(tmp_path), 8)
    client = client_for(
        tmp_path, Exchange([close_row(5, exit_price="67990", pnl="-20.6")])
    )  # stop was 68000

    (trade,) = client.get("/api/crypto/ledger").json()["trades"]

    assert trade["exit_reason"] == "stop"
    assert trade["r_multiple"] < -1.0


def test_an_unclosed_entry_is_reported_as_open_not_as_a_trade(tmp_path: Path) -> None:
    seed(runtime(tmp_path), 2)
    body = client_for(tmp_path, Exchange([])).get("/api/crypto/ledger").json()
    assert body["trades"] == []
    assert body["count"] == 0
    assert [(o["strategy"], o["symbol"]) for o in body["open_trades"]] == [(STRAT, "BTCUSDT")]


def test_when_the_exchange_is_unreachable_the_journal_estimates_the_trade_and_warns(
    tmp_path: Path,
) -> None:
    seed(runtime(tmp_path), 8)
    seed(runtime(tmp_path), 4, reasons=("position_closed: time_stop",), price="69000")
    client = client_for(tmp_path, Exchange(fail=True))

    body = client.get("/api/crypto/ledger").json()

    (trade,) = body["trades"]
    assert trade["source"] == "journal_estimate"
    assert trade["exit_reason"] == "time"
    assert trade["fees_usdt"] is not None  # an estimate, net of the modelled round-trip fee
    assert any("exchange" in w.lower() for w in body["warnings"])
    assert "gate exploded" in " ".join(body["warnings"])


def test_without_credentials_the_exchange_is_not_called_and_the_owner_is_told(
    tmp_path: Path,
) -> None:
    seed(runtime(tmp_path), 8)
    exchange = Exchange([close_row(4)])
    body = client_for(tmp_path, exchange, with_env=False).get("/api/crypto/ledger").json()
    assert exchange.calls == []
    assert any("keys are missing" in w for w in body["warnings"])
    assert any("Risk preflight" in w for w in body["warnings"])


def test_live_mode_never_calls_the_exchange(tmp_path: Path) -> None:
    seed(runtime(tmp_path), 8)
    exchange = Exchange([close_row(4)])
    client_for(tmp_path, exchange, mode="live").get("/api/crypto/ledger")
    assert exchange.calls == []


def test_a_paper_mode_never_calls_the_exchange(tmp_path: Path) -> None:
    seed(runtime(tmp_path), 8)
    exchange = Exchange([close_row(4)])
    body = client_for(tmp_path, exchange, mode="paper").get("/api/crypto/ledger").json()
    assert exchange.calls == []
    assert any("testnet" in w.lower() for w in body["warnings"])


def test_reading_the_ledger_never_rewrites_the_spot_paper_state(tmp_path: Path) -> None:
    broker = SpotPaperBroker(runtime(tmp_path) / "spot_paper_state.json")
    broker.open_long(
        symbol="BTCUSDT_SPOT",
        strategy="spot_pullback_zone_1h",
        qty=Decimal("0.0002"),
        price=Decimal("60000"),
        stop_loss=Decimal("59000"),
        take_profit=Decimal("63000"),
        now=NOW - timedelta(hours=6),
    )
    state_path = runtime(tmp_path) / "spot_paper_state.json"
    state = json.loads(state_path.read_text())
    state["peak_equity_usdt"] = "1"  # a poll that computes a new peak would save it
    state_path.write_text(json.dumps(state))
    before = state_path.read_bytes()
    client = client_for(tmp_path, Exchange())

    assert client.get("/api/crypto/ledger").status_code == 200
    assert client.get("/api/crypto/scorecard").status_code == 200

    assert state_path.read_bytes() == before


def test_a_bad_exchange_row_is_reported_as_a_warning_and_the_rest_kept(tmp_path: Path) -> None:
    seed(runtime(tmp_path), 8)
    rows = [close_row(4), close_row(3) | {"long_price": "junk"}]
    body = client_for(tmp_path, Exchange(rows)).get("/api/crypto/ledger").json()
    assert body["count"] == 1
    assert any("BTC_USDT" in w and "skipped" in w for w in body["warnings"])


def test_swapped_gate_price_fields_raise_a_ledger_warning(tmp_path: Path) -> None:
    seed(runtime(tmp_path), 8)
    swapped = close_row(4) | {"long_price": "71000", "short_price": "70000"}
    body = client_for(tmp_path, Exchange([swapped])).get("/api/crypto/ledger").json()
    assert any("Gate price fields may be swapped" in w for w in body["warnings"])
    assert body["trades"][0]["warnings"]


def test_a_close_of_a_different_size_is_kept_with_warnings(tmp_path: Path) -> None:
    seed(runtime(tmp_path), 8)
    body = (
        client_for(tmp_path, Exchange([close_row(4) | {"accum_size": "200"}]))
        .get("/api/crypto/ledger")
        .json()
    )
    (trade,) = body["trades"]
    assert any("quantity" in w for w in trade["warnings"])
    assert any("quantity" in w for w in body["warnings"])


def test_a_close_inside_a_flatten_in_the_audit_log_is_labelled_flatten(tmp_path: Path) -> None:
    seed(runtime(tmp_path), 8)
    audit = runtime(tmp_path) / "audit.log"
    audit.parent.mkdir(parents=True, exist_ok=True)
    audit.write_text(
        json.dumps(
            {
                "time": (NOW - timedelta(hours=4) + timedelta(seconds=15)).isoformat(),
                "event": "crypto_positions_flattened",
                "closed": "BTC_USDT",
            }
        )
        + "\n{not json}\n"
    )
    body = client_for(tmp_path, Exchange([close_row(4)])).get("/api/crypto/ledger").json()
    assert body["trades"][0]["exit_reason"] == "flatten"


def test_the_contract_taker_fee_drives_the_reality_fee_share(tmp_path: Path) -> None:
    seed(runtime(tmp_path), 8)
    client = _make_client(
        tmp_path,
        gateio_factory=lambda: public_gate(taker="0.001"),
        gateio_preflight_factory=Exchange([close_row(4)]).factory,
        env_path=_write_testnet_env(tmp_path),
        crypto_policy_loader=lambda: _crypto_policy(),
    )
    body = client.get("/api/crypto/ledger").json()
    # round trip 0.2% of 70000 = 140 over a 2000 stop distance
    assert body["trades"][0]["reality"]["fee_share_of_r"] == pytest.approx(0.07, abs=0.0005)


def test_the_scorecard_reports_what_it_models_and_what_is_missing(tmp_path: Path) -> None:
    seed(runtime(tmp_path), 30)
    seed(runtime(tmp_path), 20)  # the first open is never closed: unresolved
    seed(runtime(tmp_path), 10, outcome="emergency_closed")  # flatten with no exchange row
    rows = [
        close_row(25) | {"first_open_time": int((NOW - timedelta(hours=30)).timestamp())},
    ]
    body = client_for(tmp_path, Exchange(rows)).get("/api/crypto/scorecard").json()

    assert "no concurrency or group-risk limits" in body["curve_model"]
    assert "$20" in body["curve_model"]
    assert body["promotion_fee_multiple"] == 8  # the micro (live) gate the promotion numbers use
    assert body["unresolved"] == 1
    assert body["unpriced_trades"] == 1
    (row,) = body["rows"]
    assert row["estimated_trades"] == 0
    assert set(row["curve_skipped"]) == {
        "unplaceable",
        "fee_gate",
        "unpriced",
        "after_daily_stop",
        "after_weekly_stop",
        "after_drawdown_stop",
    }
    assert row["curve_skipped"]["unpriced"] == 1
    assert row["curve_trades_skipped"] == 1


def test_a_spot_paper_trade_is_mapped_with_its_excursions(tmp_path: Path) -> None:
    broker = SpotPaperBroker(runtime(tmp_path) / "spot_paper_state.json")
    broker.open_long(
        symbol="BTCUSDT_SPOT",
        strategy="spot_pullback_zone_1h",
        qty=Decimal("0.0002"),
        price=Decimal("60000"),
        stop_loss=Decimal("59000"),
        take_profit=Decimal("63000"),
        now=NOW - timedelta(hours=6),
    )
    broker.mark_to_market(
        {"BTCUSDT_SPOT": Decimal("58000")}, now=NOW - timedelta(hours=3)
    )  # through the stop
    client = client_for(tmp_path, Exchange())

    body = client.get("/api/crypto/ledger?desk=spot_paper").json()

    (trade,) = body["trades"]
    assert trade["desk"] == "spot_paper"
    assert trade["strategy"] == "spot_pullback_zone_1h"
    assert trade["symbol"] == "BTCUSDT_SPOT"
    assert trade["side"] == "buy"
    assert trade["exit_reason"] == "stop"
    assert trade["source"] == "spot_paper"
    assert trade["r_multiple"] < -1.0
    assert trade["mae_r"] is not None and trade["mfe_r"] is not None
    assert Decimal(trade["initial_stop"]) == Decimal("59000")


def test_filters_and_newest_first_and_limit(tmp_path: Path) -> None:
    seed(runtime(tmp_path), 30, strategy="alpha")
    seed(runtime(tmp_path), 20, strategy="beta")
    seed(runtime(tmp_path), 10, strategy="alpha")
    rows = [
        close_row(25) | {"first_open_time": int((NOW - timedelta(hours=30)).timestamp())},
        close_row(15) | {"first_open_time": int((NOW - timedelta(hours=20)).timestamp())},
        close_row(5) | {"first_open_time": int((NOW - timedelta(hours=10)).timestamp())},
    ]
    client = client_for(tmp_path, Exchange(rows))

    everything = client.get("/api/crypto/ledger").json()
    assert [t["strategy"] for t in everything["trades"]] == ["alpha", "beta", "alpha"]
    assert everything["trades"][0]["closed_at"] > everything["trades"][-1]["closed_at"]
    assert client.get("/api/crypto/ledger?strategy=beta").json()["count"] == 1
    limited = client.get("/api/crypto/ledger?limit=2").json()
    assert limited["count"] == 3
    assert len(limited["trades"]) == 2
    assert client.get("/api/crypto/ledger?desk=spot_paper").json()["count"] == 0
    assert client.get("/api/crypto/ledger?desk=nope").status_code == 422


def test_the_scorecard_has_one_row_per_strategy_with_statistics_and_the_small_account_curve(
    tmp_path: Path,
) -> None:
    seed(runtime(tmp_path), 30)
    seed(runtime(tmp_path), 10)
    rows = [
        close_row(25) | {"first_open_time": int((NOW - timedelta(hours=30)).timestamp())},
        close_row(5, exit_price="67990", pnl="-20.6")
        | {"first_open_time": int((NOW - timedelta(hours=10)).timestamp())},
    ]
    client = client_for(tmp_path, Exchange(rows))

    body = client.get("/api/crypto/scorecard").json()

    assert body["capital_usdt"] == 20.0
    (row,) = body["rows"]
    assert (row["desk"], row["strategy"]) == ("testnet", STRAT)
    assert row["research_trades"] == 2
    assert row["research_win_rate"] == 0.5
    assert row["research_longest_losing_streak"] == 1
    assert row["research_expectancy_r"] is not None and row["research_max_drawdown_r"] > 1.0
    assert row["placeable_rate"] == 1.0
    assert row["research_placeable_rate"] == 1.0
    assert row["psr"] is None  # two trades are too few for a Sharpe ratio
    assert row["research_gate_trades"] == 0 and row["refused_at_capital_other"] == 0
    assert row["curve"][0]["equity_usdt"] == 20.0
    assert len(row["curve"]) == 3
    assert client.get("/api/crypto/scorecard?desk=spot_paper").json()["rows"] == []


def test_a_broken_public_api_falls_back_to_default_minimums(tmp_path: Path) -> None:
    seed(runtime(tmp_path), 8)
    client = _make_client(
        tmp_path,
        gateio_factory=lambda: public_gate(fail=True),
        gateio_preflight_factory=Exchange([close_row(4)]).factory,
        env_path=_write_testnet_env(tmp_path),
        crypto_policy_loader=lambda: _crypto_policy(),
    )
    body = client.get("/api/crypto/ledger").json()
    assert body["trades"][0]["reality"]["placeable"] is True
    assert any("default" in w.lower() for w in body["warnings"])
    # the fallback is cached, and its warning must come with it on every request
    again = client.get("/api/crypto/ledger").json()
    assert any("default" in w.lower() for w in again["warnings"])


def test_a_trade_admitted_only_by_the_research_gate_is_marked_and_not_promoted(
    tmp_path: Path,
) -> None:
    opened = NOW - timedelta(hours=6)
    broker = SpotPaperBroker(runtime(tmp_path) / "spot_paper_state.json")
    broker.open_long(
        symbol="BTCUSDT_SPOT",
        strategy="spot_pullback_zone_1h",
        qty=Decimal("0.0002"),
        price=Decimal("60000"),
        stop_loss=Decimal("59400"),
        take_profit=Decimal("60900"),  # a 1.5% move: passes 3x the 0.4% fee, fails 8x
        now=opened,
    )
    broker.mark_to_market({"BTCUSDT_SPOT": Decimal("61000")}, now=NOW - timedelta(hours=3))
    JsonlCryptoDecisionJournal(runtime(tmp_path) / "crypto_journal.jsonl").record(
        CryptoDecisionEntry(
            time=opened,
            strategy="spot_pullback_zone_1h",
            symbol="BTCUSDT_SPOT",
            side=Side.BUY,
            client_order_id="d-btcusd-20260320T0500-abc123",
            outcome="filled",
            qty=Decimal("0.0002"),
            entry_price=Decimal("60000"),
            stop_loss=Decimal("59400"),
            bull_case="spot buy",
            bear_case="stop",
            reasons=("fee_gate_passed: target=60900 (research gate 3x)", "risk_approved"),
        )
    )
    client = client_for(tmp_path, Exchange())

    (trade,) = client.get("/api/crypto/ledger?desk=spot_paper").json()["trades"]
    assert trade["research_gate_multiple"] == "3"
    assert trade["reality"]["fee_gate_passes"] is False

    (row,) = client.get("/api/crypto/scorecard?desk=spot_paper").json()["rows"]
    assert row["research_trades"] == 1 and row["research_gate_trades"] == 1
    assert row["refused_at_capital_other"] == 0
    assert row["reality_trades"] == 0 and row["reality_expectancy_r"] is None
    assert row["placeable_rate"] == 0.0 and row["trades_needed"] is None
