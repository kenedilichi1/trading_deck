"""SQLite adapter for IntelligenceStore (migration 0005_intelligence.sql)."""

import json
import sqlite3
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime

from desk.intelligence.domain.calendar import CalendarEvent
from desk.intelligence.domain.macro import CotObservation, RateObservation, RiskMoodObservation
from desk.intelligence.domain.news import NewsItem
from desk.intelligence.domain.shock import ShockAlert

_TABLES = (
    "news_items",
    "calendar_events",
    "rate_observations",
    "cot_observations",
    "risk_mood_observations",
    "shock_alerts",
)


def _fmt_utc(dt: datetime) -> str:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("datetime must be timezone-aware")
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


def _parse_utc(raw: str) -> datetime:
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError(f"stored timestamp must be timezone-aware: {raw!r}")
    return dt.astimezone(UTC)


class SqliteIntelligenceStore:
    """Idempotent SQLite persistence for news, calendar, macro observations, and shock alerts."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    @contextmanager
    def _write_tx(self) -> Generator[None]:
        if self._conn.in_transaction:
            yield
            return
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
            self._conn.execute("COMMIT")
        except BaseException:
            if self._conn.in_transaction:
                self._conn.execute("ROLLBACK")
            raise

    def save_news(self, items: Sequence[NewsItem]) -> int:
        if not items:
            return 0
        rows = [
            (
                item.item_id,
                item.source,
                _fmt_utc(item.published_at),
                _fmt_utc(item.fetched_at),
                item.title,
                item.summary,
                item.url,
                json.dumps(list(item.currencies)),
                json.dumps(list(item.event_tags)),
                item.tone_score,
                item.severity,
            )
            for item in items
        ]
        with self._write_tx():
            self._conn.executemany(
                "INSERT INTO news_items"
                " (item_id, source, published_at, fetched_at, title, summary, url,"
                "  currencies_json, event_tags_json, tone_score, severity)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (item_id) DO UPDATE SET"
                "  fetched_at = excluded.fetched_at,"
                "  title = excluded.title,"
                "  summary = excluded.summary,"
                "  url = excluded.url,"
                "  currencies_json = excluded.currencies_json,"
                "  event_tags_json = excluded.event_tags_json,"
                "  tone_score = excluded.tone_score,"
                "  severity = excluded.severity",
                rows,
            )
        return len(rows)

    def news_in_window(
        self,
        start: datetime,
        end: datetime,
        *,
        currency: str | None = None,
    ) -> tuple[NewsItem, ...]:
        rows = self._conn.execute(
            "SELECT item_id, source, published_at, fetched_at, title, summary, url,"
            "       currencies_json, event_tags_json, tone_score, severity"
            " FROM news_items"
            " WHERE published_at >= ? AND published_at <= ?"
            " ORDER BY published_at ASC, item_id ASC",
            (_fmt_utc(start), _fmt_utc(end)),
        ).fetchall()
        target_ccy = currency.strip().upper() if currency is not None else None
        out: list[NewsItem] = []
        for row in rows:
            currencies = tuple(str(c) for c in json.loads(row[7]))
            if target_ccy is not None and target_ccy not in {c.upper() for c in currencies}:
                continue
            out.append(
                NewsItem(
                    item_id=row[0],
                    source=row[1],
                    published_at=_parse_utc(row[2]),
                    fetched_at=_parse_utc(row[3]),
                    title=row[4],
                    summary=row[5],
                    url=row[6],
                    currencies=currencies,
                    event_tags=tuple(str(t) for t in json.loads(row[8])),
                    tone_score=float(row[9]),
                    severity=row[10],
                )
            )
        return tuple(out)

    def save_calendar_events(self, events: Sequence[CalendarEvent]) -> int:
        if not events:
            return 0
        rows = [
            (
                ev.event_id,
                ev.source,
                ev.currency.strip().upper(),
                ev.title,
                ev.impact,
                _fmt_utc(ev.scheduled_at),
                ev.actual,
                ev.forecast,
                ev.previous,
                ev.unit,
            )
            for ev in events
        ]
        with self._write_tx():
            self._conn.executemany(
                "INSERT INTO calendar_events"
                " (event_id, source, currency, title, impact, scheduled_at,"
                "  actual, forecast, previous, unit)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (event_id) DO UPDATE SET"
                "  impact = excluded.impact,"
                "  actual = excluded.actual,"
                "  forecast = excluded.forecast,"
                "  previous = excluded.previous,"
                "  unit = excluded.unit",
                rows,
            )
        return len(rows)

    def calendar_events_in_window(
        self,
        start: datetime,
        end: datetime,
        *,
        currency: str | None = None,
    ) -> tuple[CalendarEvent, ...]:
        if currency is not None:
            rows = self._conn.execute(
                "SELECT event_id, source, currency, title, impact, scheduled_at,"
                "       actual, forecast, previous, unit"
                " FROM calendar_events"
                " WHERE scheduled_at >= ? AND scheduled_at <= ? AND currency = ?"
                " ORDER BY scheduled_at ASC, event_id ASC",
                (_fmt_utc(start), _fmt_utc(end), currency.strip().upper()),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT event_id, source, currency, title, impact, scheduled_at,"
                "       actual, forecast, previous, unit"
                " FROM calendar_events"
                " WHERE scheduled_at >= ? AND scheduled_at <= ?"
                " ORDER BY scheduled_at ASC, event_id ASC",
                (_fmt_utc(start), _fmt_utc(end)),
            ).fetchall()
        return tuple(
            CalendarEvent(
                event_id=row[0],
                source=row[1],
                currency=row[2],
                title=row[3],
                impact=row[4],
                scheduled_at=_parse_utc(row[5]),
                actual=row[6],
                forecast=row[7],
                previous=row[8],
                unit=row[9],
            )
            for row in rows
        )

    def save_rates(self, observations: Sequence[RateObservation]) -> int:
        if not observations:
            return 0
        rows = [
            (
                obs.currency.strip().upper(),
                _fmt_utc(obs.observed_at),
                obs.source,
                obs.rate_pct,
            )
            for obs in observations
        ]
        with self._write_tx():
            self._conn.executemany(
                "INSERT INTO rate_observations (currency, observed_at, source, rate_pct)"
                " VALUES (?, ?, ?, ?)"
                " ON CONFLICT (currency, observed_at, source) DO UPDATE SET"
                "  rate_pct = excluded.rate_pct",
                rows,
            )
        return len(rows)

    def rates_up_to(
        self,
        at: datetime,
        *,
        currency: str | None = None,
    ) -> tuple[RateObservation, ...]:
        if currency is not None:
            rows = self._conn.execute(
                "SELECT currency, observed_at, rate_pct, source"
                " FROM rate_observations"
                " WHERE observed_at <= ? AND currency = ?"
                " ORDER BY observed_at ASC, source ASC",
                (_fmt_utc(at), currency.strip().upper()),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT currency, observed_at, rate_pct, source"
                " FROM rate_observations"
                " WHERE observed_at <= ?"
                " ORDER BY observed_at ASC, currency ASC, source ASC",
                (_fmt_utc(at),),
            ).fetchall()
        return tuple(
            RateObservation(
                currency=row[0],
                observed_at=_parse_utc(row[1]),
                rate_pct=float(row[2]),
                source=row[3],
            )
            for row in rows
        )

    def save_cot(self, observations: Sequence[CotObservation]) -> int:
        if not observations:
            return 0
        rows = [
            (
                obs.currency.strip().upper(),
                obs.report_date.isoformat(),
                _fmt_utc(obs.published_at),
                obs.net_noncommercial,
                obs.open_interest,
                obs.source,
            )
            for obs in observations
        ]
        with self._write_tx():
            self._conn.executemany(
                "INSERT INTO cot_observations"
                " (currency, report_date, published_at, net_noncommercial, open_interest, source)"
                " VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (currency, report_date) DO UPDATE SET"
                "  published_at = excluded.published_at,"
                "  net_noncommercial = excluded.net_noncommercial,"
                "  open_interest = excluded.open_interest,"
                "  source = excluded.source",
                rows,
            )
        return len(rows)

    def cot_up_to(
        self,
        at: datetime,
        *,
        currency: str | None = None,
    ) -> tuple[CotObservation, ...]:
        if currency is not None:
            rows = self._conn.execute(
                "SELECT currency, report_date, published_at, net_noncommercial,"
                "       open_interest, source"
                " FROM cot_observations"
                " WHERE published_at <= ? AND currency = ?"
                " ORDER BY published_at ASC, report_date ASC",
                (_fmt_utc(at), currency.strip().upper()),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT currency, report_date, published_at, net_noncommercial,"
                "       open_interest, source"
                " FROM cot_observations"
                " WHERE published_at <= ?"
                " ORDER BY published_at ASC, currency ASC, report_date ASC",
                (_fmt_utc(at),),
            ).fetchall()
        return tuple(
            CotObservation(
                currency=row[0],
                report_date=date.fromisoformat(row[1]),
                published_at=_parse_utc(row[2]),
                net_noncommercial=int(row[3]),
                open_interest=int(row[4]),
                source=row[5],
            )
            for row in rows
        )

    def save_risk_mood(self, observations: Sequence[RiskMoodObservation]) -> int:
        if not observations:
            return 0
        rows = [
            (
                obs.proxy_name.strip().upper(),
                _fmt_utc(obs.observed_at),
                obs.source,
                obs.value,
            )
            for obs in observations
        ]
        with self._write_tx():
            self._conn.executemany(
                "INSERT INTO risk_mood_observations (proxy_name, observed_at, source, value)"
                " VALUES (?, ?, ?, ?)"
                " ON CONFLICT (proxy_name, observed_at, source) DO UPDATE SET"
                "  value = excluded.value",
                rows,
            )
        return len(rows)

    def risk_mood_up_to(
        self,
        at: datetime,
        *,
        proxy_name: str | None = None,
    ) -> tuple[RiskMoodObservation, ...]:
        if proxy_name is not None:
            rows = self._conn.execute(
                "SELECT proxy_name, observed_at, value, source"
                " FROM risk_mood_observations"
                " WHERE observed_at <= ? AND proxy_name = ?"
                " ORDER BY observed_at ASC, source ASC",
                (_fmt_utc(at), proxy_name.strip().upper()),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT proxy_name, observed_at, value, source"
                " FROM risk_mood_observations"
                " WHERE observed_at <= ?"
                " ORDER BY observed_at ASC, proxy_name ASC, source ASC",
                (_fmt_utc(at),),
            ).fetchall()
        return tuple(
            RiskMoodObservation(
                proxy_name=row[0],
                observed_at=_parse_utc(row[1]),
                value=float(row[2]),
                source=row[3],
            )
            for row in rows
        )

    def save_shock_alert(self, alert: ShockAlert) -> None:
        with self._write_tx():
            self._conn.execute(
                "INSERT INTO shock_alerts"
                " (alert_id, currency, level, reasons_json, triggered_at, dispatched_at)"
                " VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT (alert_id) DO UPDATE SET"
                "  level = excluded.level,"
                "  reasons_json = excluded.reasons_json,"
                "  dispatched_at = excluded.dispatched_at",
                (
                    alert.alert_id,
                    alert.currency.strip().upper(),
                    alert.level,
                    json.dumps(list(alert.reasons)),
                    _fmt_utc(alert.triggered_at),
                    _fmt_utc(alert.dispatched_at) if alert.dispatched_at is not None else None,
                ),
            )

    def recent_shock_alerts(
        self,
        *,
        limit: int = 50,
        currency: str | None = None,
    ) -> tuple[ShockAlert, ...]:
        if currency is not None:
            rows = self._conn.execute(
                "SELECT alert_id, currency, level, reasons_json, triggered_at, dispatched_at"
                " FROM shock_alerts"
                " WHERE currency = ?"
                " ORDER BY triggered_at DESC, alert_id ASC"
                " LIMIT ?",
                (currency.strip().upper(), limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT alert_id, currency, level, reasons_json, triggered_at, dispatched_at"
                " FROM shock_alerts"
                " ORDER BY triggered_at DESC, alert_id ASC"
                " LIMIT ?",
                (limit,),
            ).fetchall()
        return tuple(
            ShockAlert(
                alert_id=row[0],
                currency=row[1],
                level=row[2],
                reasons=tuple(str(r) for r in json.loads(row[3])),
                triggered_at=_parse_utc(row[4]),
                dispatched_at=_parse_utc(row[5]) if row[5] is not None else None,
            )
            for row in rows
        )

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for table in _TABLES:
            row = self._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
            out[table] = int(row[0]) if row is not None else 0
        return out
