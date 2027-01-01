import asyncio
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import httpx
import pandas as pd
import pytest

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.bars import BAR_COLUMNS, validate_bars
from desk.market_data.infrastructure.gateio_public import (
    MAINNET_BASE_URL,
    TESTNET_BASE_URL,
    CryptoTick,
    GateMarketDataError,
    GatePublicMarketData,
    OpenInterestPoint,
    SpotPairRules,
    parse_gate_contract_stats,
    parse_gate_funding_history,
    parse_gate_futures_candlesticks,
    parse_gate_futures_contract,
    parse_gate_futures_ticker,
    parse_gate_spot_candlesticks,
    parse_gate_spot_pair_rules,
    parse_gate_spot_ticker,
    stream_gate_ticks,
    to_gate_symbol,
)

# 2026-01-01T00:00:00Z = 1767225600 s
# 2026-01-01T04:00:00Z = 1767240000 s
# 2026-01-01T08:00:00Z = 1767254400 s
_T0 = 1767225600
_T1 = 1767240000
_T2 = 1767254400


# ---------------------------------------------------------------------------
# 1. Symbol mapping & URLs
# ---------------------------------------------------------------------------


def test_base_urls() -> None:
    assert MAINNET_BASE_URL == "https://api.gateio.ws/api/v4"
    assert TESTNET_BASE_URL == "https://api-testnet.gateapi.io/api/v4"


def test_to_gate_symbol_maps_known_crypto_and_rejects_unknown() -> None:
    assert to_gate_symbol("BTCUSDT") == "BTC_USDT"
    assert to_gate_symbol("BTCUSDT_SPOT") == "BTC_USDT"
    assert to_gate_symbol("ETHUSDT") == "ETH_USDT"
    assert to_gate_symbol("ETHUSDT_SPOT") == "ETH_USDT"
    assert to_gate_symbol("SOLUSDT") == "SOL_USDT"
    assert to_gate_symbol("SOLUSDT_SPOT") == "SOL_USDT"

    for bad in ("EURUSD", "", "DOGEUSDT", "BTC_USDT"):
        with pytest.raises(GateMarketDataError, match="unknown crypto symbol"):
            to_gate_symbol(bad)


# ---------------------------------------------------------------------------
# 2. Futures candlestick parser
# ---------------------------------------------------------------------------


def test_parse_gate_futures_candlesticks_sorts_ascending_and_validates() -> None:
    payload = [
        {"t": _T2, "v": 310, "c": "95500.0", "h": "95600.0", "l": "95100.0", "o": "95200.0"},
        {"t": _T0, "v": 150, "c": "95000.0", "h": "95100.0", "l": "94700.0", "o": "94800.0"},
        {"t": _T1, "v": 205, "c": "95200.0", "h": "95300.0", "l": "94900.0", "o": "95000.0"},
    ]
    df = parse_gate_futures_candlesticks(payload)
    assert tuple(df.columns) == BAR_COLUMNS
    assert isinstance(df.index, pd.DatetimeIndex)
    assert df.index.name == "time"
    assert str(df.index.tz) == "UTC"
    assert list(df.index) == [
        pd.Timestamp("2026-01-01T00:00:00Z"),
        pd.Timestamp("2026-01-01T04:00:00Z"),
        pd.Timestamp("2026-01-01T08:00:00Z"),
    ]
    assert df.iloc[0]["bid_open"] == 94800.0
    assert df.iloc[0]["ask_close"] == 95000.0
    assert df.iloc[2]["volume"] == 310.0
    validate_bars(df)


def test_parse_gate_futures_candlesticks_empty_returns_empty_bars() -> None:
    df = parse_gate_futures_candlesticks([])
    assert df.empty
    assert tuple(df.columns) == BAR_COLUMNS
    assert df.index.name == "time"


def test_parse_gate_futures_candlesticks_fails_closed() -> None:
    with pytest.raises(GateMarketDataError, match="list"):
        parse_gate_futures_candlesticks({"label": "INVALID_PARAM"})

    with pytest.raises(GateMarketDataError):
        parse_gate_futures_candlesticks(["not-a-dict"])

    with pytest.raises(GateMarketDataError):
        parse_gate_futures_candlesticks([{"t": _T0, "o": "100"}])  # missing h/l/c/v

    with pytest.raises(GateMarketDataError):
        parse_gate_futures_candlesticks(
            [{"t": _T0, "v": 10, "o": "NaN", "h": "101", "l": "99", "c": "100"}]
        )

    # Invalid OHLCV (high < low)
    with pytest.raises(GateMarketDataError, match="invalid bars"):
        parse_gate_futures_candlesticks(
            [{"t": _T0, "v": 10, "o": "100", "h": "98", "l": "101", "c": "100"}]
        )


