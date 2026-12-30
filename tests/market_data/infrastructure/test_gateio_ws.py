"""Offline unit tests for Gate.io v4 public WebSocket book-ticker streaming."""

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from desk.market_data.infrastructure.gateio_public import (
    CryptoTick,
    GateCategory,
    GateMarketDataError,
)
from desk.market_data.infrastructure.gateio_ws import (
    FUTURES_BOOK_TICKER_CHANNEL,
    FUTURES_PING_CHANNEL,
    FUTURES_WS_URL,
    SPOT_BOOK_TICKER_CHANNEL,
    SPOT_PING_CHANNEL,
    SPOT_WS_URL,
    GateWsConnection,
    parse_gate_ws_book_ticker,
    stream_gate_ws_ticks,
)

NOW = datetime(2026, 12, 30, 15, 17, 21, tzinfo=UTC)
_SAMPLE_T_MS = 1798643841586
_SAMPLE_TIME = datetime(2026, 12, 30, 15, 17, 21, 586000, tzinfo=UTC)


def _book_ticker_frame(
    *,
    channel: str = FUTURES_BOOK_TICKER_CHANNEL,
    symbol: str = "BTC_USDT",
    bid: str = "48886.3",
    ask: str = "48886.4",
    bid_size: int = 17894,
    ask_size: int = 19436,
    t: Any = _SAMPLE_T_MS,
) -> str:
    result: dict[str, Any] = {
        "u": 145114252981,
        "s": symbol,
        "b": bid,
        "B": bid_size,
        "a": ask,
        "A": ask_size,
    }
    if t is not None:
        result["t"] = t
    return json.dumps(
        {
            "time": 1798643841,
            "time_ms": 1798643841591,
            "channel": channel,
            "event": "update",
            "result": result,
        }
    )


def _subscribe_ack(channel: str, symbol: str) -> str:
    return json.dumps(
        {
            "time": 1798643841,
            "channel": channel,
            "event": "subscribe",
            "payload": [symbol],
            "result": {"status": "success"},
        }
    )


class _ScriptedWs:
    """Deterministic fake GateWsConnection for offline async tests."""

    def __init__(
        self,
        events: list[str | bytes | BaseException | Callable[[], Any]],
    ) -> None:
        self._events = list(events)
        self.sent: list[dict[str, Any]] = []
        self.closed = False
        self._idx = 0

    async def send(self, message: str) -> None:
        self.sent.append(json.loads(message))

    async def recv(self) -> str | bytes:
        if self._idx >= len(self._events):
            # Block until caller cancels via asyncio.wait_for timeout
            await asyncio.sleep(60.0)
            raise AssertionError("unreachable")
        item = self._events[self._idx]
        self._idx += 1
        if callable(item):
            res = item()
            if asyncio.iscoroutine(res):
                res = await res
            if isinstance(res, BaseException):
                raise res
            assert isinstance(res, (str, bytes))
            return res
        if isinstance(item, BaseException):
            raise item
        return item

    async def close(self) -> None:
        self.closed = True


# ---------------------------------------------------------------------------
# 1. Constants & parser tests
# ---------------------------------------------------------------------------


def test_gate_ws_constants() -> None:
    assert FUTURES_WS_URL == "wss://fx-ws.gateio.ws/v4/ws/usdt"
    assert SPOT_WS_URL == "wss://api.gateio.ws/ws/v4/"
    assert FUTURES_BOOK_TICKER_CHANNEL == "futures.book_ticker"
    assert SPOT_BOOK_TICKER_CHANNEL == "spot.book_ticker"
    assert FUTURES_PING_CHANNEL == "futures.ping"
    assert SPOT_PING_CHANNEL == "spot.ping"


def test_parse_gate_ws_book_ticker_valid_futures_and_spot() -> None:
    raw_futures = _book_ticker_frame(
        channel=FUTURES_BOOK_TICKER_CHANNEL,
        symbol="BTC_USDT",
        bid="48886.3",
        ask="48886.4",
    )
    tick_str = parse_gate_ws_book_ticker(
        raw_futures,
        expected_channel=FUTURES_BOOK_TICKER_CHANNEL,
        expected_symbol="BTC_USDT",
        now=NOW,
    )
    assert tick_str == CryptoTick(
        time=_SAMPLE_TIME,
        last=Decimal("48886.3"),
        bid=Decimal("48886.3"),
        ask=Decimal("48886.4"),
    )

    # Also accepts bytes and pre-parsed dict
    tick_bytes = parse_gate_ws_book_ticker(
        raw_futures.encode("utf-8"),
        expected_channel=FUTURES_BOOK_TICKER_CHANNEL,
        expected_symbol="BTC_USDT",
        now=NOW,
    )
    assert tick_bytes == tick_str

    raw_spot_dict = json.loads(
        _book_ticker_frame(
            channel=SPOT_BOOK_TICKER_CHANNEL,
            symbol="ETH_USDT",
            bid="2500.10",
            ask="2500.15",
            t=str(_SAMPLE_T_MS),
        )
    )
    tick_spot = parse_gate_ws_book_ticker(
        raw_spot_dict,
        expected_channel=SPOT_BOOK_TICKER_CHANNEL,
        expected_symbol="ETH_USDT",
        now=NOW,
    )
    assert tick_spot == CryptoTick(
        time=_SAMPLE_TIME,
        last=Decimal("2500.10"),
        bid=Decimal("2500.10"),
        ask=Decimal("2500.15"),
    )


