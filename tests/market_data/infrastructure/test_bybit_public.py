from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, cast

import httpx
import pandas as pd
import pytest

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.bars import BAR_COLUMNS, validate_bars
from desk.market_data.infrastructure.bybit_public import (
    MAINNET_BASE_URL,
    TESTNET_BASE_URL,
    BybitMarketDataError,
    BybitPublicMarketData,
    parse_bybit_funding_history,
    parse_bybit_klines,
)

# 2026-01-01T00:00:00Z = 1767225600000 ms
# 2026-01-01T04:00:00Z = 1767240000000 ms
# 2026-01-01T08:00:00Z = 1767254400000 ms
_T0_MS = "1767225600000"
_T1_MS = "1767240000000"
_T2_MS = "1767254400000"


def _kline_payload(
    rows: list[list[str]], *, ret_code: int = 0, ret_msg: str = "OK"
) -> dict[str, Any]:
    return {
        "retCode": ret_code,
        "retMsg": ret_msg,
        "result": {
            "symbol": "BTCUSDT",
            "category": "linear",
            "list": rows,
        },
    }


def _funding_payload(
    rows: list[dict[str, Any]], *, ret_code: int = 0, ret_msg: str = "OK"
) -> dict[str, Any]:
    return {
        "retCode": ret_code,
        "retMsg": ret_msg,
        "result": {
            "category": "linear",
            "list": rows,
        },
    }


def test_parse_bybit_klines_reverses_order_and_validates_schema() -> None:
    # Bybit returns newest-first
    payload = _kline_payload(
        [
            [_T2_MS, "95200.0", "95600.0", "95100.0", "95500.0", "310.5", "29500000.0"],
            [_T1_MS, "95000.0", "95300.0", "94900.0", "95200.0", "205.25", "19500000.0"],
            [_T0_MS, "94800.0", "95100.0", "94700.0", "95000.0", "150.0", "14200000.0"],
        ]
    )

    df = parse_bybit_klines(payload)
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
    assert df.iloc[2]["volume"] == 310.5
    # Passes canonical validate_bars without error
    validate_bars(df)


def test_parse_bybit_klines_empty_list_returns_empty_bar_frame() -> None:
    df = parse_bybit_klines(_kline_payload([]))
    assert df.empty
    assert tuple(df.columns) == BAR_COLUMNS
    assert df.index.name == "time"


def test_parse_bybit_klines_rejects_nonzero_ret_code_and_malformed_payload() -> None:
    with pytest.raises(BybitMarketDataError, match="10001"):
        parse_bybit_klines(_kline_payload([], ret_code=10001, ret_msg="params error"))

    with pytest.raises(BybitMarketDataError):
        parse_bybit_klines({"retCode": 0, "result": "bad"})

    with pytest.raises(BybitMarketDataError):
        parse_bybit_klines(_kline_payload([["1767225600000", "100.0"]]))  # too few columns


def test_parse_bybit_funding_history_sorts_ascending_utc() -> None:
    payload = _funding_payload(
        [
            {"symbol": "BTCUSDT", "fundingRate": "0.0001", "fundingRateTimestamp": _T2_MS},
            {"symbol": "BTCUSDT", "fundingRate": "-0.00005", "fundingRateTimestamp": _T0_MS},
        ]
    )

    rates = parse_bybit_funding_history(payload, symbol="BTCUSDT")
    assert len(rates) == 2
    assert rates[0].symbol == "BTCUSDT"
    assert rates[0].funding_time == datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    assert rates[0].rate == Decimal("-0.00005")
    assert rates[1].funding_time == datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
    assert rates[1].rate == Decimal("0.0001")


def test_parse_bybit_funding_history_rejects_errors() -> None:
    with pytest.raises(BybitMarketDataError, match="10001"):
        parse_bybit_funding_history(
            _funding_payload([], ret_code=10001, ret_msg="invalid symbol"),
            symbol="BTCUSDT",
        )

    with pytest.raises(BybitMarketDataError):
        parse_bybit_funding_history(
            _funding_payload([{"symbol": "BTCUSDT", "fundingRate": "not-a-decimal"}]),
            symbol="BTCUSDT",
        )