# ---------------------------------------------------------------------------
# 3. Spot candlestick parser
# ---------------------------------------------------------------------------


def test_parse_gate_spot_candlesticks_parses_7_and_8_and_6_element_rows() -> None:
    # [timestamp_sec, quote_vol, close, high, low, open, base_vol, window_closed]
    payload = [
        [str(_T1), "19500000", "95200.0", "95300.0", "94900.0", "95000.0", "205.25", "true"],
        [str(_T0), "14200000", "95000.0", "95100.0", "94700.0", "94800.0", "150.0"],
    ]
    df = parse_gate_spot_candlesticks(payload)
    assert tuple(df.columns) == BAR_COLUMNS
    assert list(df.index) == [
        pd.Timestamp("2026-01-01T00:00:00Z"),
        pd.Timestamp("2026-01-01T04:00:00Z"),
    ]
    assert df.iloc[0]["bid_open"] == 94800.0
    assert df.iloc[0]["bid_high"] == 95100.0
    assert df.iloc[0]["bid_low"] == 94700.0
    assert df.iloc[0]["bid_close"] == 95000.0
    assert df.iloc[0]["volume"] == 150.0
    assert df.iloc[1]["volume"] == 205.25

    # 6-element row falls back to [1] quote_vol
    df6 = parse_gate_spot_candlesticks(
        [[str(_T0), "14200000", "95000.0", "95100.0", "94700.0", "94800.0"]]
    )
    assert df6.iloc[0]["volume"] == 14200000.0


def test_parse_gate_spot_candlesticks_fails_closed() -> None:
    with pytest.raises(GateMarketDataError, match="list"):
        parse_gate_spot_candlesticks({"error": "bad"})

    with pytest.raises(GateMarketDataError):
        parse_gate_spot_candlesticks([[str(_T0), "1", "2", "3", "4"]])  # too short

    with pytest.raises(GateMarketDataError):
        parse_gate_spot_candlesticks(
            [[str(_T0), "1", "100", "90", "110", "100", "5"]]  # high < low
        )


# ---------------------------------------------------------------------------
# 4. Funding history parser
# ---------------------------------------------------------------------------


def test_parse_gate_funding_history_sorts_ascending_utc() -> None:
    payload = [
        {"t": _T2, "r": "0.0001"},
        {"t": _T0, "r": "-0.00005"},
    ]
    rates = parse_gate_funding_history(payload, symbol="BTCUSDT")
    assert len(rates) == 2
    assert rates[0].symbol == "BTCUSDT"
    assert rates[0].funding_time == datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    assert rates[0].rate == Decimal("-0.00005")
    assert rates[1].funding_time == datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
    assert rates[1].rate == Decimal("0.0001")


def test_parse_gate_funding_history_fails_closed() -> None:
    with pytest.raises(GateMarketDataError, match="list"):
        parse_gate_funding_history({"label": "ERR"}, symbol="BTCUSDT")

    with pytest.raises(GateMarketDataError):
        parse_gate_funding_history([{"t": _T0}], symbol="BTCUSDT")  # missing r

    with pytest.raises(GateMarketDataError):
        parse_gate_funding_history([{"t": _T0, "r": "NaN"}], symbol="BTCUSDT")

    with pytest.raises(GateMarketDataError, match="duplicate"):
        parse_gate_funding_history(
            [{"t": _T0, "r": "0.0001"}, {"t": _T0, "r": "0.0002"}],
            symbol="BTCUSDT",
        )


# ---------------------------------------------------------------------------
# 5. Client fetch_klines & fetch_funding_history
# ---------------------------------------------------------------------------


def test_client_fetch_klines_linear_and_spot_endpoints_and_params() -> None:
    calls: list[tuple[str, dict[str, str | int]]] = []

    def fake_get(url: str, params: dict[str, str | int]) -> Any:
        calls.append((url, dict(params)))
        if "/futures/" in url:
            return [{"t": _T0, "v": 100, "c": "95000", "h": "95100", "l": "94900", "o": "94950"}]
        return [[str(_T0), "1000", "95000", "95100", "94900", "94950", "10"]]

    client = GatePublicMarketData(testnet=True, http_get=fake_get)
    assert client.base_url == TESTNET_BASE_URL

    start = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    end = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)

    df_lin = client.fetch_klines("BTCUSDT", Timeframe.H4, start=start, end=end, category="linear")
    assert len(df_lin) == 1
    assert calls[0][0] == f"{TESTNET_BASE_URL}/futures/usdt/candlesticks"
    assert calls[0][1]["contract"] == "BTC_USDT"
    assert calls[0][1]["interval"] == "4h"
    assert calls[0][1]["from"] == _T0
    assert calls[0][1]["to"] == _T2

    df_spot = client.fetch_klines("ETHUSDT_SPOT", Timeframe.M15, limit=50, category="spot")
    assert len(df_spot) == 1
    assert calls[1][0] == f"{TESTNET_BASE_URL}/spot/candlesticks"
    assert calls[1][1]["currency_pair"] == "ETH_USDT"
    assert calls[1][1]["interval"] == "15m"
    assert calls[1][1]["limit"] == 50


