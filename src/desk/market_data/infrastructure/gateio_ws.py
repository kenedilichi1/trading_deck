"""Gate.io API v4 public WebSocket market-data adapter (no API key required).

Streams real-time best bid/ask updates from Gate.io's public `futures.book_ticker`
and `spot.book_ticker` WebSocket channels with size-only deduplication, burst
coalescing/throttling, application-level pings, and automatic reconnect backoff.
"""

import asyncio
import json
import time
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Final, Protocol

import websockets.asyncio.client

from desk.market_data.infrastructure.gateio_public import (
    CryptoTick,
    GateCategory,
    GateMarketDataError,
    to_gate_symbol,
)

FUTURES_WS_URL: Final = "wss://fx-ws.gateio.ws/v4/ws/usdt"
SPOT_WS_URL: Final = "wss://api.gateio.ws/ws/v4/"
FUTURES_BOOK_TICKER_CHANNEL: Final = "futures.book_ticker"
SPOT_BOOK_TICKER_CHANNEL: Final = "spot.book_ticker"
FUTURES_PING_CHANNEL: Final = "futures.ping"
SPOT_PING_CHANNEL: Final = "spot.ping"

_EPOCH_UTC: Final = datetime(1970, 1, 1, tzinfo=UTC)
_SLEEP_CHUNK_SECONDS: Final = 0.25


class GateWsConnection(Protocol):
    """Minimal WebSocket connection interface required by `stream_gate_ws_ticks`."""

    async def send(self, message: str) -> None: ...

    async def recv(self) -> str | bytes: ...

    async def close(self) -> None: ...


WsConnectFactory = Callable[[str], AbstractAsyncContextManager[GateWsConnection]]


def _require_utc(dt: datetime, name: str) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"{name} must be a timezone-aware UTC datetime, got naive {dt!r}")
    return dt.astimezone(UTC)


def _parse_positive_decimal(raw: Any, field: str, channel: str) -> Decimal:
    if isinstance(raw, bool):
        raise GateMarketDataError(f"{channel}: invalid boolean {field} {raw!r}")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise GateMarketDataError(f"{channel}: missing or blank {field} {raw!r}")
    text = raw.strip() if isinstance(raw, str) else str(raw)
    try:
        value = Decimal(text)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise GateMarketDataError(f"{channel}: invalid {field} {raw!r}") from exc
    if not value.is_finite() or value <= 0:
        raise GateMarketDataError(f"{channel}: non-positive or non-finite {field} {raw!r}")
    return value


def _parse_optional_epoch_ms(raw: Any, fallback: datetime, channel: str) -> datetime:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return fallback
    if isinstance(raw, bool) or not isinstance(raw, (int, str)):
        raise GateMarketDataError(f"{channel}: invalid timestamp t={raw!r}")
    try:
        ms = int(raw.strip() if isinstance(raw, str) else raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise GateMarketDataError(f"{channel}: invalid timestamp t={raw!r}") from exc
    if ms < 0:
        raise GateMarketDataError(f"{channel}: negative timestamp t={raw!r}")
    try:
        return _EPOCH_UTC + timedelta(milliseconds=ms)
    except (ValueError, OverflowError) as exc:
        raise GateMarketDataError(f"{channel}: out-of-range timestamp t={raw!r}") from exc


def parse_gate_ws_book_ticker(
    raw: str | bytes | dict[str, Any],
    *,
    expected_channel: str,
    expected_symbol: str,
    now: datetime,
) -> CryptoTick | None:
    """Parse a Gate.io v4 WebSocket book_ticker frame into a `CryptoTick` or `None`."""
    now_utc = _require_utc(now, "now")

    payload: Any
    if isinstance(raw, (str, bytes)):
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, ValueError) as exc:
            raise GateMarketDataError(f"{expected_channel}: invalid JSON frame: {exc}") from exc
    else:
        payload = raw

    if not isinstance(payload, dict):
        raise GateMarketDataError(
            f"{expected_channel}: frame must be a JSON object, got {type(payload).__name__}"
        )

    error = payload.get("error")
    if error:
        raise GateMarketDataError(f"Gate.io WebSocket error on {expected_channel}: {error}")

    event = payload.get("event")
    channel = payload.get("channel")

    if (isinstance(channel, str) and channel.endswith(".pong")) or event == "pong":
        return None

    if event == "subscribe":
        sub_result = payload.get("result")
        if not isinstance(sub_result, dict) or sub_result.get("status") != "success":
            raise GateMarketDataError(
                f"Gate.io WebSocket subscribe failed on {channel!r}: {payload!r}"
            )
        return None

    if event != "update" or channel != expected_channel:
        return None

    result = payload.get("result")
    if not isinstance(result, dict):
        raise GateMarketDataError(
            f"{expected_channel}: malformed result {result!r}, expected object"
        )

    if result.get("s") != expected_symbol:
        return None

    bid = _parse_positive_decimal(result.get("b"), "b", expected_channel)
    ask = _parse_positive_decimal(result.get("a"), "a", expected_channel)
    event_time = _parse_optional_epoch_ms(result.get("t"), now_utc, expected_channel)
    return CryptoTick(time=event_time, last=bid, bid=bid, ask=ask)


def _default_connect_factory(open_timeout_seconds: float) -> WsConnectFactory:
    def _connect(url: str) -> AbstractAsyncContextManager[GateWsConnection]:
        return websockets.asyncio.client.connect(
            url,
            open_timeout=open_timeout_seconds,
            close_timeout=2.0,
            ping_interval=20.0,
            ping_timeout=20.0,
        )

    return _connect