def test_client_fetch_klines_and_funding_with_injected_http_get() -> None:
    calls: list[tuple[str, dict[str, str | int]]] = []

    def fake_get(url: str, params: dict[str, str | int]) -> dict[str, Any]:
        calls.append((url, params))
        if url.endswith("/v5/market/kline"):
            return _kline_payload(
                [[_T0_MS, "94800.0", "95100.0", "94700.0", "95000.0", "150.0", "14200000.0"]]
            )
        return _funding_payload(
            [{"symbol": "BTCUSDT", "fundingRate": "0.0001", "fundingRateTimestamp": _T0_MS}]
        )

    mainnet = BybitPublicMarketData(http_get=fake_get)
    bars = mainnet.fetch_klines("BTCUSDT", Timeframe.H4, limit=50, category="linear")
    assert len(bars) == 1
    assert calls[-1] == (
        f"{MAINNET_BASE_URL}/v5/market/kline",
        {"category": "linear", "symbol": "BTCUSDT", "interval": "240", "limit": 50},
    )

    testnet = BybitPublicMarketData(testnet=True, http_get=fake_get)
    funding = testnet.fetch_funding_history("BTCUSDT", limit=20)
    assert len(funding) == 1
    assert calls[-1] == (
        f"{TESTNET_BASE_URL}/v5/market/funding/history",
        {"category": "linear", "symbol": "BTCUSDT", "limit": 20},
    )


def test_parse_bybit_klines_sorts_non_monotonic_timestamps() -> None:
    payload = _kline_payload(
        [
            [_T1_MS, "95000.0", "95300.0", "94900.0", "95200.0", "205.25", "19500000.0"],
            [_T0_MS, "94800.0", "95100.0", "94700.0", "95000.0", "150.0", "14200000.0"],
            [_T2_MS, "95200.0", "95600.0", "95100.0", "95500.0", "310.5", "29500000.0"],
        ]
    )
    df = parse_bybit_klines(payload)
    assert list(df.index) == [
        pd.Timestamp("2026-01-01T00:00:00Z"),
        pd.Timestamp("2026-01-01T04:00:00Z"),
        pd.Timestamp("2026-01-01T08:00:00Z"),
    ]


def test_parse_bybit_klines_rejects_duplicate_timestamps() -> None:
    payload = _kline_payload(
        [
            [_T0_MS, "94800.0", "95100.0", "94700.0", "95000.0", "150.0", "14200000.0"],
            [_T0_MS, "94850.0", "95150.0", "94750.0", "95050.0", "160.0", "15200000.0"],
        ]
    )
    with pytest.raises(BybitMarketDataError, match="strictly increasing"):
        parse_bybit_klines(payload)


@pytest.mark.parametrize(
    "bad_row",
    [
        [],
        [_T0_MS, "100.0", "105.0", "95.0", "102.0"],  # only 5 fields, missing volume
        "1767225600000,100,105,95,102,10",  # string instead of list
        {"start": _T0_MS},  # dict instead of list
        ["not-a-ts", "100.0", "105.0", "95.0", "102.0", "10.0"],
        [_T0_MS, "bad", "105.0", "95.0", "102.0", "10.0"],
        [_T0_MS, "NaN", "105.0", "95.0", "102.0", "10.0"],
        [_T0_MS, "Infinity", "105.0", "95.0", "102.0", "10.0"],
        [_T0_MS, "-Infinity", "105.0", "95.0", "102.0", "10.0"],
        [_T0_MS, "-100.0", "105.0", "-110.0", "102.0", "10.0"],  # negative price
        [_T0_MS, "0.0", "105.0", "0.0", "102.0", "10.0"],  # zero price
        [_T0_MS, "100.0", "105.0", "95.0", "102.0", "-1.0"],  # negative volume
        [_T0_MS, "100.0", "90.0", "95.0", "92.0", "10.0"],  # high < low and high < open
        [_T0_MS, "100.0", "100.0", "105.0", "100.0", "10.0"],  # high < low (low > open/close)
    ],
)
def test_parse_bybit_klines_rejects_malformed_or_invalid_bars(bad_row: Any) -> None:
    payload: dict[str, Any] = {
        "retCode": 0,
        "retMsg": "OK",
        "result": {"symbol": "BTCUSDT", "category": "linear", "list": [bad_row]},
    }
    with pytest.raises(BybitMarketDataError):
        parse_bybit_klines(payload)


def test_parse_bybit_klines_rejects_out_of_bounds_timestamp_as_bybit_error() -> None:
    payload = _kline_payload(
        [["99999999999999999999", "100.0", "105.0", "95.0", "102.0", "10.0", "1000.0"]]
    )
    with pytest.raises(BybitMarketDataError):
        parse_bybit_klines(payload)