def test_client_rejects_naive_datetimes_and_inverted_bounds() -> None:
    client = GatePublicMarketData(http_get=lambda u, p: [])
    naive = datetime(2026, 1, 1, 0, 0)  # noqa: DTZ001
    aware = datetime(2026, 1, 1, 4, 0, tzinfo=UTC)

    with pytest.raises(ValueError, match="timezone-aware"):
        client.fetch_klines("BTCUSDT", Timeframe.H1, start=naive)
    with pytest.raises(ValueError, match="timezone-aware"):
        client.fetch_funding_history("BTCUSDT", end=naive)
    with pytest.raises(ValueError, match="earlier than end"):
        client.fetch_klines("BTCUSDT", Timeframe.H1, start=aware, end=aware)

    # Non-UTC aware offset converts to UTC properly
    plus2 = timezone(timedelta(hours=2))
    calls: list[dict[str, str | int]] = []

    def capture(url: str, params: dict[str, str | int]) -> Any:
        del url
        calls.append(dict(params))
        return []

    c2 = GatePublicMarketData(http_get=capture)
    c2.fetch_funding_history(
        "BTCUSDT",
        start=datetime(2026, 1, 1, 2, 0, tzinfo=plus2),
        end=datetime(2026, 1, 1, 10, 0, tzinfo=plus2),
    )
    assert calls[0]["from"] == _T0
    assert calls[0]["to"] == _T2


# ---------------------------------------------------------------------------
# 6. Range pagination (klines & funding) with guards
# ---------------------------------------------------------------------------


def test_fetch_klines_range_paginates_deduplicates_and_filters_half_open() -> None:
    # 3 bars at T0, T1, T2; end=T2 so T2 must be excluded by [start, end)
    pages = [
        [
            {"t": _T1, "v": 20, "o": "100", "h": "102", "l": "99", "c": "101"},
            {"t": _T2, "v": 30, "o": "101", "h": "103", "l": "100", "c": "102"},
        ],
        [
            {"t": _T0, "v": 10, "o": "99", "h": "101", "l": "98", "c": "100"},
            {"t": _T1, "v": 20, "o": "100", "h": "102", "l": "99", "c": "101"},
        ],
    ]
    idx = 0

    def fake_get(url: str, params: dict[str, str | int]) -> Any:
        nonlocal idx
        del url, params
        out = pages[idx]
        idx += 1
        return out

    client = GatePublicMarketData(http_get=fake_get)
    df = client.fetch_klines_range(
        "BTCUSDT",
        Timeframe.H4,
        start=datetime(2026, 1, 1, 0, 0, tzinfo=UTC),
        end=datetime(2026, 1, 1, 8, 0, tzinfo=UTC),
    )
    assert list(df.index) == [
        pd.Timestamp("2026-01-01T00:00:00Z"),
        pd.Timestamp("2026-01-01T04:00:00Z"),
    ]
    validate_bars(df)


def test_fetch_klines_range_guards_no_progress_and_max_pages() -> None:
    stuck_row = [{"t": _T1, "v": 20, "o": "100", "h": "102", "l": "99", "c": "101"}]
    client_stuck = GatePublicMarketData(http_get=lambda u, p: stuck_row)
    with pytest.raises(GateMarketDataError, match="no backward progress"):
        client_stuck.fetch_klines_range(
            "BTCUSDT",
            Timeframe.H4,
            start=datetime(2026, 1, 1, 0, 0, tzinfo=UTC),
            end=datetime(2026, 1, 1, 8, 0, tzinfo=UTC),
        )

    # max_pages exceeded
    with pytest.raises(GateMarketDataError, match="max_pages"):
        client_stuck.fetch_klines_range(
            "BTCUSDT",
            Timeframe.H4,
            start=datetime(2026, 1, 1, 0, 0, tzinfo=UTC),
            end=datetime(2026, 1, 1, 8, 0, tzinfo=UTC),
            max_pages=1,
        )


