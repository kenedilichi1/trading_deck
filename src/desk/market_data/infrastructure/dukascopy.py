"""MinuteBarSource on Dukascopy's free daily M1 candle files (one BID and one ASK per day).

Each file is LZMA-compressed 24-byte big-endian records: seconds from the UTC day start
(int32), open, close, low, high (int32 points), volume (float32). A point is
10**-digits of the instrument. The field order comes from public documentation and is
not yet checked against a live file, so every decoded day is checked for the two ways a
wrong order shows up, and fails loudly naming the files:
- high/low inconsistent with open/close in most bars (a low/high/open/close mix-up);
- open and close swapped, which OHLC validation cannot see because it is symmetric in
  open and close. On real candles each minute opens near the previous minute's close, so
  median |open[t] - close[t-1]| is small next to the median body |close[t] - open[t]|.
A few bad bars among good ones, or a crossed quote (ask below bid), are reported as
invalid bars instead. Raw files are cached only after they decode and validate.
"""

import lzma
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Final, Literal

import httpx
import numpy as np
import pandas as pd

from desk.market_data.domain.bars import InvalidBars, empty_bars, validate_bars
from desk.market_data.domain.instrument import get_instrument
from desk.shared.infrastructure.paths import REPO_ROOT

BASE_URL: Final = "https://datafeed.dukascopy.com/datafeed"
DEFAULT_CACHE_DIR: Final = REPO_ROOT / "data" / "raw" / "dukascopy"
FIELD_ORDER: Final = "seconds, open, close, low, high, volume"
SOURCE_NAME: Final = "dukascopy"

_RECORD: Final = np.dtype(
    [
        ("seconds", ">i4"),
        ("open", ">i4"),
        ("close", ">i4"),
        ("low", ">i4"),
        ("high", ">i4"),
        ("volume", ">f4"),
    ]
)
_SECONDS_PER_DAY: Final = 86_400
_SETTLED_AFTER: Final = timedelta(days=2)  # days older than this are final on Dukascopy
# Field-order checks. A wrong low/high order breaks most bars, so a minority of
# inconsistent bars means bad bars, not a bad decoder.
_FIELD_ORDER_SHARE: Final = 0.5
# Open/close swap: max median |open[t] - close[t-1]| / median |close[t] - open[t]| over
# consecutive traded minutes, and the fewest consecutive pairs the ratio is trusted on.
MAX_CONTINUITY_RATIO: Final = 0.8
MIN_CONTINUITY_PAIRS: Final = 30
MAX_RETRY_AFTER_SECONDS: Final = 300.0
_ONE_MINUTE: Final = pd.Timedelta(minutes=1)
_SHOWN_TIMES: Final = 3

Side = Literal["BID", "ASK"]


class DukascopyFetchError(RuntimeError):
    pass


class DukascopyFormatError(ValueError):
    pass


@dataclass(frozen=True)
class _RawFile:
    body: bytes
    name: str  # the URL, plus the cache file when read from the cache
    cache_to: Path | None  # where to cache the body once it has decoded and validated


def _file_path(symbol: str, day: date, side: Side) -> str:
    # Dukascopy months are zero-based: January is 00.
    return f"{symbol}/{day.year}/{day.month - 1:02d}/{day.day:02d}/{side}_candles_min_1.bi5"


def day_url(symbol: str, day: date, side: Side) -> str:
    return f"{BASE_URL}/{_file_path(symbol, day, side)}"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _utc_today() -> date:
    return _utc_now().date()


