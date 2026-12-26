from datetime import UTC, datetime

import httpx

from desk.intelligence.infrastructure.rss_feeds import (
    HttpRssNewsFeed,
    ecb_press_feed,
    fed_press_feed,
    fed_speeches_feed,
    parse_rss_xml,
)

FETCHED_AT = datetime(2026, 6, 15, 15, 0, tzinfo=UTC)

FED_RSS_FIXTURE = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Federal Reserve Monetary Policy Press Releases</title>
    <item>
      <title>Federal Reserve issues FOMC statement: raises rates by 25 bps</title>
      <link>https://www.federalreserve.gov/newsevents/pressreleases/monetary20260615a.htm</link>
      <guid>fed-20260615a</guid>
      <description><![CDATA[<p>Inflation persists above expectations.</p>]]></description>
      <pubDate>Mon, 15 Jun 2026 14:00:00 GMT</pubDate>
    </item>
    <item>
      <title>Federal Reserve statistical release</title>
      <link>https://www.federalreserve.gov/newsevents/pressreleases/stat20260615b.htm</link>
      <pubDate>not-a-valid-date</pubDate>
    </item>
  </channel>
</rss>
"""

ECB_ATOM_FIXTURE = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>ECB Press Releases</title>
  <entry>
    <id>ecb-press-2026-01</id>
    <title>ECB delivers dovish rate cut amid eurozone slowdown</title>
    <link href="https://www.ecb.europa.eu/press/pr/date/2026/html/pr260615.en.html" />
    <updated>2026-06-15T12:15:00Z</updated>
    <summary>Deposit facility rate lowered.</summary>
  </entry>
</feed>
"""


def test_parse_rss_2_0_fixture_and_malformed_date_fallback() -> None:
    items = parse_rss_xml(FED_RSS_FIXTURE, "fed_rss", FETCHED_AT)
    assert len(items) == 2

    first = items[0]
    assert first.source == "fed_rss"
    assert first.published_at == datetime(2026, 6, 15, 14, 0, tzinfo=UTC)
    assert "USD" in first.currencies
    assert "rate_decision" in first.event_tags
    assert first.tone_score > 0.0
    assert first.severity == "elevated"
    assert "<p>" not in first.summary

    # Malformed pubDate falls back to fetched_at instead of crashing
    second = items[1]
    assert second.published_at == FETCHED_AT


def test_parse_atom_fixture() -> None:
    items = parse_rss_xml(ECB_ATOM_FIXTURE, "ecb_rss", FETCHED_AT)
    assert len(items) == 1
    item = items[0]
    assert item.published_at == datetime(2026, 6, 15, 12, 15, tzinfo=UTC)
    assert "EUR" in item.currencies
    assert item.tone_score < 0.0
    assert item.url.endswith("pr260615.en.html")


def test_http_rss_news_feed_uses_mock_transport_offline() -> None:
    transport = httpx.MockTransport(lambda req: httpx.Response(200, text=FED_RSS_FIXTURE))
    with httpx.Client(transport=transport) as client:
        feed = HttpRssNewsFeed(
            source_name="fed_rss",
            url="https://www.federalreserve.gov/feeds/press_monetary.xml",
            client=client,
        )
        items = feed.fetch(FETCHED_AT)
    assert len(items) == 2


def test_parse_rss_xml_strips_non_http_urls() -> None:
    malicious_rss = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <item>
      <title>Fed rate update</title>
      <link>javascript:alert(1)</link>
      <pubDate>Mon, 15 Jun 2026 14:00:00 GMT</pubDate>
    </item>
    <item>
      <title>ECB rate update</title>
      <link>data:text/html,&lt;script&gt;alert(1)&lt;/script&gt;</link>
      <pubDate>Mon, 15 Jun 2026 14:00:00 GMT</pubDate>
    </item>
  </channel>
</rss>
"""
    items = parse_rss_xml(malicious_rss, "wire", FETCHED_AT)
    assert len(items) == 2
    assert items[0].url == ""
    assert items[1].url == ""


def test_the_official_feeds_are_named_for_the_currency_they_speak_for() -> None:
    feeds = {
        feed.source_name: feed.url
        for feed in (
            fed_press_feed(),
            fed_speeches_feed(),
            ecb_press_feed(),
        )
    }
    assert feeds == {
        "fed_rss": "https://www.federalreserve.gov/feeds/press_monetary.xml",
        "fed_speech": "https://www.federalreserve.gov/feeds/speeches_and_testimony.xml",
        "ecb_rss": "https://www.ecb.europa.eu/rss/press.html",
    }
