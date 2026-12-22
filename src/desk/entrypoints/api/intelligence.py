"""Intelligence HTTP routes for the dashboard News page:
`GET /api/intelligence/summary`, `GET /api/intelligence/news`, `GET /api/intelligence/calendar`,
`POST /api/intelligence/calendar/import`, and `POST /api/jobs/intelligence-refresh`.
"""

from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from desk.entrypoints.api.jobs import IntelligenceRefreshJob, Job, JobManager
from desk.intelligence.application.ingest import snapshot_for_pair
from desk.intelligence.domain.calendar import ImpactLevel, is_in_blackout
from desk.intelligence.domain.news import NewsSeverity
from desk.intelligence.domain.shock import ShockLevel
from desk.intelligence.infrastructure.calendar_io import parse_calendar_csv, parse_calendar_json
from desk.intelligence.infrastructure.sqlite_store import SqliteIntelligenceStore
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.risk.domain.policy import NewsBlackout, RiskPolicy
from desk.risk.infrastructure.policy_file import RiskPolicyError
from desk.shared.infrastructure.database import connect, migrate

_MAX_CALENDAR_UPLOAD_CHARS: Final = 5 * 1024 * 1024  # 5 MB
_VALID_SEVERITIES: Final = frozenset({"normal", "elevated", "severe"})


class ShockView(BaseModel):
    currency: str
    level: ShockLevel
    reasons: list[str]
    evaluated_at: datetime


class SnapshotView(BaseModel):
    base_shock: ShockView
    quote_shock: ShockView
    base_blackout: bool
    quote_blackout: bool
    rate_diff_pct: float | None
    rate_score: float
    calendar_score: float
    news_score: float
    positioning_score: float
    risk_mood_score: float
    headline_count: int


class ShockAlertView(BaseModel):
    alert_id: str
    currency: str
    level: ShockLevel
    reasons: list[str]
    triggered_at: datetime
    dispatched_at: datetime | None


class IntelligenceSummaryResponse(BaseModel):
    symbol: str
    as_of: datetime
    counts: dict[str, int]
    snapshot: SnapshotView
    recent_alerts: list[ShockAlertView]


class NewsItemView(BaseModel):
    item_id: str
    source: str
    published_at: datetime
    fetched_at: datetime
    title: str
    summary: str
    url: str
    currencies: list[str]
    event_tags: list[str]
    tone_score: float
    severity: NewsSeverity


class NewsListResponse(BaseModel):
    items: list[NewsItemView]


class CalendarEventView(BaseModel):
    event_id: str
    source: str
    currency: str
    title: str
    impact: ImpactLevel
    scheduled_at: datetime
    actual: float | None
    forecast: float | None
    previous: float | None
    unit: str
    in_blackout: bool


class CalendarListResponse(BaseModel):
    events: list[CalendarEventView]


class CalendarImportRequest(BaseModel):
    format: Literal["csv", "json"]
    content: str = Field(min_length=1, max_length=_MAX_CALENDAR_UPLOAD_CHARS)
    source: str = Field(default="calendar_upload", min_length=1, max_length=100)


class CalendarImportResponse(BaseModel):
    saved: int


@contextmanager
def _intelligence_store(desk_db_path: Path) -> Generator[SqliteIntelligenceStore]:
    conn = connect(desk_db_path)
    try:
        migrate(conn)
        yield SqliteIntelligenceStore(conn)
    finally:
        conn.close()


def _load_blackout_policy(policy_loader: Callable[[], RiskPolicy]) -> NewsBlackout:
    try:
        return policy_loader().news_blackout
    except RiskPolicyError as e:
        raise HTTPException(status_code=503, detail=f"invalid risk policy: {e}") from e


def _normalize_optional(value: str | None, *, upper: bool = False) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    if not stripped:
        return None
    return stripped.upper() if upper else stripped.lower()


def _build_summary(
    desk_db_path: Path,
    symbol: str,
    now: datetime,
    blackout: NewsBlackout,
) -> IntelligenceSummaryResponse:
    sym = symbol.strip().upper()
    if sym not in INSTRUMENTS:
        raise HTTPException(status_code=422, detail=f"unknown symbol {symbol!r}")
    with _intelligence_store(desk_db_path) as store:
        counts = store.counts()
        snap = snapshot_for_pair(
            store,
            sym,
            now,
            min_impact=blackout.impact,
            minutes_before=blackout.minutes_before,
            minutes_after=blackout.minutes_after,
        )
        alerts = store.recent_shock_alerts(limit=10)

    return IntelligenceSummaryResponse(
        symbol=snap.symbol,
        as_of=snap.as_of,
        counts=counts,
        snapshot=SnapshotView(
            base_shock=ShockView(
                currency=snap.base_shock.currency,
                level=snap.base_shock.level,
                reasons=list(snap.base_shock.reasons),
                evaluated_at=snap.base_shock.evaluated_at,
            ),
            quote_shock=ShockView(
                currency=snap.quote_shock.currency,
                level=snap.quote_shock.level,
                reasons=list(snap.quote_shock.reasons),
                evaluated_at=snap.quote_shock.evaluated_at,
            ),
            base_blackout=snap.base_blackout,
            quote_blackout=snap.quote_blackout,
            rate_diff_pct=snap.rate_diff_pct,
            rate_score=snap.rate_score,
            calendar_score=snap.calendar_score,
            news_score=snap.news_score,
            positioning_score=snap.positioning_score,
            risk_mood_score=snap.risk_mood_score,
            headline_count=snap.headline_count,
        ),
        recent_alerts=[
            ShockAlertView(
                alert_id=a.alert_id,
                currency=a.currency,
                level=a.level,
                reasons=list(a.reasons),
                triggered_at=a.triggered_at,
                dispatched_at=a.dispatched_at,
            )
            for a in alerts
        ],
    )