def test_fetch_funding_range_paginates_filters_and_guards() -> None:
    pages = [
        [{"t": _T2, "r": "0.0003"}, {"t": _T1, "r": "0.0002"}],
        [{"t": _T0, "r": "0.0001"}],
    ]
    idx = 0

    def fake_get(url: str, params: dict[str, str | int]) -> Any:
        nonlocal idx
        del url, params
        out = pages[idx]
        idx += 1
        return out

    client = GatePublicMarketData(http_get=fake_get)
    rates = client.fetch_funding_range(
        "BTCUSDT",
        start=datetime(2026, 1, 1, 0, 0, tzinfo=UTC),
        end=datetime(2026, 1, 1, 8, 0, tzinfo=UTC),
    )
    assert [r.funding_time for r in rates] == [
        datetime(2026, 1, 1, 0, 0, tzinfo=UTC),
        datetime(2026, 1, 1, 4, 0, tzinfo=UTC),
    ]

    # No-progress guard
    stuck = GatePublicMarketData(http_get=lambda u, p: [{"t": _T1, "r": "0.0001"}])
    with pytest.raises(GateMarketDataError, match="no backward progress"):
        stuck.fetch_funding_range(
            "BTCUSDT",
            start=datetime(2026, 1, 1, 0, 0, tzinfo=UTC),
            end=datetime(2026, 1, 1, 8, 0, tzinfo=UTC),
        )


# ---------------------------------------------------------------------------
# 7. Real-time ticker parsers & fetch_ticker
# ---------------------------------------------------------------------------


def test_parse_gate_futures_ticker_valid_cur_time_fallback_and_blank_bid_ask() -> None:
    now = datetime(2026, 1, 1, 0, 0, 5, tzinfo=UTC)

    # With integer cur_time in epoch milliseconds
    payload = [
        {
            "contract": "BTC_USDT",
            "last": "95123.45",
            "highest_bid": "95123.40",
            "lowest_ask": "95123.50",
            "cur_time": _T0 * 1000 + 500,
        }
    ]
    tick = parse_gate_futures_ticker(payload, now=now)
    assert tick == CryptoTick(
        time=datetime(2026, 1, 1, 0, 0, 0, 500_000, tzinfo=UTC),
        last=Decimal("95123.45"),
        bid=Decimal("95123.40"),
        ask=Decimal("95123.50"),
    )
    with pytest.raises(FrozenInstanceError):
        tick.last = Decimal("1")  # type: ignore[misc]

    # String cur_time also supported
    tick_str_ts = parse_gate_futures_ticker(
        [{"last": "95000", "cur_time": str(_T0 * 1000)}],
        now=now,
    )
    assert tick_str_ts.time == datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)
    assert tick_str_ts.bid is None
    assert tick_str_ts.ask is None

    # Missing cur_time falls back to now (normalized to UTC); blank bid/ask -> None
    plus2 = timezone(timedelta(hours=2))
    now_plus2 = datetime(2026, 1, 1, 2, 0, 5, tzinfo=plus2)
    tick_fallback = parse_gate_futures_ticker(
        [{"last": "95200.1", "highest_bid": "", "lowest_ask": "   "}],
        now=now_plus2,
    )
    assert tick_fallback == CryptoTick(
        time=datetime(2026, 1, 1, 0, 0, 5, tzinfo=UTC),
        last=Decimal("95200.1"),
        bid=None,
        ask=None,
    )


def test_parse_gate_futures_ticker_fails_closed() -> None:
    now = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)

    bad_payloads: tuple[Any, ...] = (
        {"last": "95000"},
        None,
        "bad",
        [],
        ["not-a-dict"],
        [{}],
        [{"last": None}],
        [{"last": ""}],
        [{"last": "not-a-number"}],
        [{"last": True}],
        [{"last": False}],
        [{"last": "0"}],
        [{"last": "-10.5"}],
        [{"last": "NaN"}],
        [{"last": "Infinity"}],
        [{"last": "95000", "highest_bid": True}],
        [{"last": "95000", "highest_bid": "-1"}],
        [{"last": "95000", "highest_bid": "0"}],
        [{"last": "95000", "highest_bid": "NaN"}],
        [{"last": "95000", "lowest_ask": "bad"}],
        [{"last": "95000", "cur_time": True}],
        [{"last": "95000", "cur_time": "bad-ts"}],
        [{"last": "95000", "cur_time": 10**20}],
    )
    for bad_payload in bad_payloads:
        with pytest.raises(GateMarketDataError):
            parse_gate_futures_ticker(bad_payload, now=now)

    naive = datetime(2026, 1, 1, 0, 0)  # noqa: DTZ001
    with pytest.raises(ValueError, match="timezone-aware"):
        parse_gate_futures_ticker([{"last": "95000"}], now=naive)