def test_parse_gate_ws_book_ticker_control_and_ignored_frames() -> None:
    # Subscribe success ack -> None
    assert (
        parse_gate_ws_book_ticker(
            _subscribe_ack(FUTURES_BOOK_TICKER_CHANNEL, "BTC_USDT"),
            expected_channel=FUTURES_BOOK_TICKER_CHANNEL,
            expected_symbol="BTC_USDT",
            now=NOW,
        )
        is None
    )

    # Explicit null error field is ignored
    assert (
        parse_gate_ws_book_ticker(
            {
                "time": 1798643841,
                "channel": FUTURES_BOOK_TICKER_CHANNEL,
                "event": "subscribe",
                "error": None,
                "result": {"status": "success"},
            },
            expected_channel=FUTURES_BOOK_TICKER_CHANNEL,
            expected_symbol="BTC_USDT",
            now=NOW,
        )
        is None
    )

    # Pong frames -> None
    for pong_frame in (
        {"time": 1798643841, "channel": "futures.pong"},
        {"time": 1798643841, "channel": "spot.pong"},
        {"time": 1798643841, "channel": "futures.ping", "event": "pong"},
    ):
        assert (
            parse_gate_ws_book_ticker(
                pong_frame,
                expected_channel=FUTURES_BOOK_TICKER_CHANNEL,
                expected_symbol="BTC_USDT",
                now=NOW,
            )
            is None
        )

    # Wrong symbol or wrong channel -> None
    assert (
        parse_gate_ws_book_ticker(
            _book_ticker_frame(channel=FUTURES_BOOK_TICKER_CHANNEL, symbol="ETH_USDT"),
            expected_channel=FUTURES_BOOK_TICKER_CHANNEL,
            expected_symbol="BTC_USDT",
            now=NOW,
        )
        is None
    )
    assert (
        parse_gate_ws_book_ticker(
            _book_ticker_frame(channel=SPOT_BOOK_TICKER_CHANNEL, symbol="BTC_USDT"),
            expected_channel=FUTURES_BOOK_TICKER_CHANNEL,
            expected_symbol="BTC_USDT",
            now=NOW,
        )
        is None
    )


def test_parse_gate_ws_book_ticker_missing_t_falls_back_to_now_utc() -> None:
    offset_now = datetime(2026, 12, 30, 17, 17, 21, tzinfo=timezone(timedelta(hours=2)))
    tick = parse_gate_ws_book_ticker(
        _book_ticker_frame(t=None),
        expected_channel=FUTURES_BOOK_TICKER_CHANNEL,
        expected_symbol="BTC_USDT",
        now=offset_now,
    )
    assert tick is not None
    assert tick.time == NOW
    assert tick.time.tzinfo == UTC

    with pytest.raises(ValueError, match="timezone-aware"):
        parse_gate_ws_book_ticker(
            _book_ticker_frame(t=None),
            expected_channel=FUTURES_BOOK_TICKER_CHANNEL,
            expected_symbol="BTC_USDT",
            now=datetime(2026, 12, 30, 15, 17, 21),  # noqa: DTZ001
        )


