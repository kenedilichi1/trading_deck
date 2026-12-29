import hashlib
import hmac
import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from urllib.parse import urlencode

import pytest
from pydantic import ValidationError

from desk.shared.domain.primitives import Side
from desk.trading.infrastructure.bybit_broker import (
    MAINNET_BASE_URL,
    TESTNET_BASE_URL,
    BybitApiPermissions,
    BybitBroker,
    BybitBrokerError,
    BybitCredentials,
    BybitOpenPosition,
    BybitOrderRejected,
    BybitOrderRequest,
    BybitOrderResult,
    BybitPermissionError,
    DryRunBybitBroker,
    EmergencyCloseReport,
    sign_bybit_v5,
    validate_api_permissions,
)

FIXED_NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)
FIXED_TS_MS = int(FIXED_NOW.timestamp() * 1000)


def _valid_query_api_payload(
    *,
    read_only: int = 0,
    permissions: dict[str, list[str]] | None = None,
) -> dict[str, Any]:
    return {
        "retCode": 0,
        "retMsg": "",
        "result": {
            "readOnly": read_only,
            "permissions": (
                permissions
                if permissions is not None
                else {
                    "ContractTrade": ["Order", "Position"],
                    "Spot": [],
                    "Wallet": [],
                }
            ),
        },
    }


def _valid_buy_request(
    *,
    client_order_id: str = "ord-001",
    symbol: str = "BTCUSDT",
    qty: Decimal = Decimal("0.010"),
    entry_price_hint: Decimal = Decimal("60000"),
    stop_loss: Decimal = Decimal("59000"),
    take_profit: Decimal | None = Decimal("62000"),
) -> BybitOrderRequest:
    return BybitOrderRequest(
        client_order_id=client_order_id,
        symbol=symbol,
        side=Side.BUY,
        qty=qty,
        entry_price_hint=entry_price_hint,
        stop_loss=stop_loss,
        take_profit=take_profit,
    )


def _creds() -> BybitCredentials:
    return BybitCredentials(api_key="test-key-123", api_secret="super-secret-xyz")


# ---------------------------------------------------------------------------
# 1. Exceptions
# ---------------------------------------------------------------------------


def test_exception_hierarchy() -> None:
    assert issubclass(BybitBrokerError, RuntimeError)
    assert issubclass(BybitPermissionError, BybitBrokerError)
    assert issubclass(BybitOrderRejected, BybitBrokerError)


# ---------------------------------------------------------------------------
# 2. Credentials & Signing
# ---------------------------------------------------------------------------


def test_credentials_reject_empty_or_blank() -> None:
    with pytest.raises((ValueError, ValidationError)):
        BybitCredentials(api_key="", api_secret="secret")
    with pytest.raises((ValueError, ValidationError)):
        BybitCredentials(api_key="   ", api_secret="secret")
    with pytest.raises((ValueError, ValidationError)):
        BybitCredentials(api_key="key", api_secret="")
    with pytest.raises((ValueError, ValidationError)):
        BybitCredentials(api_key="key", api_secret="   ")


def test_credentials_immutable_and_hide_secret_in_repr_and_str() -> None:
    creds = _creds()
    assert "super-secret-xyz" not in repr(creds)
    assert "super-secret-xyz" not in str(creds)
    assert "test-key-123" in repr(creds)
    with pytest.raises((AttributeError, ValidationError)):
        creds.api_secret = "other"  # type: ignore[misc]


def test_sign_bybit_v5_matches_hmac_sha256_spec() -> None:
    api_key = "my-key"
    api_secret = "my-secret"
    timestamp_ms = 1717243200000
    recv_window = 5000
    payload = '{"category":"linear","symbol":"BTCUSDT"}'

    expected = hmac.new(
        api_secret.encode("utf-8"),
        f"{timestamp_ms}{api_key}{recv_window}{payload}".encode(),
        hashlib.sha256,
    ).hexdigest()

    sig = sign_bybit_v5(
        api_key=api_key,
        api_secret=api_secret,
        timestamp_ms=timestamp_ms,
        recv_window=recv_window,
        payload=payload,
    )
    assert sig == expected


# ---------------------------------------------------------------------------
# 3. API Key Hygiene (validate_api_permissions)
# ---------------------------------------------------------------------------


def test_validate_api_permissions_accepts_contract_trade_only() -> None:
    perms = validate_api_permissions(_valid_query_api_payload())
    assert isinstance(perms, BybitApiPermissions)
    assert perms.read_only is False
    assert perms.has_contract_trade is True
    assert perms.has_spot_trade is False
    assert perms.has_withdrawal_or_transfer is False


