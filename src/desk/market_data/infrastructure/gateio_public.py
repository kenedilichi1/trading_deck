"""Gate.io API v4 public REST market-data adapter (no API key required).

Fetches historical futures/spot candlesticks and funding-rate history from Gate.io's
public `/futures/usdt/candlesticks`, `/spot/candlesticks`, and
`/futures/usdt/funding_rate` endpoints.
"""

import asyncio
import math
from collections.abc import AsyncGenerator, Awaitable, Callable
from dataclasses import dataclass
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
TESTNET_BASE_URL: Final = "https://api-testnet.gateapi.io/api/v4"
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


class GateNetworkError(GateMarketDataError):
    """Gate.io could not be reached (DNS, connection, timeout) or answered 5xx or 429."""


@dataclass(frozen=True)
class CryptoTick:
    """Single real-time crypto ticker snapshot (UTC time, Decimal prices)."""

    time: datetime
    last: Decimal
    bid: Decimal | None
    ask: Decimal | None


@dataclass(frozen=True)
class SpotPairRules:
    """Live Gate.io spot currency-pair fee and order-size rules."""

    symbol: str
    gate_pair: str
    fee_rate: Decimal
    min_base_amount: Decimal
    min_quote_amount: Decimal
    amount_precision: int
    price_precision: int
    tradable: bool


@dataclass(frozen=True)
class FuturesContractSpec:
    """Live Gate.io USDT-futures contract sizing rules (read-only, public)."""

    symbol: str
    gate_contract: str
    quanto_multiplier: Decimal
    order_size_min: int
    taker_fee_rate: Decimal | None

    @property
    def min_qty(self) -> Decimal:
        """The smallest order, in base units."""
        return self.quanto_multiplier * self.order_size_min


@dataclass(frozen=True)
class OpenInterestPoint:
    """Single Gate.io futures contract_stats open-interest / LSR observation (UTC)."""

    symbol: str
    time: datetime
    open_interest: Decimal
    open_interest_usd: Decimal
    lsr_taker: Decimal | None
    lsr_account: Decimal | None
    mark_price: Decimal | None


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
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            kind = GateNetworkError if code == 429 or code >= 500 else GateMarketDataError
            raise kind(f"Gate.io request failed for {url}: {exc}") from exc
        except httpx.TransportError as exc:
            raise GateNetworkError(f"Gate.io request failed for {url}: {exc}") from exc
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


def _parse_positive_decimal(raw: Any, field: str, endpoint: str) -> Decimal:
    if isinstance(raw, bool):
        raise GateMarketDataError(f"{endpoint}: invalid boolean {field} {raw!r}")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise GateMarketDataError(f"{endpoint}: missing or blank {field} {raw!r}")
    text = raw.strip() if isinstance(raw, str) else str(raw)
    try:
        value = Decimal(text)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise GateMarketDataError(f"{endpoint}: invalid {field} {raw!r}") from exc
    if not value.is_finite() or value <= 0:
        raise GateMarketDataError(f"{endpoint}: non-positive or non-finite {field} {raw!r}")
    return value


def _parse_optional_positive_decimal(raw: Any, field: str, endpoint: str) -> Decimal | None:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    return _parse_positive_decimal(raw, field, endpoint)


