from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pandas as pd
import pytest

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.bars import BAR_COLUMNS, validate_bars
from desk.market_data.infrastructure.gateio_public import (
    MAINNET_BASE_URL,
    TESTNET_BASE_URL,
    GateMarketDataError,
    GatePublicMarketData,
    parse_gate_funding_history,
    parse_gate_futures_candlesticks,
    parse_gate_spot_candlesticks,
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
    assert TESTNET_BASE_URL == "https://fx-api-testnet.gateio.ws/api/v4"


def test_to_gate_symbol_maps_known_crypto_and_rejects_unknown() -> None:
    assert to_gate_symbol("BTCUSDT") == "BTC_USDT"
    assert to_gate_symbol("BTCUSDT_SPOT") == "BTC_USDT"
    assert to_gate_symbol("ETHUSDT") == "ETH_USDT"
    assert to_gate_symbol("ETHUSDT_SPOT") == "ETH_USDT"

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
