import hashlib
import hmac
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from desk.shared.domain.primitives import Side
from desk.trading.application.crypto_ports import (
    CryptoOpenPosition,
    CryptoOrderOutcomeUnknownError,
    CryptoOrderRequest,
    CryptoUnprotectedPositionError,
)
from desk.trading.infrastructure.gateio_broker import (
    DEFAULT_GATE_QUANTO_MULTIPLIERS,
    MAINNET_BASE_URL,
    TESTNET_BASE_URL,
    CryptoAccountSnapshot,
    DryRunGateBroker,
    GateBroker,
    GateBrokerError,
    GateCredentials,
    GateOrderOutcomeUnknown,
    GateOrderRejected,
    GatePermissionError,
    GateTransportError,
    GateUnprotectedPositionError,
    _default_http_request,
    sign_gate_v4,
)

FIXED_NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)
FIXED_TS = str(int(FIXED_NOW.timestamp()))


def _creds() -> GateCredentials:
    return GateCredentials(api_key="gate-key-123", api_secret="gate-super-secret-xyz")


def _valid_account_payload(**extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "user": 123456,
        "currency": "USDT",
        "total": "10000.0",
        "available": "9500.0",
        "permissions": {
            "futures": ["Order", "Position"],
            "spot": [],
            "wallet": [],
        },
    }
    base.update(extra)
    return base


def _valid_buy_request(
    *,
    client_order_id: str = "ord-001",
    symbol: str = "BTCUSDT",
    qty: Decimal = Decimal("0.010"),
    entry_price_hint: Decimal = Decimal("60000"),
    stop_loss: Decimal = Decimal("59000"),
    take_profit: Decimal | None = Decimal("62000"),
) -> CryptoOrderRequest:
    return CryptoOrderRequest(
        client_order_id=client_order_id,
        symbol=symbol,
        side=Side.BUY,
        qty=qty,
        entry_price_hint=entry_price_hint,
        stop_loss=stop_loss,
        take_profit=take_profit,
    )


# ---------------------------------------------------------------------------
# 1. Exceptions & Credentials
# ---------------------------------------------------------------------------


def test_exception_hierarchy() -> None:
    assert issubclass(GateBrokerError, RuntimeError)
    assert issubclass(GatePermissionError, GateBrokerError)
    assert issubclass(GateOrderRejected, GateBrokerError)


def test_credentials_validate_and_hide_secret() -> None:
    with pytest.raises((ValueError, ValidationError)):
        GateCredentials(api_key="", api_secret="s")
    with pytest.raises((ValueError, ValidationError)):
        GateCredentials(api_key="   ", api_secret="s")
    with pytest.raises((ValueError, ValidationError)):
        GateCredentials(api_key="k", api_secret="   ")

    creds = _creds()
    assert "gate-super-secret-xyz" not in repr(creds)
    assert "gate-super-secret-xyz" not in str(creds)
    assert "gate-key-123" in repr(creds)


# ---------------------------------------------------------------------------
# 2. Gate.io v4 HMAC-SHA512 signing
# ---------------------------------------------------------------------------


def test_sign_gate_v4_exact_hmac_sha512_spec() -> None:
    body = '{"contract":"BTC_USDT","size":100,"price":"0","tif":"ioc"}'
    body_hash = hashlib.sha512(body.encode("utf-8")).hexdigest()
    expected_prehash = f"POST\n/api/v4/futures/usdt/orders\n\n{body_hash}\n{FIXED_TS}"
    expected_sig = hmac.new(
        b"my-secret",
        expected_prehash.encode("utf-8"),
        hashlib.sha512,
    ).hexdigest()

    actual = sign_gate_v4(
        api_secret="my-secret",
        method="post",
        path="/api/v4/futures/usdt/orders",
        query_string="",
        body=body,
        timestamp=FIXED_TS,
    )
    assert actual == expected_sig
    assert len(actual) == 128


# ---------------------------------------------------------------------------
# 3. Account mode & base URL & fail-closed kill switch
# ---------------------------------------------------------------------------


def test_account_mode_defaults_to_testnet_and_is_immutable() -> None:
    broker_test = GateBroker(credentials=_creds(), http_request=lambda m, u, h, d: {})
    assert broker_test.account_mode == "testnet"
    assert broker_test.base_url == TESTNET_BASE_URL

    broker_live = GateBroker(
        account_mode="live",
        credentials=_creds(),
        http_request=lambda m, u, h, d: {},
    )
    assert broker_live.account_mode == "live"
    assert broker_live.base_url == MAINNET_BASE_URL

    with pytest.raises(AttributeError):
        broker_test.account_mode = "live"  # type: ignore[misc]
    with pytest.raises(ValueError, match="account_mode"):
        GateBroker(
            account_mode="paper",  # type: ignore[arg-type]
            credentials=_creds(),
            http_request=lambda m, u, h, d: {},
        )


