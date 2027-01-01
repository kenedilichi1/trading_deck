"""Whether a failure means the exchange or data source could not be reached.

The test is on exception types, not on message text: a failure counts as a network failure when
it, or anything in its `raise ... from` chain, is a transport-level error (DNS, refused or reset
connection, unreachable network, timeout, a peer closing the connection) or an HTTP 5xx or 429
answer. A 4xx answer, a malformed payload or an order the exchange rejected is not one."""

import errno
import socket

import httpx

from desk.market_data.infrastructure.gateio_public import GateNetworkError

_MAX_CHAIN: int = 8
_UNREACHABLE: frozenset[int] = frozenset(
    {
        errno.ENETUNREACH,
        errno.ENETDOWN,
        errno.EHOSTUNREACH,
        errno.EHOSTDOWN,
        errno.ECONNREFUSED,
        errno.ECONNRESET,
        errno.ECONNABORTED,
        errno.ETIMEDOUT,
        errno.EPIPE,
    }
)


def is_retryable_status(code: int) -> bool:
    """HTTP 5xx and 429 mean the service is struggling, not that the request was wrong."""
    return code == 429 or 500 <= code <= 599


def _is_network(exc: BaseException) -> bool:
    if isinstance(exc, GateNetworkError | httpx.TransportError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return is_retryable_status(exc.response.status_code)
    if isinstance(exc, socket.gaierror | ConnectionError | TimeoutError):
        return True
    return isinstance(exc, OSError) and exc.errno in _UNREACHABLE


def is_network_error(exc: BaseException) -> bool:
    current: BaseException | None = exc
    for _ in range(_MAX_CHAIN):
        if current is None:
            return False
        if _is_network(current):
            return True
        current = current.__cause__
    return False
