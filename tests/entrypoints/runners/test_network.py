"""Telling a 'couldn't reach the exchange' failure from a real one, by exception type."""

import errno
import socket
from decimal import Decimal

import httpx
import pytest

from desk.entrypoints.runners.network import is_network_error
from desk.entrypoints.runners.progress import NetworkRunFailed, RunFailed
from desk.market_data.infrastructure.gateio_public import (
    GateMarketDataError,
    GateNetworkError,
)
from desk.shared.domain.primitives import Side
from desk.trading.infrastructure.gateio_broker import (
    GateBroker,
    GateBrokerError,
    GateCredentials,
    _default_http_request,
)

REQUEST = httpx.Request("GET", "https://api.gateio.ws/x")


def _status_error(code: int) -> httpx.HTTPStatusError:
    return httpx.HTTPStatusError(
        "bad", request=REQUEST, response=httpx.Response(code, request=REQUEST)
    )


@pytest.mark.parametrize(
    "exc",
    [
        httpx.ConnectError("nodename nor servname provided, or not known"),
        httpx.ReadTimeout("The read operation timed out"),
        httpx.RemoteProtocolError("peer closed connection without sending complete message"),
        httpx.ConnectTimeout("t"),
        socket.gaierror(8, "nodename nor servname provided, or not known"),
        OSError(errno.ENETUNREACH, "Network is unreachable"),
        ConnectionResetError("reset"),
        ConnectionRefusedError("refused"),
        GateNetworkError("Gate.io request failed"),
    ],
)
def test_transport_level_failures_are_network(exc: BaseException) -> None:
    assert is_network_error(exc)


def test_a_network_error_in_the_cause_chain_counts() -> None:
    try:
        try:
            raise httpx.ConnectError("dns")
        except httpx.ConnectError as inner:
            raise RuntimeError("Crypto cycle failed") from inner
    except RuntimeError as outer:
        assert is_network_error(outer)


@pytest.mark.parametrize(
    "exc",
    [
        ValueError("bad payload"),
        GateMarketDataError("payload must be a JSON list"),
        RunFailed("Invalid crypto strategy spec"),
        RuntimeError("Gate.io rejected the order"),
        _status_error(400),
        _status_error(401),
        OSError(2, "No such file"),
    ],
)
def test_other_failures_are_not_network(exc: BaseException) -> None:
    assert not is_network_error(exc)


@pytest.mark.parametrize(
    "exc",
    [
        httpx.UnsupportedProtocol("Request URL has no scheme"),
        httpx.LocalProtocolError("illegal header"),
        httpx.ProxyError("proxy refused"),
        TimeoutError("a local or futures timeout can't be told from a socket one"),
        GateBrokerError("Gate.io HTTP request failed: ConnectError"),
    ],
)
def test_local_misuse_proxy_and_bare_timeouts_are_errors_not_network(exc: BaseException) -> None:
    assert not is_network_error(exc)


def test_a_private_api_failure_is_an_error_even_with_a_transport_cause() -> None:
    try:
        try:
            raise httpx.ConnectError("dns")
        except httpx.ConnectError as inner:
            raise GateBrokerError("Gate.io HTTP request failed for POST /orders") from inner
    except GateBrokerError as outer:
        assert not is_network_error(outer)


@pytest.mark.parametrize("call", ["close_position", "update_stop_loss"])
def test_a_transport_error_in_a_private_broker_call_is_an_error_so_the_desk_fails_closed(
    monkeypatch: pytest.MonkeyPatch, call: str
) -> None:
    """Documented: once the desk talks to the private API (positions, stops) a failure counts
    toward the error limit. An unreachable exchange mid-management may leave a stop unverified,
    so it is never written off as a harmless outage."""

    def offline(*args: object, **kwargs: object) -> httpx.Response:
        raise httpx.ConnectError("nodename nor servname provided")

    for verb in ("get", "post", "delete", "put"):
        monkeypatch.setattr(httpx, verb, offline)
    broker = GateBroker(
        account_mode="testnet",
        credentials=GateCredentials(api_key="k", api_secret="s"),
        http_request=_default_http_request(1.0),
        kill_switch_check=lambda: False,
    )
    raised: BaseException | None = None
    try:
        if call == "close_position":
            broker.close_position("BTCUSDT")
        else:
            broker.update_stop_loss("BTCUSDT", side=Side.BUY, new_stop=Decimal("99"))
    except Exception as exc:
        raised = exc
    assert raised is not None and not is_network_error(raised)


@pytest.mark.parametrize("code", [429, 500, 502, 503, 504])
def test_http_5xx_and_429_are_network(code: int) -> None:
    assert is_network_error(_status_error(code))


def test_network_run_failed_is_a_run_failed() -> None:
    exc = NetworkRunFailed("Live Gate.io bars unavailable: x")
    assert isinstance(exc, RunFailed) and exc.lines == ("Live Gate.io bars unavailable: x",)


def _patched_get(monkeypatch: pytest.MonkeyPatch, error: Exception | None, code: int = 200) -> None:
    def fake_get(url: str, **kwargs: object) -> httpx.Response:
        if error is not None:
            raise error
        return httpx.Response(code, request=REQUEST, json=[])

    monkeypatch.setattr(httpx, "get", fake_get)


def test_the_gate_client_raises_a_network_error_for_an_unreachable_host(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from desk.market_data.infrastructure.gateio_public import _default_http_get

    _patched_get(monkeypatch, httpx.ConnectError("nodename nor servname provided"))
    with pytest.raises(GateNetworkError):
        _default_http_get(1.0)("https://x", {})


def test_the_gate_client_raises_a_network_error_for_a_503_but_not_a_404(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from desk.market_data.infrastructure.gateio_public import _default_http_get

    get = _default_http_get(1.0)
    _patched_get(monkeypatch, None, 503)
    with pytest.raises(GateNetworkError):
        get("https://x", {})
    _patched_get(monkeypatch, None, 404)
    with pytest.raises(GateMarketDataError) as e:
        get("https://x", {})
    assert not isinstance(e.value, GateNetworkError)