def _parse_optional_epoch_ms(raw: Any, fallback: datetime, endpoint: str) -> datetime:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return fallback
    if isinstance(raw, bool):
        raise GateMarketDataError(f"{endpoint}: invalid boolean cur_time {raw!r}")
    try:
        ms = int(raw.strip() if isinstance(raw, str) else raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise GateMarketDataError(f"{endpoint}: invalid cur_time {raw!r}") from exc
    if ms < 0:
        raise GateMarketDataError(f"{endpoint}: negative cur_time {raw!r}")
    try:
        return _EPOCH_UTC + timedelta(milliseconds=ms)
    except (ValueError, OverflowError) as exc:
        raise GateMarketDataError(f"{endpoint}: out-of-range cur_time {raw!r}") from exc


def parse_gate_futures_ticker(payload: Any, *, now: datetime) -> CryptoTick:
    """Parse Gate.io `/futures/usdt/tickers` response into a `CryptoTick`."""
    endpoint = "/futures/usdt/tickers"
    now_utc = _require_utc(now, "now")
    if not isinstance(payload, list) or not payload:
        raise GateMarketDataError(f"{endpoint}: payload must be a non-empty JSON list")
    item = payload[0]
    if not isinstance(item, dict):
        raise GateMarketDataError(f"{endpoint}: malformed entry {item!r}, expected object")
    if "last" not in item:
        raise GateMarketDataError(f"{endpoint}: missing 'last' field in {item!r}")
    last = _parse_positive_decimal(item["last"], "last", endpoint)
    bid = _parse_optional_positive_decimal(item.get("highest_bid"), "highest_bid", endpoint)
    ask = _parse_optional_positive_decimal(item.get("lowest_ask"), "lowest_ask", endpoint)
    tick_time = _parse_optional_epoch_ms(item.get("cur_time"), now_utc, endpoint)
    return CryptoTick(time=tick_time, last=last, bid=bid, ask=ask)


def parse_gate_spot_ticker(payload: Any, *, now: datetime) -> CryptoTick:
    """Parse Gate.io `/spot/tickers` response into a `CryptoTick`."""
    endpoint = "/spot/tickers"
    now_utc = _require_utc(now, "now")
    if not isinstance(payload, list) or not payload:
        raise GateMarketDataError(f"{endpoint}: payload must be a non-empty JSON list")
    item = payload[0]
    if not isinstance(item, dict):
        raise GateMarketDataError(f"{endpoint}: malformed entry {item!r}, expected object")
    if "last" not in item:
        raise GateMarketDataError(f"{endpoint}: missing 'last' field in {item!r}")
    last = _parse_positive_decimal(item["last"], "last", endpoint)
    bid = _parse_optional_positive_decimal(item.get("highest_bid"), "highest_bid", endpoint)
    ask = _parse_optional_positive_decimal(item.get("lowest_ask"), "lowest_ask", endpoint)
    return CryptoTick(time=now_utc, last=last, bid=bid, ask=ask)


def _parse_non_negative_decimal(raw: Any, field: str, endpoint: str) -> Decimal:
    if isinstance(raw, bool):
        raise GateMarketDataError(f"{endpoint}: invalid boolean {field} {raw!r}")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise GateMarketDataError(f"{endpoint}: missing or blank {field} {raw!r}")
    text = raw.strip() if isinstance(raw, str) else str(raw)
    try:
        value = Decimal(text)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise GateMarketDataError(f"{endpoint}: invalid {field} {raw!r}") from exc
    if not value.is_finite() or value < 0:
        raise GateMarketDataError(f"{endpoint}: negative or non-finite {field} {raw!r}")
    return value


def _parse_optional_non_negative_decimal(raw: Any, field: str, endpoint: str) -> Decimal | None:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    return _parse_non_negative_decimal(raw, field, endpoint)


def _parse_non_negative_int(raw: Any, field: str, endpoint: str) -> int:
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise GateMarketDataError(f"{endpoint}: invalid integer {field} {raw!r}")
    if raw < 0:
        raise GateMarketDataError(f"{endpoint}: negative {field} {raw!r}")
    return raw


def parse_gate_spot_pair_rules(payload: Any, *, symbol: str) -> SpotPairRules:
    """Parse Gate.io `GET /spot/currency_pairs/{pair}` payload into `SpotPairRules`."""
    endpoint = "/spot/currency_pairs"
    if not isinstance(payload, dict):
        raise GateMarketDataError(f"{endpoint}: payload must be a JSON object")
    if "label" in payload:
        label = payload.get("label")
        message = payload.get("message", "unknown error")
        raise GateMarketDataError(f"{endpoint}: Gate.io error {label} ({message})")

    gate_pair = payload.get("id")
    if not isinstance(gate_pair, str) or not gate_pair.strip():
        raise GateMarketDataError(f"{endpoint}: missing or blank 'id' in {payload!r}")

    fee_pct = _parse_non_negative_decimal(payload.get("fee"), "fee", endpoint)
    fee_rate = fee_pct / Decimal("100")
    min_base_amount = _parse_positive_decimal(
        payload.get("min_base_amount"), "min_base_amount", endpoint
    )
    min_quote_amount = _parse_positive_decimal(
        payload.get("min_quote_amount"), "min_quote_amount", endpoint
    )
    amount_precision = _parse_non_negative_int(
        payload.get("amount_precision"), "amount_precision", endpoint
    )
    price_precision = _parse_non_negative_int(payload.get("precision"), "precision", endpoint)
    trade_status = payload.get("trade_status")
    if not isinstance(trade_status, str) or not trade_status.strip():
        raise GateMarketDataError(f"{endpoint}: missing or invalid 'trade_status' in {payload!r}")

    return SpotPairRules(
        symbol=symbol,
        gate_pair=gate_pair.strip(),
        fee_rate=fee_rate,
        min_base_amount=min_base_amount,
        min_quote_amount=min_quote_amount,
        amount_precision=amount_precision,
        price_precision=price_precision,
        tradable=trade_status.strip() == "tradable",
    )


def parse_gate_futures_contract(payload: Any, *, symbol: str) -> FuturesContractSpec:
    """Parse Gate.io `GET /futures/usdt/contracts/{contract}` into `FuturesContractSpec`."""
    endpoint = "/futures/usdt/contracts"
    if not isinstance(payload, dict):
        raise GateMarketDataError(f"{endpoint}: payload must be a JSON object")
    if "label" in payload:
        label = payload.get("label")
        message = payload.get("message", "unknown error")
        raise GateMarketDataError(f"{endpoint}: Gate.io error {label} ({message})")
    name = payload.get("name")
    if not isinstance(name, str) or not name.strip():
        raise GateMarketDataError(f"{endpoint}: missing or blank 'name' in {payload!r}")
    quanto = _parse_positive_decimal(
        payload.get("quanto_multiplier"), "quanto_multiplier", endpoint
    )
    size_min = _parse_positive_decimal(payload.get("order_size_min"), "order_size_min", endpoint)
    if size_min != size_min.to_integral_value():
        raise GateMarketDataError(f"{endpoint}: order_size_min must be whole, got {size_min}")
    return FuturesContractSpec(
        symbol=symbol,
        gate_contract=name.strip(),
        quanto_multiplier=quanto,
        order_size_min=int(size_min),
        taker_fee_rate=_parse_optional_non_negative_decimal(
            payload.get("taker_fee_rate"), "taker_fee_rate", endpoint
        ),
    )


def parse_gate_contract_stats(payload: Any, *, symbol: str) -> tuple[OpenInterestPoint, ...]:
    """Parse Gate.io `GET /futures/usdt/contract_stats` payload sorted ascending by UTC time."""
    endpoint = "/futures/usdt/contract_stats"
    if not isinstance(payload, list):
        raise GateMarketDataError(f"{endpoint}: payload must be a JSON list")

    points: list[OpenInterestPoint] = []
    for item in payload:
        if not isinstance(item, dict):
            raise GateMarketDataError(f"{endpoint}: malformed entry {item!r}, expected object")
        for key in ("time", "open_interest", "open_interest_usd"):
            if key not in item:
                raise GateMarketDataError(f"{endpoint}: missing field {key!r} in {item!r}")
        ts_sec = _parse_epoch_sec(item["time"], endpoint)
        try:
            obs_time = datetime.fromtimestamp(ts_sec, tz=UTC)
        except (ValueError, OverflowError, OSError) as exc:
            raise GateMarketDataError(f"{endpoint}: out-of-range timestamp {ts_sec!r}") from exc

        oi = _parse_non_negative_decimal(item["open_interest"], "open_interest", endpoint)
        oi_usd = _parse_non_negative_decimal(
            item["open_interest_usd"], "open_interest_usd", endpoint
        )
        lsr_taker = _parse_optional_non_negative_decimal(
            item.get("lsr_taker"), "lsr_taker", endpoint
        )
        lsr_account = _parse_optional_non_negative_decimal(
            item.get("lsr_account"), "lsr_account", endpoint
        )
        mark_price = _parse_optional_positive_decimal(
            item.get("mark_price"), "mark_price", endpoint
        )
        points.append(
            OpenInterestPoint(
                symbol=symbol,
                time=obs_time,
                open_interest=oi,
                open_interest_usd=oi_usd,
                lsr_taker=lsr_taker,
                lsr_account=lsr_account,
                mark_price=mark_price,
            )
        )

    points.sort(key=lambda p: p.time)
    seen_times: set[datetime] = set()
    for pt in points:
        if pt.time in seen_times:
            raise GateMarketDataError(f"{endpoint}: duplicate time {pt.time.isoformat()}")
        seen_times.add(pt.time)
    return tuple(points)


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

    def fetch_ticker(
        self,
        symbol: str,
        *,
        category: GateCategory = "linear",
        now: datetime | None = None,
    ) -> CryptoTick:
        """Fetch latest ticker snapshot from Gate.io public REST API."""
        gate_symbol = to_gate_symbol(symbol)
        now_utc = _require_utc(now, "now") if now is not None else datetime.now(UTC)

        if category == "linear":
            url = f"{self.base_url}/futures/usdt/tickers"
            payload = self._http_get(url, {"contract": gate_symbol})
            return parse_gate_futures_ticker(payload, now=now_utc)

        if category == "spot":
            url = f"{self.base_url}/spot/tickers"
            payload = self._http_get(url, {"currency_pair": gate_symbol})
            return parse_gate_spot_ticker(payload, now=now_utc)

        raise GateMarketDataError(f"unsupported category {category!r}")

    def fetch_spot_pair_rules(self, symbol: str) -> SpotPairRules:
        """Fetch live spot fee and order-size rules from `GET /spot/currency_pairs/{pair}`."""
        gate_pair = to_gate_symbol(symbol)
        url = f"{self.base_url}/spot/currency_pairs/{gate_pair}"
        payload = self._http_get(url, {})
        return parse_gate_spot_pair_rules(payload, symbol=symbol)

    def fetch_futures_contract_spec(self, symbol: str) -> FuturesContractSpec:
        """Fetch the contract's quanto multiplier and minimum order size (public, read-only)."""
        contract = to_gate_symbol(symbol)
        payload = self._http_get(f"{self.base_url}/futures/usdt/contracts/{contract}", {})
        return parse_gate_futures_contract(payload, symbol=symbol)

    def fetch_open_interest(
        self,
        symbol: str,
        *,
        interval: Literal["5m", "15m", "30m", "1h", "4h", "1d"] = "1h",
        limit: int = 100,
    ) -> tuple[OpenInterestPoint, ...]:
        """Fetch open-interest and LSR history from `GET /futures/usdt/contract_stats`."""
        gate_symbol = to_gate_symbol(symbol)
        if interval not in ("5m", "15m", "30m", "1h", "4h", "1d"):
            raise GateMarketDataError(f"unsupported contract_stats interval {interval!r}")
        if limit < 1:
            raise ValueError(f"limit must be >= 1, got {limit}")
        url = f"{self.base_url}/futures/usdt/contract_stats"
        params: dict[str, str | int] = {
            "contract": gate_symbol,
            "interval": interval,
            "limit": limit,
        }
        payload = self._http_get(url, params)
        return parse_gate_contract_stats(payload, symbol=symbol)


async def stream_gate_ticks(
    symbol: str,
    *,
    category: GateCategory = "linear",
    base_url: str = MAINNET_BASE_URL,
    interval_seconds: float = 1.0,
    timeout: float = 5.0,
    is_disconnected: Callable[[], Awaitable[bool]] | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> AsyncGenerator[CryptoTick | GateMarketDataError, None]:
    """Continuously poll Gate.io public ticker over a persistent keep-alive HTTP client.

    Yields `CryptoTick` on success or `GateMarketDataError` on transient HTTP/parse errors
    so callers (such as SSE routes) can report retrying status without terminating the stream.
    """
    gate_symbol = to_gate_symbol(symbol)
    if category == "linear":
        url = f"{base_url}/futures/usdt/tickers"
        params: dict[str, str] = {"contract": gate_symbol}
        parser = parse_gate_futures_ticker
    elif category == "spot":
        url = f"{base_url}/spot/tickers"
        params = {"currency_pair": gate_symbol}
        parser = parse_gate_spot_ticker
    else:
        raise GateMarketDataError(f"unsupported category {category!r}")

    owns_client = http_client is None
    client = http_client if http_client is not None else httpx.AsyncClient(timeout=timeout)
    try:
        while True:
            if is_disconnected is not None and await is_disconnected():
                break

            had_error = False
            item: CryptoTick | GateMarketDataError
            try:
                response = await client.get(url, params=params)
                response.raise_for_status()
                payload = response.json()
                item = parser(payload, now=datetime.now(UTC))
            except (httpx.HTTPError, ValueError) as exc:
                had_error = True
                item = GateMarketDataError(f"Gate.io request failed for {url}: {exc}")
            except GateMarketDataError as exc:
                had_error = True
                item = exc

            if is_disconnected is not None and await is_disconnected():
                break

            yield item

            if is_disconnected is not None and await is_disconnected():
                break

            delay = min(interval_seconds * 2, 5.0) if had_error else interval_seconds
            if delay > 0:
                await asyncio.sleep(delay)
    finally:
        if owns_client:
            await client.aclose()
