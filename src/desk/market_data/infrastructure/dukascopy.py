"""MinuteBarSource on Dukascopy's free daily M1 candle files (one BID and one ASK per day).

Each file is LZMA-compressed 24-byte big-endian records: seconds from the UTC day start
(int32), open, close, low, high (int32 points), volume (float32). A point is
10**-digits of the instrument. The field order comes from public documentation and is
not yet checked against a live file; validation fails loudly if it is wrong.
"""

import lzma
import os
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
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

Side = Literal["BID", "ASK"]


class DukascopyFetchError(RuntimeError):
    pass


class DukascopyFormatError(ValueError):
    pass


def _file_path(symbol: str, day: date, side: Side) -> str:
    # Dukascopy months are zero-based: January is 00.
    return f"{symbol}/{day.year}/{day.month - 1:02d}/{day.day:02d}/{side}_candles_min_1.bi5"


def day_url(symbol: str, day: date, side: Side) -> str:
    return f"{BASE_URL}/{_file_path(symbol, day, side)}"


def _utc_today() -> date:
    return datetime.now(UTC).date()


class DukascopySource:
    def __init__(
        self,
        client: httpx.Client | None = None,
        cache_dir: Path = DEFAULT_CACHE_DIR,
        *,
        retries: int = 3,
        backoff_seconds: float = 1.0,
        delay_seconds: float = 0.5,
        sleep: Callable[[float], None] = time.sleep,
        today: Callable[[], date] = _utc_today,
    ) -> None:
        self.client = client or httpx.Client(timeout=30.0)
        self.cache_dir = cache_dir
        self.retries = retries
        self.backoff_seconds = backoff_seconds
        self.delay_seconds = delay_seconds
        self.sleep = sleep
        self.today = today

    def minute_bars(self, symbol: str, day: date) -> pd.DataFrame:
        digits = get_instrument(symbol).digits
        bid_url, ask_url = day_url(symbol, day, "BID"), day_url(symbol, day, "ASK")
        bid = decode_candles(self._raw(symbol, day, "BID"), day, digits, bid_url)
        if bid.empty:
            return empty_bars()
        ask = decode_candles(self._raw(symbol, day, "ASK"), day, digits, ask_url)
        if ask.empty:
            raise DukascopyFormatError(f"{ask_url}: no ASK bars for a day with {len(bid)} BID bars")
        try:
            return _join(bid, ask)
        except InvalidBars as e:
            raise DukascopyFormatError(
                f"{bid_url} + {ask_url}: decoded bars are invalid ({e}); the record "
                f"field order ({FIELD_ORDER}) is unverified against live files"
            ) from e

    def _raw(self, symbol: str, day: date, side: Side) -> bytes:
        """The raw .bi5 body; empty when Dukascopy has no file for that day."""
        cached = self.cache_dir / _file_path(symbol, day, side)
        if cached.exists():
            return cached.read_bytes()
        body = self._download(day_url(symbol, day, side))
        if day <= self.today() - _SETTLED_AFTER:
            cached.parent.mkdir(parents=True, exist_ok=True)
            tmp = cached.with_suffix(".tmp")
            tmp.write_bytes(body)
            os.replace(tmp, cached)
        return body

    def _download(self, url: str) -> bytes:
        problem = ""
        for attempt in range(self.retries + 1):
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
            if attempt < self.retries:
                self.sleep(self.backoff_seconds * 2**attempt)
        raise DukascopyFetchError(f"{url}: gave up after {self.retries + 1} attempts ({problem})")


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


def _join(bid: pd.DataFrame, ask: pd.DataFrame) -> pd.DataFrame:
    """Join BID and ASK on time, dropping flat filler minutes with no volume on either side."""
    joined = bid.add_prefix("bid_").join(ask.add_prefix("ask_"), how="inner")
    traded = (joined["bid_volume"] > 0) | (joined["ask_volume"] > 0)
    bars = joined[traded].rename(columns={"bid_volume": "volume"}).drop(columns="ask_volume")
    return validate_bars(bars)