def test_parse_gate_ws_book_ticker_errors_and_invalid_values() -> None:
    # Subscribe error via top-level error object
    with pytest.raises(GateMarketDataError, match="invalid contract"):
        parse_gate_ws_book_ticker(
            {
                "time": 1798643841,
                "channel": FUTURES_BOOK_TICKER_CHANNEL,
                "event": "subscribe",
                "error": {"code": 2, "message": "invalid contract"},
            },
            expected_channel=FUTURES_BOOK_TICKER_CHANNEL,
            expected_symbol="BTC_USDT",
            now=NOW,
        )

    # Subscribe error via non-success status
    with pytest.raises(GateMarketDataError, match="subscribe"):
        parse_gate_ws_book_ticker(
            {
                "time": 1798643841,
                "channel": FUTURES_BOOK_TICKER_CHANNEL,
                "event": "subscribe",
                "result": {"status": "failed"},
            },
            expected_channel=FUTURES_BOOK_TICKER_CHANNEL,
            expected_symbol="BTC_USDT",
            now=NOW,
        )

    # Invalid JSON / non-UTF8 / non-dict root
    for bad_raw in ("{not-json", b"\xff\xfe", "[1, 2, 3]", '"hello"'):
        with pytest.raises(GateMarketDataError):
            parse_gate_ws_book_ticker(
                bad_raw,
                expected_channel=FUTURES_BOOK_TICKER_CHANNEL,
                expected_symbol="BTC_USDT",
                now=NOW,
            )

    # Non-positive, boolean, blank, NaN, Inf bid/ask
    for bad_val in ("0", "-1.5", "", "NaN", "Infinity", True, False, None):
        with pytest.raises(GateMarketDataError):
            parse_gate_ws_book_ticker(
                {
                    "channel": FUTURES_BOOK_TICKER_CHANNEL,
                    "event": "update",
                    "result": {"s": "BTC_USDT", "b": bad_val, "a": "48886.4", "t": _SAMPLE_T_MS},
                },
                expected_channel=FUTURES_BOOK_TICKER_CHANNEL,
                expected_symbol="BTC_USDT",
                now=NOW,
            )
        with pytest.raises(GateMarketDataError):
            parse_gate_ws_book_ticker(
                {
                    "channel": FUTURES_BOOK_TICKER_CHANNEL,
                    "event": "update",
                    "result": {"s": "BTC_USDT", "b": "48886.3", "a": bad_val, "t": _SAMPLE_T_MS},
                },
                expected_channel=FUTURES_BOOK_TICKER_CHANNEL,
                expected_symbol="BTC_USDT",
                now=NOW,
            )

    # Invalid t timestamp
    for bad_t in (True, False, "not-an-int", -1):
        with pytest.raises(GateMarketDataError):
            parse_gate_ws_book_ticker(
                {
                    "channel": FUTURES_BOOK_TICKER_CHANNEL,
                    "event": "update",
                    "result": {"s": "BTC_USDT", "b": "48886.3", "a": "48886.4", "t": bad_t},
                },
                expected_channel=FUTURES_BOOK_TICKER_CHANNEL,
                expected_symbol="BTC_USDT",
                now=NOW,
            )


# ---------------------------------------------------------------------------
# 2. Async WebSocket streaming tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("symbol", "category", "expected_url", "expected_channel", "expected_gate_sym"),
    [
        ("BTCUSDT", "linear", FUTURES_WS_URL, FUTURES_BOOK_TICKER_CHANNEL, "BTC_USDT"),
        ("ETHUSDT_SPOT", "spot", SPOT_WS_URL, SPOT_BOOK_TICKER_CHANNEL, "ETH_USDT"),
    ],
)
def test_stream_gate_ws_ticks_subscribes_futures_and_spot_exact_payloads(
    symbol: str,
    category: GateCategory,
    expected_url: str,
    expected_channel: str,
    expected_gate_sym: str,
) -> None:
    urls: list[str] = []
    ws = _ScriptedWs(
        [
            _subscribe_ack(expected_channel, expected_gate_sym),
            _book_ticker_frame(
                channel=expected_channel,
                symbol=expected_gate_sym,
                bid="50000.1",
                ask="50000.2",
            ),
        ]
    )

    @asynccontextmanager
    async def _connect(url: str) -> AsyncIterator[GateWsConnection]:
        urls.append(url)
        try:
            yield ws
        finally:
            await ws.close()

    async def _run() -> list[CryptoTick | GateMarketDataError]:
        disconnected = False

        async def _is_disc() -> bool:
            return disconnected

        out: list[CryptoTick | GateMarketDataError] = []
        async for item in stream_gate_ws_ticks(
            symbol,
            category=category,
            connect_fn=_connect,
            is_disconnected=_is_disc,
            now_clock=lambda: NOW,
        ):
            out.append(item)
            disconnected = True
        return out

    items = asyncio.run(_run())
    assert urls == [expected_url]
    assert ws.sent == [
        {
            "time": int(NOW.timestamp()),
            "channel": expected_channel,
            "event": "subscribe",
            "payload": [expected_gate_sym],
        }
    ]
    assert len(items) == 1
    assert items[0] == CryptoTick(
        time=_SAMPLE_TIME,
        last=Decimal("50000.1"),
        bid=Decimal("50000.1"),
        ask=Decimal("50000.2"),
    )
    assert ws.closed is True


