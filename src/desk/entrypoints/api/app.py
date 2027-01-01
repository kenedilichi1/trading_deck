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
from collections.abc import AsyncIterator, Callable, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Final, Literal

from fastapi import Cookie, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

from desk.entrypoints.api.jobs.crypto_autopilot import (
    CryptoAutopilot,
    PreflightCheckView,
    PreflightOutcome,
)
from desk.entrypoints.api.jobs.manager import JobManager, JobRunner
from desk.entrypoints.api.jobs.runner import DeskJobRunner, IntelligenceFeedsFactory
from desk.entrypoints.api.routes.alerts import alerts_router
from desk.entrypoints.api.routes.charts import charts_router
from desk.entrypoints.api.routes.crypto import (
    CryptoTickStreamFactory,
    crypto_router,
    run_gateio_testnet_preflight,
)
from desk.entrypoints.api.routes.crypto_autopilot import crypto_autopilot_router
from desk.entrypoints.api.routes.crypto_ledger import crypto_ledger_router
from desk.entrypoints.api.routes.crypto_pauses import crypto_pauses_router
from desk.entrypoints.api.routes.crypto_shadow import crypto_shadow_router
from desk.entrypoints.api.routes.day_review import day_review_router
from desk.entrypoints.api.routes.intelligence import intelligence_router
from desk.entrypoints.api.routes.jobs import jobs_router
from desk.entrypoints.api.routes.live_charts import live_charts_router
from desk.entrypoints.api.routes.preferences import preferences_router
from desk.entrypoints.api.routes.reports import reports_router
from desk.entrypoints.api.routes.research_lab import research_lab_router
from desk.entrypoints.api.routes.runs import ResolvedRun, RunCatalog, reading
from desk.entrypoints.api.routes.settings import settings_router
from desk.entrypoints.api.routes.strategies import strategies_router
from desk.entrypoints.api.security import (
    SESSION_COOKIE,
    Sessions,
    install_origin_check,
    own_origins,
)
from desk.entrypoints.api.spec_paths import resolve_inside
from desk.entrypoints.runners.alerts import build_notifier
from desk.entrypoints.runners.crypto_ledger import CryptoLedgerService
from desk.entrypoints.runners.crypto_pauses import StrategyPauseService
from desk.entrypoints.runners.data import dukascopy_source
from desk.intelligence.application.ports import TextAlertSink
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
from desk.market_data.infrastructure.gateio_public import GatePublicMarketData
from desk.market_data.infrastructure.parquet_store import DEFAULT_DATA_ROOT, ParquetBarStore
from desk.market_data.infrastructure.read_models import (
    BarsView,
    DataStatus,
    data_status,
    read_bars,
)
from desk.operations.application.notifier import AlertNotifier
from desk.operations.domain.crypto_autopilot import AUTOPILOT_DESKS, AutopilotDesk, desk_strategies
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
from desk.operations.infrastructure.strategy_pause_store import JsonStrategyPauseStore
from desk.research.domain.split import ResearchSplit
from desk.research.infrastructure.report import REPORTS_DIR
from desk.research.infrastructure.split_file import (
    DEFAULT_RESEARCH_SPLIT_PATH,
    ResearchSplitError,
    load_research_split,
)
from desk.research.infrastructure.trial_store import JsonlTrialStore
from desk.risk.domain.crypto_policy import CryptoRiskPolicy
from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.crypto_policy_file import load_crypto_risk_policy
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
from desk.strategies.infrastructure.check_results_file import JsonCheckResults
from desk.strategies.infrastructure.spec_file import load_spec_file
from desk.trading.infrastructure.gateio_broker import GateBroker, GateCredentials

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