def test_default_kill_switch_checks_both_kill_crypto_and_kill(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from desk.trading.infrastructure import gateio_broker

    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    monkeypatch.setattr(gateio_broker, "REPO_ROOT", tmp_path)

    broker = GateBroker(credentials=_creds(), http_request=lambda m, u, h, d: {})
    assert broker.is_kill_switch_engaged() is False

    (runtime_dir / "KILL_CRYPTO").write_text("stop")
    assert broker.is_kill_switch_engaged() is True
    (runtime_dir / "KILL_CRYPTO").unlink()
    assert broker.is_kill_switch_engaged() is False

    (runtime_dir / "KILL").write_text("stop")
    assert broker.is_kill_switch_engaged() is True


def test_standalone_dry_run_broker_defaults_to_fail_closed_kill_switch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from desk.trading.infrastructure import gateio_broker

    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    monkeypatch.setattr(gateio_broker, "REPO_ROOT", tmp_path)

    dry = DryRunGateBroker()
    assert dry.is_kill_switch_engaged() is False

    (runtime_dir / "KILL_CRYPTO").write_text("stop")
    assert dry.is_kill_switch_engaged() is True
    with pytest.raises(GateOrderRejected, match="kill switch"):
        dry.place_market_order(_valid_buy_request())


# ---------------------------------------------------------------------------
# 4. verify_api_key (fail-closed when permissions missing or unsafe)
# ---------------------------------------------------------------------------


def test_verify_api_key_succeeds_and_signs_get_accounts() -> None:
    captured: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        captured.append((method, url, dict(headers), data))
        return _valid_account_payload()

    broker = GateBroker(
        credentials=_creds(),
        http_request=fake_http,
        kill_switch_check=lambda: False,
        clock=lambda: FIXED_NOW,
    )
    perms = broker.verify_api_key()
    assert perms.read_only is False
    assert perms.has_contract_trade is True
    assert perms.has_withdrawal_or_transfer is False

    assert len(captured) == 1
    method, url, headers, _ = captured[0]
    assert method == "GET"
    assert url == f"{TESTNET_BASE_URL}/futures/usdt/accounts"
    assert headers["KEY"] == "gate-key-123"
    assert headers["Timestamp"] == FIXED_TS
    assert headers["SIGN"] == sign_gate_v4(
        api_secret="gate-super-secret-xyz",
        method="GET",
        path="/api/v4/futures/usdt/accounts",
        query_string="",
        body="",
        timestamp=FIXED_TS,
    )


def test_verify_api_key_fails_closed_when_permissions_missing_or_unsafe() -> None:
    # Live mode MUST fail closed if "permissions" field is missing!
    b_live_missing_perms = GateBroker(
        account_mode="live",
        credentials=_creds(),
        http_request=lambda m, u, h, d: {
            "user": 123456,
            "currency": "USDT",
            "total": "10000.0",
        },
        kill_switch_check=lambda: False,
    )
    with pytest.raises(GatePermissionError, match="permission scopes missing"):
        b_live_missing_perms.verify_api_key()

    # Testnet mode accepts real Gate.io /futures/usdt/accounts balance payload (no real withdrawals)
    b_testnet_unscoped = GateBroker(
        account_mode="testnet",
        credentials=_creds(),
        http_request=lambda m, u, h, d: {
            "user": 123456,
            "currency": "USDT",
            "total": "10000.0",
        },
        kill_switch_check=lambda: False,
    )
    testnet_perms = b_testnet_unscoped.verify_api_key()
    assert testnet_perms.has_contract_trade is True
    assert testnet_perms.has_withdrawal_or_transfer is False

    # HTTP/auth error -> GatePermissionError
    def raise_err(m: str, u: str, h: dict[str, str], d: dict[str, Any] | None) -> Any:
        raise GateBrokerError("401 Unauthorized")

    b_err = GateBroker(
        credentials=_creds(),
        http_request=raise_err,
        kill_switch_check=lambda: False,
    )
    with pytest.raises(GatePermissionError):
        b_err.verify_api_key()

    # Error payload with Gate.io "label"
    b_label = GateBroker(
        credentials=_creds(),
        http_request=lambda m, u, h, d: {"label": "INVALID_KEY", "message": "bad key"},
        kill_switch_check=lambda: False,
    )
    with pytest.raises(GatePermissionError, match="INVALID_KEY"):
        b_label.verify_api_key()

    # Malformed non-dict payload
    b_list = GateBroker(
        credentials=_creds(),
        http_request=lambda m, u, h, d: [],
        kill_switch_check=lambda: False,
    )
    with pytest.raises(GatePermissionError):
        b_list.verify_api_key()

    # Withdrawal permission reported -> GatePermissionError
    b_withdraw = GateBroker(
        credentials=_creds(),
        http_request=lambda m, u, h, d: _valid_account_payload(
            permissions={"wallet": ["withdraw"]}
        ),
        kill_switch_check=lambda: False,
    )
    with pytest.raises(GatePermissionError, match="withdrawal"):
        b_withdraw.verify_api_key()


# ---------------------------------------------------------------------------
# 5. open_positions (reads active price_orders SL + quanto_multiplier conversion)
# ---------------------------------------------------------------------------


def test_open_positions_converts_quanto_and_attaches_active_price_order_sl() -> None:
    assert DEFAULT_GATE_QUANTO_MULTIPLIERS["BTC_USDT"] == Decimal("0.0001")
    assert DEFAULT_GATE_QUANTO_MULTIPLIERS["ETH_USDT"] == Decimal("0.01")
    assert DEFAULT_GATE_QUANTO_MULTIPLIERS["SOL_USDT"] == Decimal("1")

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers
        if method == "GET" and url == f"{TESTNET_BASE_URL}/futures/usdt/positions":
            return [
                {
                    "contract": "BTC_USDT",
                    "size": 100,  # 100 * 0.0001 = 0.0100 BTC
                    "entry_price": "60000.5",
                    "unrealised_pnl": "120.25",
                },
                {
                    "contract": "ETH_USDT",
                    "size": -10,  # 10 * 0.01 = 0.10 ETH
                    "entry_price": "3000.0",
                    "unrealised_pnl": "-15.5",
                },
                {
                    "contract": "SOL_USDT",
                    "size": 0,
                    "entry_price": "150.0",
                    "unrealised_pnl": "0",
                },
            ]
        if method == "GET" and url == f"{TESTNET_BASE_URL}/futures/usdt/price_orders":
            assert data == {"status": "open"}
            return [
                {
                    "id": 554433,
                    "initial": {
                        "contract": "BTC_USDT",
                        "reduce_only": True,
                        "close": True,
                    },
                    "trigger": {
                        "price": "59000.0",
                        "rule": 2,
                    },
                }
            ]
        raise AssertionError(f"unexpected call: {method} {url}")

    broker = GateBroker(
        credentials=_creds(),
        http_request=fake_http,
        kill_switch_check=lambda: False,
    )
    positions = broker.open_positions("linear")
    assert positions == (
        CryptoOpenPosition(
            symbol="BTCUSDT",
            side=Side.BUY,
            qty=Decimal("0.0100"),
            avg_price=Decimal("60000.5"),
            stop_loss=Decimal("59000.0"),
            unrealised_pnl=Decimal("120.25"),
        ),
        CryptoOpenPosition(
            symbol="ETHUSDT",
            side=Side.SELL,
            qty=Decimal("0.10"),
            avg_price=Decimal("3000.0"),
            stop_loss=None,
            unrealised_pnl=Decimal("-15.5"),
        ),
    )


def test_open_positions_fails_closed_when_price_orders_malformed() -> None:
    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del method, headers, data
        if url.endswith("/futures/usdt/positions"):
            return [{"contract": "BTC_USDT", "size": 10, "entry_price": "60000"}]
        if url.endswith("/futures/usdt/price_orders"):
            return {"label": "INTERNAL_ERROR", "message": "boom"}
        raise AssertionError(f"unexpected url: {url}")

    broker = GateBroker(
        credentials=_creds(),
        http_request=fake_http,
        kill_switch_check=lambda: False,
    )
    with pytest.raises(GateBrokerError, match="price_orders"):
        broker.open_positions("linear")


# ---------------------------------------------------------------------------
# 6. place_market_order (Rule 5 SL + Rule 8 kill switch + quanto + loud rollback)
# ---------------------------------------------------------------------------


def test_place_market_order_blocked_by_kill_switch_with_zero_http_calls() -> None:
    calls: list[Any] = []
    broker = GateBroker(
        credentials=_creds(),
        http_request=lambda m, u, h, d: calls.append((m, u, d)),
        kill_switch_check=lambda: True,
    )
    with pytest.raises(GateOrderRejected, match="kill switch"):
        broker.place_market_order(_valid_buy_request())
    assert calls == []


def test_place_market_order_converts_quanto_and_uses_single_position_sl() -> None:
    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers
        calls.append((method, url, data))
        if url.endswith("/futures/usdt/accounts"):
            return _valid_account_payload()
        if url.endswith("/futures/usdt/orders"):
            return {"id": 998877, "status": "finished"}
        if url.endswith("/futures/usdt/price_orders"):
            return {"id": 554433}
        raise AssertionError(f"unexpected call: {method} {url}")

    broker = GateBroker(
        credentials=_creds(),
        http_request=fake_http,
        kill_switch_check=lambda: False,
        clock=lambda: FIXED_NOW,
    )
    long_cid = "a" * 34  # > 28 chars, must truncate cleanly to t-<28 chars>
    result = broker.place_market_order(
        _valid_buy_request(client_order_id=long_cid, qty=Decimal("0.010"))
    )

    assert result.order_id == "998877"
    assert result.client_order_id == long_cid
    assert result.symbol == "BTCUSDT"
    assert result.side is Side.BUY
    assert result.qty == Decimal("0.010")
    assert result.stop_loss == Decimal("59000")
    assert result.dry_run is False

    assert len(calls) == 3
    # 1. verify_api_key
    assert calls[0][0] == "GET" and calls[0][1].endswith("/futures/usdt/accounts")
    # 2. market order with integer contracts (0.010 / 0.0001 = 100)
    m_method, m_url, m_body = calls[1]
    assert m_method == "POST" and m_url.endswith("/futures/usdt/orders")
    assert m_body is not None
    assert m_body["contract"] == "BTC_USDT"
    assert m_body["tif"] == "ioc"
    assert m_body["price"] == "0"
    assert m_body["text"] == f"t-{'a' * 28}"
    assert m_body["size"] == 100
    assert type(m_body["size"]) is int
    # 3. mandatory stop-loss price order in single-position mode (close=True, no auto_size)
    sl_method, sl_url, sl_body = calls[2]
    assert sl_method == "POST" and sl_url.endswith("/futures/usdt/price_orders")
    assert sl_body is not None
    assert sl_body["initial"]["contract"] == "BTC_USDT"
    assert sl_body["initial"]["close"] is True
    assert sl_body["initial"]["reduce_only"] is True
    assert "auto_size" not in sl_body["initial"]
    assert sl_body["trigger"]["price"] == "59000"
    assert sl_body["trigger"]["rule"] == 2  # <= stop_loss for BUY


def test_place_market_order_rejects_non_integral_quanto_qty() -> None:
    broker = GateBroker(
        credentials=_creds(),
        http_request=lambda m, u, h, d: _valid_account_payload(),
        kill_switch_check=lambda: False,
        quanto_multipliers={"BTC_USDT": Decimal("0.003")},
    )
    # 0.010 is not an exact multiple of 0.003
    with pytest.raises(GateOrderRejected, match="quanto"):
        broker.place_market_order(_valid_buy_request(qty=Decimal("0.010")))


def test_place_market_order_reports_rollback_failure_loudly_when_sl_and_rollback_fail() -> None:
    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers
        calls.append((method, url, data))
        if url.endswith("/futures/usdt/accounts"):
            return _valid_account_payload()
        if url.endswith("/futures/usdt/orders") and len(calls) == 2:
            return {"id": "ord-123"}
        if url.endswith("/futures/usdt/price_orders"):
            raise GateBrokerError("price_orders failed")
        if url.endswith("/futures/usdt/orders") and len(calls) == 4:
            raise GateBrokerError("rollback close timed out")
        raise AssertionError(f"unexpected call: {method} {url}")

    broker = GateBroker(
        credentials=_creds(),
        http_request=fake_http,
        kill_switch_check=lambda: False,
    )
    with pytest.raises(GateUnprotectedPositionError, match="rollback close timed out") as exc_info:
        broker.place_market_order(_valid_buy_request())
    assert isinstance(exc_info.value, GateOrderRejected)
    assert isinstance(exc_info.value, CryptoUnprotectedPositionError)

    assert len(calls) == 4
    close_method, close_url, close_body = calls[3]
    assert close_method == "POST"
    assert close_url.endswith("/futures/usdt/orders")
    assert close_body is not None
    assert close_body["contract"] == "BTC_USDT"
    assert close_body["close"] is True
    assert close_body["reduce_only"] is True


def test_place_market_order_raises_unprotected_error_when_rollback_rejected_with_label() -> None:
    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers
        calls.append((method, url, data))
        if url.endswith("/futures/usdt/accounts"):
            return _valid_account_payload()
        if url.endswith("/futures/usdt/orders") and len(calls) == 2:
            return {"id": "ord-123"}
        if url.endswith("/futures/usdt/price_orders"):
            raise GateBrokerError("price_orders failed")
        if url.endswith("/futures/usdt/orders") and len(calls) == 4:
            return {"label": "ORDER_NOT_FILLED", "message": "close rejected"}
        raise AssertionError(f"unexpected call: {method} {url}")

    broker = GateBroker(
        credentials=_creds(),
        http_request=fake_http,
        kill_switch_check=lambda: False,
    )
    with pytest.raises(GateUnprotectedPositionError, match="ORDER_NOT_FILLED"):
        broker.place_market_order(_valid_buy_request())


def test_place_market_order_raises_plain_rejected_when_sl_fails_but_rollback_succeeds() -> None:
    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers
        calls.append((method, url, data))
        if url.endswith("/futures/usdt/accounts"):
            return _valid_account_payload()
        if url.endswith("/futures/usdt/orders") and len(calls) == 2:
            return {"id": "ord-123"}
        if url.endswith("/futures/usdt/price_orders"):
            raise GateBrokerError("price_orders failed")
        if url.endswith("/futures/usdt/orders") and len(calls) == 4:
            return {"id": "close-456", "status": "finished", "left": 0}
        raise AssertionError(f"unexpected call: {method} {url}")

    broker = GateBroker(
        credentials=_creds(),
        http_request=fake_http,
        kill_switch_check=lambda: False,
    )
    # the fill is confirmed, so the caller must re-check the net position (never a plain reject)
    with pytest.raises(GateOrderOutcomeUnknown, match="rollback=succeeded") as exc_info:
        broker.place_market_order(_valid_buy_request())
    assert isinstance(exc_info.value, CryptoOrderOutcomeUnknownError)
    assert not isinstance(exc_info.value, GateUnprotectedPositionError)


# ---------------------------------------------------------------------------
# 7. emergency_cancel_and_close_all (passes contract param on DELETE!)
# ---------------------------------------------------------------------------


def test_emergency_cancel_and_close_all_passes_contract_and_closes_resiliently() -> None:
    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers
        calls.append((method, url, data))
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            return [
                {
                    "contract": "BTC_USDT",
                    "size": 100,
                    "entry_price": "60000",
                    "unrealised_pnl": "0",
                },
                {"contract": "ETH_USDT", "size": -10, "entry_price": "3000", "unrealised_pnl": "0"},
            ]
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            return []
        if method == "DELETE" and url.endswith("/futures/usdt/orders"):
            assert data is not None and "contract" in data
            return []
        if method == "DELETE" and url.endswith("/futures/usdt/price_orders"):
            assert data is not None and "contract" in data
            return []
        if method == "POST" and url.endswith("/futures/usdt/orders"):
            assert data is not None
            if data["contract"] == "BTC_USDT":
                raise GateBrokerError("transient error on BTC")
            return {"id": "close-eth"}
        raise AssertionError(f"unexpected call: {method} {url}")

    broker = GateBroker(
        credentials=_creds(),
        http_request=fake_http,
        kill_switch_check=lambda: False,
    )
    report = broker.emergency_cancel_and_close_all("linear")
    assert report.cancelled_orders is True
    assert report.closed_positions == ("ETHUSDT",)
    assert len(report.errors) == 1
    assert "BTCUSDT" in report.errors[0]

    delete_orders_contracts = [
        d["contract"]
        for m, u, d in calls
        if m == "DELETE" and u.endswith("/futures/usdt/orders") and d is not None
    ]
    delete_price_contracts = [
        d["contract"]
        for m, u, d in calls
        if m == "DELETE" and u.endswith("/futures/usdt/price_orders") and d is not None
    ]
    assert set(delete_orders_contracts) == {"BTC_USDT", "ETH_USDT", "SOL_USDT"}
    # Failed close on BTC_USDT MUST preserve its stop-loss; closed ETH_USDT & flat SOL_USDT deleted.
    assert set(delete_price_contracts) == {"ETH_USDT", "SOL_USDT"}


# ---------------------------------------------------------------------------
# 8. DryRunGateBroker
# ---------------------------------------------------------------------------


def test_dry_run_gate_broker_validates_and_never_sends_writes() -> None:
    writes: list[tuple[str, str]] = []

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers, data
        if method in ("POST", "DELETE"):
            writes.append((method, url))
        if url.endswith("/futures/usdt/accounts"):
            return _valid_account_payload()
        return []

    inner = GateBroker(
        credentials=_creds(),
        http_request=fake_http,
        kill_switch_check=lambda: False,
    )
    dry = DryRunGateBroker(inner=inner)
    result = dry.place_market_order(_valid_buy_request(client_order_id="dry-1"))
    assert result.dry_run is True
    assert result.client_order_id == "dry-1"
    assert len(dry.recorded_orders) == 1
    assert writes == []

    report = dry.emergency_cancel_and_close_all()
    assert report.cancelled_orders is False
    assert report.closed_positions == ()
    assert writes == []

    # Kill switch still blocks dry-run
    dry_killed = DryRunGateBroker(inner=inner, kill_switch_check=lambda: True)
    with pytest.raises(GateOrderRejected, match="kill switch"):
        dry_killed.place_market_order(_valid_buy_request())
    assert json.dumps(writes) == "[]"


# ---------------------------------------------------------------------------
# 9. account_snapshot (M9h)
# ---------------------------------------------------------------------------


def test_account_snapshot_parses_balances_equity_margins_and_dual_mode() -> None:
    captured: list[tuple[str, str]] = []

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers, data
        captured.append((method, url))
        return {
            "user": 123456,
            "currency": "usdt",
            "total": "12500.50",
            "available": "10100.25",
            "unrealised_pnl": "-150.75",
            "position_margin": "2000.00",
            "order_margin": "400.25",
            "in_dual_mode": True,
        }

    broker = GateBroker(
        credentials=_creds(),
        http_request=fake_http,
        kill_switch_check=lambda: False,
        clock=lambda: FIXED_NOW,
    )
    snap = broker.account_snapshot()
    assert isinstance(snap, CryptoAccountSnapshot)
    assert captured == [("GET", f"{TESTNET_BASE_URL}/futures/usdt/accounts")]
    assert snap.currency == "USDT"
    assert snap.total == Decimal("12500.50")
    assert snap.available == Decimal("10100.25")
    assert snap.unrealised_pnl == Decimal("-150.75")
    assert snap.equity == Decimal("12349.75")
    assert snap.position_margin == Decimal("2000.00")
    assert snap.order_margin == Decimal("400.25")
    assert snap.in_dual_mode is True


def test_account_snapshot_defaults_optional_margins_and_rejects_bad_payloads() -> None:
    broker_min = GateBroker(
        credentials=_creds(),
        http_request=lambda m, u, h, d: {"total": "5000", "available": "5000"},
        kill_switch_check=lambda: False,
    )
    snap = broker_min.account_snapshot()
    assert snap.currency == "USDT"
    assert snap.total == Decimal("5000")
    assert snap.available == Decimal("5000")
    assert snap.unrealised_pnl == Decimal("0")
    assert snap.equity == Decimal("5000")
    assert snap.position_margin == Decimal("0")
    assert snap.order_margin == Decimal("0")
    assert snap.in_dual_mode is False

    bad_payloads: tuple[Any, ...] = (
        [],
        {"label": "INVALID_KEY", "message": "bad key"},
        {"currency": "USDT", "total": "1000"},  # missing available
        {"currency": "USDT", "available": "1000"},  # missing total
        {"total": "NaN", "available": "1000"},
    )
    for bad_payload in bad_payloads:

        def _bad_http(
            m: str,
            u: str,
            h: dict[str, str],
            d: dict[str, Any] | None,
            payload: Any = bad_payload,
        ) -> Any:
            del m, u, h, d
            return payload

        broker_bad = GateBroker(
            credentials=_creds(),
            http_request=_bad_http,
            kill_switch_check=lambda: False,
        )
        with pytest.raises(GateBrokerError):
            broker_bad.account_snapshot()


def test_dry_run_gate_broker_account_snapshot_delegates_or_returns_paper_default() -> None:
    standalone = DryRunGateBroker(kill_switch_check=lambda: False)
    default_snap = standalone.account_snapshot()
    assert default_snap.currency == "USDT"
    assert default_snap.total == Decimal("10000")
    assert default_snap.available == Decimal("10000")
    assert default_snap.unrealised_pnl == Decimal("0")
    assert default_snap.equity == Decimal("10000")
    assert default_snap.in_dual_mode is False

    inner = GateBroker(
        credentials=_creds(),
        http_request=lambda m, u, h, d: {
            "currency": "USDT",
            "total": "8000",
            "available": "7500",
            "unrealised_pnl": "250",
        },
        kill_switch_check=lambda: False,
    )
    delegating = DryRunGateBroker(inner=inner, kill_switch_check=lambda: False)
    snap = delegating.account_snapshot()
    assert snap.total == Decimal("8000")
    assert snap.available == Decimal("7500")
    assert snap.equity == Decimal("8250")


# ---------------------------------------------------------------------------
# 10. close_position & update_stop_loss (M9i)
# ---------------------------------------------------------------------------


def test_close_position_cancels_orders_and_submits_reduce_only_close_even_when_killed() -> None:
    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers
        calls.append((method, url, data))
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return _valid_account_payload()
        if method == "DELETE" and url.endswith("/futures/usdt/orders"):
            return []
        if method == "DELETE" and url.endswith("/futures/usdt/price_orders"):
            return []
        if method == "POST" and url.endswith("/futures/usdt/orders"):
            return {"id": "close-123", "status": "finished"}
        raise AssertionError(f"unexpected call: {method} {url}")

    # Risk-reducing close MUST succeed even when kill switch is engaged!
    broker = GateBroker(
        credentials=_creds(),
        http_request=fake_http,
        kill_switch_check=lambda: True,
        clock=lambda: FIXED_NOW,
    )
    assert broker.close_position("BTCUSDT") is True
    assert [(m, u.removeprefix(TESTNET_BASE_URL), d) for m, u, d in calls] == [
        ("GET", "/futures/usdt/accounts", None),
        ("DELETE", "/futures/usdt/orders", {"contract": "BTC_USDT"}),
        (
            "POST",
            "/futures/usdt/orders",
            {
                "contract": "BTC_USDT",
                "size": 0,
                "price": "0",
                "tif": "ioc",
                "close": True,
                "reduce_only": True,
            },
        ),
        ("DELETE", "/futures/usdt/price_orders", {"contract": "BTC_USDT"}),
    ]


def test_close_position_raises_gate_broker_error_on_gate_label_error() -> None:
    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers, data
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return _valid_account_payload()
        if method == "DELETE":
            return []
        if method == "POST" and url.endswith("/futures/usdt/orders"):
            return {"label": "POSITION_EMPTY", "message": "no position to close"}
        raise AssertionError(f"unexpected call: {method} {url}")

    broker = GateBroker(
        credentials=_creds(),
        http_request=fake_http,
        kill_switch_check=lambda: False,
    )
    with pytest.raises(GateBrokerError, match="POSITION_EMPTY"):
        broker.close_position("BTCUSDT")


def test_update_stop_loss_places_new_before_cancelling_old_for_long_and_short() -> None:
    # LONG tightening: 59000 -> 60500 (strictly higher)
    long_calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def long_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers
        long_calls.append((method, url, data))
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return _valid_account_payload()
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            return [{"contract": "BTC_USDT", "size": 100, "entry_price": "60000"}]
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            return [
                {
                    "id": 777,
                    "initial": {"contract": "BTC_USDT", "reduce_only": True, "close": True},
                    "trigger": {"price": "59000", "rule": 2},
                },
                {
                    "id": 888,
                    "initial": {"contract": "ETH_USDT", "reduce_only": True, "close": True},
                    "trigger": {"price": "2800", "rule": 2},
                },
            ]
        if method == "POST" and url.endswith("/futures/usdt/price_orders"):
            return {"id": 999}
        if method == "DELETE" and url.endswith("/futures/usdt/price_orders/777"):
            return {"id": 777}
        raise AssertionError(f"unexpected call: {method} {url}")

    broker = GateBroker(
        credentials=_creds(),
        http_request=long_http,
        kill_switch_check=lambda: False,
        clock=lambda: FIXED_NOW,
    )
    updated = broker.update_stop_loss("BTCUSDT", side=Side.BUY, new_stop=Decimal("60500"))
    assert updated == Decimal("60500")

    # Verify ordering: POST /price_orders MUST happen BEFORE DELETE /price_orders/777
    post_idx = next(
        i
        for i, (m, u, _) in enumerate(long_calls)
        if m == "POST" and u.endswith("/futures/usdt/price_orders")
    )
    del_idx = next(
        i
        for i, (m, u, _) in enumerate(long_calls)
        if m == "DELETE" and u.endswith("/futures/usdt/price_orders/777")
    )
    assert post_idx < del_idx
    # ETH trigger order 888 must NOT be cancelled
    assert not any("888" in u for _, u, _ in long_calls)
    post_body = long_calls[post_idx][2]
    assert post_body is not None
    assert post_body["order_type"] == "plan-close-long-position"
    assert post_body["trigger"]["rule"] == 2
    assert post_body["trigger"]["price"] == "60500"
    assert post_body["initial"]["close"] is True
    assert post_body["initial"]["reduce_only"] is True

    # SHORT tightening: 3200 -> 3050 (strictly lower)
    short_calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def short_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers
        short_calls.append((method, url, data))
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return _valid_account_payload()
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            return [{"contract": "ETH_USDT", "size": -10, "entry_price": "3100"}]
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            return [
                {
                    "id": "old-eth-sl",
                    "initial": {"contract": "ETH_USDT", "reduce_only": True, "close": True},
                    "trigger": {"price": "3200", "rule": 1},
                }
            ]
        if method == "POST" and url.endswith("/futures/usdt/price_orders"):
            return {"id": "new-eth-sl"}
        if method == "DELETE" and url.endswith("/futures/usdt/price_orders/old-eth-sl"):
            return {"id": "old-eth-sl"}
        raise AssertionError(f"unexpected call: {method} {url}")

    broker_short = GateBroker(
        credentials=_creds(),
        http_request=short_http,
        kill_switch_check=lambda: False,
    )
    assert broker_short.update_stop_loss("ETHUSDT", side=Side.SELL, new_stop=Decimal("3050")) == (
        Decimal("3050")
    )
    sp_idx = next(i for i, (m, _, _) in enumerate(short_calls) if m == "POST")
    sd_idx = next(i for i, (m, _, _) in enumerate(short_calls) if m == "DELETE")
    assert sp_idx < sd_idx
    short_body = short_calls[sp_idx][2]
    assert short_body is not None
    assert short_body["order_type"] == "plan-close-short-position"
    assert short_body["trigger"]["rule"] == 1


def test_update_stop_loss_refuses_unsafe_updates_and_preserves_old_on_post_failure() -> None:
    # 1. Kill switch engaged -> zero HTTP calls
    calls_killed: list[Any] = []
    b_killed = GateBroker(
        credentials=_creds(),
        http_request=lambda m, u, h, d: calls_killed.append((m, u)),
        kill_switch_check=lambda: True,
    )
    with pytest.raises(GateOrderRejected, match="kill switch"):
        b_killed.update_stop_loss("BTCUSDT", side=Side.BUY, new_stop=Decimal("60500"))
    assert calls_killed == []

    # 2. Non-positive or non-finite stop -> rejected with zero HTTP calls
    for bad_stop in (Decimal("0"), Decimal("-100"), Decimal("NaN"), Decimal("Infinity")):
        with pytest.raises(GateOrderRejected):
            GateBroker(
                credentials=_creds(),
                http_request=lambda m, u, h, d: calls_killed.append((m, u)),
                kill_switch_check=lambda: False,
            ).update_stop_loss("BTCUSDT", side=Side.BUY, new_stop=bad_stop)
    assert calls_killed == []

    # 3. Widening or equal stop refused for LONG and SHORT
    def long_pos_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del method, headers, data
        if url.endswith("/futures/usdt/accounts"):
            return _valid_account_payload()
        if url.endswith("/futures/usdt/positions"):
            return [{"contract": "BTC_USDT", "size": 100, "entry_price": "60000"}]
        if url.endswith("/futures/usdt/price_orders"):
            return [
                {
                    "id": 777,
                    "initial": {"contract": "BTC_USDT", "reduce_only": True, "close": True},
                    "trigger": {"price": "59000", "rule": 2},
                }
            ]
        raise AssertionError(f"must not write on widening/equal stop: {url}")

    b_long = GateBroker(
        credentials=_creds(),
        http_request=long_pos_http,
        kill_switch_check=lambda: False,
    )
    with pytest.raises(GateOrderRejected, match="widen"):
        b_long.update_stop_loss("BTCUSDT", side=Side.BUY, new_stop=Decimal("58500"))
    with pytest.raises(GateOrderRejected, match="widen"):
        b_long.update_stop_loss("BTCUSDT", side=Side.BUY, new_stop=Decimal("59000"))

    # Missing position / wrong side
    with pytest.raises(GateOrderRejected, match="position"):
        b_long.update_stop_loss("BTCUSDT", side=Side.SELL, new_stop=Decimal("59500"))
    with pytest.raises(GateOrderRejected, match="position"):
        b_long.update_stop_loss("ETHUSDT", side=Side.BUY, new_stop=Decimal("3100"))

    # 4. If POST new trigger order fails, old stop MUST NOT be cancelled!
    deletes: list[str] = []

    def fail_post_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers, data
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return _valid_account_payload()
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            return [{"contract": "BTC_USDT", "size": 100, "entry_price": "60000"}]
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            return [
                {
                    "id": 777,
                    "initial": {"contract": "BTC_USDT", "reduce_only": True, "close": True},
                    "trigger": {"price": "59000", "rule": 2},
                }
            ]
        if method == "POST" and url.endswith("/futures/usdt/price_orders"):
            raise GateBrokerError("exchange busy")
        if method == "DELETE":
            deletes.append(url)
            return {}
        raise AssertionError(f"unexpected call: {method} {url}")

    b_fail = GateBroker(
        credentials=_creds(),
        http_request=fail_post_http,
        kill_switch_check=lambda: False,
    )
    with pytest.raises(GateOrderRejected, match="exchange busy"):
        b_fail.update_stop_loss("BTCUSDT", side=Side.BUY, new_stop=Decimal("60100"))
    assert deletes == []


def test_dry_run_gate_broker_close_position_and_update_stop_loss_record_with_zero_writes() -> None:
    writes: list[tuple[str, str]] = []

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers, data
        if method in ("POST", "DELETE"):
            writes.append((method, url))
        return _valid_account_payload()

    inner = GateBroker(
        credentials=_creds(),
        http_request=fake_http,
        kill_switch_check=lambda: False,
    )
    dry = DryRunGateBroker(inner=inner)
    assert dry.close_position("BTCUSDT") is True
    assert dry.recorded_closes == ["BTCUSDT"]

    assert dry.update_stop_loss("BTCUSDT", side=Side.BUY, new_stop=Decimal("60500")) == Decimal(
        "60500"
    )
    assert dry.recorded_stop_updates == [("BTCUSDT", Side.BUY, Decimal("60500"))]
    assert writes == []

    # Invalid stop rejected
    with pytest.raises(GateOrderRejected):
        dry.update_stop_loss("BTCUSDT", side=Side.BUY, new_stop=Decimal("0"))

    # Kill switch blocks update_stop_loss, but close_position stays allowed
    dry_killed = DryRunGateBroker(inner=inner, kill_switch_check=lambda: True)
    assert dry_killed.close_position("ETHUSDT") is True
    assert dry_killed.recorded_closes == ["ETHUSDT"]
    with pytest.raises(GateOrderRejected, match="kill switch"):
        dry_killed.update_stop_loss("BTCUSDT", side=Side.BUY, new_stop=Decimal("60500"))
    assert writes == []


def test_close_position_preserves_stop_loss_when_market_close_fails() -> None:
    deleted_price_orders: list[str] = []

    def failing_close_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers, data
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return _valid_account_payload()
        if method == "DELETE" and url.endswith("/futures/usdt/orders"):
            return []
        if method == "POST" and url.endswith("/futures/usdt/orders"):
            raise GateBrokerError("503 upstream close failed")
        if method == "DELETE" and url.endswith("/futures/usdt/price_orders"):
            deleted_price_orders.append(url)
            return []
        raise AssertionError(f"unexpected call: {method} {url}")

    broker = GateBroker(
        credentials=_creds(),
        http_request=failing_close_http,
        kill_switch_check=lambda: False,
    )
    with pytest.raises(GateBrokerError, match="503 upstream close failed"):
        broker.close_position("BTCUSDT")
    # Rule 5: stop-loss trigger order MUST remain untouched if market close fails!
    assert deleted_price_orders == []


def test_update_stop_loss_compares_against_tightest_of_multiple_open_stops() -> None:
    writes: list[tuple[str, str]] = []

    def multi_stop_long_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers, data
        if method in ("POST", "DELETE"):
            writes.append((method, url))
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return _valid_account_payload()
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            return [{"contract": "BTC_USDT", "size": 100, "entry_price": "60000"}]
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            # Old 59000 appears BEFORE tighter 61000 — must compare against max (61000)!
            return [
                {
                    "id": 701,
                    "initial": {"contract": "BTC_USDT", "reduce_only": True, "close": True},
                    "trigger": {"price": "59000", "rule": 2},
                },
                {
                    "id": 702,
                    "initial": {"contract": "BTC_USDT", "reduce_only": True, "close": True},
                    "trigger": {"price": "61000", "rule": 2},
                },
            ]
        raise AssertionError(f"unexpected call: {method} {url}")

    b_long = GateBroker(
        credentials=_creds(),
        http_request=multi_stop_long_http,
        kill_switch_check=lambda: False,
    )
    with pytest.raises(GateOrderRejected, match="widen"):
        b_long.update_stop_loss("BTCUSDT", side=Side.BUY, new_stop=Decimal("60000"))
    assert writes == []

    def multi_stop_short_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers, data
        if method in ("POST", "DELETE"):
            writes.append((method, url))
        if method == "GET" and url.endswith("/futures/usdt/accounts"):
            return _valid_account_payload()
        if method == "GET" and url.endswith("/futures/usdt/positions"):
            return [{"contract": "ETH_USDT", "size": -10, "entry_price": "3000"}]
        if method == "GET" and url.endswith("/futures/usdt/price_orders"):
            # Old 3200 appears BEFORE tighter 2950 — must compare against min (2950)!
            return [
                {
                    "id": 801,
                    "initial": {"contract": "ETH_USDT", "reduce_only": True, "close": True},
                    "trigger": {"price": "3200", "rule": 1},
                },
                {
                    "id": 802,
                    "initial": {"contract": "ETH_USDT", "reduce_only": True, "close": True},
                    "trigger": {"price": "2950", "rule": 1},
                },
            ]
        raise AssertionError(f"unexpected call: {method} {url}")

    b_short = GateBroker(
        credentials=_creds(),
        http_request=multi_stop_short_http,
        kill_switch_check=lambda: False,
    )
    with pytest.raises(GateOrderRejected, match="widen"):
        b_short.update_stop_loss("ETHUSDT", side=Side.SELL, new_stop=Decimal("3050"))
    assert writes == []


def _close_row(**over: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "time": 1_780_000_600.5,
        "contract": "BTC_USDT",
        "side": "long",
        "pnl": "9.40",
        "pnl_pnl": "10.00",
        "pnl_fund": "0.10",
        "pnl_fee": "-0.70",
        "text": "api",
        "max_size": "100",
        "accum_size": "100",
        "first_open_time": 1_780_000_000,
        "long_price": "60000.0",
        "short_price": "61000.0",
    }
    row.update(over)
    return row


def test_position_close_history_is_a_signed_read_only_get_and_parses_rows() -> None:
    calls: list[tuple[str, str, dict[str, Any] | None, dict[str, str]]] = []
    pages = [
        [
            _close_row(),
            _close_row(
                contract="ETH_USDT",
                side="short",
                pnl="-3",
                pnl_fee="-0.2",
                pnl_fund="0",
                max_size="10",
                accum_size="10",
                pnl_pnl="-10",
                long_price="3100",  # a short closes with a buy: the exit
                short_price="3000",  # the entry
            ),
        ]
    ]

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        calls.append((method, url, data, headers))
        return pages.pop(0) if pages else []

    broker = GateBroker(credentials=_creds(), http_request=fake_http, clock=lambda: FIXED_NOW)
    closes = broker.position_close_history(since=datetime(2026, 5, 1, tzinfo=UTC), page_size=3)

    assert [c[0] for c in calls] == ["GET"]
    assert calls[0][1] == f"{TESTNET_BASE_URL}/futures/usdt/position_close"
    assert calls[0][2] is not None and calls[0][2]["from"] == int(
        datetime(2026, 5, 1, tzinfo=UTC).timestamp()
    )
    assert calls[0][3]["SIGN"]
    assert len(closes) == 2
    long_close, short_close = closes
    assert long_close.symbol == "BTCUSDT"
    assert long_close.side is Side.BUY
    assert long_close.qty == Decimal("0.0100")  # 100 contracts * 0.0001
    assert long_close.entry_price == Decimal("60000.0")
    assert long_close.exit_price == Decimal("61000.0")
    assert long_close.pnl_usdt == Decimal("9.40")
    assert long_close.fees_usdt == Decimal("0.70")
    assert long_close.funding_usdt == Decimal("0.10")
    assert long_close.closed_at == datetime.fromtimestamp(1_780_000_600.5, tz=UTC)
    assert long_close.opened_at == datetime.fromtimestamp(1_780_000_000, tz=UTC)
    assert short_close.symbol == "ETHUSDT"
    assert short_close.side is Side.SELL
    assert short_close.qty == Decimal("0.10")
    assert short_close.entry_price == Decimal("3000")
    assert short_close.exit_price == Decimal("3100")


def test_position_close_history_pages_until_a_short_page() -> None:
    offsets: list[Any] = []

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        assert data is not None
        offsets.append(data.get("offset"))
        return [_close_row(time=1_780_000_600 + i) for i in range(2)] if data["offset"] == 0 else []

    broker = GateBroker(credentials=_creds(), http_request=fake_http, clock=lambda: FIXED_NOW)
    closes = broker.position_close_history(page_size=2)
    assert len(closes) == 2
    assert offsets == [0, 2]


def test_position_close_history_fails_closed_on_malformed_payload() -> None:
    broker = GateBroker(
        credentials=_creds(),
        http_request=lambda m, u, h, d: {"label": "INVALID_KEY", "message": "bad"},
        clock=lambda: FIXED_NOW,
    )
    with pytest.raises(GateBrokerError):
        broker.position_close_history()


def test_position_close_history_skips_contracts_it_cannot_size() -> None:
    rows = [_close_row(contract="DOGE_USDT"), _close_row()]
    broker = GateBroker(
        credentials=_creds(),
        http_request=lambda m, u, h, d: rows if d and d["offset"] == 0 else [],
        clock=lambda: FIXED_NOW,
    )
    closes = broker.position_close_history()
    assert [c.symbol for c in closes] == ["BTCUSDT"]


def _fetch(rows: list[dict[str, Any]]) -> Any:
    broker = GateBroker(
        credentials=_creds(),
        http_request=lambda m, u, h, d: rows if d and d["offset"] == 0 else [],
        clock=lambda: FIXED_NOW,
    )
    return broker.fetch_position_close_history()


def test_a_malformed_row_is_skipped_with_a_warning_and_the_rest_are_kept() -> None:
    result = _fetch([_close_row(long_price="not-a-number"), _close_row(time=1_780_000_700)])

    assert len(result.closes) == 1
    assert len(result.warnings) == 1
    assert "BTC_USDT" in result.warnings[0]


def test_a_row_without_accum_size_is_skipped_not_sized_from_max_size() -> None:
    row = _close_row(max_size="100")
    del row["accum_size"]

    result = _fetch([row, _close_row(accum_size="")])

    assert result.closes == ()
    assert len(result.warnings) == 2
    assert all("accum_size" in w for w in result.warnings)


def test_a_maker_rebate_keeps_its_sign() -> None:
    (rebate,) = _fetch([_close_row(pnl_fee="0.30")]).closes
    (fee,) = _fetch([_close_row(pnl_fee="-0.70")]).closes

    assert rebate.fees_usdt == Decimal("-0.30")
    assert fee.fees_usdt == Decimal("0.70")


def test_price_pnl_is_parsed_and_a_consistent_row_is_not_suspect() -> None:
    (ok,) = _fetch([_close_row()]).closes

    assert ok.price_pnl_usdt == Decimal("10.00")
    assert ok.price_mapping_suspect is False


def test_swapped_price_fields_flag_the_record_instead_of_raising() -> None:
    # The row says the long made +10 (pnl_pnl) but the mapped prices say it lost 10.
    (suspect,) = _fetch([_close_row(long_price="61000.0", short_price="60000.0")]).closes

    assert suspect.price_mapping_suspect is True


def test_a_price_pnl_of_the_wrong_size_is_suspect() -> None:
    (suspect,) = _fetch([_close_row(pnl_pnl="100")]).closes

    assert suspect.price_mapping_suspect is True


def test_a_row_without_price_pnl_cannot_be_checked_and_is_not_flagged() -> None:
    row = _close_row()
    del row["pnl_pnl"]

    (close,) = _fetch([row]).closes

    assert close.price_pnl_usdt is None
    assert close.price_mapping_suspect is False


# ---- entry order whose fate is unknown ----


def _entry_fails_with(entry_result: Any) -> tuple[GateBroker, list[str]]:
    urls: list[str] = []

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del method, headers, data
        urls.append(url)
        if url.endswith("/futures/usdt/accounts"):
            return _valid_account_payload()
        if isinstance(entry_result, Exception):
            raise entry_result
        return entry_result

    broker = GateBroker(
        credentials=_creds(), http_request=fake_http, kill_switch_check=lambda: False
    )
    return broker, urls


@pytest.mark.parametrize(
    "failure",
    [
        GateTransportError("Gate.io HTTP request failed: read timeout"),
        GateTransportError("Gate.io HTTP 503 for POST: unavailable"),
        httpx.ReadTimeout("timed out"),
        ["garbled", "reply"],
        {"no": "id"},
    ],
)
def test_an_entry_with_an_unknown_fate_raises_outcome_unknown(failure: Any) -> None:
    broker, urls = _entry_fails_with(failure)
    with pytest.raises(CryptoOrderOutcomeUnknownError):
        broker.place_market_order(_valid_buy_request())
    assert not any(u.endswith("/price_orders") for u in urls)


def test_a_clean_4xx_entry_rejection_stays_a_plain_rejection() -> None:
    broker, _ = _entry_fails_with(GateBrokerError("Gate.io HTTP 400 for POST: bad size"))
    with pytest.raises(GateOrderRejected) as exc_info:
        broker.place_market_order(_valid_buy_request())
    assert not isinstance(exc_info.value, CryptoOrderOutcomeUnknownError)
    broker, _ = _entry_fails_with({"label": "INVALID_PARAM", "message": "x"})
    with pytest.raises(GateOrderRejected) as exc_info2:
        broker.place_market_order(_valid_buy_request())
    assert not isinstance(exc_info2.value, CryptoOrderOutcomeUnknownError)


class _Resp:
    def __init__(self, status: int) -> None:
        self.status_code = status
        self.is_error = status >= 400
        self.text = "body"

    def json(self) -> Any:
        return {"ok": True}


@pytest.mark.parametrize(
    ("status", "unknown"), [(500, True), (503, True), (408, True), (400, False)]
)
def test_default_http_classifies_server_errors_as_transport(
    monkeypatch: pytest.MonkeyPatch, status: int, unknown: bool
) -> None:
    monkeypatch.setattr(httpx, "post", lambda *a, **k: _Resp(status))
    request = _default_http_request(1.0)
    with pytest.raises(GateBrokerError) as exc_info:
        request("POST", "https://x/y", {}, {})
    assert isinstance(exc_info.value, GateTransportError) is unknown


def test_default_http_classifies_a_timeout_as_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a: Any, **k: Any) -> Any:
        raise httpx.ReadTimeout("t")

    monkeypatch.setattr(httpx, "post", boom)
    with pytest.raises(GateTransportError):
        _default_http_request(1.0)("POST", "https://x/y", {}, {})


