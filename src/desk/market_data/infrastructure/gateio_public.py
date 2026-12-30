"""Gate.io API v4 public REST market-data adapter (no API key required).

Fetches historical futures/spot candlesticks and funding-rate history from Gate.io's
public `/futures/usdt/candlesticks`, `/spot/candlesticks`, and
`/futures/usdt/funding_rate` endpoints.
"""

import math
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
from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS

MAINNET_BASE_URL: Final = "https://api.gateio.ws/api/v4"
TESTNET_BASE_URL: Final = "https://fx-api-testnet.gateio.ws/api/v4"
_EPOCH_UTC: Final = datetime(1970, 1, 1, tzinfo=UTC)
_MAX_PAGE_LIMIT: Final = 200

GateCategory = Literal["linear", "spot"]
HttpGet = Callable[[str, dict[str, str | int]], Any]

_TIMEFRAME_TO_GATE_INTERVAL: Final[dict[Timeframe, str]] = {
    Timeframe.M15: "15m",
    Timeframe.H1: "1h",
    Timeframe.H4: "4h",
    Timeframe.D1: "1d",
}

_TIMEFRAME_DURATION: Final[dict[Timeframe, timedelta]] = {
    Timeframe.M15: timedelta(minutes=15),
    Timeframe.H1: timedelta(hours=1),
    Timeframe.H4: timedelta(hours=4),
    Timeframe.D1: timedelta(days=1),
}


class GateMarketDataError(RuntimeError):
    """Raised when Gate.io returns an error response or malformed market-data payload."""


def to_gate_symbol(symbol: str) -> str:
    """Map an internal crypto symbol (e.g. BTCUSDT, BTCUSDT_SPOT) to Gate.io wire format."""
    instrument = CRYPTO_INSTRUMENTS.get(symbol)
    if instrument is None:
        raise GateMarketDataError(f"unknown crypto symbol {symbol!r}")
    return f"{instrument.base}_{instrument.quote}"


