"""The dashboard API: `create_app(...)` wires the read models to HTTP.

Routes are thin. Every route but /api/runs takes `?run=<id>`, resolved only against the
databases that exist (see runs.py). The one write is POST /api/kill-switch, which engages the
switch of the run's environment; nothing here can clear it. The API trusts its own machine:
no authentication, and the Origin and Host checks of security.py.
"""

import sqlite3
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Final

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from desk.entrypoints.api.runs import ResolvedRun, RunCatalog, reading
from desk.entrypoints.api.security import install_origin_check, own_origins
from desk.journal.domain.decision import Outcome
from desk.journal.infrastructure.read_models import (
    BadCursor,
    DecisionDetail,
    DecisionsPage,
    TradesView,
    decision_detail,
    list_decisions,
    round_trips,
)
from desk.market_data.domain.bar import StoredTimeframe
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.market_data.infrastructure.parquet_store import DEFAULT_DATA_ROOT, ParquetBarStore
from desk.market_data.infrastructure.read_models import BarsView, read_bars
from desk.operations.infrastructure.read_models import (
    EquityCurve,
    Overview,
    RunInfo,
    SystemView,
    account_id_of,
    equity_curve,
    overview,
    system_view,
)
from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.kill_switch import FlagFileKillSwitch, flag_engaged, write_flag
from desk.risk.infrastructure.policy_file import RiskPolicyError, load_risk_policy
from desk.risk.infrastructure.read_models import KillSwitchState, kill_switch_state
from desk.shared.infrastructure.database import connect
from desk.shared.infrastructure.paths import REPO_ROOT

DEFAULT_PORT: Final = 8765
DEFAULT_RUNTIME: Final = REPO_ROOT / "runtime"
DEFAULT_FRONTEND: Final = REPO_ROOT / "dashboard" / "dist"
DEFAULT_REASON: Final = "engaged from the dashboard"


class KillSwitchRequest(BaseModel):
    reason: str = Field(default="", max_length=500)


def create_app(
    *,
    runtime_dir: Path = DEFAULT_RUNTIME,
    data_root: Path = DEFAULT_DATA_ROOT,
    policy_loader: Callable[[], RiskPolicy] = load_risk_policy,
    frontend_dir: Path | None = DEFAULT_FRONTEND,
    port: int = DEFAULT_PORT,
    extra_origins: Iterable[str] = (),
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    desk_flag: Callable[[], Path] | None = None,
) -> FastAPI:
    app = FastAPI(title="Desk dashboard API", docs_url=None, redoc_url=None)
    install_origin_check(app, own_origins(port, extra_origins))
    catalog = RunCatalog(runtime_dir, desk_flag=desk_flag)
    store = ParquetBarStore(data_root)

    def load_policy() -> tuple[RiskPolicy | None, str | None]:
        try:
            return policy_loader(), None
        except RiskPolicyError as e:
            return None, str(e)

    def the_run(run: Annotated[str, Query(description="a run id from /api/runs")]) -> ResolvedRun:
        found = catalog.resolve(run)
        if found is None:
            raise HTTPException(status_code=404, detail="no such run")
        return found

    Run = Annotated[ResolvedRun, Depends(the_run)]

    @app.get("/api/runs")
    def runs() -> list[RunInfo]:
        return [catalog.describe(r) for r in catalog.runs()]

    @app.get("/api/overview")
    def get_overview(run: Run) -> Overview:
        policy, _ = load_policy()
        with reading(run) as conn:
            return overview(
                conn,
                run=run.id,
                account_id=account_id_of(conn),
                policy=policy,
                flag=run.flag,
            )

    @app.get("/api/equity")
    def get_equity(run: Run) -> EquityCurve:
        with reading(run) as conn:
            return equity_curve(conn, account_id_of(conn))

    @app.get("/api/decisions")
    def get_decisions(
        run: Run,
        outcome: Outcome | None = None,
        strategy: str | None = None,
        since: datetime | None = None,
        before: str | None = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 50,
    ) -> DecisionsPage:
        if since is not None and since.tzinfo is None:
            raise HTTPException(status_code=422, detail="`since` needs a timezone")
        with reading(run) as conn:
            try:
                return list_decisions(
                    conn,
                    outcome=outcome,
                    strategy=strategy,
                    since=since,
                    before=before,
                    limit=limit,
                )
            except BadCursor as e:
                raise HTTPException(status_code=422, detail=str(e)) from e

    @app.get("/api/decisions/{decision_id}")
    def get_decision(decision_id: str, run: Run) -> DecisionDetail:
        with reading(run) as conn:
            detail = decision_detail(conn, decision_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="no such decision")
        return detail

    @app.get("/api/trades")
    def get_trades(run: Run) -> TradesView:
        with reading(run) as conn:
            account = account_id_of(conn)
            return TradesView(trades=[]) if account is None else round_trips(conn, account)

    @app.get("/api/bars")
    def get_bars(
        symbol: str,
        timeframe: StoredTimeframe,
        run: Annotated[str | None, Query()] = None,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> BarsView:
        if run is not None:
            the_run(run)
        if symbol not in INSTRUMENTS:
            raise HTTPException(status_code=422, detail=f"unknown symbol {symbol!r}")
        for moment in (start, end):
            if moment is not None and moment.tzinfo is None:
                raise HTTPException(status_code=422, detail="start and end need a timezone")
        return read_bars(store, symbol, timeframe, start, end)

    @app.get("/api/system")
    def get_system(run: Run) -> SystemView:
        policy, error = load_policy()
        symbols = list(policy.allowed_pairs) if policy is not None else list(INSTRUMENTS)
        with reading(run) as conn:
            return system_view(
                conn,
                account_id=account_id_of(conn),
                policy=policy,
                policy_error=error,
                flag=run.flag,
                store=store,
                symbols=symbols,
            )

    @app.post("/api/kill-switch")
    def engage_kill_switch(run: Run, body: KillSwitchRequest | None = None) -> KillSwitchState:
        """Engage the switch of this run's environment. Already engaged: nothing changes."""
        text = (body.reason.strip() if body else "") or ""
        reason = f"dashboard: {text}" if text else DEFAULT_REASON
        now = clock()
        if not flag_engaged(run.flag):
            try:
                conn = connect(run.db)
                try:
                    with reading(run) as r:
                        account = account_id_of(r) or ""
                    FlagFileKillSwitch(run.flag, conn, account_id=account).engage(reason, now)
                finally:
                    conn.close()
            except sqlite3.Error:
                # The flag is what stops the desk; a failing database must not undo it.
                write_flag(run.flag, reason, now)
        return kill_switch_state(run.flag)

    if frontend_dir is not None and (frontend_dir / "index.html").is_file():
        app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")
    return app