@dataclass(frozen=True)
class AppConfig:
    """Configuration and injectable dependencies for `create_app`."""

    runtime_dir: Path = DEFAULT_RUNTIME
    data_root: Path = DEFAULT_DATA_ROOT
    policy_loader: Callable[[], RiskPolicy] = load_risk_policy
    frontend_dir: Path | None = DEFAULT_FRONTEND
    port: int = DEFAULT_PORT
    extra_origins: Iterable[str] = ()
    clock: Callable[[], datetime] = lambda: datetime.now(UTC)
    desk_flag: Callable[[], Path] | None = None
    session_token: str | None = None
    risk_policy_path: Path = RISK_POLICY_PATH
    risk_backups_dir: Path = DEFAULT_RISK_BACKUPS
    audit_log: Path | None = None
    strategies_root: Path = DEFAULT_STRATEGIES
    reports_dir: Path = REPORTS_DIR
    registry_factory: Callable[[], Mapping[str, BlockDefinition]] = lambda: BLOCKS
    source_factory: Callable[[Path], MinuteBarSource] = dukascopy_source
    today: Callable[[], date] = lambda: datetime.now(UTC).date()
    job_runner: JobRunner | None = None
    intelligence_feeds_factory: IntelligenceFeedsFactory | None = None
    gateio_factory: Callable[[], GatePublicMarketData] | None = None
    crypto_stream_factory: CryptoTickStreamFactory | None = None
    crypto_policy_loader: Callable[[], CryptoRiskPolicy] = load_crypto_risk_policy
    gateio_preflight_factory: Callable[[GateCredentials], GateBroker] | None = None
    crypto_journal_path: Path | None = None
    trials_path: Path | None = None  # default: runtime_dir/research_trials.jsonl
    env_path: Path = REPO_ROOT / ".env"
    require_sign_in: bool = False
    alert_sink: TextAlertSink | None = None  # None: Telegram from the env file, else no alerts


def _run_resolver(catalog: RunCatalog) -> Callable[[str], ResolvedRun]:
    def the_run(run: Annotated[str, Query(description="a run id from /api/runs")]) -> ResolvedRun:
        found = catalog.resolve(run)
        if found is None:
            raise HTTPException(status_code=404, detail="no such run")
        return found

    return the_run


def _require_known_symbol(symbol: str) -> None:
    if symbol not in INSTRUMENTS:
        raise HTTPException(status_code=422, detail=f"unknown symbol {symbol!r}")


def _require_timezones(*moments: datetime | None) -> None:
    for moment in moments:
        if moment is not None and moment.tzinfo is None:
            raise HTTPException(status_code=422, detail="start and end need a timezone")


def _decisions_page(
    run: ResolvedRun,
    *,
    outcome: Outcome | None,
    strategy: str | None,
    since: datetime | None,
    before: str | None,
    limit: int,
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


def _validated_import_name(batch_id: str, filename: str) -> str:
    if not _SAFE_BATCH_ID.match(batch_id):
        raise HTTPException(status_code=422, detail="invalid batch_id")
    clean_name = Path(filename).name
    if clean_name != filename or Path(clean_name).suffix.lower() not in {".csv", ".zip"}:
        raise HTTPException(status_code=422, detail="filename must be a .csv or .zip file")
    return clean_name


def _store_import(data_root: Path, batch_id: str, clean_name: str, body: bytes) -> None:
    if not body:
        raise HTTPException(status_code=422, detail="file is empty")
    if len(body) > _MAX_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="file exceeds 200 MB limit")
    target_dir = data_root / "imports" / batch_id
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / clean_name).write_bytes(body)


def _engage_kill_switch(run: ResolvedRun, reason: str, now: datetime) -> None:
    """Engage the run's switch. Already engaged: nothing changes."""
    if flag_engaged(run.flag):
        return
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


def _clear_kill_switch(run: ResolvedRun, why: str, now: datetime, audit_path: Path) -> None:
    """Clear the run's switch (the owner's typed CLEAR and a reason). Not engaged: no change."""
    if not flag_engaged(run.flag):
        return
    with reading(run) as r:
        account = account_id_of(r) or ""
    conn = connect(run.db)
    try:
        cleared = clear_kill_switch(run.flag, conn, f"dashboard: {why}", now, account_id=account)
    finally:
        conn.close()
    if cleared:
        _append_audit(
            audit_path,
            {
                "time": now.isoformat(),
                "event": "kill_switch_cleared",
                "run": run.id,
                "reason": why,
            },
        )