def test_validate_api_permissions_accepts_spot_trade_only() -> None:
    payload = _valid_query_api_payload(
        permissions={"ContractTrade": [], "Spot": ["SpotTrade"], "Wallet": []}
    )
    perms = validate_api_permissions(payload)
    assert perms.has_contract_trade is False
    assert perms.has_spot_trade is True
    assert perms.has_withdrawal_or_transfer is False


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"retCode": 10003, "retMsg": "invalid api key", "result": {}},
        {"retCode": False, "retMsg": "", "result": {"readOnly": 0, "permissions": {}}},
        {"retCode": 0, "result": None},
        {"retCode": 0, "result": {"readOnly": 0}},
        {"retCode": 0, "result": {"readOnly": 0, "permissions": "bad"}},
        _valid_query_api_payload(read_only=1),
        {"retCode": 0, "result": {"readOnly": False, "permissions": {"ContractTrade": ["Order"]}}},
        _valid_query_api_payload(
            permissions={"ContractTrade": ["Order"], "Wallet": ["AccountTransfer"]}
        ),
        _valid_query_api_payload(permissions={"ContractTrade": ["Order"], "Wallet": ["Withdraw"]}),
        _valid_query_api_payload(
            permissions={"ContractTrade": ["Order"], "wallet": ["SubMemberTransfer"]}
        ),
        _valid_query_api_payload(
            permissions={"ContractTrade": ["Order", "FastWithdraw"], "Wallet": []}
        ),
        _valid_query_api_payload(
            permissions={"ContractTrade": ["Order"], "SubMember": ["SubMemberTransferList"]}
        ),
        _valid_query_api_payload(permissions={"ContractTrade": [], "Spot": [], "Wallet": []}),
    ],
)
def test_validate_api_permissions_fails_closed(bad_payload: dict[str, Any]) -> None:
    with pytest.raises(BybitPermissionError):
        validate_api_permissions(bad_payload)


# ---------------------------------------------------------------------------
# 4. Order Request Validation
# ---------------------------------------------------------------------------


def test_order_request_valid_buy_and_sell() -> None:
    buy = _valid_buy_request()
    assert buy.side is Side.BUY
    assert buy.stop_loss == Decimal("59000")

    sell = BybitOrderRequest(
        client_order_id="ord-sell-1",
        symbol="ETHUSDT",
        side=Side.SELL,
        qty=Decimal("0.05"),
        entry_price_hint=Decimal("3000"),
        stop_loss=Decimal("3100"),
        take_profit=Decimal("2800"),
    )
    assert sell.side is Side.SELL
    assert sell.stop_loss == Decimal("3100")


def test_order_request_rejects_bad_client_order_id() -> None:
    with pytest.raises(ValueError):
        _valid_buy_request(client_order_id="")
    with pytest.raises(ValueError):
        _valid_buy_request(client_order_id="   ")
    with pytest.raises(ValueError):
        _valid_buy_request(client_order_id="x" * 37)


def test_order_request_rejects_unknown_symbol() -> None:
    with pytest.raises(ValueError):
        _valid_buy_request(symbol="EURUSD")
    with pytest.raises(ValueError):
        _valid_buy_request(symbol="DOGEUSDT")


@pytest.mark.parametrize(
    "bad_qty",
    [
        Decimal("0"),
        Decimal("-0.01"),
        Decimal("0.0005"),  # below min_qty 0.001 for BTCUSDT
        Decimal("0.0015"),  # off step 0.001 for BTCUSDT
        Decimal("NaN"),
        Decimal("Infinity"),
    ],
)
def test_order_request_rejects_invalid_qty(bad_qty: Decimal) -> None:
    with pytest.raises(ValueError):
        _valid_buy_request(qty=bad_qty)


def test_order_request_enforces_stop_loss_direction() -> None:
    # BUY stop_loss must be strictly below entry_price_hint
    with pytest.raises(ValueError):
        _valid_buy_request(entry_price_hint=Decimal("60000"), stop_loss=Decimal("60000"))
    with pytest.raises(ValueError):
        _valid_buy_request(entry_price_hint=Decimal("60000"), stop_loss=Decimal("61000"))
    with pytest.raises(ValueError):
        _valid_buy_request(entry_price_hint=Decimal("60000"), stop_loss=Decimal("0"))

    # SELL stop_loss must be strictly above entry_price_hint
    with pytest.raises(ValueError):
        BybitOrderRequest(
            client_order_id="ord-sell-bad",
            symbol="BTCUSDT",
            side=Side.SELL,
            qty=Decimal("0.010"),
            entry_price_hint=Decimal("60000"),
            stop_loss=Decimal("59000"),
        )