async def _send_app_ping(
    ws: GateWsConnection,
    ping_channel: str,
    clock_now: Callable[[], datetime],
) -> None:
    ping_now = _require_utc(clock_now(), "now")
    await ws.send(
        json.dumps(
            {
                "time": int(ping_now.timestamp()),
                "channel": ping_channel,
            }
        )
    )


async def stream_gate_ws_ticks(
    symbol: str,
    *,
    category: GateCategory = "linear",
    ws_url: str | None = None,
    min_emit_interval_seconds: float = 0.15,
    ping_interval_seconds: float = 20.0,
    recv_timeout_seconds: float = 1.0,
    open_timeout_seconds: float = 10.0,
    reconnect_backoff_seconds: float = 1.0,
    max_backoff_seconds: float = 10.0,
    is_disconnected: Callable[[], Awaitable[bool]] | None = None,
    connect_fn: WsConnectFactory | None = None,
    monotonic_clock: Callable[[], float] = time.monotonic,
    now_clock: Callable[[], datetime] | None = None,
) -> AsyncGenerator[CryptoTick | GateMarketDataError, None]:
    """Stream real-time ticks from Gate.io public WebSocket book_ticker channels.

    Yields `CryptoTick` on price updates or `GateMarketDataError` on connection/protocol
    errors while automatically reconnecting with exponential backoff.
    """
    if recv_timeout_seconds <= 0:
        raise ValueError(f"recv_timeout_seconds must be > 0, got {recv_timeout_seconds}")
    if open_timeout_seconds <= 0:
        raise ValueError(f"open_timeout_seconds must be > 0, got {open_timeout_seconds}")

    gate_symbol = to_gate_symbol(symbol)
    if category == "linear":
        default_url = FUTURES_WS_URL
        channel = FUTURES_BOOK_TICKER_CHANNEL
        ping_channel = FUTURES_PING_CHANNEL
    elif category == "spot":
        default_url = SPOT_WS_URL
        channel = SPOT_BOOK_TICKER_CHANNEL
        ping_channel = SPOT_PING_CHANNEL
    else:
        raise GateMarketDataError(f"unsupported category {category!r}")

    target_url = ws_url if ws_url is not None else default_url
    connector = (
        connect_fn if connect_fn is not None else _default_connect_factory(open_timeout_seconds)
    )
    clock_now = now_clock if now_clock is not None else (lambda: datetime.now(UTC))
    backoff = reconnect_backoff_seconds

    while True:
        if is_disconnected is not None and await is_disconnected():
            return

        try:
            async with connector(target_url) as ws:
                sub_now = _require_utc(clock_now(), "now")
                await ws.send(
                    json.dumps(
                        {
                            "time": int(sub_now.timestamp()),
                            "channel": channel,
                            "event": "subscribe",
                            "payload": [gate_symbol],
                        }
                    )
                )

                last_ping_at = monotonic_clock()
                last_emit_at: float | None = None
                last_emitted_pair: tuple[Decimal, Decimal] | None = None
                pending_tick: CryptoTick | None = None

                while True:
                    if is_disconnected is not None and await is_disconnected():
                        return

                    now_mono = monotonic_clock()
                    if (
                        pending_tick is not None
                        and last_emit_at is not None
                        and (now_mono - last_emit_at) >= min_emit_interval_seconds
                    ):
                        tick_to_emit = pending_tick
                        pending_tick = None
                        assert tick_to_emit.bid is not None and tick_to_emit.ask is not None
                        last_emit_at = now_mono
                        last_emitted_pair = (tick_to_emit.bid, tick_to_emit.ask)
                        yield tick_to_emit
                        continue

                    if (
                        ping_interval_seconds > 0
                        and (now_mono - last_ping_at) >= ping_interval_seconds
                    ):
                        await _send_app_ping(ws, ping_channel, clock_now)
                        last_ping_at = monotonic_clock()

                    wait_timeout = recv_timeout_seconds
                    if (
                        pending_tick is not None
                        and min_emit_interval_seconds > 0
                        and last_emit_at is not None
                    ):
                        remaining = min_emit_interval_seconds - (now_mono - last_emit_at)
                        wait_timeout = min(recv_timeout_seconds, max(0.01, remaining))

                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=wait_timeout)
                    except TimeoutError:
                        continue

                    tick = parse_gate_ws_book_ticker(
                        raw,
                        expected_channel=channel,
                        expected_symbol=gate_symbol,
                        now=clock_now(),
                    )
                    if tick is None:
                        continue

                    backoff = reconnect_backoff_seconds
                    assert tick.bid is not None and tick.ask is not None
                    pair = (tick.bid, tick.ask)

                    if pair == last_emitted_pair and pending_tick is None:
                        continue

                    now_mono = monotonic_clock()
                    if (
                        last_emit_at is None
                        or min_emit_interval_seconds <= 0
                        or (now_mono - last_emit_at) >= min_emit_interval_seconds
                    ):
                        if pair == last_emitted_pair:
                            pending_tick = None
                            continue
                        if is_disconnected is not None and await is_disconnected():
                            return
                        last_emit_at = now_mono
                        last_emitted_pair = pair
                        pending_tick = None
                        yield tick
                    elif pair != last_emitted_pair:
                        pending_tick = tick
                    else:
                        pending_tick = None

        except asyncio.CancelledError:
            raise
        except Exception as exc:
            if is_disconnected is not None and await is_disconnected():
                return
            yield (
                exc
                if isinstance(exc, GateMarketDataError)
                else GateMarketDataError(f"Gate.io WebSocket stream error: {exc}")
            )

            remaining_sleep = backoff
            while remaining_sleep > 0:
                if is_disconnected is not None and await is_disconnected():
                    return
                chunk = min(remaining_sleep, _SLEEP_CHUNK_SECONDS)
                await asyncio.sleep(chunk)
                remaining_sleep -= chunk
            backoff = min(backoff * 2, max_backoff_seconds)