def _install_session_routes(app: FastAPI, sessions: Sessions, require_sign_in: bool) -> None:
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


def _install_run_routes(
    app: FastAPI,
    catalog: RunCatalog,
    the_run: Callable[[str], ResolvedRun],
    policy_loader: Callable[[], RiskPolicy],
    store: ParquetBarStore,
) -> None:
    run_dep = Annotated[ResolvedRun, Depends(the_run)]

    def load_policy() -> tuple[RiskPolicy | None, str | None]:
        try:
            return policy_loader(), None
        except RiskPolicyError as e:
            return None, str(e)

    @app.get("/api/runs")
    def runs() -> list[RunInfo]:
        return [catalog.describe(r) for r in catalog.runs()]

    @app.get("/api/overview")
    def get_overview(run: run_dep) -> Overview:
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
    def get_equity(run: run_dep) -> EquityCurve:
        with reading(run) as conn:
            return equity_curve(conn, account_id_of(conn))

    @app.get("/api/decisions")
    def get_decisions(
        run: run_dep,
        outcome: Outcome | None = None,
        strategy: str | None = None,
        since: datetime | None = None,
        before: str | None = None,
        limit: Annotated[int, Query(ge=1, le=500)] = 50,
    ) -> DecisionsPage:
        return _decisions_page(
            run, outcome=outcome, strategy=strategy, since=since, before=before, limit=limit
        )

    @app.get("/api/decisions/{decision_id}")
    def get_decision(decision_id: str, run: run_dep) -> DecisionDetail:
        with reading(run) as conn:
            detail = decision_detail(conn, decision_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="no such decision")
        return detail

    @app.get("/api/trades")
    def get_trades(run: run_dep) -> TradesView:
        with reading(run) as conn:
            account = account_id_of(conn)
            return TradesView(trades=[]) if account is None else round_trips(conn, account)

    @app.get("/api/system")
    def get_system(run: run_dep) -> SystemView:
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


def _install_data_routes(
    app: FastAPI,
    the_run: Callable[[str], ResolvedRun],
    store: ParquetBarStore,
    data_root: Path,
    write: Callable[..., None],
) -> None:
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
        _require_known_symbol(symbol)
        _require_timezones(start, end)
        return read_bars(store, symbol, timeframe, start, end)

    @app.get("/api/data/status")
    def get_data_status(symbol: str) -> DataStatus:
        _require_known_symbol(symbol)
        return data_status(store, symbol)

    @app.post("/api/data/import-stage", dependencies=[Depends(write)])
    async def stage_import_file(
        request: Request,
        batch_id: Annotated[str, Query(min_length=1, max_length=64)],
        filename: Annotated[str, Query(min_length=1, max_length=200)],
    ) -> StagedFileResponse:
        """Stage a raw CSV or ZIP file for a subsequent data_import job."""
        clean_name = _validated_import_name(batch_id, filename)
        chunks: list[bytes] = []
        total = 0
        async for chunk in request.stream():
            total += len(chunk)
            if total > _MAX_IMPORT_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"file exceeds {_MAX_IMPORT_BYTES // (1024 * 1024)} MB limit",
                )
            chunks.append(chunk)
        body = b"".join(chunks)
        _store_import(data_root, batch_id, clean_name, body)
        return StagedFileResponse(batch_id=batch_id, filename=clean_name, size=total)

    @app.get("/api/research-split")
    def get_research_split() -> ResearchSplit | None:
        try:
            return load_research_split(DEFAULT_RESEARCH_SPLIT_PATH)
        except ResearchSplitError as e:
            raise HTTPException(status_code=500, detail=str(e)) from e