def test_stream_gate_ws_ticks_deduplicates_size_only_updates() -> None:
    ws = _ScriptedWs(
        [
            _subscribe_ack(FUTURES_BOOK_TICKER_CHANNEL, "BTC_USDT"),
            _book_ticker_frame(bid="48886.3", ask="48886.4", bid_size=100, ask_size=200),
            _book_ticker_frame(bid="48886.3", ask="48886.4", bid_size=500, ask_size=900),
            _book_ticker_frame(bid="48886.3", ask="48886.4", bid_size=50, ask_size=60),
            _book_ticker_frame(bid="48886.5", ask="48886.6", bid_size=100, ask_size=200),
        ]
    )

    @asynccontextmanager
    async def _connect(url: str) -> AsyncIterator[GateWsConnection]:
        del url
        try:
            yield ws
        finally:
            await ws.close()

    async def _run() -> list[CryptoTick | GateMarketDataError]:
        disconnected = False

        async def _is_disc() -> bool:
            return disconnected

        out: list[CryptoTick | GateMarketDataError] = []
        async for item in stream_gate_ws_ticks(
            "BTCUSDT",
            category="linear",
            min_emit_interval_seconds=0.0,
            connect_fn=_connect,
            is_disconnected=_is_disc,
            now_clock=lambda: NOW,
        ):
            out.append(item)
            if len(out) == 2:
                disconnected = True
        return out

    items = asyncio.run(_run())
    assert len(items) == 2
    assert all(isinstance(x, CryptoTick) for x in items)
    assert isinstance(items[0], CryptoTick) and items[0].bid == Decimal("48886.3")
    assert isinstance(items[1], CryptoTick) and items[1].bid == Decimal("48886.5")


def test_stream_gate_ws_ticks_throttles_coalesces_burst_and_flushes_on_quiet() -> None:
    clock_now = [100.0]

    def _frame_at(t_mono: float, bid: str, ask: str) -> Callable[[], str]:
        def _produce() -> str:
            clock_now[0] = t_mono
            return _book_ticker_frame(bid=bid, ask=ask)

        return _produce

    async def _quiet_and_advance() -> str:
        # Advance virtual clock past the throttle window, then sleep until wait_for times out
        clock_now[0] = 100.20
        await asyncio.sleep(5.0)
        raise AssertionError("should have timed out")

    ws = _ScriptedWs(
        [
            _subscribe_ack(FUTURES_BOOK_TICKER_CHANNEL, "BTC_USDT"),
            _frame_at(100.00, "48886.3", "48886.4"),  # emitted immediately
            _frame_at(100.04, "48887.0", "48887.1"),  # throttled (pending)
            _frame_at(100.08, "48888.0", "48888.1"),  # coalesces pending to latest
            _quiet_and_advance,  # market goes quiet -> timeout flushes 48888.0
        ]
    )

    @asynccontextmanager
    async def _connect(url: str) -> AsyncIterator[GateWsConnection]:
        del url
        try:
            yield ws
        finally:
            await ws.close()

    async def _run() -> list[CryptoTick | GateMarketDataError]:
        disconnected = False

        async def _is_disc() -> bool:
            return disconnected

        out: list[CryptoTick | GateMarketDataError] = []
        async for item in stream_gate_ws_ticks(
            "BTCUSDT",
            category="linear",
            min_emit_interval_seconds=0.15,
            recv_timeout_seconds=1.0,
            connect_fn=_connect,
            is_disconnected=_is_disc,
            monotonic_clock=lambda: clock_now[0],
            now_clock=lambda: NOW,
        ):
            out.append(item)
            if len(out) == 2:
                disconnected = True
        return out

    items = asyncio.run(_run())
    assert len(items) == 2
    assert isinstance(items[0], CryptoTick)
    assert items[0].bid == Decimal("48886.3")
    assert isinstance(items[1], CryptoTick)
    assert items[1].bid == Decimal("48888.0")
    assert items[1].ask == Decimal("48888.1")


def test_stream_gate_ws_ticks_yields_error_backs_off_and_reconnects() -> None:
    attempts = 0
    ws1 = _ScriptedWs(
        [
            _subscribe_ack(FUTURES_BOOK_TICKER_CHANNEL, "BTC_USDT"),
            _book_ticker_frame(bid="48886.3", ask="48886.4"),
            ConnectionError("socket dropped"),
        ]
    )
    ws2 = _ScriptedWs(
        [
            _subscribe_ack(FUTURES_BOOK_TICKER_CHANNEL, "BTC_USDT"),
            _book_ticker_frame(bid="48900.0", ask="48900.1"),
        ]
    )
    connections: list[_ScriptedWs] = [ws1, ws2]

    @asynccontextmanager
    async def _connect(url: str) -> AsyncIterator[GateWsConnection]:
        nonlocal attempts
        del url
        ws = connections[attempts]
        attempts += 1
        try:
            yield ws
        finally:
            await ws.close()

    async def _run() -> list[CryptoTick | GateMarketDataError]:
        disconnected = False

        async def _is_disc() -> bool:
            return disconnected

        out: list[CryptoTick | GateMarketDataError] = []
        async for item in stream_gate_ws_ticks(
            "BTCUSDT",
            category="linear",
            min_emit_interval_seconds=0.0,
            reconnect_backoff_seconds=0.01,
            max_backoff_seconds=0.05,
            connect_fn=_connect,
            is_disconnected=_is_disc,
            now_clock=lambda: NOW,
        ):
            out.append(item)
            if len(out) == 3:
                disconnected = True
        return out

    items = asyncio.run(_run())
    assert attempts == 2
    assert ws1.closed is True
    assert ws2.closed is True
    assert len(items) == 3
    assert isinstance(items[0], CryptoTick) and items[0].bid == Decimal("48886.3")
    assert isinstance(items[1], GateMarketDataError)
    assert "socket dropped" in str(items[1])
    assert isinstance(items[2], CryptoTick) and items[2].bid == Decimal("48900.0")