class DukascopySource:
    name: Final = SOURCE_NAME

    def __init__(
        self,
        client: httpx.Client | None = None,
        cache_dir: Path = DEFAULT_CACHE_DIR,
        *,
        retries: int = 3,
        backoff_seconds: float = 1.0,
        delay_seconds: float = 0.5,
        max_retry_after_seconds: float = MAX_RETRY_AFTER_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
        today: Callable[[], date] = _utc_today,
        now: Callable[[], datetime] = _utc_now,
    ) -> None:
        self.client = client or httpx.Client(timeout=30.0)
        self.cache_dir = cache_dir
        self.retries = retries
        self.backoff_seconds = backoff_seconds
        self.delay_seconds = delay_seconds
        self.max_retry_after_seconds = max_retry_after_seconds
        self.sleep = sleep
        self.today = today
        self.now = now

    def minute_bars(self, symbol: str, day: date) -> pd.DataFrame:
        digits = get_instrument(symbol).digits
        bid_file = self._raw(symbol, day, "BID")
        bid = _checked_candles(bid_file, day, digits)
        if bid.empty:
            self._cache(bid_file)
            return empty_bars()
        ask_file = self._raw(symbol, day, "ASK")
        ask = _checked_candles(ask_file, day, digits)
        if ask.empty:
            raise DukascopyFormatError(
                f"{ask_file.name}: no ASK bars for a day with {len(bid)} BID bars"
            )
        bars = _join(bid, ask, f"{bid_file.name} + {ask_file.name}")
        _check_open_close_order(bars, {"bid": bid_file.name, "ask": ask_file.name})
        self._cache(bid_file)
        self._cache(ask_file)
        return bars

    def _raw(self, symbol: str, day: date, side: Side) -> _RawFile:
        """The raw .bi5 body; empty when Dukascopy has no file for that day."""
        url = day_url(symbol, day, side)
        cached = self.cache_dir / _file_path(symbol, day, side)
        if cached.exists():
            return _RawFile(cached.read_bytes(), f"{url} (cached at {cached})", None)
        settled = day <= self.today() - _SETTLED_AFTER
        return _RawFile(self._download(url), url, cached if settled else None)

    def _cache(self, raw: _RawFile) -> None:
        if raw.cache_to is None:
            return
        raw.cache_to.parent.mkdir(parents=True, exist_ok=True)
        tmp = raw.cache_to.with_suffix(".tmp")
        tmp.write_bytes(raw.body)
        os.replace(tmp, raw.cache_to)

    def _download(self, url: str) -> bytes:
        problem = ""
        for attempt in range(self.retries + 1):
            retry_after: float | None = None
            self.sleep(self.delay_seconds)
            try:
                response = self.client.get(url)
            except httpx.TransportError as e:
                problem = f"{type(e).__name__}: {e}"
            else:
                status = response.status_code
                if status == httpx.codes.NOT_FOUND:
                    return b""
                if response.is_success:
                    return response.content
                if status != httpx.codes.TOO_MANY_REQUESTS and status < 500:
                    raise DukascopyFetchError(f"{url}: HTTP {status}")
                problem = f"HTTP {status}"
                if status == httpx.codes.TOO_MANY_REQUESTS:
                    retry_after = _retry_after_seconds(
                        response.headers.get("Retry-After"), now=self.now()
                    )
                    if retry_after is not None and retry_after > self.max_retry_after_seconds:
                        raise DukascopyFetchError(
                            f"{url}: HTTP 429 (Retry-After {retry_after:.0f}s exceeds max"
                            f" {self.max_retry_after_seconds:.0f}s)"
                        )
            if attempt < self.retries:
                backoff = self.backoff_seconds * 2**attempt
                self.sleep(max(backoff, retry_after or 0.0))
        raise DukascopyFetchError(f"{url}: gave up after {self.retries + 1} attempts ({problem})")


def _retry_after_seconds(value: str | None, *, now: datetime) -> float | None:
    if value is None:
        return None
    try:
        return max(0.0, float(int(value)))
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(value)
        except (TypeError, ValueError, OverflowError):
            return None
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=UTC)
        return max(0.0, (retry_at - now).total_seconds())


def decode_candles(raw: bytes, day: date, digits: int, name: str) -> pd.DataFrame:
    """Decode one .bi5 candle file into open/high/low/close/volume columns by UTC time."""
    try:
        data = lzma.decompress(raw) if raw else b""
    except lzma.LZMAError as e:
        raise DukascopyFormatError(f"{name}: not an LZMA candle file ({e})") from e
    if len(data) % _RECORD.itemsize:
        raise DukascopyFormatError(
            f"{name}: {len(data)} bytes is not a whole number of {_RECORD.itemsize}-byte records"
        )
    records = np.frombuffer(data, dtype=_RECORD)
    seconds = records["seconds"].astype(np.int64)
    if ((seconds < 0) | (seconds >= _SECONDS_PER_DAY)).any():
        raise DukascopyFormatError(f"{name}: record seconds outside the day")
    index = pd.DatetimeIndex(
        pd.Timestamp(day, tz="UTC") + pd.to_timedelta(seconds, unit="s"), name="time"
    )
    scale = 10.0**digits
    columns = {f: records[f].astype(np.float64) / scale for f in ("open", "high", "low", "close")}
    return pd.DataFrame(columns | {"volume": records["volume"].astype(np.float64)}, index=index)