def _install_kill_switch_routes(
    app: FastAPI,
    the_run: Callable[[str], ResolvedRun],
    write: Callable[..., None],
    clock: Callable[[], datetime],
    audit_path: Path,
) -> None:
    run_dep = Annotated[ResolvedRun, Depends(the_run)]

    @app.post("/api/kill-switch")
    def engage_kill_switch(run: run_dep, body: KillSwitchRequest | None = None) -> KillSwitchState:
        """Engage the switch of this run's environment. Already engaged: nothing changes."""
        text = (body.reason.strip() if body else "") or ""
        reason = f"dashboard: {text}" if text else DEFAULT_REASON
        _engage_kill_switch(run, reason, clock())
        return kill_switch_state(run.flag)

    @app.post("/api/kill-switch/clear", dependencies=[Depends(write)])
    def clear_switch(run: run_dep, body: ClearKillSwitchRequest) -> KillSwitchState:
        """Clear the switch of this run's environment (the owner's typed CLEAR and a reason).
        Not engaged: nothing changes."""
        _clear_kill_switch(run, body.reason, clock(), audit_path)
        return kill_switch_state(run.flag)


def _strategy_name(spec_summary: Callable[[str], tuple[str, tuple[str, ...]]], spec: str) -> str:
    """A catalogue strategy's real `name` (what the journal and ledger carry), falling back to
    the file's stem when the file cannot be read."""
    try:
        return spec_summary(spec)[0]
    except (OSError, ValueError, KeyError):
        return spec.removesuffix(".yaml")


