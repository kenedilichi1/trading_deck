"""Whether a failure means the exchange or data source could not be reached.

The test is on exception types, not on message text: a failure counts as a network failure when
it, or anything in its `raise ... from` chain, is a transport-level error (DNS, refused or reset
connection, unreachable network, timeout, a peer closing the connection) or an HTTP 5xx or 429
answer. A 4xx answer, a malformed payload or an order the exchange rejected is not one."""

import errno
import socket

import httpx

from desk.market_data.infrastructure.gateio_public import GateNetworkError
from desk.trading.infrastructure.gateio_broker import GateBrokerError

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


# Local mistakes and configuration problems: retrying at the next bar would never fix them.
_NOT_NETWORK = (httpx.UnsupportedProtocol, httpx.LocalProtocolError, httpx.ProxyError)


def _is_network(exc: BaseException) -> bool:
    if isinstance(exc, GateNetworkError | httpx.TransportError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return is_retryable_status(exc.response.status_code)
    if isinstance(exc, socket.gaierror | ConnectionError):
        return True
    # A bare TimeoutError is not listed: concurrent.futures.TimeoutError is the same class, so it
    # can't be told from a local timeout. A real socket timeout arrives wrapped as an httpx
    # timeout or carries errno ETIMEDOUT.
    return isinstance(exc, OSError) and exc.errno in _UNREACHABLE


def is_network_error(exc: BaseException) -> bool:
    """True when `exc` (or its cause chain) is a remote-reachability failure on the PUBLIC
    market-data side. A failure of the private broker API (`GateBrokerError`, for example a
    transport error while closing a position or moving a stop) is never network: the desk fails
    closed and counts it, because a stop may be left unverified."""
    current: BaseException | None = exc
    for _ in range(_MAX_CHAIN):
        if current is None:
            return False
        if isinstance(current, (GateBrokerError, *_NOT_NETWORK)):
            return False
        if _is_network(current):
            return True
        current = current.__cause__
    return False


class ExchangeUnreachable(RuntimeError):
    """A read-only private-API query could not reach the exchange (transport failure or 5xx).
    Unlike an order, nothing is left unverified by it, so callers may count it as an outage."""
