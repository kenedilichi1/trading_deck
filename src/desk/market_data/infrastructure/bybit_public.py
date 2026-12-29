"""Bybit V5 public REST market-data adapter (no API key required).

Fetches historical klines and 8-hour funding-rate history from Bybit's public
`/v5/market/kline` and `/v5/market/funding/history` endpoints.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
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
_EPOCH_UTC: Final = datetime(1970, 1, 1, tzinfo=UTC)
_MAX_PAGE_LIMIT: Final = 200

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


def _require_utc(dt: datetime, name: str) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"{name} must be a timezone-aware UTC datetime, got naive {dt!r}")
    return dt.astimezone(UTC)


def _validate_time_bounds(
    start: datetime | None,
    end: datetime | None,
) -> tuple[datetime | None, datetime | None]:
    start_utc = _require_utc(start, "start") if start is not None else None
    end_utc = _require_utc(end, "end") if end is not None else None
    if start_utc is not None and end_utc is not None and start_utc >= end_utc:
        raise ValueError(
            f"start ({start_utc.isoformat()}) must be earlier than end ({end_utc.isoformat()})"
        )
    return start_utc, end_utc


def _to_epoch_ms(dt: datetime) -> int:
    return (dt - _EPOCH_UTC) // timedelta(milliseconds=1)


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
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> pd.DataFrame:
        interval = _TIMEFRAME_TO_BYBIT_INTERVAL.get(timeframe)
        if interval is None:
            raise BybitMarketDataError(f"/v5/market/kline: unsupported timeframe {timeframe!r}")
        start_utc, end_utc = _validate_time_bounds(start, end)
        url = f"{self.base_url}/v5/market/kline"
        params: dict[str, str | int] = {
            "category": category,
            "symbol": symbol,
            "interval": interval,
            "limit": limit,
        }
        if start_utc is not None:
            params["start"] = _to_epoch_ms(start_utc)
        if end_utc is not None:
            params["end"] = _to_epoch_ms(end_utc)
        payload = self._http_get(url, params)
        return parse_bybit_klines(payload)

    def fetch_funding_history(
        self,
        symbol: str,
        *,
        limit: int = 200,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> tuple[FundingRate, ...]:
        start_utc, end_utc = _validate_time_bounds(start, end)
        url = f"{self.base_url}/v5/market/funding/history"
        params: dict[str, str | int] = {
            "category": "linear",
            "symbol": symbol,
            "limit": limit,
        }
        if start_utc is not None:
            params["start"] = _to_epoch_ms(start_utc)
        if end_utc is not None:
            params["end"] = _to_epoch_ms(end_utc)
        payload = self._http_get(url, params)
        return parse_bybit_funding_history(payload, symbol=symbol)

    def fetch_klines_range(
        self,
        symbol: str,
        timeframe: Timeframe,
        *,
        start: datetime,
        end: datetime,
        category: BybitCategory = "linear",
        max_pages: int = 100,
    ) -> pd.DataFrame:
        """Fetch all klines in `[start, end)` by paginating backward from `end`."""
        start_utc, end_utc = _validate_time_bounds(start, end)
        assert start_utc is not None and end_utc is not None
        if max_pages < 1:
            raise ValueError(f"max_pages must be >= 1, got {max_pages}")

        pages: list[pd.DataFrame] = []
        cursor_end = end_utc
        prev_oldest: datetime | None = None
        reached_start = False

        for _ in range(max_pages):
            page = self.fetch_klines(
                symbol,
                timeframe,
                limit=_MAX_PAGE_LIMIT,
                category=category,
                start=start_utc,
                end=cursor_end,
            )
            if page.empty:
                reached_start = True
                break
            oldest = page.index[0].to_pydatetime()
            if prev_oldest is not None and oldest >= prev_oldest:
                raise BybitMarketDataError(
                    "/v5/market/kline: pagination made no backward progress "
                    f"(oldest={oldest.isoformat()}, previous={prev_oldest.isoformat()})"
                )
            pages.append(page)
            prev_oldest = oldest
            if oldest <= start_utc:
                reached_start = True
                break
            next_end = oldest - timedelta(milliseconds=1)
            if next_end <= start_utc:
                reached_start = True
                break
            cursor_end = next_end

        if not reached_start:
            raise BybitMarketDataError(
                f"/v5/market/kline: exceeded max_pages={max_pages} "
                f"before reaching {start_utc.isoformat()}"
            )

        if not pages:
            return empty_bars()

        combined = pd.concat(pages)
        combined = combined[~combined.index.duplicated(keep="first")].sort_index()
        start_ts = pd.Timestamp(start_utc)
        end_ts = pd.Timestamp(end_utc)
        combined = combined[(combined.index >= start_ts) & (combined.index < end_ts)]
        if combined.empty:
            return empty_bars()
        return validate_bars(combined)

    def fetch_funding_range(
        self,
        symbol: str,
        *,
        start: datetime,
        end: datetime,
        max_pages: int = 100,
    ) -> tuple[FundingRate, ...]:
        """Fetch all funding rates in `[start, end)` by paginating backward from `end`."""
        start_utc, end_utc = _validate_time_bounds(start, end)
        assert start_utc is not None and end_utc is not None
        if max_pages < 1:
            raise ValueError(f"max_pages must be >= 1, got {max_pages}")

        by_time: dict[datetime, FundingRate] = {}
        cursor_end = end_utc
        prev_oldest: datetime | None = None
        reached_start = False

        for _ in range(max_pages):
            page = self.fetch_funding_history(
                symbol,
                limit=_MAX_PAGE_LIMIT,
                start=start_utc,
                end=cursor_end,
            )
            if not page:
                reached_start = True
                break
            oldest = page[0].funding_time
            if prev_oldest is not None and oldest >= prev_oldest:
                raise BybitMarketDataError(
                    "/v5/market/funding/history: pagination made no backward progress "
                    f"(oldest={oldest.isoformat()}, previous={prev_oldest.isoformat()})"
                )
            for item in page:
                by_time.setdefault(item.funding_time, item)
            prev_oldest = oldest
            if oldest <= start_utc:
                reached_start = True
                break
            next_end = oldest - timedelta(milliseconds=1)
            if next_end <= start_utc:
                reached_start = True
                break
            cursor_end = next_end

        if not reached_start:
            raise BybitMarketDataError(
                f"/v5/market/funding/history: exceeded max_pages={max_pages} "
                f"before reaching {start_utc.isoformat()}"
            )

        filtered = [r for r in by_time.values() if start_utc <= r.funding_time < end_utc]
        filtered.sort(key=lambda r: r.funding_time)
        return tuple(filtered)
