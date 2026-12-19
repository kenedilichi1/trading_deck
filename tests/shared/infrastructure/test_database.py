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
