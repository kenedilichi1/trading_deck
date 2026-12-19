import lzma
import struct
from collections.abc import Callable
from datetime import date
from pathlib import Path

import httpx
import pandas as pd
import pytest

from desk.market_data.domain.bars import BAR_COLUMNS
from desk.market_data.infrastructure.dukascopy import (
    DukascopyFetchError,
    DukascopyFormatError,
    DukascopySource,
    day_url,
)

OLD_DAY = date(2024, 1, 9)
TODAY = date(2024, 6, 1)
YESTERDAY = date(2024, 5, 31)
BID_URL = "https://datafeed.dukascopy.com/datafeed/EURUSD/2024/00/09/BID_candles_min_1.bi5"
ASK_URL = "https://datafeed.dukascopy.com/datafeed/EURUSD/2024/00/09/ASK_candles_min_1.bi5"

Record = tuple[int, int, int, int, int, float]  # seconds, open, close, low, high, volume


def bi5(records: list[Record]) -> bytes:
    raw = b"".join(struct.pack(">5if", *r) for r in records)
    return lzma.compress(raw, format=lzma.FORMAT_ALONE)


BID: list[Record] = [
    (0, 110372, 110375, 110360, 110380, 1.5),
    (60, 110375, 110370, 110368, 110377, 2.25),
]
ASK: list[Record] = [
    (0, 110374, 110377, 110362, 110382, 1.0),
    (60, 110377, 110372, 110370, 110379, 2.0),
]


class Server:
    """A fake Dukascopy: maps URL -> (status, body) and records every request."""

    def __init__(self, files: dict[str, bytes | int | list[bytes | int]]) -> None:
        self.files = files
        self.requests: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requests.append(url)
        reply = self.files.get(url, 404)
        if isinstance(reply, list):
            reply = reply.pop(0) if len(reply) > 1 else reply[0]
        if isinstance(reply, int):
            return httpx.Response(reply)
        return httpx.Response(200, content=reply)


def source_for(
    server: Callable[[httpx.Request], httpx.Response],
    tmp_path: Path,
    sleeps: list[float] | None = None,
) -> DukascopySource:
    return DukascopySource(
        httpx.Client(transport=httpx.MockTransport(server)),
        tmp_path / "raw",
        retries=2,
        backoff_seconds=1.0,
        delay_seconds=0.25,
        sleep=(sleeps if sleeps is not None else []).append,
        today=lambda: TODAY,
    )


def test_url_uses_a_zero_based_month() -> None:
    assert day_url("EURUSD", OLD_DAY, "BID") == BID_URL
    assert day_url("USDJPY", date(2023, 12, 31), "ASK") == (
        "https://datafeed.dukascopy.com/datafeed/USDJPY/2023/11/31/ASK_candles_min_1.bi5"
    )


def test_bid_and_ask_files_are_decoded_and_joined_on_time(tmp_path: Path) -> None:
    server = Server({BID_URL: bi5(BID), ASK_URL: bi5(ASK)})

    bars = source_for(server, tmp_path).minute_bars("EURUSD", OLD_DAY)

    assert list(bars.columns) == list(BAR_COLUMNS)
    assert list(bars.index) == [
        pd.Timestamp("2024-01-09 00:00", tz="UTC"),
        pd.Timestamp("2024-01-09 00:01", tz="UTC"),
    ]
    first = bars.iloc[0]
    assert (first.bid_open, first.bid_high, first.bid_low, first.bid_close) == (
        1.10372,
        1.10380,
        1.10360,
        1.10375,
    )
    assert (first.ask_open, first.ask_high, first.ask_low, first.ask_close) == (
        1.10374,
        1.10382,
        1.10362,
        1.10377,
    )
    assert bars["volume"].tolist() == [1.5, 2.25]  # the bid file's volume
    assert server.requests == [BID_URL, ASK_URL]


def test_jpy_prices_use_three_digit_points(tmp_path: Path) -> None:
    base = "https://datafeed.dukascopy.com/datafeed/USDJPY/2024/00/09/"
    server = Server(
        {
            base + "BID_candles_min_1.bi5": bi5([(0, 145123, 145130, 145100, 145150, 3.0)]),
            base + "ASK_candles_min_1.bi5": bi5([(0, 145133, 145140, 145110, 145160, 3.0)]),
        }
    )
    bars = source_for(server, tmp_path).minute_bars("USDJPY", OLD_DAY)
    assert bars["bid_open"].iloc[0] == 145.123
    assert bars["ask_high"].iloc[0] == 145.160


def test_flat_minutes_without_volume_are_dropped(tmp_path: Path) -> None:
    flat_bid: Record = (120, 110370, 110370, 110370, 110370, 0.0)
    flat_ask: Record = (120, 110372, 110372, 110372, 110372, 0.0)
    server = Server({BID_URL: bi5([*BID, flat_bid]), ASK_URL: bi5([*ASK, flat_ask])})

    bars = source_for(server, tmp_path).minute_bars("EURUSD", OLD_DAY)

    assert len(bars) == 2


@pytest.mark.parametrize("missing", [404, b""])
def test_a_missing_or_empty_file_means_no_bars(tmp_path: Path, missing: bytes | int) -> None:
    server = Server({BID_URL: missing, ASK_URL: bi5(ASK)})

    bars = source_for(server, tmp_path).minute_bars("EURUSD", OLD_DAY)

    assert bars.empty
    assert list(bars.columns) == list(BAR_COLUMNS)
    assert server.requests == [BID_URL]


