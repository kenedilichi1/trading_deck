"""Offline tests for cTrader trendbar delta decoding and period mapping."""

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from desk.trading.infrastructure.ctrader.market_feed import (
    TRENDBAR_PERIODS,
    MarketFeedError,
    decode_trendbars,
)


def test_trendbar_periods_cover_all_requested_timeframes() -> None:
    assert set(TRENDBAR_PERIODS) == {"M1", "M5", "M15", "H1", "H4", "D1", "W1", "MN1"}


def test_decode_trendbars_converts_deltas_and_sorts_ascending() -> None:
    msg = {
        "payloadType": 2138,
        "payload": {
            "trendbar": [
                {
                    "utcTimestampInMinutes": 29_000_060,
                    "low": 110_000,
                    "deltaOpen": 10,
                    "deltaHigh": 50,
                    "deltaClose": 35,
                    "volume": 42,
                },
                {
                    "utcTimestampInMinutes": 29_000_000,
                    "low": 109_900,
                    "deltaOpen": 20,
                    "deltaHigh": 80,
                    "deltaClose": 60,
                    "volume": 100,
                },
            ]
        },
    }
    bars = decode_trendbars(msg, precision=5)
    assert len(bars) == 2
    assert bars[0].time < bars[1].time
    assert bars[0].time == datetime.fromtimestamp(29_000_000 * 60, tz=UTC)
    assert bars[0].low == Decimal("1.09900")
    assert bars[0].open == Decimal("1.09920")
    assert bars[0].high == Decimal("1.09980")
    assert bars[0].close == Decimal("1.09960")
    assert bars[0].volume == 100


def test_decode_trendbars_rejects_unexpected_payload_type() -> None:
    with pytest.raises(MarketFeedError, match="2138"):
        decode_trendbars({"payloadType": 9999, "payload": {}})


def test_decode_spot_event_parses_bid_and_ask() -> None:
    from desk.trading.infrastructure.ctrader.market_feed import decode_spot_event

    msg = {
        "payloadType": 2131,
        "payload": {
            "symbolId": 1,
            "bid": 110_010,
            "ask": 110_022,
            "timestamp": 1_766_598_000_000,
        },
    }
    tick = decode_spot_event(msg, precision=5)
    assert tick is not None
    assert tick.bid == Decimal("1.10010")
    assert tick.ask == Decimal("1.10022")
    assert decode_spot_event({"payloadType": 9999, "payload": {}}) is None