def test_parse_gate_spot_ticker_valid_and_blank_bid_ask() -> None:
    plus2 = timezone(timedelta(hours=2))
    now_plus2 = datetime(2026, 1, 1, 2, 0, 10, tzinfo=plus2)
    expected_utc = datetime(2026, 1, 1, 0, 0, 10, tzinfo=UTC)

    tick = parse_gate_spot_ticker(
        [
            {
                "currency_pair": "ETH_USDT",
                "last": "2500.75",
                "highest_bid": "2500.70",
                "lowest_ask": "2500.80",
            }
        ],
        now=now_plus2,
    )
    assert tick == CryptoTick(
        time=expected_utc,
        last=Decimal("2500.75"),
        bid=Decimal("2500.70"),
        ask=Decimal("2500.80"),
    )

    tick_blank = parse_gate_spot_ticker(
        [{"currency_pair": "ETH_USDT", "last": "2500.75", "highest_bid": "", "lowest_ask": None}],
        now=expected_utc,
    )
    assert tick_blank == CryptoTick(
        time=expected_utc,
        last=Decimal("2500.75"),
        bid=None,
        ask=None,
    )


def test_parse_gate_spot_ticker_fails_closed() -> None:
    now = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)

    bad_payloads: tuple[Any, ...] = (
        {"last": "2500"},
        [],
        [123],
        [{}],
        [{"last": ""}],
        [{"last": True}],
        [{"last": "0"}],
        [{"last": "-5"}],
        [{"last": "NaN"}],
        [{"last": "2500", "highest_bid": "0"}],
        [{"last": "2500", "lowest_ask": False}],
        [{"last": "2500", "lowest_ask": "Infinity"}],
    )
    for bad_payload in bad_payloads:
        with pytest.raises(GateMarketDataError):
            parse_gate_spot_ticker(bad_payload, now=now)

    naive = datetime(2026, 1, 1, 0, 0)  # noqa: DTZ001
    with pytest.raises(ValueError, match="timezone-aware"):
        parse_gate_spot_ticker([{"last": "2500"}], now=naive)


def test_client_fetch_ticker_linear_and_spot_endpoints_and_params() -> None:
    calls: list[tuple[str, dict[str, str | int]]] = []

    def fake_get(url: str, params: dict[str, str | int]) -> Any:
        calls.append((url, dict(params)))
        if "/futures/" in url:
            return [
                {
                    "contract": "BTC_USDT",
                    "last": "95000.25",
                    "highest_bid": "95000.20",
                    "lowest_ask": "95000.30",
                    "cur_time": _T0 * 1000,
                }
            ]
        return [
            {
                "currency_pair": "ETH_USDT",
                "last": "2500.50",
                "highest_bid": "2500.40",
                "lowest_ask": "2500.60",
            }
        ]

    client = GatePublicMarketData(testnet=True, http_get=fake_get)
    now = datetime(2026, 1, 1, 0, 1, 0, tzinfo=UTC)

    perp_tick = client.fetch_ticker("BTCUSDT", category="linear", now=now)
    assert calls[0] == (f"{TESTNET_BASE_URL}/futures/usdt/tickers", {"contract": "BTC_USDT"})
    assert perp_tick == CryptoTick(
        time=datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC),
        last=Decimal("95000.25"),
        bid=Decimal("95000.20"),
        ask=Decimal("95000.30"),
    )

    spot_tick = client.fetch_ticker("ETHUSDT_SPOT", category="spot", now=now)
    assert calls[1] == (f"{TESTNET_BASE_URL}/spot/tickers", {"currency_pair": "ETH_USDT"})
    assert spot_tick == CryptoTick(
        time=now,
        last=Decimal("2500.50"),
        bid=Decimal("2500.40"),
        ask=Decimal("2500.60"),
    )

    with pytest.raises(GateMarketDataError, match="unknown crypto symbol"):
        client.fetch_ticker("EURUSD")


# ---------------------------------------------------------------------------
# 8. Async streaming helper (stream_gate_ticks)
# ---------------------------------------------------------------------------


