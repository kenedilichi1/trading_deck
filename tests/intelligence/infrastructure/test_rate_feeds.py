from datetime import UTC, datetime

import httpx
import pytest

from desk.intelligence.infrastructure.rate_feeds import (
    FredRateFeed,
    parse_fred_csv,
    parse_rates_csv,
)

FRED_DFF_FIXTURE = """observation_date,DFF
2026-06-10,5.33
2026-06-11,.
2026-06-12,5.08
"""

GENERIC_RATES_FIXTURE = """currency,observed_at,rate_pct,source
EUR,2026-06-10T00:00:00Z,3.50,ecb_portal
USD,2026-06-10,5.25,fred
"""


def test_parse_fred_csv_skips_missing_dot_values_and_avoids_same_day_lookahead() -> None:
    obs = parse_fred_csv(FRED_DFF_FIXTURE, "usd", source="fred_dff")
    assert len(obs) == 2
    assert obs[0].currency == "USD"
    # Date-only row 2026-06-10 is stamped at 2026-06-11 00:00 UTC (no same-day lookahead)
    assert obs[0].observed_at == datetime(2026, 6, 11, 0, 0, tzinfo=UTC)
    assert obs[0].rate_pct == 5.33
    assert obs[1].observed_at == datetime(2026, 6, 13, 0, 0, tzinfo=UTC)
    assert obs[1].rate_pct == 5.08


def test_parse_generic_rates_csv() -> None:
    obs = parse_rates_csv(GENERIC_RATES_FIXTURE)
    assert len(obs) == 2
    assert obs[0].currency == "EUR"
    assert obs[0].observed_at == datetime(2026, 6, 10, 0, 0, tzinfo=UTC)
    assert obs[0].source == "ecb_portal"
    assert obs[1].currency == "USD"
    assert obs[1].observed_at == datetime(2026, 6, 11, 0, 0, tzinfo=UTC)
    assert obs[1].rate_pct == 5.25


def test_parse_rates_csv_rejects_missing_headers_and_incomplete_rows() -> None:
    with pytest.raises(ValueError, match="missing required columns"):
        parse_rates_csv("currency,observed_at\nUSD,2026-06-10\n")

    with pytest.raises(ValueError, match="rate_pct"):
        parse_rates_csv("currency,observed_at,rate_pct\nUSD,2026-06-10,\n")


def test_fred_rate_feed_offline_mock_transport() -> None:
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text=FRED_DFF_FIXTURE))
    with httpx.Client(transport=transport) as client:
        feed = FredRateFeed(currency="USD", series_id="DFF", client=client)
        obs = feed.fetch(datetime(2026, 6, 15, 0, 0, tzinfo=UTC))
    assert len(obs) == 2
    assert feed.source_name == "fred_dff"
