"""The use case behind `desk replay` and the dashboard's replay job.

A replay writes only to its own database, `runtime/replays/<account_id>.db`, with its own
kill-switch flag `runtime/replays/<account_id>.KILL` beside it. It never opens
`runtime/desk.db` and never reads or writes `runtime/KILL`. Each run starts from scratch:
the previous files of the same account id are removed first.
"""

import re
import sqlite3
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pandas as pd

from desk.assessment.application.ports import Assessor, RuleBasedAssessor
from desk.assessment.domain.context import AssessmentContext
from desk.assessment.infrastructure.config_file import (
    AssessmentConfigError,
    load_assessment_config,
)
from desk.entrypoints.runners.progress import SILENT, Cancelled, Reporter, RunFailed
from desk.intelligence.application.ingest import snapshot_for_pair
from desk.intelligence.application.market_events import IntelligenceMarketEvents
from desk.intelligence.application.rate_series import align_rate_differential
from desk.intelligence.domain.macro import RateObservation
from desk.intelligence.infrastructure.sqlite_store import SqliteIntelligenceStore
from desk.journal.infrastructure.sqlite_journal import SqliteJournal
from desk.market_data.application.ports import BarStore
from desk.market_data.domain.instrument import get_instrument
from desk.operations.application.desk_loop import ContextBuilder
from desk.operations.application.replay import Replay, ReplayEnvironment, ReplaySummary
from desk.operations.infrastructure.sqlite_equity_marks import SqliteEquityMarks
from desk.operations.infrastructure.sqlite_loop_states import SqliteLoopStates
from desk.research.application.backtest import NoBars
from desk.risk.application.ports import MarketEvents
from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.kill_switch import FlagFileKillSwitch
from desk.risk.infrastructure.no_market_events import NoMarketEvents
from desk.risk.infrastructure.policy_file import RiskPolicyError
from desk.risk.infrastructure.sqlite_risk_books import SqliteRiskBooks
from desk.shared.domain.money import Money
from desk.shared.infrastructure.database import DEFAULT_DB_PATH, connect, migrate
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.strategies.application.ports import SpecFileError
from desk.strategies.domain.blocks.base import BlockDefinition, FloatArray
from desk.strategies.domain.session import StrategySession
from desk.strategies.domain.signal import Signal
from desk.strategies.domain.spec import SpecReport, build_strategy, validate_spec
from desk.strategies.infrastructure.spec_file import YamlSpecFiles
from desk.trading.application.executor import Executor
from desk.trading.domain.position import Position
from desk.trading.infrastructure.paper_broker import PaperBroker
from desk.trading.infrastructure.sqlite_intents import SqliteEventRecorder, SqliteIntentRepository

REPLAYS_DIR = REPO_ROOT / "runtime" / "replays"
ACCOUNT_CURRENCY = "USD"
_PLAIN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


