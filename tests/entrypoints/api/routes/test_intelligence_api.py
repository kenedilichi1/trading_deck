"""Offline API tests for /api/intelligence/* and POST /api/jobs/intelligence-refresh."""

import json
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from desk.entrypoints.api.app import AppConfig, create_app
from desk.intelligence.domain.calendar import CalendarEvent, make_event_id
from desk.intelligence.domain.macro import CotObservation, RateObservation
from desk.intelligence.domain.news import NewsItem, classify_news
from desk.intelligence.domain.shock import ShockAlert
from desk.intelligence.infrastructure.sqlite_store import SqliteIntelligenceStore
from desk.risk.infrastructure.policy_file import RiskPolicyError
from desk.shared.infrastructure.database import connect, migrate
from tests.risk.risk_fixtures import policy

NOW = datetime(2026, 3, 18, 14, 0, tzinfo=UTC)


class _StubNewsFeed:
    def __init__(self, source_name: str, items: tuple[NewsItem, ...] = (), *, fail: bool = False):
        self.source_name = source_name
        self._items = items
        self._fail = fail

    def fetch(self, now: datetime) -> tuple[NewsItem, ...]:
        del now
        if self._fail:
            raise RuntimeError("feed unreachable")
        return self._items


class _StubRateFeed:
    def __init__(self, source_name: str, items: tuple[RateObservation, ...] = ()):
        self.source_name = source_name
        self._items = items

    def fetch(self, now: datetime) -> tuple[RateObservation, ...]:
        del now
        return self._items


class _StubCotFeed:
    def __init__(self, source_name: str, items: tuple[CotObservation, ...] = ()):
        self.source_name = source_name
        self._items = items

    def fetch(self, now: datetime) -> tuple[CotObservation, ...]:
        del now
        return self._items


def _make_client(
    tmp_path: Path,
    *,
    news_feeds: tuple[_StubNewsFeed, ...] = (),
    rate_feeds: tuple[_StubRateFeed, ...] = (),
    cot_feeds: tuple[_StubCotFeed, ...] = (),
) -> TestClient:
    app = create_app(
        AppConfig(
            runtime_dir=tmp_path / "runtime",
            data_root=tmp_path / "data",
            policy_loader=lambda: policy(),
            frontend_dir=None,
            clock=lambda: NOW,
            intelligence_feeds_factory=lambda: (news_feeds, rate_feeds, cot_feeds),
        )
    )
    return TestClient(app, base_url="http://127.0.0.1:8765")


def _seed_desk_db(tmp_path: Path) -> SqliteIntelligenceStore:
    db = tmp_path / "runtime" / "desk.db"
    conn = connect(db)
    migrate(conn)
    return SqliteIntelligenceStore(conn)


# --- GET /api/intelligence/summary ---------------------------------------------------------