def _checked_candles(raw: _RawFile, day: date, digits: int) -> pd.DataFrame:
    candles = decode_candles(raw.body, day, digits, raw.name)
    _check_high_low(candles, raw.name)
    return candles


def _times(index: pd.Index) -> str:
    shown = ", ".join(f"{t:%Y-%m-%d %H:%M}" for t in index[:_SHOWN_TIMES])
    return shown + (f" and {len(index) - _SHOWN_TIMES} more" if len(index) > _SHOWN_TIMES else "")


def _check_high_low(candles: pd.DataFrame, name: str) -> None:
    """Most bars inconsistent means a wrong field order; a few means invalid bars."""
    o, h, low, c = (candles[f] for f in ("open", "high", "low", "close"))
    bad = (h < np.maximum(o, c)) | (low > np.minimum(o, c))
    if not bad.any():
        return
    moving = int((h != low).sum())
    if bad.sum() >= _FIELD_ORDER_SHARE * moving:
        raise DukascopyFormatError(
            f"{name}: {int(bad.sum())} of {moving} bars have high/low inconsistent with "
            f"open/close; the record field order ({FIELD_ORDER}) is suspected to be wrong"
        )
    raise DukascopyFormatError(
        f"{name}: invalid bar at {_times(candles.index[bad])}: high/low inconsistent "
        "with open/close"
    )


def _join(bid: pd.DataFrame, ask: pd.DataFrame, name: str) -> pd.DataFrame:
    """Join BID and ASK on time, dropping flat filler minutes with no volume on either side."""
    joined = bid.add_prefix("bid_").join(ask.add_prefix("ask_"), how="inner")
    traded = (joined["bid_volume"] > 0) | (joined["ask_volume"] > 0)
    bars = joined[traded].rename(columns={"bid_volume": "volume"}).drop(columns="ask_volume")
    for field in ("open", "high", "low", "close"):
        crossed = bars[f"ask_{field}"] < bars[f"bid_{field}"]
        if crossed.any():
            raise DukascopyFormatError(
                f"{name}: invalid bar at {_times(bars.index[crossed])}: ask_{field} below "
                f"bid_{field} (a crossed quote)"
            )
    try:
        return validate_bars(bars)
    except InvalidBars as e:
        raise DukascopyFormatError(f"{name}: invalid bars ({e})") from e


def continuity_ratio(opens: pd.Series, closes: pd.Series) -> float | None:
    """median |open[t] - close[t-1]| / median |close[t] - open[t]| over consecutive minutes.

    None when there are too few consecutive minutes, or every body is zero (then open and
    close are equal and their order cannot matter).
    """
    times = pd.DatetimeIndex(opens.index)
    consecutive = np.asarray(times[1:] - times[:-1] == _ONE_MINUTE)
    if consecutive.sum() < MIN_CONTINUITY_PAIRS:
        return None
    o, c = opens.to_numpy(), closes.to_numpy()
    gaps = np.abs(o[1:] - c[:-1])[consecutive]
    bodies = np.abs(c[1:] - o[1:])[consecutive]
    body = float(np.median(bodies))
    if body == 0.0:
        return None
    return float(np.median(gaps)) / body


def _check_open_close_order(bars: pd.DataFrame, names: dict[str, str]) -> None:
    suspects: list[str] = []
    for side, name in names.items():
        ratio = continuity_ratio(bars[f"{side}_open"], bars[f"{side}_close"])
        if ratio is not None and ratio > MAX_CONTINUITY_RATIO:
            suspects.append(f"{name} (ratio {ratio:.2f})")
    if suspects:
        raise DukascopyFormatError(
            f"{' and '.join(suspects)}: open and close look swapped: minutes open far from "
            f"the previous minute's close (median gap over median body above "
            f"{MAX_CONTINUITY_RATIO}); the record field order ({FIELD_ORDER}) is suspected "
            "to be wrong"
        )