def test_stream_gate_ticks_yields_ticks_recovers_from_503_and_stops_on_disconnect() -> None:
    requests_seen: list[httpx.URL] = []
    disconnected = False

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request.url)
        n = len(requests_seen)
        if n == 1:
            return httpx.Response(
                200,
                json=[
                    {
                        "contract": "BTC_USDT",
                        "last": "95000.50",
                        "highest_bid": "95000.40",
                        "lowest_ask": "95000.60",
                        "cur_time": _T0 * 1000,
                    }
                ],
            )
        if n == 2:
            return httpx.Response(503, text="Service Unavailable")
        return httpx.Response(
            200,
            json=[
                {
                    "contract": "BTC_USDT",
                    "last": "95010.25",
                    "highest_bid": "95010.10",
                    "lowest_ask": "95010.30",
                    "cur_time": (_T0 + 1) * 1000,
                }
            ],
        )

    async def _is_disconnected() -> bool:
        return disconnected

    async def _run() -> list[CryptoTick | GateMarketDataError]:
        nonlocal disconnected
        items: list[CryptoTick | GateMarketDataError] = []
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as http_client:
            async for item in stream_gate_ticks(
                "BTCUSDT",
                category="linear",
                interval_seconds=0.0,
                is_disconnected=_is_disconnected,
                http_client=http_client,
            ):
                items.append(item)
                if len(items) == 3:
                    disconnected = True
        return items

    items = asyncio.run(_run())
    assert len(items) == 3
    assert len(requests_seen) == 3
    assert str(requests_seen[0]) == f"{MAINNET_BASE_URL}/futures/usdt/tickers?contract=BTC_USDT"

    assert isinstance(items[0], CryptoTick)
    assert items[0].last == Decimal("95000.50")
    assert items[0].bid == Decimal("95000.40")
    assert items[0].ask == Decimal("95000.60")
    assert items[0].time == datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)

    assert isinstance(items[1], GateMarketDataError)
    assert "503" in str(items[1])

    assert isinstance(items[2], CryptoTick)
    assert items[2].last == Decimal("95010.25")
    assert items[2].time == datetime(2026, 1, 1, 0, 0, 1, tzinfo=UTC)


def test_stream_gate_ticks_spot_and_immediate_disconnect() -> None:
    requests_seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(request.url)
        return httpx.Response(
            200,
            json=[
                {
                    "currency_pair": "ETH_USDT",
                    "last": "2500.12",
                    "highest_bid": "2500.10",
                    "lowest_ask": "2500.15",
                }
            ],
        )

    async def _run_spot() -> list[CryptoTick | GateMarketDataError]:
        disconnected = False

        async def _is_disconnected() -> bool:
            return disconnected

        items: list[CryptoTick | GateMarketDataError] = []
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as http_client:
            async for item in stream_gate_ticks(
                "ETHUSDT_SPOT",
                category="spot",
                interval_seconds=0.0,
                is_disconnected=_is_disconnected,
                http_client=http_client,
            ):
                items.append(item)
                disconnected = True
        return items

    items = asyncio.run(_run_spot())
    assert len(items) == 1
    assert isinstance(items[0], CryptoTick)
    assert items[0].last == Decimal("2500.12")
    assert items[0].time.tzinfo == UTC
    assert str(requests_seen[0]) == f"{MAINNET_BASE_URL}/spot/tickers?currency_pair=ETH_USDT"

    # Immediate disconnect yields nothing and makes zero HTTP calls
    requests_seen.clear()

    async def _already_disconnected() -> bool:
        return True

    async def _run_already_disconnected() -> list[CryptoTick | GateMarketDataError]:
        out: list[CryptoTick | GateMarketDataError] = []
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as http_client:
            async for item in stream_gate_ticks(
                "ETHUSDT_SPOT",
                category="spot",
                interval_seconds=0.0,
                is_disconnected=_already_disconnected,
                http_client=http_client,
            ):
                out.append(item)
        return out

    assert asyncio.run(_run_already_disconnected()) == []
    assert requests_seen == []