def _install_job_routers(
    app: FastAPI, cfg: AppConfig, write: Callable[..., None], audit_path: Path
) -> None:
    global_flag: Callable[[], Path] = cfg.desk_flag or (lambda: cfg.runtime_dir / "KILL")
    crypto_flag = cfg.runtime_dir / "KILL_CRYPTO"
    crypto_journal_path = cfg.crypto_journal_path or (cfg.runtime_dir / "crypto_journal.jsonl")

    def spec_summary(spec: str) -> tuple[str, tuple[str, ...]]:
        """A crypto strategy file's display name and the `pairs` it lists (the runner refuses
        any other symbol)."""
        raw = load_spec_file(resolve_inside(cfg.strategies_root / "crypto", f"crypto/{spec}"))
        if not isinstance(raw, dict):
            raise ValueError(f"{spec} is not a strategy file")
        pairs = raw.get("pairs")
        if not isinstance(pairs, list) or not all(isinstance(p, str) for p in pairs):
            raise ValueError(f"{spec} has no pairs list")
        name = raw.get("name")
        return (name if isinstance(name, str) else spec.removesuffix(".yaml")), tuple(pairs)

    gate_public = cfg.gateio_factory or (lambda: GatePublicMarketData(timeout=5.0))
    ledger = CryptoLedgerService(
        crypto_journal_path=crypto_journal_path,
        runtime_dir=cfg.runtime_dir,
        audit_path=audit_path,
        clock=cfg.clock,
        crypto_policy_loader=cfg.crypto_policy_loader,
        gateio_factory=gate_public,
        gateio_preflight_factory=cfg.gateio_preflight_factory,
        env_path=cfg.env_path,
    )
    notifier = build_notifier(sink=cfg.alert_sink, env_path=cfg.env_path, clock=cfg.clock)
    app.state.notifier = notifier
    app.include_router(alerts_router(notifier, write, cfg.clock))
    pauses = StrategyPauseService(
        notifier=notifier,
        trades=ledger,
        store=JsonStrategyPauseStore(cfg.runtime_dir / "crypto_strategy_pauses.json"),
        clock=cfg.clock,
        audit_path=audit_path,
        known_strategies=lambda desk: tuple(
            _strategy_name(spec_summary, s.spec) for s in desk_strategies(desk)
        ),
    )

    trial_store = JsonlTrialStore(cfg.trials_path or cfg.runtime_dir / "research_trials.jsonl")

    def desk_runner() -> DeskJobRunner:
        return DeskJobRunner(
            strategies_root=cfg.strategies_root,
            data_root=cfg.data_root,
            reports_dir=cfg.reports_dir,
            replays_dir=cfg.runtime_dir / "replays",
            registry_factory=cfg.registry_factory,
            policy_loader=cfg.policy_loader,
            source_factory=cfg.source_factory,
            today=cfg.today,
            clock=cfg.clock,
            desk_db_path=cfg.runtime_dir / "desk.db",
            intelligence_feeds_factory=cfg.intelligence_feeds_factory,
            gateio_factory=cfg.gateio_factory,
            crypto_policy_loader=cfg.crypto_policy_loader,
            gateio_broker_factory=cfg.gateio_preflight_factory,
            crypto_journal_path=crypto_journal_path,
            crypto_flag=crypto_flag,
            global_flag=global_flag,
            env_path=cfg.env_path,
            strategy_pauses=pauses,
            notifier=notifier,
            trial_store=trial_store,
        )

    runner = cfg.job_runner or desk_runner()
    # The position-stop guard always uses a DeskJobRunner, even when a test injects a job runner.
    guard = runner if isinstance(runner, DeskJobRunner) else desk_runner()
    jobs = JobManager(cfg.runtime_dir / "jobs", runner, clock=cfg.clock)
    app.state.jobs = jobs
    app.include_router(jobs_router(jobs, write))
    app.include_router(
        intelligence_router(
            cfg.runtime_dir / "desk.db",
            policy_loader=cfg.policy_loader,
            clock=cfg.clock,
            jobs=jobs,
            write=write,
        )
    )
    app.include_router(
        crypto_router(
            data_root=cfg.data_root,
            strategies_root=cfg.strategies_root,
            registry_factory=cfg.registry_factory,
            forex_flag=cfg.runtime_dir / "KILL_FOREX",
            crypto_flag=crypto_flag,
            global_flag=global_flag,
            audit_path=audit_path,
            crypto_journal_path=crypto_journal_path,
            runtime_dir=cfg.runtime_dir,
            clock=cfg.clock,
            jobs=jobs,
            write=write,
            crypto_policy_loader=cfg.crypto_policy_loader,
            gateio_factory=gate_public,
            crypto_stream_factory=cfg.crypto_stream_factory,
            gateio_preflight_factory=cfg.gateio_preflight_factory,
            env_path=cfg.env_path,
        )
    )
    app.include_router(crypto_ledger_router(service=ledger, pauses=pauses))
    app.include_router(
        crypto_pauses_router(
            pauses=pauses,
            crypto_policy_loader=cfg.crypto_policy_loader,
            write=write,
        )
    )

    app.include_router(
        crypto_shadow_router(
            crypto_journal_path=crypto_journal_path,
            runtime_dir=cfg.runtime_dir,
            strategies_root=cfg.strategies_root,
            data_root=cfg.data_root,
            audit_path=cfg.audit_log or cfg.runtime_dir / "audit.log",
            clock=cfg.clock,
            crypto_policy_loader=cfg.crypto_policy_loader,
            gateio_factory=gate_public,
            gateio_preflight_factory=cfg.gateio_preflight_factory,
            env_path=cfg.env_path,
        )
    )

    def preflight() -> PreflightOutcome:
        report = run_gateio_testnet_preflight(
            crypto_policy_loader=cfg.crypto_policy_loader,
            env_path=cfg.env_path,
            gateio_preflight_factory=cfg.gateio_preflight_factory,
        )
        return PreflightOutcome(
            ok=report.ok,
            error=report.error,
            checks=[
                PreflightCheckView(name=c.name, ok=c.ok, detail=c.detail) for c in report.checks
            ],
        )

    def spec_pairs(spec: str) -> frozenset[str]:
        return frozenset(spec_summary(spec)[1])

    autopilots: dict[AutopilotDesk, CryptoAutopilot] = {
        desk: CryptoAutopilot(
            desk=desk,
            jobs=jobs,
            clock=cfg.clock,
            crypto_flag=crypto_flag,
            global_flag=global_flag,
            account_mode=lambda: cfg.crypto_policy_loader().account_mode,
            preflight=preflight,
            spec_pairs=spec_pairs,
            notifier=notifier,
            stop_check=guard.open_positions_missing_stop,
            engage_kill=guard.engage_crypto_kill_switch,
        )
        for desk in AUTOPILOT_DESKS
    }
    app.state.autopilots = autopilots
    app.include_router(crypto_autopilot_router(autopilots, write, spec_summary))


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """On shutdown, stop the crypto autopilot thread and the job worker (never touches flags)."""
    yield
    autopilots: dict[AutopilotDesk, CryptoAutopilot] = getattr(app.state, "autopilots", {})
    for autopilot in autopilots.values():  # signal all first so the threads wind down together
        autopilot.signal_stop()
    for autopilot in autopilots.values():
        autopilot.join()
    jobs: JobManager | None = getattr(app.state, "jobs", None)
    if jobs is not None:
        jobs.close()
    notifier: AlertNotifier | None = getattr(app.state, "notifier", None)
    if notifier is not None:
        notifier.close()