def test_stream_gate_ws_ticks_sends_app_ping_after_ping_interval() -> None:
    clock_now = [0.0]

    async def _idle_then_timeout() -> str:
        clock_now[0] = 25.0
        await asyncio.sleep(5.0)
        raise AssertionError("should have timed out")

    ws = _ScriptedWs(
        [
            _subscribe_ack(FUTURES_BOOK_TICKER_CHANNEL, "BTC_USDT"),
            _idle_then_timeout,
            json.dumps({"time": 1798643866, "channel": "futures.pong"}),
            _book_ticker_frame(bid="48886.3", ask="48886.4"),
        ]
    )

    @asynccontextmanager
    async def _connect(url: str) -> AsyncIterator[GateWsConnection]:
        del url
        try:
            yield ws
        finally:
            await ws.close()

    async def _run() -> list[CryptoTick | GateMarketDataError]:
        disconnected = False

        async def _is_disc() -> bool:
            return disconnected

        out: list[CryptoTick | GateMarketDataError] = []
        async for item in stream_gate_ws_ticks(
            "BTCUSDT",
            category="linear",
            ping_interval_seconds=20.0,
            recv_timeout_seconds=0.02,
            connect_fn=_connect,
            is_disconnected=_is_disc,
            monotonic_clock=lambda: clock_now[0],
            now_clock=lambda: NOW,
        ):
            out.append(item)
            disconnected = True
        return out

    items = asyncio.run(_run())
    assert len(items) == 1
    assert isinstance(items[0], CryptoTick)
    assert ws.sent == [
        {
            "time": int(NOW.timestamp()),
            "channel": FUTURES_BOOK_TICKER_CHANNEL,
            "event": "subscribe",
            "payload": ["BTC_USDT"],
        },
        {
            "time": int(NOW.timestamp()),
            "channel": FUTURES_PING_CHANNEL,
        },
    ]


def test_stream_gate_ws_ticks_stops_cleanly_on_disconnect_and_aclose() -> None:
    # 1. Immediate disconnect before connecting -> 0 connections opened
    opened = 0

    @asynccontextmanager
    async def _never_connect(url: str) -> AsyncIterator[GateWsConnection]:
        nonlocal opened
        del url
        opened += 1
        yield _ScriptedWs([])

    async def _already_disconnected() -> bool:
        return True

    async def _run_immediate() -> list[CryptoTick | GateMarketDataError]:
        return [
            item
            async for item in stream_gate_ws_ticks(
                "BTCUSDT",
                connect_fn=_never_connect,
                is_disconnected=_already_disconnected,
            )
        ]

    assert asyncio.run(_run_immediate()) == []
    assert opened == 0

    # 2. aclose() mid-stream closes WebSocket cleanly
    ws = _ScriptedWs(
        [
            _subscribe_ack(FUTURES_BOOK_TICKER_CHANNEL, "BTC_USDT"),
            _book_ticker_frame(bid="48886.3", ask="48886.4"),
            _book_ticker_frame(bid="48887.0", ask="48887.1"),
        ]
    )

    @asynccontextmanager
    async def _connect(url: str) -> AsyncIterator[GateWsConnection]:
        del url
        try:
            yield ws
        finally:
            await ws.close()

    async def _run_aclose() -> CryptoTick | GateMarketDataError:
        gen = stream_gate_ws_ticks(
            "BTCUSDT",
            min_emit_interval_seconds=0.0,
            connect_fn=_connect,
            now_clock=lambda: NOW,
        )
        try:
            return await anext(gen)
        finally:
            await gen.aclose()

    first = asyncio.run(_run_aclose())
    assert isinstance(first, CryptoTick)
    assert first.bid == Decimal("48886.3")
    assert ws.closed is True