def test_parse_bybit_funding_history_empty_and_non_monotonic() -> None:
    assert parse_bybit_funding_history(_funding_payload([]), symbol="BTCUSDT") == ()

    payload = _funding_payload(
        [
            {"symbol": "BTCUSDT", "fundingRate": "0.0002", "fundingRateTimestamp": _T1_MS},
            {"fundingRate": "-0.0001", "fundingRateTimestamp": _T0_MS},  # missing symbol fallback
            {"symbol": "BTCUSDT", "fundingRate": "0.0003", "fundingRateTimestamp": _T2_MS},
        ]
    )
    rates = parse_bybit_funding_history(payload, symbol="BTCUSDT")
    assert [r.funding_time for r in rates] == [
        datetime(2026, 1, 1, 0, 0, tzinfo=UTC),
        datetime(2026, 1, 1, 4, 0, tzinfo=UTC),
        datetime(2026, 1, 1, 8, 0, tzinfo=UTC),
    ]
    assert rates[0].symbol == "BTCUSDT"


def test_parse_bybit_funding_history_rejects_duplicate_timestamps() -> None:
    payload = _funding_payload(
        [
            {"symbol": "BTCUSDT", "fundingRate": "0.0001", "fundingRateTimestamp": _T0_MS},
            {"symbol": "BTCUSDT", "fundingRate": "0.0002", "fundingRateTimestamp": _T0_MS},
        ]
    )
    with pytest.raises(BybitMarketDataError):
        parse_bybit_funding_history(payload, symbol="BTCUSDT")


@pytest.mark.parametrize(
    "bad_entry",
    [
        "not-a-dict",
        {"symbol": "BTCUSDT", "fundingRate": "0.0001"},  # missing timestamp
        {"symbol": "BTCUSDT", "fundingRateTimestamp": _T0_MS},  # missing rate
        {"symbol": "BTCUSDT", "fundingRate": "NaN", "fundingRateTimestamp": _T0_MS},
        {"symbol": "BTCUSDT", "fundingRate": "Infinity", "fundingRateTimestamp": _T0_MS},
        {"symbol": "BTCUSDT", "fundingRate": "-Infinity", "fundingRateTimestamp": _T0_MS},
        {"symbol": "BTCUSDT", "fundingRate": "0.0001", "fundingRateTimestamp": "not-an-int"},
    ],
)
def test_parse_bybit_funding_history_rejects_malformed_entries(bad_entry: Any) -> None:
    payload: dict[str, Any] = {
        "retCode": 0,
        "retMsg": "OK",
        "result": {"category": "linear", "list": [bad_entry]},
    }
    with pytest.raises(BybitMarketDataError):
        parse_bybit_funding_history(payload, symbol="BTCUSDT")


def test_parse_bybit_funding_history_rejects_out_of_bounds_timestamp_as_bybit_error() -> None:
    payload = _funding_payload(
        [
            {
                "symbol": "BTCUSDT",
                "fundingRate": "0.0001",
                "fundingRateTimestamp": "99999999999999999999",
            }
        ]
    )
    with pytest.raises(BybitMarketDataError):
        parse_bybit_funding_history(payload, symbol="BTCUSDT")


def test_client_fetch_klines_rejects_unsupported_timeframe_as_bybit_error() -> None:
    client = BybitPublicMarketData(http_get=lambda _u, _p: _kline_payload([]))
    with pytest.raises(BybitMarketDataError):
        client.fetch_klines("BTCUSDT", cast(Any, "M1"))


