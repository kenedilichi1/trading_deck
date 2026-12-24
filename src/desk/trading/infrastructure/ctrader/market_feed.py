"""Live & historical trendbars from cTrader Open API (unframed JSON-over-SSL, port 5036).

Host is chosen strictly from `RiskPolicy.account_mode` via `resolve_host`.
No secrets are ever logged or returned in exceptions.
"""

import socket
import ssl
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Final, Literal

from desk.trading.infrastructure.ctrader.accounts import (
    JSON_PORT,
    PAYLOAD_APP_AUTH_REQ,
    PAYLOAD_APP_AUTH_RES,
    _raise_if_error,
    _recv_frame,
    _send_frame,
)
from desk.trading.infrastructure.ctrader.config import CTraderConfig, resolve_host

LiveTimeframe = Literal["M1", "M5", "M15", "H1", "H4", "D1", "W1", "MN1"]

PAYLOAD_ACCOUNT_AUTH_REQ: Final[int] = 2102
PAYLOAD_ACCOUNT_AUTH_RES: Final[int] = 2103
PAYLOAD_SYMBOLS_LIST_REQ: Final[int] = 2114
PAYLOAD_SYMBOLS_LIST_RES: Final[int] = 2115
PAYLOAD_GET_TRENDBARS_REQ: Final[int] = 2137
PAYLOAD_GET_TRENDBARS_RES: Final[int] = 2138

TRENDBAR_PERIODS: Final[dict[LiveTimeframe, int]] = {
    "M1": 1,
    "M5": 5,
    "M15": 7,
    "H1": 9,
    "H4": 10,
    "D1": 12,
    "W1": 13,
    "MN1": 14,
}

# Approximate window duration to fetch ~count bars (padded for weekends/holidays).
WINDOW_FOR_TIMEFRAME: Final[dict[LiveTimeframe, timedelta]] = {
    "M1": timedelta(hours=8),
    "M5": timedelta(days=2),
    "M15": timedelta(days=5),
    "H1": timedelta(days=20),
    "H4": timedelta(days=80),
    "D1": timedelta(days=420),
    "W1": timedelta(days=1825),
    "MN1": timedelta(days=3650),
}

TRENDBAR_SCALE: Final[Decimal] = Decimal(100_000)


class MarketFeedError(RuntimeError):
    """Raised when fetching live/historical trendbars from cTrader fails."""


@dataclass(frozen=True)
class TrendBar:
    time: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: int


def decode_trendbars(
    message: dict[str, Any],
    *,
    precision: int = 5,
) -> tuple[TrendBar, ...]:
    """Decode a `ProtoOAGetTrendbarsRes` (2138) JSON message into sorted TrendBars."""
    _raise_if_error(message)
    if message.get("payloadType") != PAYLOAD_GET_TRENDBARS_RES:
        raise MarketFeedError(
            f"unexpected payloadType {message.get('payloadType')} (expected 2138)"
        )
    payload = message.get("payload", {})
    raw_bars = payload.get("trendbar", []) if isinstance(payload, dict) else []
    quant = Decimal(10) ** -precision
    bars: list[TrendBar] = []
    for item in raw_bars:
        if not isinstance(item, dict):
            continue
        low_raw = item.get("low")
        ts_min = item.get("utcTimestampInMinutes")
        if low_raw is None or ts_min is None:
            continue
        low_i = int(low_raw)
        open_i = low_i + int(item.get("deltaOpen", 0))
        high_i = low_i + int(item.get("deltaHigh", 0))
        close_i = low_i + int(item.get("deltaClose", 0))
        bars.append(
            TrendBar(
                time=datetime.fromtimestamp(int(ts_min) * 60, tz=UTC),
                open=(Decimal(open_i) / TRENDBAR_SCALE).quantize(quant),
                high=(Decimal(high_i) / TRENDBAR_SCALE).quantize(quant),
                low=(Decimal(low_i) / TRENDBAR_SCALE).quantize(quant),
                close=(Decimal(close_i) / TRENDBAR_SCALE).quantize(quant),
                volume=int(item.get("volume", 0)),
            )
        )
    bars.sort(key=lambda b: b.time)
    return tuple(bars)


