"""Every read endpoint, against a short synthetic replay (and an empty desk database)."""

from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from desk.shared.infrastructure.database import schema_version
from tests.entrypoints.api.api_fixtures import (
    RUN,
    SKIPPED_AT,
    Runtime,
    make_client,
    make_desk_db,
)

PARAMS = {"run": RUN}


def get(client: TestClient, path: str, **extra: object) -> Any:
    response = client.get(path, params={**PARAMS, **extra})
    assert response.status_code == 200, response.text
    return response.json()


# --- overview ------------------------------------------------------------------------------


def test_the_overview_shows_mode_money_limits_and_positions(
    shared_client: TestClient, shared_runtime: Runtime
) -> None:
    view = get(shared_client, "/api/overview")
    assert view["account_mode"] == "demo"
    assert view["account_id"] == "replay-test"
    assert view["currency"] == "USD"
    balance, equity = Decimal(view["balance"]), Decimal(view["equity"])
    assert isinstance(view["balance"], str) and isinstance(view["equity"], str)
    assert abs(balance - Decimal(10_000)) < 100  # one small trade's P&L
    assert Decimal(view["unrealised_pnl"]) == equity - balance
    for gauge, limit in (("day", "2"), ("week", "5"), ("drawdown", "10")):
        assert Decimal(view[gauge]["limit_pct"]) == Decimal(limit)
        assert Decimal(view[gauge]["used_pct"]) >= 0
    assert isinstance(view["day"]["pnl"], str)
    (position,) = view["open_positions"]
    assert position["side"] == "sell" and position["units"] > 0
    assert Decimal(position["stop_price"]) > Decimal(position["entry_price"])
    assert position["symbol"] == "EURUSD"
    assert view["kill_switch"]["engaged"] is False
    assert view["last_bar_time"] is not None
    assert shared_runtime.bars > 0


def test_the_overview_of_an_empty_database_is_empty_not_an_error(runtime: Runtime) -> None:
    make_desk_db(runtime)
    view = make_client(runtime).get("/api/overview", params={"run": "desk"}).json()
    assert view["account_mode"] == "demo"
    assert view["account_id"] is None
    assert view["balance"] is None and view["equity"] is None
    assert view["open_positions"] == []
    assert view["last_bar_time"] is None
    assert view["day"]["pnl"] is None and view["day"]["limit_pct"] == "2"
    assert view["kill_switch"]["engaged"] is False


def test_an_invalid_risk_policy_shows_the_mode_as_unknown(runtime: Runtime) -> None:
    from desk.entrypoints.api.app import AppConfig, create_app
    from desk.risk.infrastructure.policy_file import RiskPolicyError

    def broken() -> Any:
        raise RiskPolicyError("config/risk.yaml: bad")

    app = create_app(
        AppConfig(
            runtime_dir=runtime.root,
            data_root=runtime.store.root,
            policy_loader=broken,
            port=8765,
        )
    )
    client = TestClient(app, base_url="http://127.0.0.1:8765")
    assert client.get("/api/overview", params=PARAMS).json()["account_mode"] == "unknown"
    system = client.get("/api/system", params=PARAMS).json()
    assert system["policy"] is None and "bad" in system["policy_error"]


# --- equity --------------------------------------------------------------------------------


def test_equity_is_one_point_per_processed_close(
    shared_client: TestClient, shared_runtime: Runtime
) -> None:
    curve = get(shared_client, "/api/equity")
    assert curve["currency"] == "USD"
    points = curve["points"]
    assert len(points) == shared_runtime.bars
    times = [p["time"] for p in points]
    assert times == sorted(times) and len(set(times)) == len(times)
    assert Decimal(points[0]["equity"]) == Decimal(10_000) == Decimal(points[0]["balance"])


def test_equity_of_an_empty_database_is_empty(runtime: Runtime) -> None:
    make_desk_db(runtime)
    curve = make_client(runtime).get("/api/equity", params={"run": "desk"}).json()
    assert curve["points"] == [] and curve["currency"] is None


# --- decisions -----------------------------------------------------------------------------