def test_order_request_enforces_take_profit_direction() -> None:
    # BUY take_profit must be strictly above entry_price_hint
    with pytest.raises(ValueError):
        _valid_buy_request(entry_price_hint=Decimal("60000"), take_profit=Decimal("60000"))
    with pytest.raises(ValueError):
        _valid_buy_request(entry_price_hint=Decimal("60000"), take_profit=Decimal("59500"))

    # SELL take_profit must be strictly below entry_price_hint
    with pytest.raises(ValueError):
        BybitOrderRequest(
            client_order_id="ord-sell-bad-tp",
            symbol="BTCUSDT",
            side=Side.SELL,
            qty=Decimal("0.010"),
            entry_price_hint=Decimal("60000"),
            stop_loss=Decimal("61000"),
            take_profit=Decimal("60500"),
        )


# ---------------------------------------------------------------------------
# 5. BybitBroker
# ---------------------------------------------------------------------------


def test_broker_defaults_to_testnet_and_mode_is_immutable() -> None:
    broker = BybitBroker(credentials=_creds())
    assert broker.account_mode == "testnet"
    assert broker.base_url == TESTNET_BASE_URL

    live_broker = BybitBroker(account_mode="live", credentials=_creds())
    assert live_broker.account_mode == "live"
    assert live_broker.base_url == MAINNET_BASE_URL

    with pytest.raises(AttributeError):
        broker.account_mode = "live"  # type: ignore[misc]
    with pytest.raises(AttributeError):
        broker.base_url = MAINNET_BASE_URL  # type: ignore[misc]


