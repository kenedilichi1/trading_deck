"""A runtime directory with one synthetic replay run (and optionally an empty desk database),
and the API app over it."""

import shutil
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from desk.assessment.domain.assessment import Assessment, Reason
from desk.entrypoints.api.app import AppConfig, create_app
from desk.entrypoints.runners.replay import SqliteReplayEnvironments
from desk.journal.domain.decision import Decision
from desk.journal.infrastructure.sqlite_journal import SqliteJournal
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.operations.application.replay import Replay
from desk.risk.domain.manager import RiskSettings
from desk.risk.domain.verdict import RiskVerdict
from desk.shared.domain.primitives import Side
from desk.shared.infrastructure.database import connect, migrate
from desk.strategies.domain.blocks.base import TradeState
from desk.strategies.domain.session import BarDecision, SessionState
from tests.factories import signal
from tests.operations.replay_fixtures import ingested_store, m1_history
from tests.operations.session_fixtures import FixedStop, ScriptedSession, entry_on
from tests.risk.risk_fixtures import RISK_YAML, policy, usd

ACCOUNT = "replay-test"
RUN = f"replay:{ACCOUNT}"
ORIGIN = "http://127.0.0.1:8765"
TOKEN = "test-token"
START = datetime(2024, 1, 7, tzinfo=UTC)
END = datetime(2024, 1, 13, tzinfo=UTC)
BLOCKED_AT = datetime(2024, 1, 9, 12, tzinfo=UTC)
SKIPPED_AT = datetime(2024, 1, 9, 13, tzinfo=UTC)


@dataclass
class Runtime:
    root: Path  # runtime/
    store: ParquetBarStore
    bars: int  # strategy bars the replay processed

    @property
    def replays(self) -> Path:
        return self.root / "replays"

    @property
    def replay_db(self) -> Path:
        return self.replays / f"{ACCOUNT}.db"

    @property
    def replay_flag(self) -> Path:
        return self.replays / f"{ACCOUNT}.KILL"

    @property
    def desk_db(self) -> Path:
        return self.root / "desk.db"

    def query(self, db: Path, sql: str) -> list[tuple[object, ...]]:
        with closing(sqlite3.connect(db)) as conn:
            return [tuple(r) for r in conn.execute(sql).fetchall()]

    def copy_to(self, root: Path) -> "Runtime":
        shutil.copytree(self.root, root)
        return Runtime(root=root, store=self.store, bars=self.bars)


def build_runtime(root: Path, store: ParquetBarStore) -> Runtime:
    """A replay in which the scripted strategy buys at bar 5, closes at bar 9, and sells at
    bar 20 (left open); two more decisions (blocked, skipped) are journaled by hand."""
    session = ScriptedSession()

    def rule(
        number: int, bars: pd.DataFrame, position: TradeState | None, state: SessionState
    ) -> BarDecision:
        if number == 5 and position is None:
            return BarDecision(state=state, entry=entry_on(bars, Side.BUY))
        if number == 9 and position is not None:
            return BarDecision(state=state, close_reason="exit_signal")
        if number == 20 and position is None:
            return BarDecision(state=state, entry=entry_on(bars, Side.SELL, FixedStop(0.01)))
        return BarDecision(state=state)

    session.rule = rule
    environments = SqliteReplayEnvironments(root / "replays")
    replay = Replay(
        session=session,
        policy=policy(),
        store=store,
        open_environment=environments,
        settings=RiskSettings(),
    )
    summary = replay.run(START, END, account_id=ACCOUNT, balance=usd(10_000))
    conn = connect(environments.db_path(ACCOUNT))
    try:
        journal = SqliteJournal(conn)
        journal.record_decision(
            Decision(
                id="blocked-1",
                time=BLOCKED_AT,
                signal=signal(id="blocked-1", time=BLOCKED_AT, strategy="scripted"),
                assessment=Assessment(size_multiplier=Decimal(1)),
                risk=RiskVerdict(approved=False, units=0, reasons=("kill switch engaged",)),
            )
        )
        veto = Reason(source="counter.news_due", score=-0.9, text="CPI soon")
        journal.record_decision(
            Decision(
                id="skipped-1",
                time=SKIPPED_AT,
                signal=signal(id="skipped-1", time=SKIPPED_AT, strategy="scripted"),
                assessment=Assessment(
                    size_multiplier=Decimal(0),
                    bull_case=(Reason(source="confluence.trend", score=0.6, text="above SMA"),),
                    bear_case=(veto,),
                    vetoes=(veto,),
                ),
                risk=RiskVerdict(approved=False, units=0, reasons=("skipped by the desk",)),
            )
        )
    finally:
        conn.close()
    return Runtime(root=root, store=store, bars=summary.bars)


def open_session(client: TestClient) -> dict[str, str]:
    """Trade the token for a session: the cookie stays in the client, and the CSRF header the
    writes need is returned."""
    response = client.post("/api/session", json={"token": TOKEN})
    assert response.status_code == 200, response.text
    return {"X-Desk-CSRF": response.json()["csrf"]}


def make_desk_db(runtime: Runtime) -> None:
    conn = connect(runtime.desk_db)
    try:
        migrate(conn)
    finally:
        conn.close()


def make_client(
    runtime: Runtime, *, frontend_dir: Path | None = None, **options: Any
) -> TestClient:
    config = runtime.root.parent / "config"  # a copy: no test ever hands the app the real file
    if not (config / "risk.yaml").exists():
        config.mkdir(exist_ok=True)
        (config / "risk.yaml").write_text(RISK_YAML)
    settings: dict[str, Any] = {
        "risk_policy_path": config / "risk.yaml",
        "risk_backups_dir": config / "backups",
        "runtime_dir": runtime.root,
        "data_root": runtime.store.root,
        "policy_loader": lambda: policy(),
        "frontend_dir": frontend_dir,
        "port": 8765,
        "session_token": TOKEN,
        "require_sign_in": True,  # the token flow; tests of the default pass False
    }
    app = create_app(AppConfig(**{**settings, **options}))
    return TestClient(app, base_url=ORIGIN)


@pytest.fixture(scope="module")
def shared_runtime(tmp_path_factory: pytest.TempPathFactory) -> Runtime:
    """Built once per test module: tests that only read share it."""
    store = ingested_store(tmp_path_factory.mktemp("bars"), m1_history(2))
    return build_runtime(tmp_path_factory.mktemp("shared") / "runtime", store)


@pytest.fixture(scope="module")
def shared_client(shared_runtime: Runtime) -> TestClient:
    return make_client(shared_runtime)


@pytest.fixture
def runtime(shared_runtime: Runtime, tmp_path: Path) -> Runtime:
    """A private copy, for tests that change the runtime (kill switch, desk database)."""
    return shared_runtime.copy_to(tmp_path / "runtime")