def test_decisions_come_newest_first_with_their_verdicts(shared_client: TestClient) -> None:
    page = get(shared_client, "/api/decisions")
    items = page["items"]
    assert len(items) == 4 and page["next_before"] is None
    times = [i["time"] for i in items]
    assert times == sorted(times, reverse=True)
    by_outcome = {i["id"]: i for i in items}
    taken = [i for i in items if i["outcome"] == "taken"]
    assert len(taken) == 2
    assert all(i["units"] > 0 and i["order_status"] for i in taken)
    assert {i["order_status"] for i in taken} == {"closed", "filled"}
    blocked = by_outcome["blocked-1"]
    assert (blocked["outcome"], blocked["units"], blocked["order_status"]) == (
        "blocked_by_risk",
        0,
        None,
    )
    assert blocked["reasons"] == ["kill switch engaged"]
    skipped = by_outcome["skipped-1"]
    assert skipped["outcome"] == "skipped_by_desk"
    assert skipped["size_multiplier"] == "0"
    assert skipped["bull_case"] == [
        {"source": "confluence.trend", "score": 0.6, "text": "above SMA"}
    ]
    assert skipped["bear_case"][0]["text"] == "CPI soon"
    assert blocked["bull_case"] == [] and blocked["bear_case"] == []
    assert {i["strategy"] for i in items} == {"scripted"}


def test_decisions_filter_by_outcome_strategy_and_date(shared_client: TestClient) -> None:
    only = get(shared_client, "/api/decisions", outcome="blocked_by_risk")["items"]
    assert [i["id"] for i in only] == ["blocked-1"]
    assert get(shared_client, "/api/decisions", strategy="other")["items"] == []
    since = get(shared_client, "/api/decisions", since=SKIPPED_AT.isoformat())["items"]
    assert [i["id"] for i in since][-1] == "skipped-1"
    assert "blocked-1" not in [i["id"] for i in since]
    bad = shared_client.get("/api/decisions", params={**PARAMS, "outcome": "bogus"})
    assert bad.status_code == 422


def test_decisions_paginate_without_skipping_or_repeating(shared_client: TestClient) -> None:
    everything = [i["id"] for i in get(shared_client, "/api/decisions")["items"]]
    seen: list[str] = []
    cursor: str | None = None
    for _ in range(10):
        extra: dict[str, object] = {"limit": 1}
        if cursor is not None:
            extra["before"] = cursor
        page = get(shared_client, "/api/decisions", **extra)
        seen += [i["id"] for i in page["items"]]
        cursor = page["next_before"]
        if cursor is None:
            break
    assert seen == everything
    bad = shared_client.get("/api/decisions", params={**PARAMS, "before": "garbage"})
    assert bad.status_code == 422
    too_many = shared_client.get("/api/decisions", params={**PARAMS, "limit": 100_000})
    assert too_many.status_code == 422


def test_a_decision_in_full_has_its_intent_and_fills(shared_client: TestClient) -> None:
    items = get(shared_client, "/api/decisions", outcome="taken")["items"]
    closed = next(i for i in items if i["order_status"] == "closed")
    detail = get(shared_client, f"/api/decisions/{closed['id']}")
    assert detail["id"] == closed["id"] and detail["symbol"] == "EURUSD"
    assert detail["signal"]["timeframe"] == "H1"
    assert Decimal(detail["signal"]["stop_price"]) < Decimal(detail["signal"]["reference_price"])
    assert detail["intent"]["status"] == "closed"
    assert detail["intent"]["client_id"] == closed["id"]
    assert [f["reason"] for f in detail["fills"]] == ["open", "close"]
    assert all(isinstance(f["price"], str) for f in detail["fills"])
    assert detail["fills"][0]["side"] == "buy" and detail["fills"][1]["side"] == "sell"


def test_a_decision_without_an_order_has_no_intent_or_fills(shared_client: TestClient) -> None:
    detail = get(shared_client, "/api/decisions/skipped-1")
    assert detail["intent"] is None and detail["fills"] == []
    assert detail["vetoes"][0]["source"] == "counter.news_due"


def test_an_unknown_decision_is_404(shared_client: TestClient) -> None:
    assert shared_client.get("/api/decisions/nope", params=PARAMS).status_code == 404


def test_decisions_of_an_empty_database_are_empty(runtime: Runtime) -> None:
    make_desk_db(runtime)
    page = make_client(runtime).get("/api/decisions", params={"run": "desk"}).json()
    assert page == {"items": [], "next_before": None}


# --- trades --------------------------------------------------------------------------------


