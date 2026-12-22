import sqlite3
from pathlib import Path

import pytest

from desk.shared.infrastructure import database
from desk.shared.infrastructure.database import connect, migrate, schema_version


def test_migrate_creates_schema_and_is_idempotent(tmp_path: Path) -> None:
    conn = connect(tmp_path / "desk.db")
    assert schema_version(conn) == 0
    version = migrate(conn)
    assert version >= 1
    assert migrate(conn) == version
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"decisions", "fills", "events"} <= tables


def test_file_database_uses_wal(tmp_path: Path) -> None:
    conn = connect(tmp_path / "nested" / "desk.db")
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_database_newer_than_code_is_refused(tmp_path: Path) -> None:
    conn = connect(tmp_path / "desk.db")
    conn.execute("PRAGMA user_version = 999")
    with pytest.raises(RuntimeError, match="newer"):
        migrate(conn)


def test_failed_migration_rolls_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "0001_ok.sql").write_text("CREATE TABLE a (x INTEGER);")
    (migrations / "0002_bad.sql").write_text("CREATE TABLE b (x INTEGER);\nNOT SQL;")
    monkeypatch.setattr(database, "MIGRATIONS_DIR", migrations)
    conn = connect(tmp_path / "desk.db")
    with pytest.raises(sqlite3.OperationalError):
        migrate(conn)
    assert schema_version(conn) == 1
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {"a"}


def test_gap_in_migration_numbers_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "0001_a.sql").write_text("SELECT 1;")
    (tmp_path / "0003_c.sql").write_text("SELECT 1;")
    monkeypatch.setattr(database, "MIGRATIONS_DIR", tmp_path)
    with pytest.raises(RuntimeError, match="gaps"):
        migrate(connect(":memory:"))


def test_migration_0005_creates_intelligence_tables_and_indexes(tmp_path: Path) -> None:
    conn = connect(tmp_path / "desk.db")
    version = migrate(conn)
    assert version >= 5
    # Re-running migrations is idempotent.
    assert migrate(conn) == version

    expected_columns: dict[str, set[str]] = {
        "news_items": {
            "item_id",
            "source",
            "published_at",
            "fetched_at",
            "title",
            "summary",
            "url",
            "currencies_json",
            "event_tags_json",
            "tone_score",
            "severity",
        },
        "calendar_events": {
            "event_id",
            "source",
            "currency",
            "title",
            "impact",
            "scheduled_at",
            "actual",
            "forecast",
            "previous",
            "unit",
        },
        "rate_observations": {
            "currency",
            "observed_at",
            "source",
            "rate_pct",
        },
        "cot_observations": {
            "currency",
            "report_date",
            "published_at",
            "net_noncommercial",
            "open_interest",
            "source",
        },
        "risk_mood_observations": {
            "proxy_name",
            "observed_at",
            "source",
            "value",
        },
        "shock_alerts": {
            "alert_id",
            "currency",
            "level",
            "reasons_json",
            "triggered_at",
            "dispatched_at",
        },
    }

    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert set(expected_columns) <= tables

    for table, columns in expected_columns.items():
        actual_columns = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        assert actual_columns == columns, f"columns mismatch for {table}"

    indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    expected_indexes = {
        "news_items_published_at",
        "calendar_events_scheduled_at",
        "calendar_events_currency_scheduled_at",
        "rate_observations_currency_observed_at",
        "cot_observations_currency_published_at",
        "risk_mood_observations_proxy_observed_at",
        "shock_alerts_currency_triggered_at",
    }
    assert expected_indexes <= indexes