def _build_news(
    desk_db_path: Path,
    *,
    currency: str | None,
    severity: str | None,
    days: int,
    limit: int,
    now: datetime,
) -> NewsListResponse:
    clean_ccy = _normalize_optional(currency, upper=True)
    clean_sev = _normalize_optional(severity, upper=False)
    if clean_sev is not None and clean_sev not in _VALID_SEVERITIES:
        raise HTTPException(
            status_code=422,
            detail=f"invalid severity {severity!r}: expected normal, elevated, or severe",
        )
    start = now - timedelta(days=days)
    end = now + timedelta(minutes=5)
    with _intelligence_store(desk_db_path) as store:
        raw = store.news_in_window(start, end, currency=clean_ccy)

    newest_first = sorted(raw, key=lambda item: (item.published_at, item.item_id), reverse=True)
    if clean_sev is not None:
        newest_first = [item for item in newest_first if item.severity == clean_sev]
    return NewsListResponse(
        items=[
            NewsItemView(
                item_id=item.item_id,
                source=item.source,
                published_at=item.published_at,
                fetched_at=item.fetched_at,
                title=item.title,
                summary=item.summary,
                url=item.url,
                currencies=list(item.currencies),
                event_tags=list(item.event_tags),
                tone_score=item.tone_score,
                severity=item.severity,
            )
            for item in newest_first[:limit]
        ]
    )


def _build_calendar(
    desk_db_path: Path,
    *,
    currency: str | None,
    days_ahead: int,
    days_back: int,
    now: datetime,
    blackout: NewsBlackout,
) -> CalendarListResponse:
    clean_ccy = _normalize_optional(currency, upper=True)
    start = now - timedelta(days=days_back)
    end = now + timedelta(days=days_ahead)
    with _intelligence_store(desk_db_path) as store:
        events = store.calendar_events_in_window(start, end, currency=clean_ccy)

    return CalendarListResponse(
        events=[
            CalendarEventView(
                event_id=ev.event_id,
                source=ev.source,
                currency=ev.currency,
                title=ev.title,
                impact=ev.impact,
                scheduled_at=ev.scheduled_at,
                actual=ev.actual,
                forecast=ev.forecast,
                previous=ev.previous,
                unit=ev.unit,
                in_blackout=is_in_blackout(
                    (ev,),
                    ev.currency,
                    now,
                    min_impact=blackout.impact,
                    minutes_before=blackout.minutes_before,
                    minutes_after=blackout.minutes_after,
                ),
            )
            for ev in events
        ]
    )


def _import_calendar(desk_db_path: Path, body: CalendarImportRequest) -> CalendarImportResponse:
    parser = parse_calendar_json if body.format == "json" else parse_calendar_csv
    try:
        events = parser(body.content, source=body.source)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e

    with _intelligence_store(desk_db_path) as store:
        saved = store.save_calendar_events(events)
    return CalendarImportResponse(saved=saved)


def intelligence_router(
    desk_db_path: Path,
    *,
    policy_loader: Callable[[], RiskPolicy],
    clock: Callable[[], datetime],
    jobs: JobManager,
    write: Callable[..., None],
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/intelligence/summary")
    def get_summary(
        symbol: Annotated[str, Query(min_length=1, max_length=20)] = "EURUSD",
    ) -> IntelligenceSummaryResponse:
        return _build_summary(desk_db_path, symbol, clock(), _load_blackout_policy(policy_loader))

    @router.get("/api/intelligence/news")
    def get_news(
        currency: str | None = None,
        severity: str | None = None,
        days: Annotated[int, Query(ge=1, le=365)] = 30,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
    ) -> NewsListResponse:
        return _build_news(
            desk_db_path,
            currency=currency,
            severity=severity,
            days=days,
            limit=limit,
            now=clock(),
        )

    @router.get("/api/intelligence/calendar")
    def get_calendar(
        currency: str | None = None,
        days_ahead: Annotated[int, Query(ge=0, le=365)] = 14,
        days_back: Annotated[int, Query(ge=0, le=365)] = 2,
    ) -> CalendarListResponse:
        return _build_calendar(
            desk_db_path,
            currency=currency,
            days_ahead=days_ahead,
            days_back=days_back,
            now=clock(),
            blackout=_load_blackout_policy(policy_loader),
        )

    @router.post("/api/intelligence/calendar/import", dependencies=[Depends(write)])
    def import_calendar(body: CalendarImportRequest) -> CalendarImportResponse:
        return _import_calendar(desk_db_path, body)

    @router.post("/api/jobs/intelligence-refresh", dependencies=[Depends(write)])
    def start_intelligence_refresh() -> Job:
        """Queue a background job to refresh official news, rate, and COT feeds."""
        return jobs.submit(IntelligenceRefreshJob(kind="intelligence_refresh"))

    return router