def test_broker_verify_api_key_signs_get_request_and_caches() -> None:
    calls: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []

    def fake_http(
        method: str,
        url: str,
        headers: dict[str, str],
        data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        calls.append((method, url, headers, data))
        return _valid_query_api_payload()

    broker = BybitBroker(
        credentials=_creds(),
        http_request=fake_http,
        clock=lambda: FIXED_NOW,
        recv_window=5000,
    )
    perms = broker.verify_api_key()
    assert perms.has_contract_trade is True
    assert len(calls) == 1

    method, url, headers, data = calls[0]
    assert method == "GET"
    assert url == f"{TESTNET_BASE_URL}/v5/user/query-api"
    assert data is None
    assert headers["X-BAPI-API-KEY"] == "test-key-123"
    assert headers["X-BAPI-TIMESTAMP"] == str(FIXED_TS_MS)
    assert headers["X-BAPI-RECV-WINDOW"] == "5000"
    assert headers["X-BAPI-SIGN"] == sign_bybit_v5(
        api_key="test-key-123",
        api_secret="super-secret-xyz",
        timestamp_ms=FIXED_TS_MS,
        recv_window=5000,
        payload="",
    )


def test_broker_open_positions_parses_nonzero_positions() -> None:
    calls: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []

    def fake_http(
        method: str,
        url: str,
        headers: dict[str, str],
        data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        calls.append((method, url, headers, data))
        return {
            "retCode": 0,
            "retMsg": "OK",
            "result": {
                "list": [
                    {
                        "symbol": "BTCUSDT",
                        "side": "Buy",
                        "size": "0.025",
                        "avgPrice": "61250.50",
                        "stopLoss": "59500.00",
                        "unrealisedPnl": "42.15",
                    },
                    {
                        "symbol": "ETHUSDT",
                        "side": "Sell",
                        "size": "0",
                        "avgPrice": "0",
                        "stopLoss": "",
                        "unrealisedPnl": "0",
                    },
                    {
                        "symbol": "ETHUSDT",
                        "side": "Sell",
                        "size": "0.50",
                        "avgPrice": "3100.00",
                        "stopLoss": "",
                        "unrealisedPnl": "-12.50",
                    },
                ]
            },
        }

    broker = BybitBroker(
        credentials=_creds(),
        http_request=fake_http,
        clock=lambda: FIXED_NOW,
    )
    positions = broker.open_positions()
    assert len(positions) == 2
    assert positions[0] == BybitOpenPosition(
        symbol="BTCUSDT",
        side=Side.BUY,
        qty=Decimal("0.025"),
        avg_price=Decimal("61250.50"),
        stop_loss=Decimal("59500.00"),
        unrealised_pnl=Decimal("42.15"),
    )
    assert positions[1] == BybitOpenPosition(
        symbol="ETHUSDT",
        side=Side.SELL,
        qty=Decimal("0.50"),
        avg_price=Decimal("3100.00"),
        stop_loss=None,
        unrealised_pnl=Decimal("-12.50"),
    )

    method, url, headers, data = calls[0]
    assert method == "GET"
    assert url == f"{TESTNET_BASE_URL}/v5/position/list"
    assert data == {"category": "linear", "settleCoin": "USDT"}
    expected_query = urlencode({"category": "linear", "settleCoin": "USDT"})
    assert headers["X-BAPI-SIGN"] == sign_bybit_v5(
        api_key="test-key-123",
        api_secret="super-secret-xyz",
        timestamp_ms=FIXED_TS_MS,
        recv_window=5000,
        payload=expected_query,
    )


def test_broker_place_market_order_blocked_by_kill_switch() -> None:
    calls: list[Any] = []

    def fake_http(
        method: str,
        url: str,
        headers: dict[str, str],
        data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        calls.append((method, url))
        return _valid_query_api_payload()

    broker = BybitBroker(
        credentials=_creds(),
        http_request=fake_http,
        kill_switch_check=lambda: True,
    )
    with pytest.raises(BybitOrderRejected, match="kill switch"):
        broker.place_market_order(_valid_buy_request())
    assert calls == []


def test_broker_place_market_order_refuses_withdrawal_api_key() -> None:
    calls: list[tuple[str, str]] = []

    def fake_http(
        method: str,
        url: str,
        headers: dict[str, str],
        data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        calls.append((method, url))
        return _valid_query_api_payload(
            permissions={"ContractTrade": ["Order"], "Wallet": ["Withdraw"]}
        )

    broker = BybitBroker(credentials=_creds(), http_request=fake_http)
    with pytest.raises(BybitPermissionError):
        broker.place_market_order(_valid_buy_request())
    assert calls == [("GET", f"{TESTNET_BASE_URL}/v5/user/query-api")]


def test_broker_place_market_order_sends_signed_payload_and_caches_verification() -> None:
    calls: list[tuple[str, str, dict[str, str], dict[str, Any] | None]] = []

    def fake_http(
        method: str,
        url: str,
        headers: dict[str, str],
        data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        calls.append((method, url, headers, data))
        if url.endswith("/v5/user/query-api"):
            return _valid_query_api_payload()
        return {
            "retCode": 0,
            "retMsg": "OK",
            "result": {"orderId": "bybit-ord-999", "orderLinkId": "ord-001"},
        }

    broker = BybitBroker(
        credentials=_creds(),
        http_request=fake_http,
        clock=lambda: FIXED_NOW,
    )
    req = _valid_buy_request()
    res = broker.place_market_order(req)

    assert res == BybitOrderResult(
        order_id="bybit-ord-999",
        client_order_id="ord-001",
        symbol="BTCUSDT",
        side=Side.BUY,
        qty=Decimal("0.010"),
        stop_loss=Decimal("59000"),
        dry_run=False,
    )
    assert len(calls) == 2
    assert calls[0][1].endswith("/v5/user/query-api")

    method, url, headers, body = calls[1]
    assert method == "POST"
    assert url == f"{TESTNET_BASE_URL}/v5/order/create"
    assert body == {
        "category": "linear",
        "symbol": "BTCUSDT",
        "side": "Buy",
        "orderType": "Market",
        "qty": "0.010",
        "orderLinkId": "ord-001",
        "stopLoss": "59000",
        "takeProfit": "62000",
    }
    expected_json = json.dumps(body, separators=(",", ":"))
    assert headers["X-BAPI-SIGN"] == sign_bybit_v5(
        api_key="test-key-123",
        api_secret="super-secret-xyz",
        timestamp_ms=FIXED_TS_MS,
        recv_window=5000,
        payload=expected_json,
    )

    # Second order reuses cached API key verification (only 1 additional HTTP call)
    broker.place_market_order(_valid_buy_request(client_order_id="ord-002", take_profit=None))
    assert len(calls) == 3
    assert calls[2][3] is not None
    assert "takeProfit" not in calls[2][3]


def test_broker_place_market_order_rejects_nonzero_retcode_or_missing_order_id() -> None:
    def fake_http_retcode(
        method: str,
        url: str,
        headers: dict[str, str],
        data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        if url.endswith("/v5/user/query-api"):
            return _valid_query_api_payload()
        return {"retCode": 110007, "retMsg": "insufficient balance", "result": {}}

    broker = BybitBroker(credentials=_creds(), http_request=fake_http_retcode)
    with pytest.raises(BybitOrderRejected, match="110007"):
        broker.place_market_order(_valid_buy_request())

    def fake_http_no_id(
        method: str,
        url: str,
        headers: dict[str, str],
        data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        if url.endswith("/v5/user/query-api"):
            return _valid_query_api_payload()
        return {"retCode": 0, "retMsg": "OK", "result": {}}

    broker2 = BybitBroker(credentials=_creds(), http_request=fake_http_no_id)
    with pytest.raises(BybitOrderRejected, match="orderId"):
        broker2.place_market_order(_valid_buy_request())


def test_broker_emergency_cancel_and_close_all_partial_failure_resilience() -> None:
    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def fake_http(
        method: str,
        url: str,
        headers: dict[str, str],
        data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        calls.append((method, url, data))
        if url.endswith("/v5/order/cancel-all"):
            return {"retCode": 0, "retMsg": "OK", "result": {"list": []}}
        if url.endswith("/v5/position/list"):
            return {
                "retCode": 0,
                "retMsg": "OK",
                "result": {
                    "list": [
                        {
                            "symbol": "BTCUSDT",
                            "side": "Buy",
                            "size": "0.010",
                            "avgPrice": "60000",
                            "stopLoss": "59000",
                            "unrealisedPnl": "0",
                        },
                        {
                            "symbol": "ETHUSDT",
                            "side": "Sell",
                            "size": "0.20",
                            "avgPrice": "3000",
                            "stopLoss": "3100",
                            "unrealisedPnl": "0",
                        },
                    ]
                },
            }
        if url.endswith("/v5/order/create"):
            assert data is not None
            if data["symbol"] == "BTCUSDT":
                return {"retCode": 110017, "retMsg": "reduce-only failed", "result": {}}
            return {"retCode": 0, "retMsg": "OK", "result": {"orderId": "close-eth-1"}}
        raise AssertionError(f"unexpected url {url}")

    broker = BybitBroker(credentials=_creds(), http_request=fake_http)
    report = broker.emergency_cancel_and_close_all()

    assert isinstance(report, EmergencyCloseReport)
    assert report.cancelled_orders is True
    assert report.closed_positions == ("ETHUSDT",)
    assert len(report.errors) == 1
    assert "BTCUSDT" in report.errors[0]

    # Verify both close orders were attempted with reduceOnly=True and opposite side
    close_calls = [c for c in calls if c[1].endswith("/v5/order/create")]
    assert len(close_calls) == 2
    assert close_calls[0][2] == {
        "category": "linear",
        "symbol": "BTCUSDT",
        "side": "Sell",
        "orderType": "Market",
        "qty": "0.010",
        "reduceOnly": True,
    }
    assert close_calls[1][2] == {
        "category": "linear",
        "symbol": "ETHUSDT",
        "side": "Buy",
        "orderType": "Market",
        "qty": "0.20",
        "reduceOnly": True,
    }


# ---------------------------------------------------------------------------
# 6. DryRunBybitBroker
# ---------------------------------------------------------------------------


def test_dry_run_broker_validates_and_records_without_sending_write_requests() -> None:
    calls: list[tuple[str, str]] = []

    def fake_http(
        method: str,
        url: str,
        headers: dict[str, str],
        data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        calls.append((method, url))
        if url.endswith("/v5/user/query-api"):
            return _valid_query_api_payload()
        if url.endswith("/v5/position/list"):
            return {"retCode": 0, "retMsg": "OK", "result": {"list": []}}
        raise AssertionError(f"dry-run must NEVER send write request: {method} {url}")

    inner = BybitBroker(credentials=_creds(), http_request=fake_http)
    dry = DryRunBybitBroker(inner)

    result = dry.place_market_order(_valid_buy_request())
    assert result.dry_run is True
    assert result.symbol == "BTCUSDT"
    assert result.stop_loss == Decimal("59000")
    assert dry.recorded_orders == [result]

    report = dry.emergency_cancel_and_close_all()
    assert report == EmergencyCloseReport(cancelled_orders=False, closed_positions=(), errors=())

    # Only read-only query-api was ever called; zero POST write calls
    assert calls == [("GET", f"{TESTNET_BASE_URL}/v5/user/query-api")]
    assert dry.open_positions() == ()


def test_dry_run_broker_enforces_kill_switch_and_api_key_hygiene() -> None:
    # Kill switch engaged on inner broker
    inner_killed = BybitBroker(
        credentials=_creds(),
        http_request=lambda m, u, h, d: _valid_query_api_payload(),
        kill_switch_check=lambda: True,
    )
    dry_killed = DryRunBybitBroker(inner_killed)
    with pytest.raises(BybitOrderRejected, match="kill switch"):
        dry_killed.place_market_order(_valid_buy_request())
    assert dry_killed.recorded_orders == []

    # Standalone dry run with its own kill switch
    dry_standalone_killed = DryRunBybitBroker(kill_switch_check=lambda: True)
    with pytest.raises(BybitOrderRejected, match="kill switch"):
        dry_standalone_killed.place_market_order(_valid_buy_request())
    assert dry_standalone_killed.recorded_orders == []

    # Inner broker with withdrawal permission API key
    inner_bad_key = BybitBroker(
        credentials=_creds(),
        http_request=lambda m, u, h, d: _valid_query_api_payload(
            permissions={"ContractTrade": ["Order"], "Wallet": ["Withdraw"]}
        ),
    )
    dry_bad_key = DryRunBybitBroker(inner_bad_key)
    with pytest.raises(BybitPermissionError):
        dry_bad_key.place_market_order(_valid_buy_request())
    assert dry_bad_key.recorded_orders == []


# ---------------------------------------------------------------------------
# 7. Adversarial edge-case tests
# ---------------------------------------------------------------------------


def test_credentials_never_leak_secret_in_repr_str_format_or_errors() -> None:
    secret = "ultra-top-secret-987654321"
    creds = BybitCredentials(api_key="public-key-abc", api_secret=secret)
    assert secret not in repr(creds)
    assert secret not in str(creds)
    assert secret not in f"{creds}"
    assert secret not in f"{creds!r}"

    # Verify broker error messages also never leak api_secret
    broker = BybitBroker(
        credentials=creds,
        http_request=lambda m, u, h, d: {"retCode": 10003, "retMsg": "bad key", "result": {}},
    )
    with pytest.raises(BybitPermissionError) as perm_exc:
        broker.verify_api_key()
    assert secret not in str(perm_exc.value)

    broker_killed = BybitBroker(
        credentials=creds,
        http_request=lambda m, u, h, d: _valid_query_api_payload(),
        kill_switch_check=lambda: True,
    )
    with pytest.raises(BybitOrderRejected) as rej_exc:
        broker_killed.place_market_order(_valid_buy_request())
    assert secret not in str(rej_exc.value)


@pytest.mark.parametrize(
    "bad_payload",
    [
        None,
        [],
        "not-a-dict",
        {
            "retCode": True,
            "retMsg": "OK",
            "result": {"readOnly": 0, "permissions": {"Spot": ["SpotTrade"]}},
        },
        {
            "retCode": "0",
            "retMsg": "OK",
            "result": {"readOnly": 0, "permissions": {"Spot": ["SpotTrade"]}},
        },
        {"retCode": 0, "result": {"readOnly": True, "permissions": {"ContractTrade": ["Order"]}}},
        {"retCode": 0, "result": {"readOnly": "0", "permissions": {"ContractTrade": ["Order"]}}},
        {"retCode": 0, "result": {"readOnly": -1, "permissions": {"ContractTrade": ["Order"]}}},
        {"retCode": 0, "result": {"readOnly": 2, "permissions": {"ContractTrade": ["Order"]}}},
        {"retCode": 0, "result": {"readOnly": 0, "permissions": {}}},
        {
            "retCode": 0,
            "result": {
                "readOnly": 0,
                "permissions": {"ContractTrade": ["Order"], "Wallet": {"Withdraw": True}},
            },
        },
        {"retCode": 0, "result": {"readOnly": 0, "permissions": {"ContractTrade": [["Order"]]}}},
        {"retCode": 0, "result": {"readOnly": 0, "permissions": {"ContractTrade": ["Order", 123]}}},
        {
            "retCode": 0,
            "result": {
                "readOnly": 0,
                "permissions": {"ContractTrade": ["Order"], "Other": [{"withdraw": True}]},
            },
        },
        _valid_query_api_payload(permissions={"ContractTrade": ["Order"], "Spot": ["WITHDRAW"]}),
        _valid_query_api_payload(
            permissions={"ContractTrade": ["Order"], "Assets": ["CryptoWithdraw"]}
        ),
        _valid_query_api_payload(
            permissions={"ContractTrade": ["Order"], "Assets": ["InternalTransfer"]}
        ),
        _valid_query_api_payload(
            permissions={"ContractTrade": ["Order"], "Sub": ["sUbMeMbErTrAnSfEr"]}
        ),
        _valid_query_api_payload(permissions={"ContractTrade": ["Order"], "WALLET": ["ReadOnly"]}),
    ],
)
def test_validate_api_permissions_rejects_adversarial_variants(bad_payload: Any) -> None:
    with pytest.raises(BybitPermissionError):
        validate_api_permissions(bad_payload)


def test_place_market_order_kill_switch_never_calls_http_even_after_cached_verify() -> None:
    calls: list[tuple[str, str]] = []
    killed = False

    def fake_http(
        method: str,
        url: str,
        headers: dict[str, str],
        data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        calls.append((method, url))
        if url.endswith("/v5/user/query-api"):
            return _valid_query_api_payload()
        return {"retCode": 0, "retMsg": "OK", "result": {"orderId": "ord-1"}}

    broker = BybitBroker(
        credentials=_creds(),
        http_request=fake_http,
        kill_switch_check=lambda: killed,
    )
    broker.verify_api_key()
    assert len(calls) == 1

    # Engage kill switch after verification is cached; repeated orders must make ZERO HTTP calls
    killed = True
    for i in range(3):
        with pytest.raises(BybitOrderRejected, match="kill switch"):
            broker.place_market_order(_valid_buy_request(client_order_id=f"killed-{i}"))
    assert len(calls) == 1


def test_dry_run_broker_never_invokes_mutating_endpoints_even_repeatedly() -> None:
    calls: list[tuple[str, str]] = []

    def fake_http(
        method: str,
        url: str,
        headers: dict[str, str],
        data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        calls.append((method, url))
        if method != "GET":
            raise AssertionError(f"DryRunBybitBroker invoked mutating method {method} {url}")
        if url.endswith("/v5/user/query-api"):
            return _valid_query_api_payload()
        if url.endswith("/v5/position/list"):
            return {"retCode": 0, "retMsg": "OK", "result": {"list": []}}
        raise AssertionError(f"unexpected endpoint {method} {url}")

    inner = BybitBroker(credentials=_creds(), http_request=fake_http)
    dry = DryRunBybitBroker(inner)

    for i in range(5):
        req = _valid_buy_request(client_order_id=f"dry-ord-{i}")
        res = dry.place_market_order(req)
        assert res.dry_run is True
        assert res.order_id == f"dry-run-{i + 1}"

    for _ in range(3):
        report = dry.emergency_cancel_and_close_all()
        assert report == EmergencyCloseReport(
            cancelled_orders=False, closed_positions=(), errors=()
        )

    assert len(dry.recorded_orders) == 5
    # Only a single cached GET /v5/user/query-api was ever made; zero POST or write calls
    assert calls == [("GET", f"{TESTNET_BASE_URL}/v5/user/query-api")]


def test_emergency_cancel_and_close_all_continues_on_exceptions_and_under_kill_switch() -> None:
    close_attempted: list[str] = []

    def fake_http(
        method: str,
        url: str,
        headers: dict[str, str],
        data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        if url.endswith("/v5/order/cancel-all"):
            raise BybitBrokerError("cancel-all network timeout")
        if url.endswith("/v5/position/list"):
            return {
                "retCode": 0,
                "retMsg": "OK",
                "result": {
                    "list": [
                        {
                            "symbol": "BTCUSDT",
                            "side": "Buy",
                            "size": "0.010",
                            "avgPrice": "60000",
                            "stopLoss": "59000",
                            "unrealisedPnl": "0",
                        },
                        {
                            "symbol": "ETHUSDT",
                            "side": "Sell",
                            "size": "0.20",
                            "avgPrice": "3000",
                            "stopLoss": "3100",
                            "unrealisedPnl": "0",
                        },
                        {
                            "symbol": "BTCUSDT",
                            "side": "Sell",
                            "size": "0.005",
                            "avgPrice": "61000",
                            "stopLoss": "62000",
                            "unrealisedPnl": "0",
                        },
                    ]
                },
            }
        if url.endswith("/v5/order/create"):
            assert data is not None
            key = f"{data['symbol']}:{data['side']}:{data['qty']}"
            close_attempted.append(key)
            if len(close_attempted) == 1:
                raise BybitBrokerError("connection reset on first close")
            if len(close_attempted) == 2:
                return {"retCode": 110017, "retMsg": "reduce-only rejected", "result": {}}
            return {"retCode": 0, "retMsg": "OK", "result": {"orderId": "close-3"}}
        raise AssertionError(f"unexpected url {url}")

    # Emergency close must still execute when kill_switch_check is True!
    broker = BybitBroker(
        credentials=_creds(),
        http_request=fake_http,
        kill_switch_check=lambda: True,
    )
    report = broker.emergency_cancel_and_close_all()

    assert report.cancelled_orders is False
    assert report.closed_positions == ("BTCUSDT",)
    assert len(report.errors) == 3
    assert "cancel-all" in report.errors[0]
    assert "BTCUSDT" in report.errors[1]
    assert "ETHUSDT" in report.errors[2]
    assert close_attempted == [
        "BTCUSDT:Sell:0.010",
        "ETHUSDT:Buy:0.20",
        "BTCUSDT:Buy:0.005",
    ]


def test_default_kill_switch_check_fails_closed_on_runtime_flags(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import desk.trading.infrastructure.bybit_broker as mod

    runtime = tmp_path / "runtime"
    runtime.mkdir()
    monkeypatch.setattr(mod, "REPO_ROOT", tmp_path)

    broker = BybitBroker(
        credentials=_creds(),
        http_request=lambda m, u, h, d: _valid_query_api_payload(),
    )
    assert broker.is_kill_switch_engaged() is False

    # Engaging KILL_CRYPTO stops BybitBroker even when kill_switch_check was omitted
    (runtime / "KILL_CRYPTO").write_text("stop", encoding="utf-8")
    assert broker.is_kill_switch_engaged() is True
    with pytest.raises(BybitOrderRejected, match="kill switch"):
        broker.place_market_order(_valid_buy_request())

    # Removing KILL_CRYPTO and engaging global KILL still stops BybitBroker
    (runtime / "KILL_CRYPTO").unlink()
    (runtime / "KILL").write_text("stop all", encoding="utf-8")
    assert broker.is_kill_switch_engaged() is True
    with pytest.raises(BybitOrderRejected, match="kill switch"):
        broker.place_market_order(_valid_buy_request())


def test_spot_order_maps_to_bybit_wire_symbol_and_enforces_spot_permission() -> None:
    posted: list[dict[str, Any]] = []

    def fake_http(
        method: str,
        url: str,
        headers: dict[str, str],
        data: dict[str, Any] | None,
    ) -> dict[str, Any]:
        if url.endswith("/v5/user/query-api"):
            return _valid_query_api_payload(permissions={"Spot": ["SpotTrade"]})
        assert data is not None
        posted.append(dict(data))
        return {"retCode": 0, "retMsg": "OK", "result": {"orderId": "spot-ord-1"}}

    broker = BybitBroker(
        credentials=_creds(),
        http_request=fake_http,
        kill_switch_check=lambda: False,
    )
    req = BybitOrderRequest(
        client_order_id="spot-1",
        symbol="BTCUSDT_SPOT",
        side=Side.BUY,
        qty=Decimal("0.0010"),
        entry_price_hint=Decimal("60000"),
        stop_loss=Decimal("58000"),
    )
    res = broker.place_market_order(req)
    assert res.symbol == "BTCUSDT_SPOT"
    assert res.order_id == "spot-ord-1"
    assert len(posted) == 1
    assert posted[0]["category"] == "spot"
    assert posted[0]["symbol"] == "BTCUSDT"

    # A ContractTrade-only key must be refused for spot orders
    contract_only_broker = BybitBroker(
        credentials=_creds(),
        http_request=lambda m, u, h, d: _valid_query_api_payload(
            permissions={"ContractTrade": ["Order"]}
        ),
        kill_switch_check=lambda: False,
    )
    with pytest.raises(BybitPermissionError, match="Spot permission"):
        contract_only_broker.place_market_order(req)


def test_open_positions_missing_symbol_raises_bybit_broker_error() -> None:
    broker = BybitBroker(
        credentials=_creds(),
        http_request=lambda m, u, h, d: {
            "retCode": 0,
            "retMsg": "OK",
            "result": {"list": [{"side": "Buy", "size": "0.01", "avgPrice": "60000"}]},
        },
        kill_switch_check=lambda: False,
    )
    with pytest.raises(BybitBrokerError, match="symbol"):
        broker.open_positions()
