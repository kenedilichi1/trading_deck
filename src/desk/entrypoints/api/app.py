"""The dashboard API: `create_app(...)` wires the read models to HTTP.

Routes are thin. Every route but /api/runs takes `?run=<id>`, resolved only against the
databases that exist (see runs.py). Engaging the kill switch (POST /api/kill-switch) is one
click; clearing it (POST /api/kill-switch/clear) needs the typed word CLEAR and a reason. The API
trusts its own machine: sign-in is off unless `require_sign_in`, and the loopback Host and Origin
checks of security.py always apply.
"""

import json
import re
import secrets
import sqlite3
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Final, Literal

from fastapi import Cookie, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from desk.entrypoints.api.job_runner import DeskJobRunner
from desk.entrypoints.api.jobs import JobManager, JobRunner
from desk.entrypoints.api.jobs_routes import jobs_router
from desk.entrypoints.api.preferences import preferences_router
from desk.entrypoints.api.reports import reports_router
from desk.entrypoints.api.runs import ResolvedRun, RunCatalog, reading
from desk.entrypoints.api.security import (
    SESSION_COOKIE,
    Sessions,
    install_origin_check,
    own_origins,
)
from desk.entrypoints.api.settings import settings_router
from desk.entrypoints.api.strategies import strategies_router
from desk.entrypoints.data_cli import dukascopy_source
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
from desk.market_data.application.ports import MinuteBarSource
from desk.market_data.domain.bar import StoredTimeframe
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.market_data.infrastructure.parquet_store import DEFAULT_DATA_ROOT, ParquetBarStore
from desk.market_data.infrastructure.read_models import (
    BarsView,
    DataStatus,
    data_status,
    read_bars,
)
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
from desk.research.domain.split import ResearchSplit
from desk.research.infrastructure.report import REPORTS_DIR
from desk.research.infrastructure.split_file import (
    DEFAULT_RESEARCH_SPLIT_PATH,
    ResearchSplitError,
    load_research_split,
)
from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.kill_switch import (
    FlagFileKillSwitch,
    clear_kill_switch,
    flag_engaged,
    write_flag,
)
from desk.risk.infrastructure.policy_editor import PolicyEditor
from desk.risk.infrastructure.policy_file import RISK_POLICY_PATH, RiskPolicyError, load_risk_policy
from desk.risk.infrastructure.read_models import KillSwitchState, kill_switch_state
from desk.shared.infrastructure.database import connect
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.strategies.domain.blocks.base import BlockDefinition
from desk.strategies.domain.blocks.registry import BLOCKS

DEFAULT_PORT: Final = 8765
DEFAULT_RUNTIME: Final = REPO_ROOT / "runtime"
DEFAULT_FRONTEND: Final = REPO_ROOT / "dashboard" / "dist"
DEFAULT_STRATEGIES: Final = REPO_ROOT / "strategies"
DEFAULT_RISK_BACKUPS: Final = REPO_ROOT / "config" / "backups"
DEFAULT_REASON: Final = "engaged from the dashboard"
_SAFE_BATCH_ID: Final = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MAX_IMPORT_BYTES: Final = 200 * 1024 * 1024  # 200 MB per uploaded file


class StagedFileResponse(BaseModel):
    batch_id: str
    filename: str
    size: int


class KillSwitchRequest(BaseModel):
    reason: str = Field(default="", max_length=500)