# ---- the rollback close is verified (H1) ----


def _stop_fails_then_rollback(rollback: Any, stop_error: Exception | None = None) -> GateBroker:
    calls: list[str] = []

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del headers, data
        calls.append(url)
        if url.endswith("/futures/usdt/accounts"):
            return _valid_account_payload()
        if url.endswith("/futures/usdt/price_orders"):
            raise stop_error or GateTransportError("read timeout")
        if url.endswith("/futures/usdt/orders"):
            orders = [c for c in calls if c.endswith("/futures/usdt/orders")]
            if len(orders) == 1:
                return {"id": 111, "left": 0}
            return rollback
        raise AssertionError(url)

    return GateBroker(credentials=_creds(), http_request=fake_http, kill_switch_check=lambda: False)


@pytest.mark.parametrize(
    "rollback",
    [
        {"id": 222, "left": 1},  # partial IOC: part of the position is still open
        {"id": 222},  # no left: not proven closed
        {"id": 222, "left": "0.5"},
        None,  # JSON null
        [],
        {"left": 0},  # no order id
        {"id": "", "left": 0},
    ],
)
def test_an_unverified_rollback_close_is_an_unprotected_position(rollback: Any) -> None:
    broker = _stop_fails_then_rollback(rollback)
    with pytest.raises(GateUnprotectedPositionError, match="rollback=unverified"):
        broker.place_market_order(_valid_buy_request())


