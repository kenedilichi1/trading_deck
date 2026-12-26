"""What the intelligence refresh reads, and how the owner's risk policy shapes a snapshot.

One definition for the CLI and the dashboard's refresh job, so a source added here reaches both."""

from desk.intelligence.application.ports import CotFeed, NewsFeed, RateFeed
from desk.intelligence.domain.macro import SnapshotSettings
from desk.intelligence.infrastructure.cot_feed import CFTC_FIN_FUT_URL, HttpCftcCotFeed
from desk.intelligence.infrastructure.rate_feeds import FredRateFeed
from desk.intelligence.infrastructure.rss_feeds import (
    ecb_press_feed,
    fed_press_feed,
    fed_speeches_feed,
)
from desk.risk.domain.policy import NewsBlackout


def default_news_feeds() -> tuple[NewsFeed, ...]:
    """The official central-bank feeds: the Fed's monetary policy releases and speeches, and
    the ECB's press releases. The Fed's all-releases feed is left out on purpose: it is mostly
    routine supervisory notices that arrive in clusters, and a cluster of headlines counts
    toward a shock."""
    return (fed_press_feed(), fed_speeches_feed(), ecb_press_feed())


def default_rate_feeds() -> tuple[RateFeed, ...]:
    return (
        FredRateFeed(currency="USD", series_id="DFF"),
        FredRateFeed(currency="EUR", series_id="ECBDFR"),
    )


def default_cot_feeds() -> tuple[CotFeed, ...]:
    return (HttpCftcCotFeed(url=CFTC_FIN_FUT_URL),)


def default_intelligence_feeds() -> tuple[
    tuple[NewsFeed, ...], tuple[RateFeed, ...], tuple[CotFeed, ...]
]:
    return default_news_feeds(), default_rate_feeds(), default_cot_feeds()


def snapshot_settings(blackout: NewsBlackout) -> SnapshotSettings:
    """The policy's news blackout window, with every other setting at its default."""
    return SnapshotSettings(
        blackout_min_impact=blackout.impact,
        blackout_minutes_before=blackout.minutes_before,
        blackout_minutes_after=blackout.minutes_after,
    )
