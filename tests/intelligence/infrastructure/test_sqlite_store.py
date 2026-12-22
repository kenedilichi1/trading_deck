from datetime import UTC, date, datetime, timedelta

import pytest

from desk.intelligence.domain.calendar import CalendarEvent, make_event_id
from desk.intelligence.domain.macro import CotObservation, RateObservation, RiskMoodObservation
from desk.intelligence.domain.news import classify_news
from desk.intelligence.domain.shock import ShockAlert
from desk.intelligence.infrastructure.sqlite_store import SqliteIntelligenceStore
from desk.shared.infrastructure.database import connect, migrate

T0 = datetime(2026, 6, 15, 14, 0, tzinfo=UTC)


def _store() -> SqliteIntelligenceStore:
    conn = connect(":memory:")
    migrate(conn)
    return SqliteIntelligenceStore(conn)


def test_empty_store_returns_empty_and_zero_counts() -> None:
    store = _store()
    assert store.counts() == {
        "news_items": 0,
        "calendar_events": 0,
        "rate_observations": 0,
        "cot_observations": 0,
        "risk_mood_observations": 0,
        "shock_alerts": 0,
    }
    assert store.news_in_window(T0 - timedelta(hours=1), T0) == ()
    assert store.calendar_events_in_window(T0 - timedelta(hours=1), T0) == ()
    assert store.rates_up_to(T0) == ()
    assert store.cot_up_to(T0) == ()
    assert store.risk_mood_up_to(T0) == ()
    assert store.recent_shock_alerts() == ()


def test_idempotent_upserts_and_point_in_time_queries() -> None:
    store = _store()

    n1 = classify_news(
        source="fed_rss",
        external_key="1",
        published_at=T0 - timedelta(minutes=20),
        fetched_at=T0,
        title="Federal Reserve holds rates",
    )
    n_future = classify_news(
        source="ecb_rss",
        external_key="2",
        published_at=T0 + timedelta(minutes=5),
        fetched_at=T0,
        title="ECB raises rates",
    )
    store.save_news([n1, n_future])
    store.save_news([n1])  # idempotent upsert
    assert store.counts()["news_items"] == 2
    assert store.news_in_window(T0 - timedelta(hours=1), T0) == (n1,)
    assert store.news_in_window(T0 - timedelta(hours=1), T0, currency="USD") == (n1,)
    assert store.news_in_window(T0 - timedelta(hours=1), T0, currency="EUR") == ()

    ev1 = CalendarEvent(
        event_id=make_event_id("bls", "USD", T0, "US CPI"),
        source="bls",
        currency="USD",
        title="US CPI",
        impact="high",
        scheduled_at=T0,
        actual=0.3,
        forecast=0.2,
        previous=0.2,
        unit="%",
    )
    store.save_calendar_events([ev1, ev1])
    assert store.counts()["calendar_events"] == 1
    assert store.calendar_events_in_window(T0 - timedelta(minutes=5), T0, currency="usd") == (ev1,)

    r1 = RateObservation(
        currency="USD",
        observed_at=T0 - timedelta(days=1),
        rate_pct=5.25,
        source="fred",
    )
    r_future = RateObservation(
        currency="USD",
        observed_at=T0 + timedelta(days=1),
        rate_pct=5.50,
        source="fred",
    )
    store.save_rates([r1, r_future])
    store.save_rates([r1])
    assert store.counts()["rate_observations"] == 2
    assert store.rates_up_to(T0, currency="USD") == (r1,)

    c1 = CotObservation(
        currency="EUR",
        report_date=date(2026, 6, 9),
        published_at=T0 - timedelta(days=3),
        net_noncommercial=80_000,
        open_interest=300_000,
        source="cftc",
    )
    c_future = CotObservation(
        currency="EUR",
        report_date=date(2026, 6, 16),
        published_at=T0 + timedelta(days=4),
        net_noncommercial=-10_000,
        open_interest=300_000,
        source="cftc",
    )
    store.save_cot([c1, c_future])
    store.save_cot([c1])
    assert store.counts()["cot_observations"] == 2
    assert store.cot_up_to(T0, currency="EUR") == (c1,)

    m1 = RiskMoodObservation(
        observed_at=T0 - timedelta(hours=1),
        proxy_name="VIX",
        value=18.5,
        source="cboe",
    )
    store.save_risk_mood([m1, m1])
    assert store.counts()["risk_mood_observations"] == 1
    assert store.risk_mood_up_to(T0, proxy_name="VIX") == (m1,)

    alert = ShockAlert(
        alert_id="a-1",
        currency="USD",
        level="severe",
        reasons=("Unscheduled Fed cut",),
        triggered_at=T0,
    )
    store.save_shock_alert(alert)
    store.save_shock_alert(alert)
    assert store.counts()["shock_alerts"] == 1
    assert store.recent_shock_alerts(currency="USD") == (alert,)


def test_naive_timestamp_in_db_raises_value_error() -> None:
    conn = connect(":memory:")
    migrate(conn)
    conn.execute(
        "INSERT INTO calendar_events"
        " (event_id, source, currency, title, impact, scheduled_at, unit)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("bad-1", "manual", "USD", "US CPI", "high", "2026-06-15T14:00:00", "%"),
    )
    store = SqliteIntelligenceStore(conn)
    with pytest.raises(ValueError, match="timezone-aware"):
        store.calendar_events_in_window(T0 - timedelta(hours=1), T0 + timedelta(hours=1))