def test_default_http_get_wraps_transport_status_and_non_json_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = BybitPublicMarketData()

    def raise_connect(*_args: Any, **_kwargs: Any) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "get", raise_connect)
    with pytest.raises(BybitMarketDataError, match="Bybit request failed"):
        client.fetch_klines("BTCUSDT", Timeframe.H4)

    def return_502(*_args: Any, **_kwargs: Any) -> httpx.Response:
        req = httpx.Request("GET", f"{MAINNET_BASE_URL}/v5/market/kline")
        return httpx.Response(502, text="<html>Bad Gateway</html>", request=req)

    monkeypatch.setattr(httpx, "get", return_502)
    with pytest.raises(BybitMarketDataError, match="Bybit request failed"):
        client.fetch_klines("BTCUSDT", Timeframe.H4)

    def return_non_json_200(*_args: Any, **_kwargs: Any) -> httpx.Response:
        req = httpx.Request("GET", f"{MAINNET_BASE_URL}/v5/market/kline")
        return httpx.Response(200, text="<html>maintenance</html>", request=req)

    monkeypatch.setattr(httpx, "get", return_non_json_200)
    with pytest.raises(BybitMarketDataError, match="Bybit request failed"):
        client.fetch_klines("BTCUSDT", Timeframe.H4)

    def return_json_array(*_args: Any, **_kwargs: Any) -> httpx.Response:
        req = httpx.Request("GET", f"{MAINNET_BASE_URL}/v5/market/kline")
        return httpx.Response(200, json=[1, 2, 3], request=req)

    monkeypatch.setattr(httpx, "get", return_json_array)
    with pytest.raises(BybitMarketDataError, match="not a JSON object"):
        client.fetch_klines("BTCUSDT", Timeframe.H4)


# --- start / end parameters & range pagination ----------------------------------------------


def _ms(dt: datetime) -> str:
    return str(int(dt.timestamp() * 1000))


def _kline_row(dt: datetime, price: float = 95000.0) -> list[str]:
    return [
        _ms(dt),
        f"{price}",
        f"{price + 100.0}",
        f"{price - 100.0}",
        f"{price + 50.0}",
        "100.0",
        "9500000.0",
    ]


def test_fetch_klines_and_funding_pass_start_end_epoch_ms_and_validate() -> None:
    calls: list[tuple[str, dict[str, str | int]]] = []

    def fake_get(url: str, params: dict[str, str | int]) -> dict[str, Any]:
        calls.append((url, params))
        if url.endswith("/v5/market/kline"):
            return _kline_payload([])
        return _funding_payload([])

    client = BybitPublicMarketData(http_get=fake_get)
    start = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    end = datetime(2026, 1, 2, 0, 0, tzinfo=UTC)

    client.fetch_klines("BTCUSDT", Timeframe.H4, start=start, end=end)
    assert calls[-1][1]["start"] == int(start.timestamp() * 1000)
    assert calls[-1][1]["end"] == int(end.timestamp() * 1000)

    client.fetch_funding_history("BTCUSDT", start=start, end=end)
    assert calls[-1][1]["start"] == int(start.timestamp() * 1000)
    assert calls[-1][1]["end"] == int(end.timestamp() * 1000)

    # Naive datetimes rejected
    naive = datetime(2026, 1, 1, 0, 0)  # noqa: DTZ001
    with pytest.raises(ValueError, match="timezone-aware"):
        client.fetch_klines("BTCUSDT", Timeframe.H4, start=naive)
    with pytest.raises(ValueError, match="timezone-aware"):
        client.fetch_funding_history("BTCUSDT", end=naive)

    # start >= end rejected
    with pytest.raises(ValueError, match="start"):
        client.fetch_klines("BTCUSDT", Timeframe.H4, start=end, end=start)
    with pytest.raises(ValueError, match="start"):
        client.fetch_funding_history("BTCUSDT", start=start, end=start)


def test_fetch_klines_range_paginates_backward_deduplicates_and_filters_half_open() -> None:
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    t1 = datetime(2026, 1, 1, 4, 0, tzinfo=UTC)
    t2 = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
    t3 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    t4 = datetime(2026, 1, 1, 16, 0, tzinfo=UTC)  # == end, must be excluded

    # Simulate 2 pages returned newest-first, with overlap on t2 and a bar at exact end (t4)
    pages = [
        _kline_payload([_kline_row(t4, 95400), _kline_row(t3, 95300), _kline_row(t2, 95200)]),
        _kline_payload([_kline_row(t2, 95200), _kline_row(t1, 95100), _kline_row(t0, 95000)]),
    ]
    seen_ends: list[int] = []

    def fake_get(_url: str, params: dict[str, str | int]) -> dict[str, Any]:
        seen_ends.append(int(params["end"]))
        return pages.pop(0)

    client = BybitPublicMarketData(http_get=fake_get)
    df = client.fetch_klines_range("BTCUSDT", Timeframe.H4, start=t0, end=t4)

    assert len(seen_ends) == 2
    assert seen_ends[1] < seen_ends[0]
    assert list(df.index) == [
        pd.Timestamp(t0),
        pd.Timestamp(t1),
        pd.Timestamp(t2),
        pd.Timestamp(t3),
    ]
    validate_bars(df)


