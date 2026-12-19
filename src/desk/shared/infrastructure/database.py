"""SQLite connection and numbered migrations (src/desk/shared/infrastructure/migrations/NNNN_*.sql).

The applied version is stored in PRAGMA user_version. Migrations only move forward.
"""

import sqlite3
from pathlib import Path

from desk.shared.infrastructure.paths import REPO_ROOT

DEFAULT_DB_PATH = REPO_ROOT / "runtime" / "desk.db"
MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def connect(path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    """Open the database. WAL lets the dashboard read while the desk writes."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None)  # explicit transactions only
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


def _migrations() -> list[tuple[int, Path]]:
    found = sorted((int(p.name.split("_", 1)[0]), p) for p in MIGRATIONS_DIR.glob("*.sql"))
    versions = [v for v, _ in found]
    if versions != list(range(1, len(found) + 1)):
        raise RuntimeError(f"migrations must be numbered 1..n without gaps, found {versions}")
    return found


def schema_version(conn: sqlite3.Connection) -> int:
    version: int = conn.execute("PRAGMA user_version").fetchone()[0]
    return version


def migrate(conn: sqlite3.Connection) -> int:
    """Apply pending migrations, each in its own transaction. Returns the new version."""
    migrations = _migrations()
    for version, path in migrations:
        conn.execute("BEGIN IMMEDIATE")  # takes the write lock before reading the version
        try:
            current = schema_version(conn)
            if current > len(migrations):
                raise RuntimeError(f"database is at version {current}, newer than this code")
            if version > current:
                for statement in _split(path.read_text()):
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version = {version}")
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:  # SQLite may already have rolled back on I/O errors
                conn.execute("ROLLBACK")
            raise
    return schema_version(conn)


def _split(script: str) -> list[str]:
    """Split a migration into statements (executescript would commit implicitly)."""
    statements, current = [], ""
    for line in script.splitlines(keepends=True):
        current += line
        if sqlite3.complete_statement(current):
            statements.append(current)
            current = ""
    if current.strip() and not all(
        ln.strip().startswith("--") or not ln.strip() for ln in current.splitlines()
    ):
        raise ValueError("migration ends with an incomplete statement")
    return statements