def test_stream_gate_ws_ticks_validates_symbol_category_and_handles_subscribe_error() -> None:
    async def _collect_unknown() -> None:
        async for _ in stream_gate_ws_ticks("EURUSD"):
            pass

    with pytest.raises(GateMarketDataError, match="unknown crypto symbol"):
        asyncio.run(_collect_unknown())

    async def _collect_bad_cat() -> None:
        async for _ in stream_gate_ws_ticks("BTCUSDT", category="inverse"):  # type: ignore[arg-type]
            pass

    with pytest.raises(GateMarketDataError, match="unsupported category"):
        asyncio.run(_collect_bad_cat())

    # Subscribe error frame triggers GateMarketDataError yield and reconnect, plus spot ping
    urls: list[str] = []
    clock_now = [0.0]

    async def _idle_then_timeout() -> str:
        clock_now[0] = 25.0
        await asyncio.sleep(5.0)
        raise AssertionError("should have timed out")

    ws1 = _ScriptedWs(
        [
            json.dumps(
                {
                    "time": 1798643841,
                    "channel": SPOT_BOOK_TICKER_CHANNEL,
                    "event": "subscribe",
                    "error": {"code": 2, "message": "temporary error"},
                }
            )
        ]
    )
    ws2 = _ScriptedWs(
        [
            _subscribe_ack(SPOT_BOOK_TICKER_CHANNEL, "ETH_USDT"),
            _idle_then_timeout,
            _book_ticker_frame(
                channel=SPOT_BOOK_TICKER_CHANNEL,
                symbol="ETH_USDT",
                bid="2500.10",
                ask="2500.15",
            ),
        ]
    )
    conns = [ws1, ws2]
    idx = 0

    @asynccontextmanager
    async def _connect(url: str) -> AsyncIterator[GateWsConnection]:
        nonlocal idx
        urls.append(url)
        ws = conns[idx]
        idx += 1
        try:
            yield ws
        finally:
            await ws.close()

    async def _run() -> list[CryptoTick | GateMarketDataError]:
        disconnected = False

        async def _is_disc() -> bool:
            return disconnected

        out: list[CryptoTick | GateMarketDataError] = []
        async for item in stream_gate_ws_ticks(
            "ETHUSDT_SPOT",
            category="spot",
            ws_url="wss://custom.example/ws",
            ping_interval_seconds=20.0,
            recv_timeout_seconds=0.02,
            reconnect_backoff_seconds=0.0,
            connect_fn=_connect,
            is_disconnected=_is_disc,
            monotonic_clock=lambda: clock_now[0],
            now_clock=lambda: NOW,
        ):
            out.append(item)
            if len(out) == 2:
                disconnected = True
        return out

    items = asyncio.run(_run())
    assert urls == ["wss://custom.example/ws", "wss://custom.example/ws"]
    assert len(items) == 2
    assert isinstance(items[0], GateMarketDataError)
    assert "temporary error" in str(items[0])
    assert isinstance(items[1], CryptoTick)
    assert items[1].bid == Decimal("2500.10")
    assert ws2.sent == [
        {
            "time": int(NOW.timestamp()),
            "channel": SPOT_BOOK_TICKER_CHANNEL,
            "event": "subscribe",
            "payload": ["ETH_USDT"],
        },
        {
            "time": int(NOW.timestamp()),
            "channel": SPOT_PING_CHANNEL,
        },
    ]


def test_parse_gate_ws_book_ticker_rejects_non_dict_result_and_bad_timestamps() -> None:
    bad_results: tuple[Any, ...] = (None, [], "not-a-dict")
    for bad_result in bad_results:
        with pytest.raises(GateMarketDataError):
            parse_gate_ws_book_ticker(
                {
                    "channel": FUTURES_BOOK_TICKER_CHANNEL,
                    "event": "update",
                    "result": bad_result,
                },
                expected_channel=FUTURES_BOOK_TICKER_CHANNEL,
                expected_symbol="BTC_USDT",
                now=NOW,
            )

    for bad_t in (10**20, 1234.5, True, "not-an-int"):
        with pytest.raises(GateMarketDataError):
            parse_gate_ws_book_ticker(
                {
                    "channel": FUTURES_BOOK_TICKER_CHANNEL,
                    "event": "update",
                    "result": {
                        "t": bad_t,
                        "s": "BTC_USDT",
                        "b": "48886.3",
                        "a": "48886.4",
                    },
                },
                expected_channel=FUTURES_BOOK_TICKER_CHANNEL,
                expected_symbol="BTC_USDT",
                now=NOW,
            )