class SqliteReplayEnvironments:
    """The EnvironmentFactory on a paper broker and one SQLite file per account id."""

    def __init__(self, replays_dir: Path, *, market_events: MarketEvents | None = None) -> None:
        self._dir = replays_dir
        self._market_events: MarketEvents = (
            market_events if market_events is not None else NoMarketEvents()
        )

    def with_market_events(self, market_events: MarketEvents) -> "SqliteReplayEnvironments":
        return SqliteReplayEnvironments(self._dir, market_events=market_events)

    def db_path(self, account_id: str) -> Path:
        return self._dir / f"{account_id}.db"

    def flag_path(self, account_id: str) -> Path:
        return self._dir / f"{account_id}.KILL"

    def remove(self, account_id: str) -> None:
        db = self.db_path(account_id)
        for stale in (db, Path(f"{db}-wal"), Path(f"{db}-shm"), self.flag_path(account_id)):
            stale.unlink(missing_ok=True)

    @contextmanager
    def __call__(
        self, account_id: str, balance: Money, slippage_pips: Decimal, commission_per_lot: Decimal
    ) -> Iterator[ReplayEnvironment]:
        db, flag = self.db_path(account_id), self.flag_path(account_id)
        if db.resolve() == DEFAULT_DB_PATH.resolve():
            raise ValueError(f"{db} is the desk's own database; a replay never opens it")
        self.remove(account_id)  # a replay starts from scratch, with its switch off
        conn = connect(db)
        try:
            migrate(conn)
            broker = PaperBroker(
                account_id=account_id,
                balance=balance,
                slippage_pips=slippage_pips,
                commission_per_lot=commission_per_lot,
            )
            intents = SqliteIntentRepository(conn)
            events = SqliteEventRecorder(conn)
            yield ReplayEnvironment(
                broker=broker,
                executor=Executor(
                    broker=broker,
                    intents=intents,
                    events=events,
                    now=lambda: broker.account().time or datetime.now(UTC),
                ),
                intents=intents,
                journal=SqliteJournal(conn),
                books=SqliteRiskBooks(conn),
                kill_switch=FlagFileKillSwitch(flag, conn, account_id=account_id),
                market_events=self._market_events,
                events=events,
                loop_states=SqliteLoopStates(conn),
                equity_marks=SqliteEquityMarks(conn),
            )
        finally:
            conn.close()


@dataclass(frozen=True)
class ReplayOutcome:
    summary: ReplaySummary
    account_id: str
    db: Path
    flag: Path


