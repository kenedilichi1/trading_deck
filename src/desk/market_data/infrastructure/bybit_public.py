"""Bybit V5 public REST market-data adapter (no API key required).

Fetches historical klines and 8-hour funding-rate history from Bybit's public
`/v5/market/kline` and `/v5/market/funding/history` endpoints.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Final, Literal

import httpx
import numpy as np
import pandas as pd
from pydantic import ValidationError

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.bars import InvalidBars, empty_bars, validate_bars
from desk.market_data.domain.funding import FundingRate

MAINNET_BASE_URL: Final = "https://api.bybit.com"
TESTNET_BASE_URL: Final = "https://api-testnet.bybit.com"

BybitCategory = Literal["linear", "spot"]
HttpGet = Callable[[str, dict[str, str | int]], dict[str, Any]]

_TIMEFRAME_TO_BYBIT_INTERVAL: Final[dict[Timeframe, str]] = {
    Timeframe.M15: "15",
    Timeframe.H1: "60",
    Timeframe.H4: "240",
    Timeframe.D1: "D",
}


class BybitMarketDataError(RuntimeError):
    """Raised when Bybit returns an error response or malformed market-data payload."""


def _extract_result_list(payload: dict[str, Any], endpoint: str) -> list[Any]:
    if not isinstance(payload, dict):
        raise BybitMarketDataError(f"{endpoint}: payload must be a JSON object")
    ret_code = payload.get("retCode")
    if type(ret_code) is not int or ret_code != 0:
        ret_msg = payload.get("retMsg", "unknown error")
        raise BybitMarketDataError(f"{endpoint}: Bybit retCode={ret_code} ({ret_msg})")
    result = payload.get("result")
    if not isinstance(result, dict):
        raise BybitMarketDataError(f"{endpoint}: missing or invalid 'result' object")
    rows = result.get("list")
    if not isinstance(rows, list):
        raise BybitMarketDataError(f"{endpoint}: missing or invalid 'result.list'")
    return rows


def parse_bybit_klines(payload: dict[str, Any]) -> pd.DataFrame:
    """Parse a Bybit `/v5/market/kline` response into a canonical validated bar frame."""
    rows = _extract_result_list(payload, "/v5/market/kline")
    if not rows:
        return empty_bars()

    times: list[pd.Timestamp] = []
    opens: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    closes: list[float] = []
    volumes: list[float] = []

    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            raise BybitMarketDataError(
                f"/v5/market/kline: malformed row {row!r}, expected at least 6 fields"
            )
        try:
            start_ms = int(row[0])
            o, h, low, c, vol = (float(row[i]) for i in range(1, 6))
            ts = pd.Timestamp(start_ms, unit="ms", tz="UTC")
        except (TypeError, ValueError, OverflowError) as exc:
            raise BybitMarketDataError(
                f"/v5/market/kline: invalid numeric value or timestamp in {row!r}"
            ) from exc
        times.append(ts)
        opens.append(o)
        highs.append(h)
        lows.append(low)
        closes.append(c)
        volumes.append(vol)

    df = pd.DataFrame(
        {
            "bid_open": np.asarray(opens, dtype=np.float64),
            "bid_high": np.asarray(highs, dtype=np.float64),
            "bid_low": np.asarray(lows, dtype=np.float64),
            "bid_close": np.asarray(closes, dtype=np.float64),
            "ask_open": np.asarray(opens, dtype=np.float64),
            "ask_high": np.asarray(highs, dtype=np.float64),
            "ask_low": np.asarray(lows, dtype=np.float64),
            "ask_close": np.asarray(closes, dtype=np.float64),
            "volume": np.asarray(volumes, dtype=np.float64),
        },
        index=pd.DatetimeIndex(times, name="time"),
    ).sort_index()

    try:
        return validate_bars(df)
    except InvalidBars as exc:
        raise BybitMarketDataError(f"/v5/market/kline: invalid bars ({exc})") from exc


def parse_bybit_funding_history(payload: dict[str, Any], symbol: str) -> tuple[FundingRate, ...]:
    """Parse a Bybit `/v5/market/funding/history` response sorted ascending by UTC time."""
    rows = _extract_result_list(payload, "/v5/market/funding/history")
    rates: list[FundingRate] = []

    for item in rows:
        if not isinstance(item, dict):
            raise BybitMarketDataError(
                f"/v5/market/funding/history: malformed entry {item!r}, expected object"
            )
        try:
            raw_ts = item["fundingRateTimestamp"]
            raw_rate = item["fundingRate"]
            ts_ms = int(raw_ts)
            funding_time = datetime.fromtimestamp(ts_ms / 1000, tz=UTC)
            rate = Decimal(str(raw_rate))
            item_symbol = str(item.get("symbol") or symbol)
            rates.append(FundingRate(symbol=item_symbol, funding_time=funding_time, rate=rate))
        except (
            KeyError,
            TypeError,
            ValueError,
            OverflowError,
            OSError,
            InvalidOperation,
            ValidationError,
        ) as exc:
            raise BybitMarketDataError(
                f"/v5/market/funding/history: invalid funding entry {item!r}"
            ) from exc

    rates.sort(key=lambda r: r.funding_time)
    seen_times: set[datetime] = set()
    for rate_item in rates:
        if rate_item.funding_time in seen_times:
            raise BybitMarketDataError(
                "/v5/market/funding/history: duplicate funding_time "
                f"{rate_item.funding_time.isoformat()}"
            )
        seen_times.add(rate_item.funding_time)
    return tuple(rates)


def _default_http_get(timeout: float) -> HttpGet:
    def _get(url: str, params: dict[str, str | int]) -> dict[str, Any]:
        try:
            response = httpx.get(url, params=params, timeout=timeout)
            response.raise_for_status()
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise BybitMarketDataError(f"Bybit request failed for {url}: {exc}") from exc
        if not isinstance(data, dict):
            raise BybitMarketDataError(f"Bybit response for {url} was not a JSON object")
        return data

    return _get


class BybitPublicMarketData:
    """Thin client for Bybit V5 public market-data endpoints (no API keys required)."""

    def __init__(
        self,
        *,
        testnet: bool = False,
        http_get: HttpGet | None = None,
        timeout: float = 15.0,
    ) -> None:
        self.base_url = TESTNET_BASE_URL if testnet else MAINNET_BASE_URL
        self._http_get = http_get if http_get is not None else _default_http_get(timeout)

    def fetch_klines(
        self,
        symbol: str,
        timeframe: Timeframe,
        *,
        limit: int = 200,
        category: BybitCategory = "linear",
    ) -> pd.DataFrame:
        interval = _TIMEFRAME_TO_BYBIT_INTERVAL.get(timeframe)
        if interval is None:
            raise BybitMarketDataError(f"/v5/market/kline: unsupported timeframe {timeframe!r}")
        url = f"{self.base_url}/v5/market/kline"
        params: dict[str, str | int] = {
            "category": category,
            "symbol": symbol,
            "interval": interval,
            "limit": limit,
        }
        payload = self._http_get(url, params)
        return parse_bybit_klines(payload)

    def fetch_funding_history(
        self,
        symbol: str,
        *,
        limit: int = 200,
    ) -> tuple[FundingRate, ...]:
        url = f"{self.base_url}/v5/market/funding/history"
        params: dict[str, str | int] = {
            "category": "linear",
            "symbol": symbol,
            "limit": limit,
        }
        payload = self._http_get(url, params)
        return parse_bybit_funding_history(payload, symbol=symbol)