def test_stream_gate_ws_ticks_validates_positive_timeouts() -> None:
    async def _bad_recv() -> None:
        async for _ in stream_gate_ws_ticks("BTCUSDT", recv_timeout_seconds=0.0):
            pass

    async def _bad_open() -> None:
        async for _ in stream_gate_ws_ticks("BTCUSDT", open_timeout_seconds=-1.0):
            pass

    with pytest.raises(ValueError, match="recv_timeout_seconds"):
        asyncio.run(_bad_recv())
    with pytest.raises(ValueError, match="open_timeout_seconds"):
        asyncio.run(_bad_open())


def test_stream_gate_ws_ticks_reversion_and_pong_flush() -> None:
    clock_now = [0.0]

    def _frame_at(t_mono: float, frame: str) -> Any:
        async def _emit() -> str:
            clock_now[0] = t_mono
            return frame

        return _emit

    async def _advance_and_timeout() -> str:
        clock_now[0] = 0.25
        await asyncio.sleep(5.0)
        raise AssertionError("should have timed out")

    # 1. A -> B -> A within throttle window clears pending B; quiet timeout yields nothing stale.
    ws_revert = _ScriptedWs(
        [
            _frame_at(0.00, _book_ticker_frame(bid="100.0", ask="100.1")),  # emit A
            _frame_at(0.05, _book_ticker_frame(bid="101.0", ask="101.1")),  # pending B
            _frame_at(0.08, _book_ticker_frame(bid="100.0", ask="100.1")),  # revert A -> clears B
            _advance_and_timeout,
            _frame_at(0.30, _book_ticker_frame(bid="102.0", ask="102.1")),  # emit C
        ]
    )

    @asynccontextmanager
    async def _connect_revert(url: str) -> AsyncIterator[GateWsConnection]:
        del url
        yield ws_revert

    async def _run_revert() -> list[CryptoTick | GateMarketDataError]:
        disconnected = False

        async def _is_disc() -> bool:
            return disconnected

        out: list[CryptoTick | GateMarketDataError] = []
        async for item in stream_gate_ws_ticks(
            "BTCUSDT",
            min_emit_interval_seconds=0.15,
            recv_timeout_seconds=0.02,
            ping_interval_seconds=0.0,
            connect_fn=_connect_revert,
            is_disconnected=_is_disc,
            monotonic_clock=lambda: clock_now[0],
            now_clock=lambda: NOW,
        ):
            out.append(item)
            if len(out) == 2:
                disconnected = True
        return out

    reverted = asyncio.run(_run_revert())
    assert [t.bid for t in reverted if isinstance(t, CryptoTick)] == [
        Decimal("100.0"),
        Decimal("102.0"),
    ]

    # 2. Pending tick flushes at top of loop after a pong frame once throttle window elapses.
    clock_now[0] = 0.0
    pong_frame = json.dumps({"channel": "futures.pong", "event": "pong"})
    ws_pong = _ScriptedWs(
        [
            _frame_at(0.00, _book_ticker_frame(bid="200.0", ask="200.1")),  # emit A
            _frame_at(0.05, _book_ticker_frame(bid="201.0", ask="201.1")),  # pending B
            _frame_at(0.20, pong_frame),  # window elapsed -> next loop iteration flushes B
        ]
    )

    @asynccontextmanager
    async def _connect_pong(url: str) -> AsyncIterator[GateWsConnection]:
        del url
        yield ws_pong

    async def _run_pong() -> list[CryptoTick | GateMarketDataError]:
        disconnected = False

        async def _is_disc() -> bool:
            return disconnected

        out: list[CryptoTick | GateMarketDataError] = []
        async for item in stream_gate_ws_ticks(
            "BTCUSDT",
            min_emit_interval_seconds=0.15,
            recv_timeout_seconds=0.02,
            ping_interval_seconds=0.0,
            connect_fn=_connect_pong,
            is_disconnected=_is_disc,
            monotonic_clock=lambda: clock_now[0],
            now_clock=lambda: NOW,
        ):
            out.append(item)
            if len(out) == 2:
                disconnected = True
        return out

    pong_items = asyncio.run(_run_pong())
    assert [t.bid for t in pong_items if isinstance(t, CryptoTick)] == [
        Decimal("200.0"),
        Decimal("201.0"),
    ]


