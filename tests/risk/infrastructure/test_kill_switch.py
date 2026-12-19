"""The flag-file kill switch. The flag is the source of truth; events record every change."""

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from desk.risk.application.ports import KillSwitch
from desk.risk.infrastructure.kill_switch import (
    FlagFileKillSwitch,
    clear_kill_switch,
    flag_engaged,
)
from desk.shared.infrastructure.database import connect, migrate
from tests.risk.risk_fixtures import utc

NOW = utc("2026-12-02 10:00")


@pytest.fixture
def conn() -> Iterator[sqlite3.Connection]:
    db = connect(":memory:")
    migrate(db)
    yield db
    db.close()


def events(conn: sqlite3.Connection) -> list[tuple[str, str, str, str]]:
    rows = conn.execute("SELECT time, kind, detail, account_id FROM events ORDER BY seq")
    return [tuple(r) for r in rows.fetchall()]


# --- reading the flag -----------------------------------------------------------------------


def test_no_flag_means_off(tmp_path: Path) -> None:
    assert flag_engaged(tmp_path / "KILL") is False


def test_a_flag_file_means_engaged(tmp_path: Path) -> None:
    (tmp_path / "KILL").touch()
    assert flag_engaged(tmp_path / "KILL") is True


def test_a_dangling_symlink_counts_as_engaged(tmp_path: Path) -> None:
    (tmp_path / "KILL").symlink_to(tmp_path / "missing-target")
    assert flag_engaged(tmp_path / "KILL") is True


def test_a_directory_counts_as_engaged(tmp_path: Path) -> None:
    (tmp_path / "KILL").mkdir()
    assert flag_engaged(tmp_path / "KILL") is True


def test_an_unreadable_location_counts_as_engaged(tmp_path: Path) -> None:
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0)
    try:
        assert flag_engaged(locked / "KILL") is True
    finally:
        locked.chmod(0o700)


# --- engaging -------------------------------------------------------------------------------


def test_engage_writes_the_flag_and_an_event(tmp_path: Path, conn: sqlite3.Connection) -> None:
    flag = tmp_path / "runtime" / "KILL"  # the parent is created if missing
    switch: KillSwitch = FlagFileKillSwitch(flag, conn, account_id="paper-1")
    assert switch.is_engaged() is False
    switch.engage("drawdown limit hit", NOW)
    assert switch.is_engaged() is True
    assert "drawdown limit hit" in flag.read_text()
    assert events(conn) == [
        (NOW.isoformat(), "kill_switch_engaged", "drawdown limit hit", "paper-1")
    ]


def test_engaging_twice_keeps_the_first_reason_and_event(
    tmp_path: Path, conn: sqlite3.Connection
) -> None:
    flag = tmp_path / "KILL"
    switch = FlagFileKillSwitch(flag, conn, account_id="paper-1")
    switch.engage("first", NOW)
    switch.engage("second", NOW)
    assert "first" in flag.read_text()
    assert "second" not in flag.read_text()
    assert len(events(conn)) == 1


def test_engage_sets_the_flag_even_if_the_event_cannot_be_written(tmp_path: Path) -> None:
    db = connect(":memory:")  # no migrations: there is no events table
    switch = FlagFileKillSwitch(tmp_path / "KILL", db)
    with pytest.raises(sqlite3.Error):
        switch.engage("drawdown", NOW)
    assert switch.is_engaged() is True
    db.close()


def test_the_switch_cannot_be_cleared_through_the_port() -> None:
    assert not hasattr(FlagFileKillSwitch, "clear")


# --- clearing (owner only, from the CLI) ----------------------------------------------------


def test_clear_removes_the_flag_and_writes_an_event(
    tmp_path: Path, conn: sqlite3.Connection
) -> None:
    flag = tmp_path / "KILL"
    FlagFileKillSwitch(flag, conn).engage("manual", NOW)
    later = utc("2026-12-02 11:00")
    assert clear_kill_switch(flag, conn, "owner checked the account", later) is True
    assert flag_engaged(flag) is False
    assert events(conn)[-1] == (
        later.isoformat(),
        "kill_switch_cleared",
        "owner checked the account",
        "",
    )


def test_clear_removes_a_dangling_symlink(tmp_path: Path, conn: sqlite3.Connection) -> None:
    flag = tmp_path / "KILL"
    flag.symlink_to(tmp_path / "missing-target")
    assert clear_kill_switch(flag, conn, "owner", NOW) is True
    assert flag_engaged(flag) is False


def test_clear_when_off_changes_nothing(tmp_path: Path, conn: sqlite3.Connection) -> None:
    assert clear_kill_switch(tmp_path / "KILL", conn, "owner", NOW) is False
    assert events(conn) == []


def test_clear_records_the_account_when_given(tmp_path: Path, conn: sqlite3.Connection) -> None:
    flag = tmp_path / "KILL"
    flag.touch()
    clear_kill_switch(flag, conn, "owner", NOW, account_id="paper-1")
    assert events(conn)[-1][3] == "paper-1"
