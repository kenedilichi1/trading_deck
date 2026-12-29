"""Which databases the API may open. Run ids are looked up in what is on disk, never turned
into paths: `desk` is runtime/desk.db and `replay:<name>` is runtime/replays/<name>.db."""

import sqlite3
from collections.abc import Callable, Generator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from desk.operations.infrastructure.read_models import (
    RunInfo,
    account_id_of,
    closed_trade_count,
    run_span,
)

DESK_RUN = "desk"
REPLAY_PREFIX = "replay:"


@dataclass(frozen=True)
class ResolvedRun:
    id: str
    kind: Literal["desk", "replay"]
    db: Path
    flag: Path  # the kill-switch flag of this run's environment
    label: str


class RunCatalog:
    def __init__(self, runtime_dir: Path, *, desk_flag: Callable[[], Path] | None = None) -> None:
        """`desk_flag` gives the desk's kill-switch flag, the one the risk policy names. It is
        read on every lookup so a policy change is picked up without a restart."""
        self._root = runtime_dir
        self._desk_flag = desk_flag or (lambda: runtime_dir / "KILL")

    def runs(self) -> list[ResolvedRun]:
        found: list[ResolvedRun] = []
        desk = self._root / "desk.db"
        if _is_plain_file(desk):
            found.append(ResolvedRun(DESK_RUN, "desk", desk, self._desk_flag(), "desk"))
        replays = self._root / "replays"
        if replays.is_dir():
            for db in sorted(replays.glob("*.db")):
                if _is_plain_file(db):
                    name = db.name.removesuffix(".db")
                    flag = db.with_name(f"{name}.KILL")
                    found.append(ResolvedRun(f"{REPLAY_PREFIX}{name}", "replay", db, flag, name))
        return found

    def resolve(self, run_id: str) -> ResolvedRun | None:
        return next((r for r in self.runs() if r.id == run_id), None)

    def describe(self, run: ResolvedRun) -> RunInfo:
        with closing(open_read_only(run.db)) as conn:
            account = account_id_of(conn)
            first, last = run_span(conn, account)
            return RunInfo.model_validate(
                {
                    "id": run.id,
                    "label": run.label,
                    "kind": run.kind,
                    "account_id": account,
                    "first_time": first,
                    "last_time": last,
                    "trades": closed_trade_count(conn, account),
                }
            )


def _is_plain_file(path: Path) -> bool:
    return path.is_file() and not path.is_symlink()


def open_read_only(db: Path) -> sqlite3.Connection:
    """A connection that cannot write, usable from the threads FastAPI runs routes in."""
    conn = sqlite3.connect(db, isolation_level=None, check_same_thread=False)
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA query_only = ON")
    return conn


@contextmanager
def reading(run: ResolvedRun) -> Generator[sqlite3.Connection]:
    conn = open_read_only(run.db)
    try:
        yield conn
    finally:
        conn.close()