def create_app(config: AppConfig | None = None) -> FastAPI:
    cfg = config or AppConfig()
    app = FastAPI(title="Desk dashboard API", docs_url=None, redoc_url=None, lifespan=_lifespan)
    install_origin_check(app, own_origins(cfg.port, cfg.extra_origins))
    sessions = Sessions(cfg.session_token or secrets.token_urlsafe(32))
    audit_path = cfg.audit_log or cfg.runtime_dir / "audit.log"
    # With sign-in off the loopback bind and the Host/Origin checks above are the only gate.
    write: Callable[..., None] = sessions.require if cfg.require_sign_in else _no_sign_in
    app.include_router(
        settings_router(
            PolicyEditor(cfg.risk_policy_path, cfg.risk_backups_dir, audit_path, clock=cfg.clock),
            audit_path,
            write,  # every write but engaging the kill switch needs the session (when on)
        )
    )
    _install_job_routers(app, cfg, write, audit_path)
    app.include_router(
        strategies_router(
            cfg.registry_factory,
            cfg.strategies_root,
            cfg.reports_dir,
            JsonCheckResults(cfg.runtime_dir / "validation_checks.json"),
        )
    )
    app.include_router(preferences_router(cfg.runtime_dir / "preferences.json", write))
    app.include_router(reports_router(cfg.reports_dir))

    catalog = RunCatalog(cfg.runtime_dir, desk_flag=cfg.desk_flag)
    store = ParquetBarStore(cfg.data_root)
    app.include_router(
        charts_router(lambda: store, cfg.strategies_root, cfg.runtime_dir / "desk.db")
    )
    app.include_router(day_review_router(lambda: store, cfg.registry_factory, cfg.strategies_root))
    app.include_router(
        live_charts_router(cfg.policy_loader, REPO_ROOT / ".env", cfg.strategies_root)
    )
    app.include_router(
        research_lab_router(
            lambda: store,
            cfg.registry_factory,
            cfg.strategies_root,
            JsonlTrialStore(cfg.trials_path or cfg.runtime_dir / "research_trials.jsonl"),
        )
    )
    the_run = _run_resolver(catalog)
    _install_session_routes(app, sessions, cfg.require_sign_in)
    _install_run_routes(app, catalog, the_run, cfg.policy_loader, store)
    _install_data_routes(app, the_run, store, cfg.data_root, write)
    _install_kill_switch_routes(app, the_run, write, cfg.clock, audit_path)

    frontend_dir = cfg.frontend_dir
    if frontend_dir is not None and (frontend_dir / "index.html").is_file():
        app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")
    return app