class ReplayRunner:
    def __init__(
        self,
        *,
        registry_factory: Callable[[], Mapping[str, BlockDefinition]],
        store_factory: Callable[[], BarStore],
        replays_dir: Path,
        policy_loader: Callable[[], RiskPolicy],
    ) -> None:
        self._registry_factory = registry_factory
        self._store_factory = store_factory
        self.environments = SqliteReplayEnvironments(replays_dir)
        self._policy_loader = policy_loader

    def run(
        self,
        spec_path: Path,
        start: date,
        end: date,
        *,
        pair: str | None = None,
        account_id: str | None = None,
        balance: Decimal = Decimal(10_000),
        intelligence_db: Path | None = None,
        assessment_config: Path | None = None,
        reporter: Reporter = SILENT,
    ) -> ReplayOutcome:
        """Replay `spec_path` over the UTC days [start, end]. Raises RunFailed when it cannot
        run, and Cancelled (after removing the partial replay) when the reporter says so."""
        try:
            policy = self._policy_loader()
        except RiskPolicyError as e:
            raise RunFailed(f"cannot replay without a valid risk policy: {e}") from e
        registry = self._registry_factory()

        assessor: Assessor | None = None
        if assessment_config is not None:
            if not assessment_config.is_file():
                raise RunFailed(f"assessment config not found: {assessment_config}")
            try:
                assessor = RuleBasedAssessor(load_assessment_config(assessment_config))
            except AssessmentConfigError as e:
                raise RunFailed(f"invalid assessment config: {e}") from e

        intel_conn = None
        intel_store: SqliteIntelligenceStore | None = None
        open_env = self.environments
        rate_fn: Callable[[pd.DatetimeIndex], FloatArray] | None = None
        end_utc = _day_start(end + timedelta(days=1))
        try:
            rates: tuple[RateObservation, ...] = ()
            if intelligence_db is not None:
                if not intelligence_db.is_file():
                    raise RunFailed(f"intelligence database not found: {intelligence_db}")
                try:
                    intel_conn = connect(intelligence_db)
                    migrate(intel_conn)
                    intel_store = SqliteIntelligenceStore(intel_conn)
                    rates = intel_store.rates_up_to(end_utc)
                except (sqlite3.Error, OSError) as e:
                    raise RunFailed(
                        f"cannot read intelligence database {intelligence_db}: {e}"
                    ) from e
                open_env = self.environments.with_market_events(
                    IntelligenceMarketEvents(
                        intel_store,
                        min_impact=policy.news_blackout.impact,
                        minutes_before=policy.news_blackout.minutes_before,
                        minutes_after=policy.news_blackout.minutes_after,
                    )
                )

            context_builder: ContextBuilder | None = None
            if assessor is not None:
                store_ref = intel_store

                def _build_context(
                    sig: Signal,
                    window: pd.DataFrame,
                    positions: tuple[Position, ...],
                    now: datetime,
                ) -> AssessmentContext:
                    del window
                    snap = (
                        None
                        if store_ref is None
                        else snapshot_for_pair(
                            store_ref,
                            sig.symbol,
                            now,
                            min_impact=policy.news_blackout.impact,
                            minutes_before=policy.news_blackout.minutes_before,
                            minutes_after=policy.news_blackout.minutes_after,
                        )
                    )
                    return AssessmentContext(now=now, snapshot=snap, open_positions=positions)

                context_builder = _build_context

            report = _load_spec_report(spec_path, registry)
            spec = report.spec
            assert spec is not None
            chosen = pair or spec.pairs[0]
            try:
                instrument = get_instrument(chosen)
            except KeyError as e:
                raise RunFailed(str(e)) from e

            rate_ccys = {obs.currency.strip().upper() for obs in rates}
            has_pair_rates = instrument.base in rate_ccys and instrument.quote in rate_ccys
            _check_unmet_data(spec_path, report, has_rates=has_pair_rates)

            name = account_id if account_id is not None else f"replay-{spec.name}-{chosen}"
            if not _PLAIN_NAME.fullmatch(name):
                raise RunFailed(
                    f"account id {name!r} must be a plain name (letters, digits, _ . -)"
                )
            try:
                money = Money(amount=balance, currency=ACCOUNT_CURRENCY)
                if money.amount <= 0:
                    raise ValueError("the balance must be positive")
            except (ValueError, InvalidOperation) as e:
                raise RunFailed(f"invalid --balance: {e}") from e

            if has_pair_rates:
                stored_rates = rates
                base_ccy, quote_ccy = instrument.base, instrument.quote
                rate_fn = lambda idx: align_rate_differential(  # noqa: E731
                    idx, stored_rates, base_ccy, quote_ccy
                )

            session = StrategySession(
                build_strategy(spec, registry), instrument, spec.timeframe, registry=registry
            )
            replay = Replay(
                session=session,
                policy=policy,
                store=self._store_factory(),
                open_environment=open_env,
                rate_differential=rate_fn,
                assessor=assessor,
                context_builder=context_builder,
            )

            def tick(fraction: float) -> None:
                reporter.progress(fraction)
                reporter.checkpoint()

            reporter.log(f"replay {spec.name} {chosen} {start} to {end}")
            try:
                reporter.checkpoint()
                summary = replay.run(
                    _day_start(start),
                    end_utc,
                    account_id=name,
                    balance=money,
                    progress=tick,
                )
            except Cancelled:
                self.environments.remove(name)
                raise
            except NoBars as e:
                raise RunFailed(
                    f"{spec.name} {chosen}: {e};"
                    " fetch them first: Market data → Update in the dashboard"
                ) from e
            return ReplayOutcome(
                summary, name, self.environments.db_path(name), self.environments.flag_path(name)
            )
        finally:
            if intel_conn is not None:
                intel_conn.close()


def _load_spec_report(path: Path, registry: Mapping[str, BlockDefinition]) -> SpecReport:
    try:
        raw = YamlSpecFiles().load(path)
    except SpecFileError as e:
        raise RunFailed(str(e)) from e
    report = validate_spec(raw, registry)
    if not report.ok or report.spec is None:
        raise RunFailed(f"{path}: invalid spec", *(f"  error: {e}" for e in report.errors))
    return report


def _check_unmet_data(path: Path, report: SpecReport, *, has_rates: bool) -> None:
    remaining_unmet = tuple(
        u for u in report.unmet_data if not (u == "rate_differential" and has_rates)
    )
    if remaining_unmet:
        raise RunFailed(
            f"{path}: not run: needs {', '.join(remaining_unmet)} data,"
            " which is not available yet (M4)"
        )


def _day_start(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)