def test_stream_gate_ticks_closes_owned_async_client_on_aclose(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created_clients: list[httpx.AsyncClient] = []
    real_async_client = httpx.AsyncClient

    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(
            200,
            json=[
                {
                    "contract": "BTC_USDT",
                    "last": "95000.0",
                    "highest_bid": "94999.5",
                    "lowest_ask": "95000.5",
                    "cur_time": 1767225600000,
                }
            ],
        )

    def _patched_async_client(*, timeout: float = 5.0) -> httpx.AsyncClient:
        client = real_async_client(transport=httpx.MockTransport(handler), timeout=timeout)
        created_clients.append(client)
        return client

    monkeypatch.setattr(httpx, "AsyncClient", _patched_async_client)

    async def _run() -> CryptoTick | GateMarketDataError:
        gen = stream_gate_ticks("BTCUSDT", category="linear", interval_seconds=0.0)
        try:
            return await anext(gen)
        finally:
            await gen.aclose()

    first = asyncio.run(_run())
    assert isinstance(first, CryptoTick)
    assert len(created_clients) == 1
    assert created_clients[0].is_closed is True


# ---------------------------------------------------------------------------
# 9. Spot pair rules & open interest parsers / client methods
# ---------------------------------------------------------------------------


def test_parse_gate_spot_pair_rules_parses_live_gate_payload() -> None:
    payload = {
        "id": "BTC_USDT",
        "base": "BTC",
        "quote": "USDT",
        "fee": "0.2",
        "min_base_amount": "0.000001",
        "min_quote_amount": "3",
        "amount_precision": 6,
        "precision": 1,
        "trade_status": "tradable",
    }
    rules = parse_gate_spot_pair_rules(payload, symbol="BTCUSDT_SPOT")
    assert rules == SpotPairRules(
        symbol="BTCUSDT_SPOT",
        gate_pair="BTC_USDT",
        fee_rate=Decimal("0.002"),
        min_base_amount=Decimal("0.000001"),
        min_quote_amount=Decimal("3"),
        amount_precision=6,
        price_precision=1,
        tradable=True,
    )
    with pytest.raises(FrozenInstanceError):
        rules.fee_rate = Decimal("0")  # type: ignore[misc]

    untradable = parse_gate_spot_pair_rules(
        {**payload, "trade_status": "untradable", "fee": "0"},
        symbol="BTCUSDT_SPOT",
    )
    assert untradable.tradable is False
    assert untradable.fee_rate == Decimal("0")


def test_parse_gate_spot_pair_rules_fails_closed_on_malformed_payloads() -> None:
    valid = {
        "id": "SOL_USDT",
        "fee": "0.2",
        "min_base_amount": "0.001",
        "min_quote_amount": "3",
        "amount_precision": 3,
        "precision": 2,
        "trade_status": "tradable",
    }
    bad_payloads: tuple[Any, ...] = (
        [],
        None,
        {"label": "INVALID_CURRENCY_PAIR", "message": "not found"},
        {**valid, "id": ""},
        {**valid, "fee": "-0.1"},
        {**valid, "fee": "NaN"},
        {**valid, "fee": True},
        {**valid, "min_base_amount": "0"},
        {**valid, "min_quote_amount": "-3"},
        {**valid, "amount_precision": -1},
        {**valid, "amount_precision": True},
        {**valid, "precision": "bad"},
        {**valid, "trade_status": None},
        {k: v for k, v in valid.items() if k != "min_quote_amount"},
    )
    for bad in bad_payloads:
        with pytest.raises(GateMarketDataError):
            parse_gate_spot_pair_rules(bad, symbol="SOLUSDT_SPOT")


def test_client_fetch_spot_pair_rules_hits_spot_currency_pairs_endpoint() -> None:
    calls: list[tuple[str, dict[str, str | int]]] = []

    def fake_get(url: str, params: dict[str, str | int]) -> Any:
        calls.append((url, dict(params)))
        return {
            "id": "SOL_USDT",
            "fee": "0.2",
            "min_base_amount": "0.001",
            "min_quote_amount": "3",
            "amount_precision": 3,
            "precision": 2,
            "trade_status": "tradable",
        }

    client = GatePublicMarketData(http_get=fake_get)
    rules = client.fetch_spot_pair_rules("SOLUSDT_SPOT")
    assert calls == [(f"{MAINNET_BASE_URL}/spot/currency_pairs/SOL_USDT", {})]
    assert rules.symbol == "SOLUSDT_SPOT"
    assert rules.gate_pair == "SOL_USDT"
    assert rules.fee_rate == Decimal("0.002")
    assert rules.min_quote_amount == Decimal("3")
    assert rules.tradable is True


def test_parse_gate_contract_stats_sorts_ascending_and_parses_optional_fields() -> None:
    payload = [
        {
            "time": _T1,
            "open_interest": "125000",
            "open_interest_usd": "12000000.50",
            "lsr_taker": "1.15",
            "lsr_account": "1.42",
            "mark_price": "95200.25",
        },
        {
            "time": _T0,
            "open_interest": "120000",
            "open_interest_usd": "11400000.00",
            "lsr_taker": "",
            "lsr_account": None,
            "mark_price": None,
        },
    ]
    pts = parse_gate_contract_stats(payload, symbol="BTCUSDT")
    assert len(pts) == 2
    assert pts[0] == OpenInterestPoint(
        symbol="BTCUSDT",
        time=datetime(2026, 1, 1, 0, 0, tzinfo=UTC),
        open_interest=Decimal("120000"),
        open_interest_usd=Decimal("11400000.00"),
        lsr_taker=None,
        lsr_account=None,
        mark_price=None,
    )
    assert pts[1] == OpenInterestPoint(
        symbol="BTCUSDT",
        time=datetime(2026, 1, 1, 4, 0, tzinfo=UTC),
        open_interest=Decimal("125000"),
        open_interest_usd=Decimal("12000000.50"),
        lsr_taker=Decimal("1.15"),
        lsr_account=Decimal("1.42"),
        mark_price=Decimal("95200.25"),
    )
    assert parse_gate_contract_stats([], symbol="SOLUSDT") == ()


def test_parse_gate_contract_stats_fails_closed() -> None:
    bad_payloads: tuple[Any, ...] = (
        {"label": "ERR"},
        ["not-a-dict"],
        [{"time": _T0, "open_interest": "100"}],  # missing open_interest_usd
        [{"time": _T0, "open_interest": "-1", "open_interest_usd": "100"}],
        [{"time": _T0, "open_interest": "NaN", "open_interest_usd": "100"}],
        [{"time": _T0, "open_interest": True, "open_interest_usd": "100"}],
        [{"time": _T0, "open_interest": "100", "open_interest_usd": "100", "lsr_taker": "NaN"}],
        [{"time": _T0, "open_interest": "100", "open_interest_usd": "100", "mark_price": "0"}],
        [
            {"time": _T0, "open_interest": "100", "open_interest_usd": "100"},
            {"time": _T0, "open_interest": "101", "open_interest_usd": "101"},
        ],
    )
    for bad in bad_payloads:
        with pytest.raises(GateMarketDataError):
            parse_gate_contract_stats(bad, symbol="SOLUSDT")


def test_client_fetch_open_interest_hits_contract_stats_endpoint() -> None:
    calls: list[tuple[str, dict[str, str | int]]] = []

    def fake_get(url: str, params: dict[str, str | int]) -> Any:
        calls.append((url, dict(params)))
        return [
            {
                "time": _T0,
                "open_interest": "50000",
                "open_interest_usd": "7500000",
                "lsr_taker": "0.95",
                "lsr_account": "1.10",
                "mark_price": "150.25",
            }
        ]

    client = GatePublicMarketData(http_get=fake_get)
    pts = client.fetch_open_interest("SOLUSDT", interval="4h", limit=50)
    assert calls == [
        (
            f"{MAINNET_BASE_URL}/futures/usdt/contract_stats",
            {"contract": "SOL_USDT", "interval": "4h", "limit": 50},
        )
    ]
    assert len(pts) == 1
    assert pts[0].symbol == "SOLUSDT"
    assert pts[0].open_interest == Decimal("50000")
    assert pts[0].lsr_taker == Decimal("0.95")


_CONTRACT = {
    "name": "ETH_USDT",
    "quanto_multiplier": "0.01",
    "order_size_min": 1,
    "taker_fee_rate": "0.0005",
    "trade_status": "trading",
}


def test_parse_gate_futures_contract_reads_quanto_and_minimum_order() -> None:
    spec = parse_gate_futures_contract(_CONTRACT, symbol="ETHUSDT")
    assert spec.gate_contract == "ETH_USDT"
    assert spec.quanto_multiplier == Decimal("0.01")
    assert spec.order_size_min == 1
    assert spec.min_qty == Decimal("0.01")
    assert spec.taker_fee_rate == Decimal("0.0005")
    assert parse_gate_futures_contract(
        {**_CONTRACT, "order_size_min": "3", "taker_fee_rate": ""}, symbol="ETHUSDT"
    ).min_qty == Decimal("0.03")


def test_parse_gate_futures_contract_fails_closed_on_bad_payloads() -> None:
    bad: tuple[Any, ...] = (
        [],
        {"label": "CONTRACT_NOT_FOUND", "message": "no"},
        {**_CONTRACT, "quanto_multiplier": "0"},
        {**_CONTRACT, "quanto_multiplier": None},
        {**_CONTRACT, "order_size_min": 0},
        {**_CONTRACT, "order_size_min": "x"},
        {**_CONTRACT, "name": ""},
    )
    for payload in bad:
        with pytest.raises(GateMarketDataError):
            parse_gate_futures_contract(payload, symbol="ETHUSDT")


def test_client_fetches_the_futures_contract_spec_from_the_public_endpoint() -> None:
    seen: list[tuple[str, dict[str, Any]]] = []

    def fake_get(url: str, params: dict[str, Any]) -> Any:
        seen.append((url, params))
        return _CONTRACT

    client = GatePublicMarketData(testnet=True, http_get=fake_get)
    spec = client.fetch_futures_contract_spec("ETHUSDT")
    assert seen == [(f"{TESTNET_BASE_URL}/futures/usdt/contracts/ETH_USDT", {})]
    assert spec.min_qty == Decimal("0.01")