def test_bid_without_ask_is_an_error(tmp_path: Path) -> None:
    server = Server({BID_URL: bi5(BID)})
    with pytest.raises(DukascopyFormatError, match=r"ASK_candles_min_1\.bi5"):
        source_for(server, tmp_path).minute_bars("EURUSD", OLD_DAY)


def test_waits_politely_before_each_request(tmp_path: Path) -> None:
    sleeps: list[float] = []
    server = Server({BID_URL: bi5(BID), ASK_URL: bi5(ASK)})
    source_for(server, tmp_path, sleeps).minute_bars("EURUSD", OLD_DAY)
    assert sleeps == [0.25, 0.25]


def test_retries_server_errors_and_timeouts_with_backoff(tmp_path: Path) -> None:
    sleeps: list[float] = []
    calls = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        if str(request.url) == BID_URL:
            calls["n"] += 1
            if calls["n"] == 1:
                raise httpx.ReadTimeout("slow", request=request)
            if calls["n"] == 2:
                return httpx.Response(503)
            return httpx.Response(200, content=bi5(BID))
        return httpx.Response(200, content=bi5(ASK))

    bars = source_for(flaky, tmp_path, sleeps).minute_bars("EURUSD", OLD_DAY)

    assert len(bars) == 2
    assert calls["n"] == 3
    # polite delay, backoff 1s, polite delay, backoff 2s, polite delay, then the ASK file
    assert sleeps == [0.25, 1.0, 0.25, 2.0, 0.25, 0.25]


def test_gives_up_after_the_retries_and_names_the_file(tmp_path: Path) -> None:
    server = Server({BID_URL: 503})
    with pytest.raises(DukascopyFetchError, match=r"BID_candles_min_1\.bi5"):
        source_for(server, tmp_path).minute_bars("EURUSD", OLD_DAY)
    assert len(server.requests) == 3


def test_client_errors_other_than_404_are_not_retried(tmp_path: Path) -> None:
    server = Server({BID_URL: 403})
    with pytest.raises(DukascopyFetchError, match="403"):
        source_for(server, tmp_path).minute_bars("EURUSD", OLD_DAY)
    assert len(server.requests) == 1


def test_raw_files_are_cached_for_settled_days(tmp_path: Path) -> None:
    server = Server({BID_URL: bi5(BID), ASK_URL: bi5(ASK)})
    first = source_for(server, tmp_path).minute_bars("EURUSD", OLD_DAY)

    cached = tmp_path / "raw" / "EURUSD" / "2024" / "00" / "09" / "BID_candles_min_1.bi5"
    assert cached.read_bytes() == bi5(BID)

    server.requests.clear()
    again = source_for(server, tmp_path).minute_bars("EURUSD", OLD_DAY)
    assert server.requests == []
    pd.testing.assert_frame_equal(again, first)


def test_a_missing_file_for_a_settled_day_is_cached_as_empty(tmp_path: Path) -> None:
    server = Server({})
    source_for(server, tmp_path).minute_bars("EURUSD", OLD_DAY)
    server.requests.clear()

    assert source_for(server, tmp_path).minute_bars("EURUSD", OLD_DAY).empty
    assert server.requests == []


def test_recent_days_are_not_cached(tmp_path: Path) -> None:
    # Dukascopy may not have published yesterday yet; ask again next time.
    server = Server({})
    source = source_for(server, tmp_path)
    source.minute_bars("EURUSD", YESTERDAY)
    source.minute_bars("EURUSD", YESTERDAY)
    assert len(server.requests) == 2
    assert not (tmp_path / "raw").exists()


def test_bars_that_fail_validation_name_the_files(tmp_path: Path) -> None:
    # High below low: what a wrong field order would look like.
    swapped: list[Record] = [(0, 110372, 110375, 110380, 110360, 1.0)]
    server = Server({BID_URL: bi5(swapped), ASK_URL: bi5(ASK[:1])})
    with pytest.raises(DukascopyFormatError, match=r"BID_candles_min_1\.bi5.*field order"):
        source_for(server, tmp_path).minute_bars("EURUSD", OLD_DAY)


def test_a_body_that_is_not_whole_records_is_a_format_error(tmp_path: Path) -> None:
    server = Server({BID_URL: lzma.compress(b"x" * 25, format=lzma.FORMAT_ALONE)})
    with pytest.raises(DukascopyFormatError, match=r"BID_candles_min_1\.bi5"):
        source_for(server, tmp_path).minute_bars("EURUSD", OLD_DAY)


def test_a_body_that_is_not_lzma_is_a_format_error(tmp_path: Path) -> None:
    server = Server({BID_URL: b"<html>not a candle file</html>"})
    with pytest.raises(DukascopyFormatError, match=r"BID_candles_min_1\.bi5"):
        source_for(server, tmp_path).minute_bars("EURUSD", OLD_DAY)


def test_times_outside_the_day_are_a_format_error(tmp_path: Path) -> None:
    late: list[Record] = [(86_400, 110372, 110375, 110360, 110380, 1.0)]
    server = Server({BID_URL: bi5(late), ASK_URL: bi5(late)})
    with pytest.raises(DukascopyFormatError, match="seconds"):
        source_for(server, tmp_path).minute_bars("EURUSD", OLD_DAY)


def test_the_default_client_has_a_timeout() -> None:
    source = DukascopySource()
    assert source.client.timeout.read is not None
