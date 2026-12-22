from datetime import UTC, datetime

from desk.intelligence.application.alerts import record_and_dispatch_shock
from desk.intelligence.domain.shock import ShockAlert, ShockAssessment
from desk.intelligence.infrastructure.sqlite_store import SqliteIntelligenceStore
from desk.shared.infrastructure.database import connect, migrate

T0 = datetime(2026, 6, 15, 14, 0, tzinfo=UTC)


def _store() -> SqliteIntelligenceStore:
    conn = connect(":memory:")
    migrate(conn)
    return SqliteIntelligenceStore(conn)


class _RecordingSink:
    def __init__(self) -> None:
        self.sent: list[ShockAlert] = []

    def send(self, alert: ShockAlert) -> None:
        self.sent.append(alert)


class _FailingSink:
    def send(self, alert: ShockAlert) -> None:
        del alert
        raise RuntimeError("telegram unreachable")


def test_record_and_dispatch_shock_ignores_none_level() -> None:
    store = _store()
    sink = _RecordingSink()
    assessment = ShockAssessment(currency="USD", level="none", reasons=(), evaluated_at=T0)

    res = record_and_dispatch_shock(store, sink, assessment, T0)
    assert res.attempted == 0
    assert res.dispatched == 0
    assert res.errors == ()
    assert sink.sent == []
    assert store.counts()["shock_alerts"] == 0


def test_record_and_dispatch_shock_persists_and_marks_dispatched() -> None:
    store = _store()
    sink = _RecordingSink()
    assessment = ShockAssessment(
        currency="USD",
        level="severe",
        reasons=("Unscheduled Fed emergency cut",),
        evaluated_at=T0,
    )

    res = record_and_dispatch_shock(store, sink, assessment, T0)
    assert res.attempted == 1
    assert res.dispatched == 1
    assert res.errors == ()
    assert len(sink.sent) == 1

    stored = store.recent_shock_alerts(currency="USD")
    assert len(stored) == 1
    assert stored[0].level == "severe"
    assert stored[0].dispatched_at == T0


def test_record_and_dispatch_shock_survives_sink_failure_and_keeps_undispatched() -> None:
    store = _store()
    sink = _FailingSink()
    assessment = ShockAssessment(
        currency="EUR",
        level="elevated",
        reasons=("Elevated headline burst: 3 EUR headlines in 15m",),
        evaluated_at=T0,
    )

    res = record_and_dispatch_shock(store, sink, assessment, T0)
    assert res.attempted == 1
    assert res.dispatched == 0
    assert len(res.errors) == 1
    assert "telegram unreachable" in res.errors[0]

    stored = store.recent_shock_alerts(currency="EUR")
    assert len(stored) == 1
    assert stored[0].dispatched_at is None