def test_a_verified_rollback_after_a_stop_timeout_is_still_an_unknown_outcome() -> None:
    broker = _stop_fails_then_rollback({"id": 222, "left": 0})
    with pytest.raises(GateOrderOutcomeUnknown, match="rollback=succeeded") as exc_info:
        broker.place_market_order(_valid_buy_request())
    assert "111" in str(exc_info.value)


# ---- the default client on odd 200 bodies ----


class _BodyResp:
    status_code = 200
    is_error = False
    text = ""

    def __init__(self, body: Any) -> None:
        self._body = body

    def json(self) -> Any:
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


@pytest.mark.parametrize("body", [ValueError("Expecting value"), ValueError("empty body")])
def test_default_client_non_json_200_is_a_transport_error(
    monkeypatch: pytest.MonkeyPatch, body: Exception
) -> None:
    monkeypatch.setattr(httpx, "post", lambda *a, **k: _BodyResp(body))
    with pytest.raises(GateTransportError):
        _default_http_request(1.0)("POST", "https://x/y", {}, {})


def test_an_entry_reply_of_json_null_is_an_unknown_outcome(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def post(url: str, **kwargs: Any) -> Any:
        return _BodyResp(None)

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(httpx, "get", lambda *a, **k: _BodyResp(_valid_account_payload()))
    broker = GateBroker(credentials=_creds(), kill_switch_check=lambda: False)
    with pytest.raises(CryptoOrderOutcomeUnknownError):
        broker.place_market_order(_valid_buy_request())


# ---- the stop is picked on the position's loss side (L3) ----


def test_a_take_profit_listed_first_does_not_hide_the_real_stop() -> None:
    def order(oid: int, contract: str, price: str, rule: int) -> dict[str, Any]:
        return {
            "id": oid,
            "initial": {"contract": contract, "reduce_only": True, "close": True},
            "trigger": {"price": price, "rule": rule},
        }

    def fake_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        if url.endswith("/futures/usdt/positions"):
            return [
                {
                    "contract": "BTC_USDT",
                    "size": 100,
                    "entry_price": "60000",
                    "unrealised_pnl": "0",
                },
                {"contract": "ETH_USDT", "size": -10, "entry_price": "3000", "unrealised_pnl": "0"},
            ]
        if url.endswith("/futures/usdt/price_orders"):
            return [
                order(1, "BTC_USDT", "62000", 1),  # long take-profit first
                order(2, "BTC_USDT", "59000", 2),  # the real stop
                order(3, "ETH_USDT", "2800", 2),  # short take-profit first
                order(4, "ETH_USDT", "3100", 1),  # the real stop
            ]
        raise AssertionError(url)

    broker = GateBroker(
        credentials=_creds(), http_request=fake_http, kill_switch_check=lambda: False
    )
    btc, eth = broker.open_positions("linear")
    assert btc.stop_loss == Decimal("59000")
    assert eth.stop_loss == Decimal("3100")
