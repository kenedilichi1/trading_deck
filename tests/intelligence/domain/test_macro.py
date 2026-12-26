from datetime import UTC, date, datetime, timedelta

from desk.intelligence.domain.calendar import CalendarEvent, make_event_id
from desk.intelligence.domain.macro import (
    CotObservation,
    RateObservation,
    RiskMoodObservation,
    SnapshotSettings,
    build_snapshot,
    rate_differential,
    score_news_bias,
    score_positioning,
    score_rate_differential,
    score_risk_mood,
)
from desk.intelligence.domain.news import NewsItem, make_item_id

T0 = datetime(2026, 6, 19, 16, 0, tzinfo=UTC)


def test_rate_differential_and_score_no_lookahead() -> None:
    rates = [
        RateObservation(
            currency="EUR",
            observed_at=T0 - timedelta(days=5),
            rate_pct=3.5,
            source="ecb",
        ),
        RateObservation(
            currency="USD",
            observed_at=T0 - timedelta(days=5),
            rate_pct=5.25,
            source="fred",
        ),
        # Future observation must be ignored
        RateObservation(
            currency="EUR",
            observed_at=T0 + timedelta(hours=1),
            rate_pct=6.0,
            source="ecb",
        ),
    ]
    diff = rate_differential(rates, "EUR", "USD", T0)
    assert diff == -1.75
    assert -1.0 <= score_rate_differential(diff) < 0.0
    assert score_rate_differential(None) == 0.0
    assert score_rate_differential(0.0) == 0.0
    assert 0.0 < score_rate_differential(2.0) <= 1.0
    assert rate_differential(rates, "GBP", "USD", T0) is None


def test_score_positioning_uses_published_at_not_report_date() -> None:
    # Report date is Tuesday, but published Friday 20:30 UTC (after T0 = Friday 16:00 UTC)
    unreleased_eur = CotObservation(
        currency="EUR",
        report_date=date(2026, 6, 16),
        published_at=datetime(2026, 6, 19, 20, 30, tzinfo=UTC),
        net_noncommercial=-200_000,
        open_interest=400_000,
        source="cftc",
    )
    released_eur = CotObservation(
        currency="EUR",
        report_date=date(2026, 6, 9),
        published_at=datetime(2026, 6, 12, 20, 30, tzinfo=UTC),
        net_noncommercial=120_000,
        open_interest=400_000,
        source="cftc",
    )
    released_usd = CotObservation(
        currency="USD",
        report_date=date(2026, 6, 9),
        published_at=datetime(2026, 6, 12, 20, 30, tzinfo=UTC),
        net_noncommercial=-40_000,
        open_interest=200_000,
        source="cftc",
    )

    score = score_positioning([unreleased_eur, released_eur, released_usd], "EUR", "USD", T0)
    # EUR ratio = +0.3, USD ratio = -0.2 => +0.5
    assert 0.0 < score <= 1.0
    assert abs(score - 0.5) < 1e-6

    # Zero open interest is handled safely
    zero_oi = CotObservation(
        currency="EUR",
        report_date=date(2026, 6, 9),
        published_at=T0 - timedelta(days=1),
        net_noncommercial=100,
        open_interest=0,
        source="cftc",
    )
    assert score_positioning([zero_oi], "EUR", "USD", T0) == 0.0


def test_score_risk_mood_direction_and_no_lookahead() -> None:
    high_vix = RiskMoodObservation(
        observed_at=T0 - timedelta(hours=1),
        proxy_name="VIX",
        value=35.0,
        source="cboe",
    )
    future_low_vix = RiskMoodObservation(
        observed_at=T0 + timedelta(minutes=1),
        proxy_name="VIX",
        value=11.0,
        source="cboe",
    )

    # Risk-off (VIX=35) is bearish AUDJPY and EURUSD
    audjpy_score = score_risk_mood([high_vix, future_low_vix], "AUD", "JPY", T0)
    eurusd_score = score_risk_mood([high_vix, future_low_vix], "EUR", "USD", T0)
    assert -1.0 <= audjpy_score < eurusd_score < 0.0

    # Risk-on (VIX=12) is bullish AUDJPY
    calm_vix = RiskMoodObservation(
        observed_at=T0,
        proxy_name="VIX",
        value=12.0,
        source="cboe",
    )
    assert 0.0 < score_risk_mood([calm_vix], "AUD", "JPY", T0) <= 1.0

    # No data -> 0.0
    assert score_risk_mood([future_low_vix], "EUR", "USD", T0) == 0.0