def test_trades_are_round_trips_built_from_fills(shared_client: TestClient) -> None:
    (trade,) = get(shared_client, "/api/trades")["trades"]
    assert (trade["side"], trade["symbol"], trade["exit_reason"]) == (
        "buy",
        "EURUSD",
        "exit_signal",
    )
    assert trade["exit_time"] > trade["entry_time"]
    assert trade["units"] > 0 and trade["currency"] == "USD"
    assert Decimal(trade["stop_price"]) < Decimal(trade["entry_price"])
    assert abs(Decimal(trade["pnl"])) < 500  # a decimal string, after commissions
    decisions = get(shared_client, "/api/decisions", outcome="taken")["items"]
    assert trade["decision_id"] in [d["id"] for d in decisions]


def test_trades_of_an_empty_database_are_empty(runtime: Runtime) -> None:
    make_desk_db(runtime)
    assert make_client(runtime).get("/api/trades", params={"run": "desk"}).json() == {"trades": []}


# --- bars ----------------------------------------------------------------------------------


def test_bars_come_from_the_parquet_store(shared_client: TestClient) -> None:
    body = get(
        shared_client,
        "/api/bars",
        symbol="EURUSD",
        timeframe="H1",
        start="2024-01-08T00:00:00Z",
        end="2024-01-09T00:00:00Z",
    )
    assert (body["symbol"], body["timeframe"]) == ("EURUSD", "H1")
    bars = body["bars"]
    assert 20 <= len(bars) <= 24
    assert all(b["time"] >= "2024-01-08" and b["time"] < "2024-01-09" for b in bars)
    first = bars[0]
    assert set(first) == {"time", "open", "high", "low", "close", "volume"}
    assert isinstance(first["open"], str) and Decimal(first["high"]) >= Decimal(first["low"])


def test_bars_validate_symbol_and_timeframe_and_cap_the_count(shared_client: TestClient) -> None:
    ok = {"symbol": "EURUSD", "timeframe": "M1"}
    assert (
        shared_client.get("/api/bars", params={**PARAMS, **ok, "symbol": "XXXYYY"}).status_code
        == 422
    )
    assert (
        shared_client.get("/api/bars", params={**PARAMS, **ok, "timeframe": "W1"}).status_code
        == 422
    )
    body = get(shared_client, "/api/bars", **ok)  # no range: the newest, capped
    assert 0 < len(body["bars"]) <= 5000
    other = get(shared_client, "/api/bars", symbol="GBPUSD", timeframe="H1")
    assert other["bars"] == []  # nothing stored: empty, not an error


# --- system --------------------------------------------------------------------------------


def test_system_shows_policy_kill_switch_events_freshness_and_schema(
    shared_client: TestClient, shared_runtime: Runtime
) -> None:
    view = get(shared_client, "/api/system")
    policy = view["policy"]
    assert policy["account_mode"] == "demo"
    assert policy["max_leverage"] == "30" and policy["leverage_set"] is True
    assert (policy["daily_pct"], policy["weekly_pct"], policy["max_drawdown_pct"]) == (
        "2",
        "5",
        "10",
    )
    assert policy["max_open_trades"] == 3 and "EURUSD" in policy["allowed_pairs"]
    assert view["policy_error"] is None
    assert view["kill_switch"]["engaged"] is False
    kinds = {e["kind"] for e in view["events"]}
    assert "book_started" in kinds
    times = [e["time"] for e in view["events"]]
    assert times == sorted(times, reverse=True)
    fresh = {(f["symbol"], f["timeframe"]): f["last_bar_time"] for f in view["freshness"]}
    assert ("EURUSD", "H1") in fresh and ("EURUSD", "M1") in fresh
    assert fresh[("EURUSD", "H1")].startswith("2024-01-")
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(shared_runtime.replay_db)) as conn:
        assert view["schema_version"] == schema_version(conn)


def test_an_unset_leverage_cap_is_reported_as_not_set(runtime: Runtime, tmp_path: Path) -> None:
    from desk.entrypoints.api.app import AppConfig, create_app
    from tests.risk.risk_fixtures import policy

    app = create_app(
        AppConfig(
            runtime_dir=runtime.root,
            data_root=runtime.store.root,
            policy_loader=lambda: policy(leverage={}),
            port=8765,
        )
    )
    view = TestClient(app, base_url="http://127.0.0.1:8765").get("/api/system", params=PARAMS)
    assert view.json()["policy"]["max_leverage"] is None
    assert view.json()["policy"]["leverage_set"] is False


def test_system_of_an_empty_database(runtime: Runtime) -> None:
    make_desk_db(runtime)
    view = make_client(runtime).get("/api/system", params={"run": "desk"}).json()
    assert view["events"] == [] and view["schema_version"] >= 4
