"""Telling a 'couldn't reach the exchange' failure from a real one, by exception type."""

import socket

import httpx
import pytest

from desk.entrypoints.runners.network import is_network_error
from desk.entrypoints.runners.progress import NetworkRunFailed, RunFailed
from desk.market_data.infrastructure.gateio_public import (
    GateMarketDataError,
    GateNetworkError,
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
        OSError(51, "Network is unreachable"),
        ConnectionResetError("reset"),
        ConnectionRefusedError("refused"),
        TimeoutError("timed out"),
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
