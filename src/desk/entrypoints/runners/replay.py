"""The use case behind `desk replay` and the dashboard's replay job.

A replay writes only to its own database, `runtime/replays/<account_id>.db`, with its own
kill-switch flag `runtime/replays/<account_id>.KILL` beside it. It never opens
`runtime/desk.db` and never reads or writes `runtime/KILL`. Each run starts from scratch:
the previous files of the same account id are removed first.
"""

import re
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from desk.entrypoints.runners.progress import SILENT, Cancelled, Reporter, RunFailed
from desk.journal.infrastructure.sqlite_journal import SqliteJournal
from desk.market_data.application.ports import BarStore
from desk.market_data.domain.instrument import get_instrument
from desk.operations.application.replay import Replay, ReplayEnvironment, ReplaySummary
from desk.operations.infrastructure.sqlite_equity_marks import SqliteEquityMarks
from desk.operations.infrastructure.sqlite_loop_states import SqliteLoopStates
from desk.research.application.backtest import NoBars
from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.kill_switch import FlagFileKillSwitch
from desk.risk.infrastructure.no_market_events import NoMarketEvents
from desk.risk.infrastructure.policy_file import RiskPolicyError
from desk.risk.infrastructure.sqlite_risk_books import SqliteRiskBooks
from desk.shared.domain.money import Money
from desk.shared.infrastructure.database import DEFAULT_DB_PATH, connect, migrate
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.strategies.application.ports import SpecFileError
from desk.strategies.domain.blocks.base import BlockDefinition
from desk.strategies.domain.session import StrategySession
from desk.strategies.domain.spec import StrategySpec, build_strategy, validate_spec
from desk.strategies.infrastructure.spec_file import YamlSpecFiles
from desk.trading.application.executor import Executor
from desk.trading.infrastructure.paper_broker import PaperBroker
from desk.trading.infrastructure.sqlite_intents import SqliteEventRecorder, SqliteIntentRepository

REPLAYS_DIR = REPO_ROOT / "runtime" / "replays"
ACCOUNT_CURRENCY = "USD"
_PLAIN_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


class SqliteReplayEnvironments:
    """The EnvironmentFactory on a paper broker and one SQLite file per account id."""

    def __init__(self, replays_dir: Path) -> None:
        self._dir = replays_dir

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
                market_events=NoMarketEvents(),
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
        reporter: Reporter = SILENT,
    ) -> ReplayOutcome:
        """Replay `spec_path` over the UTC days [start, end]. Raises RunFailed when it cannot
        run, and Cancelled (after removing the partial replay) when the reporter says so."""
        try:
            policy = self._policy_loader()
        except RiskPolicyError as e:
            raise RunFailed(f"cannot replay without a valid risk policy: {e}") from e
        registry = self._registry_factory()
        spec = _load_spec(spec_path, registry)
        chosen = pair or spec.pairs[0]
        try:
            instrument = get_instrument(chosen)
        except KeyError as e:
            raise RunFailed(str(e)) from e
        name = account_id if account_id is not None else f"replay-{spec.name}-{chosen}"
        if not _PLAIN_NAME.fullmatch(name):
            raise RunFailed(f"account id {name!r} must be a plain name (letters, digits, _ . -)")
        try:
            money = Money(amount=balance, currency=ACCOUNT_CURRENCY)
            if money.amount <= 0:
                raise ValueError("the balance must be positive")
        except (ValueError, InvalidOperation) as e:
            raise RunFailed(f"invalid --balance: {e}") from e
        session = StrategySession(
            build_strategy(spec, registry), instrument, spec.timeframe, registry=registry
        )
        replay = Replay(
            session=session,
            policy=policy,
            store=self._store_factory(),
            open_environment=self.environments,
        )

        def tick(fraction: float) -> None:
            reporter.progress(fraction)
            reporter.checkpoint()

        reporter.log(f"replay {spec.name} {chosen} {start} to {end}")
        try:
            reporter.checkpoint()
            summary = replay.run(
                _day_start(start),
                _day_start(end + timedelta(days=1)),
                account_id=name,
                balance=money,
                progress=tick,
            )
        except Cancelled:
            self.environments.remove(name)
            raise
        except NoBars as e:
            raise RunFailed(
                f"{spec.name} {chosen}: {e}; fetch them first: Run → Fetch data in the dashboard"
                f" (or `desk data fetch`)"
            ) from e
        return ReplayOutcome(
            summary, name, self.environments.db_path(name), self.environments.flag_path(name)
        )


def _load_spec(path: Path, registry: Mapping[str, BlockDefinition]) -> StrategySpec:
    try:
        raw = YamlSpecFiles().load(path)
    except SpecFileError as e:
        raise RunFailed(str(e)) from e
    report = validate_spec(raw, registry)
    if not report.ok or report.spec is None:
        raise RunFailed(f"{path}: invalid spec", *(f"  error: {e}" for e in report.errors))
    if report.unmet_data:
        raise RunFailed(
            f"{path}: not run: needs {', '.join(report.unmet_data)} data,"
            " which is not available yet (M4)"
        )
    return report.spec


def _day_start(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)
