"""`desk replay SPEC.yaml --start --end`: a strategy over stored history through the whole
pipeline (strategy session, risk manager, journal, executor) on a throwaway paper broker.

A replay writes only to its own database, `runtime/replays/<account_id>.db`, with its own
kill-switch flag `runtime/replays/<account_id>.KILL` beside it. It never opens
`runtime/desk.db` and never reads or writes `runtime/KILL`. Each run starts from scratch:
the previous files of the same account id are removed first.
"""

import argparse
import re
import sys
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from desk.journal.infrastructure.sqlite_journal import SqliteJournal
from desk.market_data.application.ports import BarStore
from desk.market_data.domain.instrument import get_instrument
from desk.operations.application.replay import (
    Replay,
    ReplayEnvironment,
    ReplaySummary,
)
from desk.operations.infrastructure.sqlite_equity_marks import SqliteEquityMarks
from desk.operations.infrastructure.sqlite_loop_states import SqliteLoopStates
from desk.research.application.backtest import NoBars
from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.kill_switch import FlagFileKillSwitch
from desk.risk.infrastructure.no_market_events import NoMarketEvents
from desk.risk.infrastructure.policy_file import RiskPolicyError, load_risk_policy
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

RegistryFactory = Callable[[], Mapping[str, BlockDefinition]]
StoreFactory = Callable[[], BarStore]


def register(
    subparsers: Any,  # argparse's _SubParsersAction, which has no public type
    registry_factory: RegistryFactory,
    store_factory: StoreFactory,
    *,
    replays_dir: Path = REPLAYS_DIR,
    policy_loader: Callable[[], RiskPolicy] = load_risk_policy,
) -> None:
    cli = _ReplayCli(registry_factory, store_factory, replays_dir, policy_loader)
    replay = subparsers.add_parser(
        "replay", help="run a strategy over stored history through the whole desk pipeline"
    )
    replay.add_argument("spec", type=Path, metavar="SPEC.yaml")
    replay.add_argument("--start", type=date.fromisoformat, required=True, help="first UTC day")
    replay.add_argument(
        "--end", type=date.fromisoformat, required=True, help="last UTC day, included"
    )
    replay.add_argument("--pair", help="run on this pair instead of the spec's first pair")
    replay.add_argument(
        "--account-id", help="names the replay database (default: replay-<strategy>-<pair>)"
    )
    replay.add_argument(
        "--balance", type=Decimal, default=Decimal(10_000), help="USD to start with"
    )
    replay.set_defaults(handler=cli.run)


class SqliteReplayEnvironments:
    """The EnvironmentFactory on a paper broker and one SQLite file per account id."""

    def __init__(self, replays_dir: Path) -> None:
        self._dir = replays_dir

    def db_path(self, account_id: str) -> Path:
        return self._dir / f"{account_id}.db"

    def flag_path(self, account_id: str) -> Path:
        return self._dir / f"{account_id}.KILL"

    @contextmanager
    def __call__(
        self, account_id: str, balance: Money, slippage_pips: Decimal, commission_per_lot: Decimal
    ) -> Iterator[ReplayEnvironment]:
        db, flag = self.db_path(account_id), self.flag_path(account_id)
        if db.resolve() == DEFAULT_DB_PATH.resolve():
            raise ValueError(f"{db} is the desk's own database; a replay never opens it")
        for stale in (db, Path(f"{db}-wal"), Path(f"{db}-shm"), flag):
            stale.unlink(missing_ok=True)  # a replay starts from scratch, with its switch off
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


class _ReplayCli:
    def __init__(
        self,
        registry_factory: RegistryFactory,
        store_factory: StoreFactory,
        replays_dir: Path,
        policy_loader: Callable[[], RiskPolicy],
    ) -> None:
        self._registry_factory = registry_factory
        self._store_factory = store_factory
        self._environments = SqliteReplayEnvironments(replays_dir)
        self._policy_loader = policy_loader

    def run(self, args: argparse.Namespace) -> int:
        try:
            policy = self._policy_loader()
        except RiskPolicyError as e:
            _err(f"cannot replay without a valid risk policy: {e}")
            return 1
        registry = self._registry_factory()
        spec = self._load_spec(args.spec, registry)
        if spec is None:
            return 1
        pair = args.pair or spec.pairs[0]
        try:
            instrument = get_instrument(pair)
        except KeyError as e:
            _err(str(e))
            return 1
        account_id = args.account_id if args.account_id is not None else _default_id(spec, pair)
        if not _PLAIN_NAME.fullmatch(account_id):
            _err(f"account id {account_id!r} must be a plain name (letters, digits, _ . -)")
            return 1
        try:
            balance = Money(amount=args.balance, currency=ACCOUNT_CURRENCY)
            if balance.amount <= 0:
                raise ValueError("the balance must be positive")
        except (ValueError, InvalidOperation) as e:
            _err(f"invalid --balance: {e}")
            return 1
        start = _day_start(args.start)
        end = _day_start(args.end + timedelta(days=1))
        session = StrategySession(
            build_strategy(spec, registry), instrument, spec.timeframe, registry=registry
        )
        replay = Replay(
            session=session,
            policy=policy,
            store=self._store_factory(),
            open_environment=self._environments,
        )
        try:
            summary = replay.run(start, end, account_id=account_id, balance=balance)
        except NoBars as e:
            _err(f"{spec.name} {pair}: {e}; fetch them first with `desk data fetch`")
            return 1
        _print(
            summary,
            self._environments.db_path(account_id),
            self._environments.flag_path(account_id),
        )
        return 0

    def _load_spec(
        self, path: Path, registry: Mapping[str, BlockDefinition]
    ) -> StrategySpec | None:
        try:
            raw = YamlSpecFiles().load(path)
        except SpecFileError as e:
            _err(str(e))
            return None
        report = validate_spec(raw, registry)
        if not report.ok or report.spec is None:
            _err(f"{path}: invalid spec")
            for error in report.errors:
                _err(f"  error: {error}")
            return None
        if report.unmet_data:
            _err(
                f"{path}: not run: needs {', '.join(report.unmet_data)} data,"
                " which is not available yet (M4)"
            )
            return None
        return report.spec


def _default_id(spec: StrategySpec, pair: str) -> str:
    return f"replay-{spec.name}-{pair}"


def _day_start(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def _err(message: str) -> None:
    print(message, file=sys.stderr)


def _print(summary: ReplaySummary, db: Path, flag: Path) -> None:
    ccy = summary.net_pnl.currency
    wins = sum(1 for t in summary.trades if t.pnl.amount > 0)
    print(f"{summary.strategy} {summary.pair} replay of {summary.bars:,} bars, net of costs")
    print(
        f"  trades {len(summary.trades)} ({wins} winners)"
        f"  net P&L {summary.net_pnl.amount:,.2f} {ccy}"
        f"  final balance {summary.final_balance.amount:,.2f} {ccy}"
        f"  still open {summary.open_positions}"
    )
    decisions = ", ".join(f"{n} {k}" for k, n in sorted(summary.decisions.items())) or "none"
    print(f"  decisions: {decisions}")
    events = ", ".join(f"{n} {k}" for k, n in sorted(summary.events.items())) or "none"
    print(f"  events: {events}")
    print(f"  database: {db}  (kill switch: {flag})")