def test_fetch_klines_range_stops_on_empty_page() -> None:
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    t2 = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
    t3 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    pages = [
        _kline_payload([_kline_row(t2, 95200)]),
        _kline_payload([]),
    ]
    client = BybitPublicMarketData(http_get=lambda _u, _p: pages.pop(0))
    df = client.fetch_klines_range("BTCUSDT", Timeframe.H4, start=t0, end=t3)
    assert list(df.index) == [pd.Timestamp(t2)]


def test_fetch_klines_range_guards_no_progress_and_max_pages() -> None:
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    t1 = datetime(2026, 1, 1, 4, 0, tzinfo=UTC)
    t2 = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
    t3 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    # Server ignores `end` and keeps returning t2 -> fail-closed no-progress guard
    stuck_client = BybitPublicMarketData(
        http_get=lambda _u, _p: _kline_payload([_kline_row(t2, 95200)])
    )
    with pytest.raises(BybitMarketDataError, match="progress"):
        stuck_client.fetch_klines_range("BTCUSDT", Timeframe.H4, start=t0, end=t3)

    # Exceeds max_pages before reaching start
    pages = [
        _kline_payload([_kline_row(t2, 95200)]),
        _kline_payload([_kline_row(t1, 95100)]),
    ]
    limited_client = BybitPublicMarketData(http_get=lambda _u, _p: pages.pop(0))
    with pytest.raises(BybitMarketDataError, match="max_pages"):
        limited_client.fetch_klines_range("BTCUSDT", Timeframe.H4, start=t0, end=t3, max_pages=2)


def test_fetch_funding_range_paginates_deduplicates_filters_and_guards() -> None:
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    t1 = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
    t2 = datetime(2026, 1, 1, 16, 0, tzinfo=UTC)
    t3 = datetime(2026, 1, 2, 0, 0, tzinfo=UTC)  # == end, must be excluded

    pages = [
        _funding_payload(
            [
                {"symbol": "BTCUSDT", "fundingRate": "0.0003", "fundingRateTimestamp": _ms(t3)},
                {"symbol": "BTCUSDT", "fundingRate": "0.0002", "fundingRateTimestamp": _ms(t2)},
            ]
        ),
        _funding_payload(
            [
                {"symbol": "BTCUSDT", "fundingRate": "0.0002", "fundingRateTimestamp": _ms(t2)},
                {"symbol": "BTCUSDT", "fundingRate": "0.0001", "fundingRateTimestamp": _ms(t1)},
                {"symbol": "BTCUSDT", "fundingRate": "-0.00005", "fundingRateTimestamp": _ms(t0)},
            ]
        ),
    ]
    client = BybitPublicMarketData(http_get=lambda _u, _p: pages.pop(0))
    rates = client.fetch_funding_range("BTCUSDT", start=t0, end=t3)

    assert [r.funding_time for r in rates] == [t0, t1, t2]
    assert [r.rate for r in rates] == [Decimal("-0.00005"), Decimal("0.0001"), Decimal("0.0002")]

    # No progress guard
    stuck_client = BybitPublicMarketData(
        http_get=lambda _u, _p: _funding_payload(
            [{"symbol": "BTCUSDT", "fundingRate": "0.0002", "fundingRateTimestamp": _ms(t2)}]
        )
    )
    with pytest.raises(BybitMarketDataError, match="progress"):
        stuck_client.fetch_funding_range("BTCUSDT", start=t0, end=t3)

    # max_pages guard
    pages_max = [
        _funding_payload(
            [{"symbol": "BTCUSDT", "fundingRate": "0.0002", "fundingRateTimestamp": _ms(t2)}]
        ),
        _funding_payload(
            [{"symbol": "BTCUSDT", "fundingRate": "0.0001", "fundingRateTimestamp": _ms(t1)}]
        ),
    ]
    limited_client = BybitPublicMarketData(http_get=lambda _u, _p: pages_max.pop(0))
    with pytest.raises(BybitMarketDataError, match="max_pages"):
        limited_client.fetch_funding_range("BTCUSDT", start=t0, end=t3, max_pages=2)


# --- QA adversarial pagination edge cases ---------------------------------------------------