def _parse_epoch_sec(raw: Any, endpoint: str) -> int:
    if isinstance(raw, bool):
        raise GateMarketDataError(f"{endpoint}: invalid boolean timestamp {raw!r}")
    try:
        return int(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise GateMarketDataError(f"{endpoint}: invalid timestamp {raw!r}") from exc


def _parse_finite_float(raw: Any, endpoint: str) -> float:
    if isinstance(raw, bool):
        raise GateMarketDataError(f"{endpoint}: invalid boolean numeric value {raw!r}")
    try:
        val = float(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise GateMarketDataError(f"{endpoint}: invalid numeric value {raw!r}") from exc
    if not math.isfinite(val):
        raise GateMarketDataError(f"{endpoint}: non-finite numeric value {raw!r}")
    return val


def _build_validated_frame(
    times: list[pd.Timestamp],
    opens: list[float],
    highs: list[float],
    lows: list[float],
    closes: list[float],
    volumes: list[float],
    endpoint: str,
) -> pd.DataFrame:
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
        raise GateMarketDataError(f"{endpoint}: invalid bars ({exc})") from exc


def parse_gate_futures_candlesticks(payload: Any) -> pd.DataFrame:
    """Parse Gate.io `/futures/usdt/candlesticks` list of objects into validated bars."""
    endpoint = "/futures/usdt/candlesticks"
    if not isinstance(payload, list):
        raise GateMarketDataError(f"{endpoint}: payload must be a JSON list")
    if not payload:
        return empty_bars()

    times: list[pd.Timestamp] = []
    opens: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    closes: list[float] = []
    volumes: list[float] = []

    for row in payload:
        if not isinstance(row, dict):
            raise GateMarketDataError(f"{endpoint}: malformed row {row!r}, expected object")
        for key in ("t", "o", "h", "l", "c", "v"):
            if key not in row:
                raise GateMarketDataError(f"{endpoint}: missing field {key!r} in {row!r}")
        ts_sec = _parse_epoch_sec(row["t"], endpoint)
        try:
            ts = pd.Timestamp(ts_sec, unit="s", tz="UTC")
        except (ValueError, OverflowError) as exc:
            raise GateMarketDataError(f"{endpoint}: out-of-range timestamp {ts_sec!r}") from exc
        times.append(ts)
        opens.append(_parse_finite_float(row["o"], endpoint))
        highs.append(_parse_finite_float(row["h"], endpoint))
        lows.append(_parse_finite_float(row["l"], endpoint))
        closes.append(_parse_finite_float(row["c"], endpoint))
        volumes.append(_parse_finite_float(row["v"], endpoint))

    return _build_validated_frame(times, opens, highs, lows, closes, volumes, endpoint)


def parse_gate_spot_candlesticks(payload: Any) -> pd.DataFrame:
    """Parse Gate.io `/spot/candlesticks` list of 6-8 element arrays into validated bars."""
    endpoint = "/spot/candlesticks"
    if not isinstance(payload, list):
        raise GateMarketDataError(f"{endpoint}: payload must be a JSON list")
    if not payload:
        return empty_bars()

    times: list[pd.Timestamp] = []
    opens: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    closes: list[float] = []
    volumes: list[float] = []

    for row in payload:
        if not isinstance(row, (list, tuple)) or not (6 <= len(row) <= 8):
            raise GateMarketDataError(
                f"{endpoint}: malformed row {row!r}, expected 6-8 element list"
            )
        ts_sec = _parse_epoch_sec(row[0], endpoint)
        try:
            ts = pd.Timestamp(ts_sec, unit="s", tz="UTC")
        except (ValueError, OverflowError) as exc:
            raise GateMarketDataError(f"{endpoint}: out-of-range timestamp {ts_sec!r}") from exc
        vol_raw = row[6] if len(row) >= 7 else row[1]
        times.append(ts)
        opens.append(_parse_finite_float(row[5], endpoint))
        highs.append(_parse_finite_float(row[3], endpoint))
        lows.append(_parse_finite_float(row[4], endpoint))
        closes.append(_parse_finite_float(row[2], endpoint))
        volumes.append(_parse_finite_float(vol_raw, endpoint))

    return _build_validated_frame(times, opens, highs, lows, closes, volumes, endpoint)


def parse_gate_funding_history(payload: Any, symbol: str) -> tuple[FundingRate, ...]:
    """Parse Gate.io `/futures/usdt/funding_rate` response sorted ascending by UTC time."""
    endpoint = "/futures/usdt/funding_rate"
    if not isinstance(payload, list):
        raise GateMarketDataError(f"{endpoint}: payload must be a JSON list")

    rates: list[FundingRate] = []
    for item in payload:
        if not isinstance(item, dict):
            raise GateMarketDataError(f"{endpoint}: malformed entry {item!r}, expected object")
        if "t" not in item or "r" not in item:
            raise GateMarketDataError(f"{endpoint}: missing 't' or 'r' in {item!r}")
        ts_sec = _parse_epoch_sec(item["t"], endpoint)
        raw_rate = item["r"]
        if isinstance(raw_rate, bool):
            raise GateMarketDataError(f"{endpoint}: invalid boolean rate {raw_rate!r}")
        try:
            funding_time = datetime.fromtimestamp(ts_sec, tz=UTC)
            rate = Decimal(str(raw_rate))
            if not rate.is_finite():
                raise GateMarketDataError(f"{endpoint}: non-finite funding rate {raw_rate!r}")
            rates.append(FundingRate(symbol=symbol, funding_time=funding_time, rate=rate))
        except (
            TypeError,
            ValueError,
            OverflowError,
            OSError,
            InvalidOperation,
            ValidationError,
        ) as exc:
            raise GateMarketDataError(f"{endpoint}: invalid funding entry {item!r}") from exc

    rates.sort(key=lambda r: r.funding_time)
    seen_times: set[datetime] = set()
    for rate_item in rates:
        if rate_item.funding_time in seen_times:
            raise GateMarketDataError(
                f"{endpoint}: duplicate funding_time {rate_item.funding_time.isoformat()}"
            )
        seen_times.add(rate_item.funding_time)
    return tuple(rates)


def _default_http_get(timeout: float) -> HttpGet:
    def _get(url: str, params: dict[str, str | int]) -> Any:
        try:
            response = httpx.get(url, params=params, timeout=timeout)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise GateMarketDataError(f"Gate.io request failed for {url}: {exc}") from exc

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


def _to_epoch_sec(dt: datetime) -> int:
    return (dt - _EPOCH_UTC) // timedelta(seconds=1)


class GatePublicMarketData:
    """Thin client for Gate.io API v4 public market-data endpoints (no API keys required)."""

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
        category: GateCategory = "linear",
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> pd.DataFrame:
        gate_symbol = to_gate_symbol(symbol)
        interval = _TIMEFRAME_TO_GATE_INTERVAL.get(timeframe)
        if interval is None:
            raise GateMarketDataError(f"unsupported timeframe {timeframe!r}")
        start_utc, end_utc = _validate_time_bounds(start, end)

        if category == "linear":
            url = f"{self.base_url}/futures/usdt/candlesticks"
            params: dict[str, str | int] = {"contract": gate_symbol, "interval": interval}
            if start_utc is not None:
                params["from"] = _to_epoch_sec(start_utc)
            if end_utc is not None:
                params["to"] = _to_epoch_sec(end_utc)
            if start_utc is None and end_utc is None:
                params["limit"] = limit
            payload = self._http_get(url, params)
            return parse_gate_futures_candlesticks(payload)

        if category == "spot":
            url = f"{self.base_url}/spot/candlesticks"
            params = {"currency_pair": gate_symbol, "interval": interval}
            if start_utc is not None:
                params["from"] = _to_epoch_sec(start_utc)
            if end_utc is not None:
                params["to"] = _to_epoch_sec(end_utc)
            if start_utc is None and end_utc is None:
                params["limit"] = limit
            payload = self._http_get(url, params)
            return parse_gate_spot_candlesticks(payload)

        raise GateMarketDataError(f"unsupported category {category!r}")

    def fetch_funding_history(
        self,
        symbol: str,
        *,
        limit: int = 200,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> tuple[FundingRate, ...]:
        gate_symbol = to_gate_symbol(symbol)
        start_utc, end_utc = _validate_time_bounds(start, end)
        url = f"{self.base_url}/futures/usdt/funding_rate"
        params: dict[str, str | int] = {
            "contract": gate_symbol,
            "limit": limit,
        }
        if start_utc is not None:
            params["from"] = _to_epoch_sec(start_utc)
        if end_utc is not None:
            params["to"] = _to_epoch_sec(end_utc)
        payload = self._http_get(url, params)
        return parse_gate_funding_history(payload, symbol=symbol)

    def fetch_klines_range(
        self,
        symbol: str,
        timeframe: Timeframe,
        *,
        start: datetime,
        end: datetime,
        category: GateCategory = "linear",
        max_pages: int = 100,
    ) -> pd.DataFrame:
        """Fetch all klines in `[start, end)` by paginating backward from `end`."""
        start_utc, end_utc = _validate_time_bounds(start, end)
        assert start_utc is not None and end_utc is not None
        if max_pages < 1:
            raise ValueError(f"max_pages must be >= 1, got {max_pages}")
        bar_step = _TIMEFRAME_DURATION.get(timeframe)
        if bar_step is None:
            raise GateMarketDataError(f"unsupported timeframe {timeframe!r}")
        window = bar_step * _MAX_PAGE_LIMIT

        pages: list[pd.DataFrame] = []
        cursor_end = end_utc
        prev_oldest: datetime | None = None
        reached_start = False

        for _ in range(max_pages):
            chunk_start = max(start_utc, cursor_end - window)
            page = self.fetch_klines(
                symbol,
                timeframe,
                limit=_MAX_PAGE_LIMIT,
                category=category,
                start=chunk_start,
                end=cursor_end,
            )
            if page.empty:
                if chunk_start <= start_utc:
                    reached_start = True
                    break
                cursor_end = chunk_start - timedelta(seconds=1)
                continue

            oldest = page.index[0].to_pydatetime()
            if prev_oldest is not None and oldest >= prev_oldest:
                raise GateMarketDataError(
                    "candlesticks: pagination made no backward progress "
                    f"(oldest={oldest.isoformat()}, previous={prev_oldest.isoformat()})"
                )
            pages.append(page)
            prev_oldest = oldest
            if oldest <= start_utc:
                reached_start = True
                break
            next_end = oldest - timedelta(seconds=1)
            if next_end <= start_utc:
                reached_start = True
                break
            cursor_end = next_end

        if not reached_start:
            raise GateMarketDataError(
                f"candlesticks: exceeded max_pages={max_pages} "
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
                raise GateMarketDataError(
                    "/futures/usdt/funding_rate: pagination made no backward progress "
                    f"(oldest={oldest.isoformat()}, previous={prev_oldest.isoformat()})"
                )
            for item in page:
                by_time.setdefault(item.funding_time, item)
            prev_oldest = oldest
            if oldest <= start_utc:
                reached_start = True
                break
            next_end = oldest - timedelta(seconds=1)
            if next_end <= start_utc:
                reached_start = True
                break
            cursor_end = next_end

        if not reached_start:
            raise GateMarketDataError(
                f"/futures/usdt/funding_rate: exceeded max_pages={max_pages} "
                f"before reaching {start_utc.isoformat()}"
            )

        filtered = [r for r in by_time.values() if start_utc <= r.funding_time < end_utc]
        filtered.sort(key=lambda r: r.funding_time)
        return tuple(filtered)
