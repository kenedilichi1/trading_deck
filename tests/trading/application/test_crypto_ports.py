from decimal import Decimal
from typing import Any

import pytest
from pydantic import ValidationError

from desk.shared.domain.primitives import Side
from desk.trading.application.crypto_ports import (
    CryptoAccountMode,
    CryptoApiPermissions,
    CryptoBrokerPort,
    CryptoCategory,
    CryptoOpenPosition,
    CryptoOrderRequest,
    CryptoOrderResult,
    EmergencyCloseReport,
)
from desk.trading.infrastructure import gateio_broker


def _accepts_port(broker: CryptoBrokerPort) -> CryptoAccountMode:
    return broker.account_mode


def test_gateio_broker_reexports_exact_port_types() -> None:
    assert gateio_broker.CryptoAccountMode is CryptoAccountMode
    assert gateio_broker.CryptoCategory is CryptoCategory
    assert gateio_broker.CryptoApiPermissions is CryptoApiPermissions
    assert gateio_broker.CryptoOrderRequest is CryptoOrderRequest
    assert gateio_broker.CryptoOrderResult is CryptoOrderResult
    assert gateio_broker.CryptoOpenPosition is CryptoOpenPosition
    assert gateio_broker.EmergencyCloseReport is EmergencyCloseReport


def test_gate_broker_satisfies_crypto_broker_port() -> None:
    def _dummy_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del method, url, headers, data
        return {}

    broker = gateio_broker.GateBroker(
        account_mode="testnet",
        credentials=gateio_broker.GateCredentials(api_key="k", api_secret="s"),
        http_request=_dummy_http,
        kill_switch_check=lambda: False,
    )
    assert _accepts_port(broker) == "testnet"
    assert broker.is_kill_switch_engaged() is False


def test_dry_run_gate_broker_satisfies_crypto_broker_port() -> None:
    killed = False
    dry = gateio_broker.DryRunGateBroker(kill_switch_check=lambda: killed)
    assert _accepts_port(dry) == "testnet"
    assert dry.is_kill_switch_engaged() is False

    killed = True
    assert dry.is_kill_switch_engaged() is True

    req = CryptoOrderRequest(
        client_order_id="cid-port-1",
        symbol="BTCUSDT",
        side=Side.BUY,
        qty=Decimal("0.010"),
        entry_price_hint=Decimal("60000"),
        stop_loss=Decimal("59000"),
    )
    assert req.symbol == "BTCUSDT"


def test_dry_run_gate_broker_delegates_account_mode_and_kill_switch_to_inner() -> None:
    def _dummy_http(
        method: str, url: str, headers: dict[str, str], data: dict[str, Any] | None
    ) -> Any:
        del method, url, headers, data
        return {}

    inner = gateio_broker.GateBroker(
        account_mode="live",
        credentials=gateio_broker.GateCredentials(api_key="k", api_secret="s"),
        http_request=_dummy_http,
        kill_switch_check=lambda: True,
    )
    dry = gateio_broker.DryRunGateBroker(inner=inner)
    assert _accepts_port(dry) == "live"
    assert dry.is_kill_switch_engaged() is True


def test_crypto_order_request_rejects_invalid_boundaries() -> None:
    # Exact 36-char client_order_id is allowed
    ok = CryptoOrderRequest(
        client_order_id="c" * 36,
        symbol="BTCUSDT",
        side=Side.BUY,
        qty=Decimal("0.001"),
        entry_price_hint=Decimal("60000"),
        stop_loss=Decimal("59000"),
        take_profit=Decimal("62000"),
    )
    assert len(ok.client_order_id) == 36

    # 37-char client_order_id rejected
    with pytest.raises((ValueError, ValidationError), match="max length 36"):
        CryptoOrderRequest(
            client_order_id="c" * 37,
            symbol="BTCUSDT",
            side=Side.BUY,
            qty=Decimal("0.001"),
            entry_price_hint=Decimal("60000"),
            stop_loss=Decimal("59000"),
        )

    # Whitespace-only client_order_id rejected
    with pytest.raises((ValueError, ValidationError), match="empty or whitespace"):
        CryptoOrderRequest(
            client_order_id="   ",
            symbol="BTCUSDT",
            side=Side.BUY,
            qty=Decimal("0.001"),
            entry_price_hint=Decimal("60000"),
            stop_loss=Decimal("59000"),
        )

    # Non-crypto symbol rejected
    with pytest.raises((ValueError, ValidationError), match="unknown crypto instrument"):
        CryptoOrderRequest(
            client_order_id="cid-fx",
            symbol="EURUSD",
            side=Side.BUY,
            qty=Decimal("0.01"),
            entry_price_hint=Decimal("1.10"),
            stop_loss=Decimal("1.09"),
        )

    # Qty below min_qty or off qty_step rejected
    with pytest.raises((ValueError, ValidationError), match="invalid qty"):
        CryptoOrderRequest(
            client_order_id="cid-qty",
            symbol="BTCUSDT",
            side=Side.BUY,
            qty=Decimal("0.00005"),
            entry_price_hint=Decimal("60000"),
            stop_loss=Decimal("59000"),
        )

    # Stop equal to entry rejected for both BUY and SELL
    for side in (Side.BUY, Side.SELL):
        with pytest.raises((ValueError, ValidationError), match="wrong side"):
            CryptoOrderRequest(
                client_order_id=f"cid-sl-eq-{side.value}",
                symbol="BTCUSDT",
                side=side,
                qty=Decimal("0.001"),
                entry_price_hint=Decimal("60000"),
                stop_loss=Decimal("60000"),
            )

    # Take-profit equal to or wrong side of entry rejected for SELL
    with pytest.raises((ValueError, ValidationError), match="take_profit"):
        CryptoOrderRequest(
            client_order_id="cid-tp-bad",
            symbol="BTCUSDT",
            side=Side.SELL,
            qty=Decimal("0.001"),
            entry_price_hint=Decimal("60000"),
            stop_loss=Decimal("61000"),
            take_profit=Decimal("60500"),
        )

    # NaN rejected
    with pytest.raises((ValueError, ValidationError)):
        CryptoOrderRequest(
            client_order_id="cid-nan",
            symbol="BTCUSDT",
            side=Side.BUY,
            qty=Decimal("0.001"),
            entry_price_hint=Decimal("60000"),
            stop_loss=Decimal("NaN"),
        )