def _recv_matching(sock: ssl.SSLSocket, expected_type: int) -> dict[str, Any]:
    for _ in range(20):
        msg = _recv_frame(sock)
        _raise_if_error(msg)
        if msg.get("payloadType") == expected_type:
            return msg
    raise MarketFeedError(f"timed out waiting for payloadType {expected_type}")


def _resolve_symbol_id(message: dict[str, Any], symbol: str) -> int:
    payload = message.get("payload", {})
    items = payload.get("symbol", []) if isinstance(payload, dict) else []
    want = symbol.strip().upper()
    for item in items:
        if not isinstance(item, dict):
            continue
        name = str(item.get("symbolName") or "").strip().upper()
        if name == want and "symbolId" in item:
            return int(item["symbolId"])
    raise MarketFeedError(f"symbol {want!r} not found in cTrader symbol list")


def fetch_trendbars(
    *,
    config: CTraderConfig,
    symbol: str,
    timeframe: LiveTimeframe,
    to_time: datetime | None = None,
    from_time: datetime | None = None,
    count: int = 300,
    precision: int = 5,
    timeout_seconds: float = 20.0,
) -> tuple[TrendBar, ...]:
    """Fetch historical/live trendbars for `symbol` and `timeframe` from cTrader."""
    host, _ = resolve_host(config.account_mode)
    end = (to_time or datetime.now(tz=UTC)).astimezone(UTC)
    start = (from_time or (end - WINDOW_FOR_TIMEFRAME[timeframe])).astimezone(UTC)
    from_ms = int(start.timestamp() * 1000)
    to_ms = int(end.timestamp() * 1000)
    period = TRENDBAR_PERIODS[timeframe]

    ctx = ssl.create_default_context()
    try:
        with (
            socket.create_connection((host, JSON_PORT), timeout=timeout_seconds) as raw_sock,
            ctx.wrap_socket(raw_sock, server_hostname=host) as sock,
        ):
            sock.settimeout(timeout_seconds)
            # 1. App Auth
            _send_frame(
                sock,
                {
                    "clientMsgId": "app-auth",
                    "payloadType": PAYLOAD_APP_AUTH_REQ,
                    "payload": {
                        "clientId": config.client_id,
                        "clientSecret": config.client_secret,
                    },
                },
            )
            _recv_matching(sock, PAYLOAD_APP_AUTH_RES)

            # 2. Account Auth
            _send_frame(
                sock,
                {
                    "clientMsgId": "acct-auth",
                    "payloadType": PAYLOAD_ACCOUNT_AUTH_REQ,
                    "payload": {
                        "ctidTraderAccountId": config.account_id,
                        "accessToken": config.access_token,
                    },
                },
            )
            _recv_matching(sock, PAYLOAD_ACCOUNT_AUTH_RES)

            # 3. Symbol ID lookup
            _send_frame(
                sock,
                {
                    "clientMsgId": "sym-list",
                    "payloadType": PAYLOAD_SYMBOLS_LIST_REQ,
                    "payload": {
                        "ctidTraderAccountId": config.account_id,
                        "includeArchivedSymbols": False,
                    },
                },
            )
            sym_res = _recv_matching(sock, PAYLOAD_SYMBOLS_LIST_RES)
            symbol_id = _resolve_symbol_id(sym_res, symbol)

            # 4. Trendbars
            _send_frame(
                sock,
                {
                    "clientMsgId": "bars-1",
                    "payloadType": PAYLOAD_GET_TRENDBARS_REQ,
                    "payload": {
                        "ctidTraderAccountId": config.account_id,
                        "symbolId": symbol_id,
                        "period": period,
                        "fromTimestamp": from_ms,
                        "toTimestamp": to_ms,
                        "count": count,
                    },
                },
            )
            bars_res = _recv_matching(sock, PAYLOAD_GET_TRENDBARS_RES)
            return decode_trendbars(bars_res, precision=precision)
    except OSError as e:
        raise MarketFeedError(f"failed to reach {host}:{JSON_PORT}: {e}") from e
    except Exception as e:
        if isinstance(e, MarketFeedError):
            raise
        raise MarketFeedError(str(e)) from e