def test_score_news_bias_exponential_decay_and_no_lookahead() -> None:
    recent_eur_hawk = NewsItem(
        item_id=make_item_id("ecb", "1"),
        source="ecb",
        published_at=T0 - timedelta(hours=1),
        fetched_at=T0,
        title="ECB hawkish",
        summary="",
        url="",
        currencies=("EUR",),
        event_tags=("central_bank_speech",),
        tone_score=0.8,
        severity="normal",
    )
    old_eur_dove = NewsItem(
        item_id=make_item_id("ecb", "2"),
        source="ecb",
        published_at=T0 - timedelta(hours=72),
        fetched_at=T0,
        title="Old ECB dovish",
        summary="",
        url="",
        currencies=("EUR",),
        event_tags=("central_bank_speech",),
        tone_score=-0.8,
        severity="normal",
    )
    future_eur_dove = NewsItem(
        item_id=make_item_id("ecb", "3"),
        source="ecb",
        published_at=T0 + timedelta(minutes=5),
        fetched_at=T0,
        title="Future ECB dovish",
        summary="",
        url="",
        currencies=("EUR",),
        event_tags=(),
        tone_score=-1.0,
        severity="normal",
    )
    usd_dove = NewsItem(
        item_id=make_item_id("fed", "4"),
        source="fed",
        published_at=T0 - timedelta(hours=2),
        fetched_at=T0,
        title="Fed dovish",
        summary="",
        url="",
        currencies=("USD",),
        event_tags=(),
        tone_score=-0.4,
        severity="normal",
    )

    score = score_news_bias(
        [recent_eur_hawk, old_eur_dove, future_eur_dove, usd_dove],
        "EUR",
        "USD",
        T0,
        half_life_hours=24.0,
    )
    assert 0.0 < score <= 1.0


def test_build_snapshot_combines_all_point_in_time_signals() -> None:
    news = [
        NewsItem(
            item_id=make_item_id("ecb", "10"),
            source="ecb",
            published_at=T0 - timedelta(minutes=10),
            fetched_at=T0,
            title="ECB rate hike",
            summary="",
            url="",
            currencies=("EUR",),
            event_tags=("rate_decision",),
            tone_score=0.6,
            severity="elevated",
        ),
        NewsItem(
            item_id=make_item_id("fed", "future"),
            source="fed",
            published_at=T0 + timedelta(minutes=10),
            fetched_at=T0,
            title="Future Fed emergency",
            summary="",
            url="",
            currencies=("USD",),
            event_tags=("unscheduled",),
            tone_score=-0.9,
            severity="severe",
        ),
    ]
    cal = [
        CalendarEvent(
            event_id=make_event_id("bls", "USD", T0 + timedelta(minutes=10), "US CPI"),
            source="bls",
            currency="USD",
            title="US CPI",
            impact="high",
            scheduled_at=T0 + timedelta(minutes=10),
            actual=0.5,
            forecast=0.2,
        ),
        CalendarEvent(
            event_id=make_event_id("eurostat", "EUR", T0 - timedelta(hours=2), "EU CPI"),
            source="eurostat",
            currency="EUR",
            title="EU CPI",
            impact="high",
            scheduled_at=T0 - timedelta(hours=2),
            actual=0.4,
            forecast=0.2,
            previous=0.2,
        ),
    ]
    rates = [
        RateObservation(
            currency="EUR", observed_at=T0 - timedelta(days=1), rate_pct=3.5, source="ecb"
        ),
        RateObservation(
            currency="USD", observed_at=T0 - timedelta(days=1), rate_pct=5.0, source="fred"
        ),
    ]
    cot = [
        CotObservation(
            currency="EUR",
            report_date=date(2026, 6, 9),
            published_at=T0 - timedelta(days=7),
            net_noncommercial=50_000,
            open_interest=250_000,
            source="cftc",
        )
    ]
    mood = [
        RiskMoodObservation(
            observed_at=T0 - timedelta(hours=1), proxy_name="VIX", value=15.0, source="cboe"
        )
    ]

    snap = build_snapshot(
        "EURUSD",
        T0,
        news=news,
        calendar=cal,
        rates=rates,
        cot=cot,
        risk_mood=mood,
    )
    assert snap.symbol == "EURUSD"
    assert snap.as_of == T0
    assert snap.base_shock.level == "elevated"
    assert snap.quote_shock.level == "none"
    assert snap.base_blackout is False
    assert snap.quote_blackout is True
    assert snap.rate_diff_pct == -1.5
    assert -1.0 <= snap.rate_score < 0.0
    assert 0.0 < snap.calendar_score <= 1.0
    assert 0.0 < snap.news_score <= 1.0
    assert 0.0 < snap.positioning_score <= 1.0
    assert 0.0 < snap.risk_mood_score <= 1.0
    assert snap.headline_count == 1


def test_snapshot_settings_default_to_the_documented_values() -> None:
    settings = SnapshotSettings()
    assert settings.blackout_min_impact == "high"
    assert (settings.blackout_minutes_before, settings.blackout_minutes_after) == (30, 15)
    assert settings.shock_config is None
    assert settings.atr_move_multiple is None
    assert settings.spread_multiple is None
    assert settings.news_half_life_hours == 24.0
    assert settings.calendar_lookback_hours == 24.0


def test_a_narrower_blackout_window_in_the_settings_changes_the_snapshot() -> None:
    cpi = CalendarEvent(
        event_id=make_event_id("bls", "USD", T0 + timedelta(minutes=10), "US CPI"),
        source="bls",
        currency="USD",
        title="US CPI",
        impact="high",
        scheduled_at=T0 + timedelta(minutes=10),
        actual=None,
        forecast=None,
    )
    default = build_snapshot("EURUSD", T0, calendar=[cpi])
    narrow = build_snapshot(
        "EURUSD", T0, calendar=[cpi], settings=SnapshotSettings(blackout_minutes_before=5)
    )
    assert default.quote_blackout is True  # 10 minutes ahead is inside the 30-minute window
    assert narrow.quote_blackout is False  # but outside a 5-minute one
