from datetime import UTC, date, datetime, timedelta

from desk.intelligence.application.ingest import refresh_intelligence, snapshot_for_pair
from desk.intelligence.domain.calendar import CalendarEvent, make_event_id
from desk.intelligence.domain.macro import (
    CotObservation,
    RateObservation,
    RiskMoodObservation,
    SnapshotSettings,
)
from desk.intelligence.domain.news import NewsItem, classify_news
from desk.intelligence.infrastructure.sqlite_store import SqliteIntelligenceStore
from desk.shared.infrastructure.database import connect, migrate

T0 = datetime(2026, 6, 15, 14, 0, tzinfo=UTC)


def _store() -> SqliteIntelligenceStore:
    conn = connect(":memory:")
    migrate(conn)
    return SqliteIntelligenceStore(conn)


class _StaticNewsFeed:
    def __init__(self, source_name: str, items: tuple[NewsItem, ...]) -> None:
        self.source_name = source_name
        self._items = items

    def fetch(self, now: datetime) -> tuple[NewsItem, ...]:
        return self._items


class _FailingNewsFeed:
    source_name = "down_rss"

    def fetch(self, now: datetime) -> tuple[NewsItem, ...]:
        raise RuntimeError("503 service unavailable")


class _StaticRateFeed:
    def __init__(self, source_name: str, items: tuple[RateObservation, ...]) -> None:
        self.source_name = source_name
        self._items = items

    def fetch(self, now: datetime) -> tuple[RateObservation, ...]:
        return self._items


class _StaticCotFeed:
    def __init__(self, source_name: str, items: tuple[CotObservation, ...]) -> None:
        self.source_name = source_name
        self._items = items

    def fetch(self, now: datetime) -> tuple[CotObservation, ...]:
        return self._items


def test_refresh_intelligence_survives_feed_failure_and_is_idempotent() -> None:
    store = _store()
    item_a = classify_news(
        source="fed_rss",
        external_key="fed-1",
        published_at=T0 - timedelta(minutes=10),
        fetched_at=T0,
        title="Federal Reserve holds interest rates steady",
    )
    # Near-duplicate from another source within 2h on USD -> should be deduped
    item_dup = classify_news(
        source="wire_rss",
        external_key="wire-1",
        published_at=T0 - timedelta(minutes=5),
        fetched_at=T0,
        title="Federal Reserve holds interest rates steady!",
    )
    rate_usd = RateObservation(
        currency="USD",
        observed_at=T0 - timedelta(days=1),
        rate_pct=5.25,
        source="fred",
    )
    cot_eur = CotObservation(
        currency="EUR",
        report_date=date(2026, 6, 9),
        published_at=T0 - timedelta(days=3),
        net_noncommercial=50_000,
        open_interest=250_000,
        source="cftc_cot",
    )

    summary = refresh_intelligence(
        store,
        news_feeds=[
            _FailingNewsFeed(),
            _StaticNewsFeed("fed_rss", (item_a,)),
            _StaticNewsFeed("wire_rss", (item_dup,)),
        ],
        rate_feeds=[_StaticRateFeed("fred_usd", (rate_usd,))],
        cot_feeds=[_StaticCotFeed("cftc", (cot_eur,))],
        now=T0,
    )
    assert summary.news_saved == 1
    assert summary.rates_saved == 1
    assert summary.cot_saved == 1
    assert len(summary.errors) == 1
    assert "down_rss" in summary.errors[0]
    assert store.counts()["news_items"] == 1

    # Re-running is idempotent: row counts do not grow
    refresh_intelligence(
        store,
        news_feeds=[_StaticNewsFeed("fed_rss", (item_a,))],
        rate_feeds=[_StaticRateFeed("fred_usd", (rate_usd,))],
        cot_feeds=[_StaticCotFeed("cftc", (cot_eur,))],
        now=T0,
    )
    counts = store.counts()
    assert counts["news_items"] == 1
    assert counts["rate_observations"] == 1
    assert counts["cot_observations"] == 1


