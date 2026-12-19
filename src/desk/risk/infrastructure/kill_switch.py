"""The flag-file kill switch (runtime/KILL by default; the path comes from the risk policy).

The flag is the source of truth: anything at its path, even a dangling symlink, means
engaged, and so does a path that can't be checked. Each change also writes an `events` row.
Clearing is not part of the KillSwitch port: `clear_kill_switch` is called only by the
owner's `desk kill --clear`.
"""

import os
import sqlite3
from datetime import datetime
from pathlib import Path

ENGAGED = "kill_switch_engaged"
CLEARED = "kill_switch_cleared"


def flag_engaged(path: Path) -> bool:
    """True if anything exists at `path`; fails closed on any error but "not found"."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def _record(
    conn: sqlite3.Connection, kind: str, reason: str, now: datetime, account_id: str
) -> None:
    conn.execute(
        "INSERT INTO events (time, kind, detail, account_id) VALUES (?, ?, ?, ?)",
        (now.isoformat(), kind, reason, account_id),
    )


class FlagFileKillSwitch:
    """The KillSwitch port over the flag file. `account_id` tags the events it writes."""

    def __init__(self, flag: Path, conn: sqlite3.Connection, *, account_id: str = "") -> None:
        self._flag, self._conn, self._account_id = flag, conn, account_id

    @property
    def flag(self) -> Path:
        return self._flag

    def is_engaged(self) -> bool:
        return flag_engaged(self._flag)

    def engage(self, reason: str, now: datetime) -> None:
        """Create the flag, then record the event. The flag comes first, so a failing
        database still leaves the switch engaged (the error is raised after)."""
        if write_flag(self._flag, reason, now):
            _record(self._conn, ENGAGED, reason, now, self._account_id)


def write_flag(path: Path, reason: str, now: datetime) -> bool:
    """Create the flag file without touching the database. True if this call created it;
    False if the switch was already engaged. For engaging when the database is down."""
    if flag_engaged(path):
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x") as f:  # exclusive: never overwrites another engage
            f.write(f"{now.isoformat()} {reason}\n")
    except FileExistsError:
        return False  # engaged by someone else in the meantime
    return True


def clear_kill_switch(
    path: Path, conn: sqlite3.Connection, reason: str, now: datetime, *, account_id: str = ""
) -> bool:
    """Owner only: remove the flag and record why. False if it was not engaged."""
    if not flag_engaged(path):
        return False
    path.unlink()
    _record(conn, CLEARED, reason, now, account_id)
    return True