class ClearKillSwitchRequest(BaseModel):
    """Clearing is deliberate: the word CLEAR typed exactly, and why."""

    confirmation: Literal["CLEAR"]
    reason: str = Field(max_length=500)

    @field_validator("reason")
    @classmethod
    def _reason_given(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("say why the kill switch is being cleared")
        return value.strip()


class SessionRequest(BaseModel):
    token: str = Field(min_length=1, max_length=200)


class SessionStatus(BaseModel):
    """`csrf` is the value to send as the X-Desk-CSRF header; None without a session."""

    active: bool
    csrf: str | None
    required: bool  # False: sign-in is off, writes need no session


def _append_audit(path: Path, entry: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def _no_sign_in() -> None:
    """The write dependency when sign-in is off: nothing to check."""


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
    session_token: str | None = None,
    risk_policy_path: Path = RISK_POLICY_PATH,
    risk_backups_dir: Path = DEFAULT_RISK_BACKUPS,
    audit_log: Path | None = None,
    strategies_root: Path = DEFAULT_STRATEGIES,
    reports_dir: Path = REPORTS_DIR,
    registry_factory: Callable[[], Mapping[str, BlockDefinition]] = lambda: BLOCKS,
    source_factory: Callable[[Path], MinuteBarSource] = dukascopy_source,
    today: Callable[[], date] = lambda: datetime.now(UTC).date(),
    job_runner: JobRunner | None = None,
    require_sign_in: bool = False,
) -> FastAPI:
    app = FastAPI(title="Desk dashboard API", docs_url=None, redoc_url=None)
    install_origin_check(app, own_origins(port, extra_origins))
    sessions = Sessions(session_token or secrets.token_urlsafe(32))
    audit_path = audit_log or runtime_dir / "audit.log"
    # With sign-in off the loopback bind and the Host/Origin checks above are the only gate.
    write: Callable[..., None] = sessions.require if require_sign_in else _no_sign_in
    app.include_router(
        settings_router(
            PolicyEditor(risk_policy_path, risk_backups_dir, audit_path, clock=clock),
            audit_path,
            write,  # every write but engaging the kill switch needs the session (when on)
        )
    )
    runner = job_runner or DeskJobRunner(
        strategies_root=strategies_root,
        data_root=data_root,
        reports_dir=reports_dir,
        replays_dir=runtime_dir / "replays",
        registry_factory=registry_factory,
        policy_loader=policy_loader,
        source_factory=source_factory,
        today=today,
        clock=clock,
    )
    jobs = JobManager(runtime_dir / "jobs", runner, clock=clock)
    app.state.jobs = jobs
    app.include_router(jobs_router(jobs, write))
    app.include_router(strategies_router(registry_factory, strategies_root, reports_dir))
    app.include_router(preferences_router(runtime_dir / "preferences.json", write))
    app.include_router(reports_router(reports_dir))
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

    @app.post("/api/session")
    def open_session(body: SessionRequest, response: Response) -> SessionStatus:
        """Trade the startup token for the session cookie and the CSRF value."""
        opened = sessions.open(body.token)
        if opened is None:
            raise HTTPException(status_code=401, detail="wrong token")
        session_id, csrf = opened
        response.set_cookie(SESSION_COOKIE, session_id, httponly=True, samesite="strict", path="/")
        return SessionStatus(active=True, csrf=csrf, required=True)

    @app.get("/api/session")
    def session_status(
        session: Annotated[str | None, Cookie(alias=SESSION_COOKIE)] = None,
    ) -> SessionStatus:
        if not require_sign_in:
            return SessionStatus(active=True, csrf=None, required=False)
        csrf = sessions.csrf_of(session)
        return SessionStatus(active=csrf is not None, csrf=csrf, required=True)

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

    @app.get("/api/data/status")
    def get_data_status(symbol: str) -> DataStatus:
        if symbol not in INSTRUMENTS:
            raise HTTPException(status_code=422, detail=f"unknown symbol {symbol!r}")
        return data_status(store, symbol)

    @app.post("/api/data/import-stage", dependencies=[Depends(write)])
    async def stage_import_file(
        request: Request,
        batch_id: Annotated[str, Query(min_length=1, max_length=64)],
        filename: Annotated[str, Query(min_length=1, max_length=200)],
    ) -> StagedFileResponse:
        """Stage a raw CSV or ZIP file for a subsequent data_import job."""
        if not _SAFE_BATCH_ID.match(batch_id):
            raise HTTPException(status_code=422, detail="invalid batch_id")
        clean_name = Path(filename).name
        if clean_name != filename or Path(clean_name).suffix.lower() not in {".csv", ".zip"}:
            raise HTTPException(status_code=422, detail="filename must be a .csv or .zip file")
        body = await request.body()
        if not body:
            raise HTTPException(status_code=422, detail="file is empty")
        if len(body) > _MAX_IMPORT_BYTES:
            raise HTTPException(status_code=413, detail="file exceeds 200 MB limit")
        target_dir = data_root / "imports" / batch_id
        target_dir.mkdir(parents=True, exist_ok=True)
        (target_dir / clean_name).write_bytes(body)
        return StagedFileResponse(batch_id=batch_id, filename=clean_name, size=len(body))

    @app.get("/api/research-split")
    def get_research_split() -> ResearchSplit | None:
        try:
            return load_research_split(DEFAULT_RESEARCH_SPLIT_PATH)
        except ResearchSplitError as e:
            raise HTTPException(status_code=500, detail=str(e)) from e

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

    @app.post("/api/kill-switch/clear", dependencies=[Depends(write)])
    def clear_switch(run: Run, body: ClearKillSwitchRequest) -> KillSwitchState:
        """Clear the switch of this run's environment (the owner's typed CLEAR and a reason).
        Not engaged: nothing changes."""
        now = clock()
        if flag_engaged(run.flag):
            reason = f"dashboard: {body.reason}"
            with reading(run) as r:
                account = account_id_of(r) or ""
            conn = connect(run.db)
            try:
                cleared = clear_kill_switch(run.flag, conn, reason, now, account_id=account)
            finally:
                conn.close()
            if cleared:
                _append_audit(
                    audit_path,
                    {
                        "time": now.isoformat(),
                        "event": "kill_switch_cleared",
                        "run": run.id,
                        "reason": body.reason,
                    },
                )
        return kill_switch_state(run.flag)

    if frontend_dir is not None and (frontend_dir / "index.html").is_file():
        app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")
    return app