def test_refresh_intelligence_deduplicates_across_polls_against_existing_store() -> None:
    store = _store()
    first = classify_news(
        source="fed_rss",
        external_key="fed-100",
        published_at=T0 - timedelta(minutes=25),
        fetched_at=T0 - timedelta(minutes=20),
        title="Federal Reserve holds interest rates steady",
    )
    second_near_dup = classify_news(
        source="wire_rss",
        external_key="wire-200",
        published_at=T0 - timedelta(minutes=5),
        fetched_at=T0,
        title="Federal Reserve holds interest rates steady!",
    )

    s1 = refresh_intelligence(
        store,
        news_feeds=[_StaticNewsFeed("fed_rss", (first,))],
        now=T0 - timedelta(minutes=20),
    )
    assert s1.news_saved == 1
    assert store.counts()["news_items"] == 1

    s2 = refresh_intelligence(
        store,
        news_feeds=[_StaticNewsFeed("wire_rss", (second_near_dup,))],
        now=T0,
    )
    assert s2.news_saved == 0
    assert store.counts()["news_items"] == 1


def test_snapshot_for_pair_reads_point_in_time_state_from_store() -> None:
    store = _store()
    store.save_news(
        [
            classify_news(
                source="ecb_rss",
                external_key="ecb-1",
                published_at=T0 - timedelta(minutes=15),
                fetched_at=T0,
                title="ECB raises rates in hawkish rate decision",
            )
        ]
    )
    store.save_calendar_events(
        [
            CalendarEvent(
                event_id=make_event_id("bls", "USD", T0 + timedelta(minutes=10), "US CPI"),
                source="bls",
                currency="USD",
                title="US CPI",
                impact="high",
                scheduled_at=T0 + timedelta(minutes=10),
            )
        ]
    )
    store.save_rates(
        [
            RateObservation(
                currency="EUR",
                observed_at=T0 - timedelta(days=2),
                rate_pct=3.5,
                source="fred",
            ),
            RateObservation(
                currency="USD",
                observed_at=T0 - timedelta(days=2),
                rate_pct=5.0,
                source="fred",
            ),
        ]
    )
    store.save_risk_mood(
        [
            RiskMoodObservation(
                observed_at=T0 - timedelta(hours=1),
                proxy_name="VIX",
                value=14.0,
                source="cboe",
            )
        ]
    )

    snap = snapshot_for_pair(
        store,
        "EURUSD",
        T0,
        settings=SnapshotSettings(
            blackout_min_impact="high", blackout_minutes_before=30, blackout_minutes_after=15
        ),
    )
    assert snap.symbol == "EURUSD"
    assert snap.base_shock.level == "elevated"
    assert snap.quote_shock.level == "none"
    assert snap.base_blackout is False
    assert snap.quote_blackout is True
    assert snap.rate_diff_pct == -1.5
    assert snap.news_score > 0.0
    assert snap.risk_mood_score > 0.0
    assert snap.headline_count == 1


def test_refresh_corrects_the_classification_of_items_already_stored() -> None:
    store = _store()
    stale = NewsItem(
        item_id="fomc-1",
        source="fed_rss",
        published_at=T0 - timedelta(days=3),
        fetched_at=T0 - timedelta(days=3),
        title="Federal Reserve issues FOMC statement",
        summary="",
        url="https://www.federalreserve.gov/newsevents/pressreleases/monetary20260612a.htm",
        currencies=(),
        event_tags=(),
        tone_score=0.0,
        severity="normal",
    )
    store.save_news([stale])

    refresh_intelligence(store, news_feeds=[_StaticNewsFeed("fed_rss", ())], now=T0)

    [stored] = store.news_in_window(T0 - timedelta(days=10), T0)
    assert stored.item_id == "fomc-1"
    assert stored.currencies == ("USD",)
    assert stored.event_tags == ("rate_decision",)
    assert stored.severity == "elevated"
    assert stored.fetched_at == stale.fetched_at  # only the classification was redone