def test_summary_works_on_empty_db(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    resp = client.get("/api/intelligence/summary?symbol=EURUSD")
    assert resp.status_code == 200
    body = resp.json()
    assert body["symbol"] == "EURUSD"
    assert body["counts"] == {
        "news_items": 0,
        "calendar_events": 0,
        "rate_observations": 0,
        "cot_observations": 0,
        "risk_mood_observations": 0,
        "shock_alerts": 0,
    }
    snap = body["snapshot"]
    assert snap["base_shock"]["level"] == "none"
    assert snap["quote_shock"]["level"] == "none"
    assert snap["base_blackout"] is False
    assert snap["quote_blackout"] is False
    assert snap["rate_diff_pct"] is None
    assert body["recent_alerts"] == []


def test_summary_returns_populated_shock_blackout_scores_and_alerts(tmp_path: Path) -> None:
    store = _seed_desk_db(tmp_path)
    store.save_rates(
        [
            RateObservation(
                currency="EUR",
                observed_at=datetime(2026, 3, 1, 0, 0, tzinfo=UTC),
                rate_pct=3.5,
                source="fred_ecbdfr",
            ),
            RateObservation(
                currency="USD",
                observed_at=datetime(2026, 3, 1, 0, 0, tzinfo=UTC),
                rate_pct=5.0,
                source="fred_dff",
            ),
        ]
    )
    store.save_calendar_events(
        [
            CalendarEvent(
                event_id=make_event_id("cal", "USD", NOW + timedelta(minutes=10), "FOMC Rate"),
                source="cal",
                currency="USD",
                title="FOMC Rate",
                impact="high",
                scheduled_at=NOW + timedelta(minutes=10),
            )
        ]
    )
    store.save_news(
        [
            classify_news(
                source="fed_rss",
                external_key="emergency-1",
                published_at=NOW - timedelta(minutes=15),
                fetched_at=NOW,
                title="Federal Reserve emergency intervention amid sovereign default crisis",
            )
        ]
    )
    store.save_shock_alert(
        ShockAlert(
            alert_id="alert-1",
            currency="USD",
            level="severe",
            reasons=("severe headline",),
            triggered_at=NOW - timedelta(minutes=10),
        )
    )

    client = _make_client(tmp_path)
    resp = client.get("/api/intelligence/summary?symbol=EURUSD")
    assert resp.status_code == 200
    body = resp.json()
    assert body["counts"]["rate_observations"] == 2
    assert body["counts"]["calendar_events"] == 1
    assert body["counts"]["news_items"] == 1
    assert body["counts"]["shock_alerts"] == 1

    snap = body["snapshot"]
    assert snap["rate_diff_pct"] == -1.5
    assert snap["quote_blackout"] is True
    assert snap["base_blackout"] is False
    assert snap["quote_shock"]["level"] == "severe"
    assert snap["headline_count"] == 1
    assert len(body["recent_alerts"]) == 1
    assert body["recent_alerts"][0]["alert_id"] == "alert-1"


def test_summary_rejects_unknown_symbol(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    resp = client.get("/api/intelligence/summary?symbol=FAKEFX")
    assert resp.status_code == 422


# --- GET /api/intelligence/news ------------------------------------------------------------


def test_news_endpoint_filters_by_currency_severity_and_limit(tmp_path: Path) -> None:
    store = _seed_desk_db(tmp_path)
    store.save_news(
        [
            classify_news(
                source="fed_rss",
                external_key="n1",
                published_at=NOW - timedelta(hours=3),
                fetched_at=NOW,
                title="Federal Reserve publishes routine minutes",
            ),
            classify_news(
                source="ecb_rss",
                external_key="n2",
                published_at=NOW - timedelta(hours=2),
                fetched_at=NOW,
                title="ECB holds euro area policy steady",
            ),
            classify_news(
                source="fed_rss",
                external_key="n3",
                published_at=NOW - timedelta(hours=1),
                fetched_at=NOW,
                title="Federal Reserve emergency intervention amid sovereign default crisis",
            ),
        ]
    )

    client = _make_client(tmp_path)
    # Default: newest first
    all_resp = client.get("/api/intelligence/news?currency=&severity=&limit=50")
    assert all_resp.status_code == 200
    items = all_resp.json()["items"]
    assert len(items) == 3
    assert items[0]["published_at"] > items[1]["published_at"] > items[2]["published_at"]

    # Filter by currency (case-insensitive)
    eur_resp = client.get("/api/intelligence/news?currency=eur")
    assert eur_resp.status_code == 200
    assert len(eur_resp.json()["items"]) == 1
    assert "EUR" in eur_resp.json()["items"][0]["currencies"]

    # Filter by severity
    sev_resp = client.get("/api/intelligence/news?severity=severe")
    assert sev_resp.status_code == 200
    assert len(sev_resp.json()["items"]) == 1
    assert sev_resp.json()["items"][0]["severity"] == "severe"

    # Limit
    lim_resp = client.get("/api/intelligence/news?limit=2")
    assert lim_resp.status_code == 200
    assert len(lim_resp.json()["items"]) == 2


# --- GET /api/intelligence/calendar --------------------------------------------------------


def test_calendar_endpoint_returns_events_with_in_blackout_flag(tmp_path: Path) -> None:
    store = _seed_desk_db(tmp_path)
    store.save_calendar_events(
        [
            CalendarEvent(
                event_id=make_event_id("cal", "USD", NOW + timedelta(minutes=15), "US CPI"),
                source="cal",
                currency="USD",
                title="US CPI",
                impact="high",
                scheduled_at=NOW + timedelta(minutes=15),
            ),
            CalendarEvent(
                event_id=make_event_id("cal", "EUR", NOW + timedelta(days=3), "ECB Press"),
                source="cal",
                currency="EUR",
                title="ECB Press",
                impact="high",
                scheduled_at=NOW + timedelta(days=3),
            ),
            CalendarEvent(
                event_id=make_event_id("cal", "USD", NOW + timedelta(days=30), "Far Future"),
                source="cal",
                currency="USD",
                title="Far Future",
                impact="high",
                scheduled_at=NOW + timedelta(days=30),
            ),
        ]
    )

    client = _make_client(tmp_path)
    resp = client.get("/api/intelligence/calendar?days_ahead=14&days_back=2")
    assert resp.status_code == 200
    events = resp.json()["events"]
    assert len(events) == 2
    assert events[0]["title"] == "US CPI"
    assert events[0]["in_blackout"] is True
    assert events[1]["title"] == "ECB Press"
    assert events[1]["in_blackout"] is False


# --- POST /api/intelligence/calendar/import ------------------------------------------------


def test_calendar_import_csv_json_idempotent_and_rejects_invalid(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    csv_payload = {
        "format": "csv",
        "content": (
            "currency,title,impact,scheduled_at,actual,forecast,previous,unit\n"
            "USD,US NFP,high,2026-03-20T12:30:00Z,,180,175,K\n"
        ),
        "source": "bls_upload",
    }
    r1 = client.post("/api/intelligence/calendar/import", json=csv_payload)
    assert r1.status_code == 200
    assert r1.json() == {"saved": 1}

    # Re-importing the exact same CSV is idempotent.
    r2 = client.post("/api/intelligence/calendar/import", json=csv_payload)
    assert r2.status_code == 200
    assert r2.json() == {"saved": 1}

    json_payload = {
        "format": "json",
        "content": json.dumps(
            {
                "events": [
                    {
                        "currency": "EUR",
                        "title": "Eurostat CPI",
                        "impact": "high",
                        "scheduled_at": "2026-03-21T10:00:00Z",
                    }
                ]
            }
        ),
    }
    r3 = client.post("/api/intelligence/calendar/import", json=json_payload)
    assert r3.status_code == 200
    assert r3.json() == {"saved": 1}

    summary = client.get("/api/intelligence/summary?symbol=EURUSD").json()
    assert summary["counts"]["calendar_events"] == 2

    # Invalid input -> HTTP 422
    bad = client.post(
        "/api/intelligence/calendar/import",
        json={"format": "json", "content": "{not valid json"},
    )
    assert bad.status_code == 422


# --- POST /api/jobs/intelligence-refresh ---------------------------------------------------


def test_intelligence_refresh_job_runs_offline_feeds_and_records_counts(tmp_path: Path) -> None:
    item = classify_news(
        source="fed_rss",
        external_key="fed-refresh-1",
        published_at=NOW - timedelta(minutes=30),
        fetched_at=NOW,
        title="Federal Reserve policy statement",
    )
    rate = RateObservation(
        currency="USD",
        observed_at=datetime(2026, 3, 17, 0, 0, tzinfo=UTC),
        rate_pct=5.25,
        source="fred_dff",
    )
    cot = CotObservation(
        currency="EUR",
        report_date=date(2026, 3, 10),
        published_at=datetime(2026, 3, 13, 20, 30, tzinfo=UTC),
        net_noncommercial=12_000,
        open_interest=400_000,
        source="cftc_cot",
    )
    client = _make_client(
        tmp_path,
        news_feeds=(
            _StubNewsFeed("fed_rss", (item,)),
            _StubNewsFeed("ecb_rss", fail=True),
        ),
        rate_feeds=(_StubRateFeed("fred_dff", (rate,)),),
        cot_feeds=(_StubCotFeed("cftc_cot", (cot,)),),
    )

    resp = client.post("/api/jobs/intelligence-refresh")
    assert resp.status_code == 200
    job = resp.json()
    assert job["kind"] == "intelligence_refresh"

    # Poll until done (background worker runs immediately in-process).
    deadline = time.monotonic() + 5.0
    while job["status"] in ("queued", "running") and time.monotonic() < deadline:
        time.sleep(0.02)
        job = client.get(f"/api/jobs/{job['id']}").json()

    assert job["status"] == "done"
    assert job["result"]["news_saved"] == 1
    assert job["result"]["rates_saved"] == 1
    assert job["result"]["cot_saved"] == 1
    assert any("ecb_rss" in err for err in job["result"]["errors"])


# --- Audit regressions: fail-closed 503, bounded news window, sign-in CSRF gate ------------


def test_summary_and_calendar_fail_closed_with_503_on_invalid_risk_policy(tmp_path: Path) -> None:
    def broken_policy() -> object:
        raise RiskPolicyError("corrupt config/risk.yaml")

    app = create_app(
        AppConfig(
            runtime_dir=tmp_path / "runtime",
            data_root=tmp_path / "data",
            policy_loader=broken_policy,  # type: ignore[arg-type]
            frontend_dir=None,
            clock=lambda: NOW,
        )
    )
    client = TestClient(app, base_url="http://127.0.0.1:8765")

    r_sum = client.get("/api/intelligence/summary?symbol=EURUSD")
    assert r_sum.status_code == 503
    assert "invalid risk policy" in r_sum.json()["detail"].lower()

    r_cal = client.get("/api/intelligence/calendar")
    assert r_cal.status_code == 503
    assert "invalid risk policy" in r_cal.json()["detail"].lower()


def test_news_endpoint_bounds_query_window_by_days(tmp_path: Path) -> None:
    store = _seed_desk_db(tmp_path)
    store.save_news(
        [
            classify_news(
                source="fed_rss",
                external_key="recent-1",
                published_at=NOW - timedelta(days=2),
                fetched_at=NOW,
                title="Federal Reserve recent statement",
            ),
            classify_news(
                source="fed_rss",
                external_key="old-1",
                published_at=NOW - timedelta(days=90),
                fetched_at=NOW,
                title="Federal Reserve old archive statement",
            ),
        ]
    )

    client = _make_client(tmp_path)
    r_default = client.get("/api/intelligence/news?days=30")
    assert r_default.status_code == 200
    assert len(r_default.json()["items"]) == 1
    assert r_default.json()["items"][0]["title"] == "Federal Reserve recent statement"

    r_wide = client.get("/api/intelligence/news?days=120")
    assert r_wide.status_code == 200
    assert len(r_wide.json()["items"]) == 2


def test_mutating_intelligence_endpoints_require_session_when_sign_in_enabled(
    tmp_path: Path,
) -> None:
    app = create_app(
        AppConfig(
            runtime_dir=tmp_path / "runtime",
            data_root=tmp_path / "data",
            policy_loader=lambda: policy(),
            frontend_dir=None,
            clock=lambda: NOW,
            require_sign_in=True,
            session_token="test-secret-token",
            intelligence_feeds_factory=lambda: ((), (), ()),
        )
    )
    client = TestClient(app, base_url="http://127.0.0.1:8765")

    r_import = client.post(
        "/api/intelligence/calendar/import",
        json={"format": "json", "content": "[]"},
    )
    assert r_import.status_code in (401, 403)

    r_refresh = client.post("/api/jobs/intelligence-refresh")
    assert r_refresh.status_code in (401, 403)