@pytest.mark.parametrize("bad_max_pages", [0, -1])
def test_range_fetchers_reject_non_positive_max_pages(bad_max_pages: int) -> None:
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    t1 = datetime(2026, 1, 2, 0, 0, tzinfo=UTC)
    client = BybitPublicMarketData(http_get=lambda _u, _p: _kline_payload([]))

    with pytest.raises(ValueError, match="max_pages"):
        client.fetch_klines_range(
            "BTCUSDT", Timeframe.H4, start=t0, end=t1, max_pages=bad_max_pages
        )
    with pytest.raises(ValueError, match="max_pages"):
        client.fetch_funding_range("BTCUSDT", start=t0, end=t1, max_pages=bad_max_pages)


def test_range_fetchers_reject_naive_and_inverted_bounds() -> None:
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    t1 = datetime(2026, 1, 2, 0, 0, tzinfo=UTC)
    naive = datetime(2026, 1, 1, 0, 0)  # noqa: DTZ001
    client = BybitPublicMarketData(http_get=lambda _u, _p: _kline_payload([]))

    with pytest.raises(ValueError, match="timezone-aware"):
        client.fetch_klines_range("BTCUSDT", Timeframe.H4, start=naive, end=t1)
    with pytest.raises(ValueError, match="timezone-aware"):
        client.fetch_funding_range("BTCUSDT", start=t0, end=naive)
    with pytest.raises(ValueError, match="start"):
        client.fetch_klines_range("BTCUSDT", Timeframe.H4, start=t0, end=t0)
    with pytest.raises(ValueError, match="start"):
        client.fetch_funding_range("BTCUSDT", start=t1, end=t0)


def test_range_fetchers_guard_against_forward_moving_cursor() -> None:
    t0 = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    t1 = datetime(2026, 1, 1, 4, 0, tzinfo=UTC)
    t2 = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
    t3 = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

    # Second page returns a NEWER timestamp than first page's oldest -> must fail closed.
    kline_pages = [
        _kline_payload([_kline_row(t1, 95100)]),
        _kline_payload([_kline_row(t2, 95200)]),
    ]
    kline_client = BybitPublicMarketData(http_get=lambda _u, _p: kline_pages.pop(0))
    with pytest.raises(BybitMarketDataError, match="progress"):
        kline_client.fetch_klines_range("BTCUSDT", Timeframe.H4, start=t0, end=t3)

    funding_pages = [
        _funding_payload(
            [{"symbol": "BTCUSDT", "fundingRate": "0.0001", "fundingRateTimestamp": _ms(t1)}]
        ),
        _funding_payload(
            [{"symbol": "BTCUSDT", "fundingRate": "0.0002", "fundingRateTimestamp": _ms(t2)}]
        ),
    ]
    funding_client = BybitPublicMarketData(http_get=lambda _u, _p: funding_pages.pop(0))
    with pytest.raises(BybitMarketDataError, match="progress"):
        funding_client.fetch_funding_range("BTCUSDT", start=t0, end=t3)


def test_fetch_klines_range_all_rows_outside_window_returns_empty() -> None:
    t0 = datetime(2026, 1, 1, 4, 0, tzinfo=UTC)
    t1 = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
    before_start = datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    at_end = t1

    client = BybitPublicMarketData(
        http_get=lambda _u, _p: _kline_payload(
            [_kline_row(at_end, 95200), _kline_row(before_start, 95000)]
        )
    )
    df = client.fetch_klines_range("BTCUSDT", Timeframe.H4, start=t0, end=t1)
    assert df.empty
    assert tuple(df.columns) == BAR_COLUMNS


def test_non_utc_aware_datetimes_converted_to_utc_epoch_ms() -> None:
    calls: list[dict[str, str | int]] = []

    def fake_get(_url: str, params: dict[str, str | int]) -> dict[str, Any]:
        calls.append(params)
        return _kline_payload([])

    client = BybitPublicMarketData(http_get=fake_get)
    tz_plus2 = timezone(timedelta(hours=2))
    start_local = datetime(2026, 1, 1, 2, 0, tzinfo=tz_plus2)  # == 2026-01-01T00:00:00Z
    end_local = datetime(2026, 1, 1, 6, 0, tzinfo=tz_plus2)  # == 2026-01-01T04:00:00Z

    client.fetch_klines("BTCUSDT", Timeframe.H4, start=start_local, end=end_local)
    assert calls[-1]["start"] == int(_T0_MS)
    assert calls[-1]["end"] == int(_T1_MS)