def test_stream_gate_ws_ticks_backoff_progression_cap_reset_and_mid_backoff_disconnect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    disconnected = False
    disconnect_on_sleep_count: int | None = None

    async def _fake_sleep(delay: float) -> None:
        nonlocal disconnected
        sleeps.append(delay)
        if disconnect_on_sleep_count is not None and len(sleeps) >= disconnect_on_sleep_count:
            disconnected = True

    monkeypatch.setattr("desk.market_data.infrastructure.gateio_ws.asyncio.sleep", _fake_sleep)

    # Fail twice (backoff 0.4 -> 0.8), succeed with a tick (resets to 0.4), fail again (0.4),
    # then disconnect mid-backoff on the next failure.
    attempt = 0

    @asynccontextmanager
    async def _connect(url: str) -> AsyncIterator[GateWsConnection]:
        nonlocal attempt, disconnect_on_sleep_count
        del url
        attempt += 1
        if attempt in (1, 2):
            raise ConnectionError(f"outage-{attempt}")
        if attempt == 3:
            yield _ScriptedWs(
                [
                    _book_ticker_frame(bid="49000.0", ask="49000.1"),
                    ConnectionError("drop-after-tick"),
                ]
            )
            return
        disconnect_on_sleep_count = len(sleeps) + 1
        raise ConnectionError("outage-final")

    async def _is_disc() -> bool:
        return disconnected

    async def _run() -> list[CryptoTick | GateMarketDataError]:
        return [
            item
            async for item in stream_gate_ws_ticks(
                "BTCUSDT",
                min_emit_interval_seconds=0.0,
                ping_interval_seconds=0.0,
                reconnect_backoff_seconds=0.4,
                max_backoff_seconds=0.6,
                connect_fn=_connect,
                is_disconnected=_is_disc,
                now_clock=lambda: NOW,
            )
        ]

    items = asyncio.run(_run())
    # attempt 1 err (0.4 = 0.25+0.15), attempt 2 err (capped 0.6 = 0.25+0.25+0.10),
    # attempt 3 tick (resets backoff to 0.4) + err (0.4 = 0.25+0.15),
    # attempt 4 err (disconnects after first 0.25s chunk).
    assert len(items) == 5
    assert isinstance(items[0], GateMarketDataError)
    assert isinstance(items[1], GateMarketDataError)
    assert isinstance(items[2], CryptoTick)
    assert isinstance(items[3], GateMarketDataError)
    assert isinstance(items[4], GateMarketDataError)
    assert sleeps == pytest.approx([0.25, 0.15, 0.25, 0.25, 0.10, 0.25, 0.15, 0.25])


def test_stream_gate_ws_ticks_cancels_cleanly_and_skips_ping_after_disconnect() -> None:
    # 1. Task cancellation mid-recv propagates CancelledError and closes WebSocket.
    started = asyncio.Event()

    async def _block_forever() -> str:
        started.set()
        await asyncio.sleep(60.0)
        return ""

    ws_cancel = _ScriptedWs([_block_forever])

    @asynccontextmanager
    async def _connect_cancel(url: str) -> AsyncIterator[GateWsConnection]:
        del url
        try:
            yield ws_cancel
        finally:
            await ws_cancel.close()

    async def _run_cancel() -> None:
        async def _consume() -> None:
            async for _ in stream_gate_ws_ticks(
                "BTCUSDT",
                recv_timeout_seconds=10.0,
                connect_fn=_connect_cancel,
                now_clock=lambda: NOW,
            ):
                pass

        task = asyncio.create_task(_consume())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_run_cancel())
    assert ws_cancel.closed is True

    # 2. Disconnect after timeout does NOT flush pending tick or send ping.
    clock_now = [0.0]
    disconnected = False

    async def _timeout_and_disconnect() -> str:
        nonlocal disconnected
        clock_now[0] = 30.0
        disconnected = True
        await asyncio.sleep(5.0)
        raise AssertionError("should have timed out")

    async def _emit_at(t_mono: float, frame: str) -> str:
        clock_now[0] = t_mono
        return frame

    ws_disc = _ScriptedWs(
        [
            lambda: _emit_at(0.0, _book_ticker_frame(bid="300.0", ask="300.1")),
            lambda: _emit_at(0.05, _book_ticker_frame(bid="301.0", ask="301.1")),
            _timeout_and_disconnect,
        ]
    )

    @asynccontextmanager
    async def _connect_disc(url: str) -> AsyncIterator[GateWsConnection]:
        del url
        try:
            yield ws_disc
        finally:
            await ws_disc.close()

    async def _is_disc() -> bool:
        return disconnected

    async def _run_disc() -> list[CryptoTick | GateMarketDataError]:
        return [
            item
            async for item in stream_gate_ws_ticks(
                "BTCUSDT",
                min_emit_interval_seconds=0.15,
                ping_interval_seconds=20.0,
                recv_timeout_seconds=0.02,
                connect_fn=_connect_disc,
                is_disconnected=_is_disc,
                monotonic_clock=lambda: clock_now[0],
                now_clock=lambda: NOW,
            )
        ]

    disc_items = asyncio.run(_run_disc())
    assert [t.bid for t in disc_items if isinstance(t, CryptoTick)] == [Decimal("300.0")]
    # Only the initial subscribe frame was sent — NO ping fired after disconnect!
    assert len(ws_disc.sent) == 1
    assert ws_disc.closed is True
