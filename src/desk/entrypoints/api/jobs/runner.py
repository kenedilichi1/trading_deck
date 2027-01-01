"""The real work of each job kind: the same runners the CLI commands call, wired to the
stores, the risk policy and the report folders."""

import hashlib
import logging
import math
import shutil
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal

import pandas as pd

from desk.entrypoints.api.jobs.crypto_pause_gate import (
    EntryBlock,
    paused_entry_outcome,
    spot_sleeve_open_risk,
    testnet_sleeve_open_risk,
)
from desk.entrypoints.api.jobs.crypto_pause_gate import pause_reason as pause_reason_for
from desk.entrypoints.api.jobs.models import (
    BacktestJob,
    BacktestResult,
    BacktestRunView,
    CryptoBacktestJob,
    CryptoBacktestJobResult,
    CryptoFetchJob,
    CryptoFetchResult,
    CryptoFundingCaptureJob,
    CryptoFundingCaptureJobResult,
    CryptoRunStepJob,
    CryptoRunStepParams,
    CryptoRunStepResult,
    CryptoValidateJob,
    CryptoValidateJobResult,
    DataFetchJob,
    DataFetchResult,
    DataImportJob,
    DataImportResult,
    DayFailureView,
    IntelligenceRefreshJob,
    IntelligenceRefreshResult,
    JobOutcome,
    JobRequest,
    RebuildBarsJob,
    RebuildBarsResult,
    ReplayJob,
    ReplayResult,
    StrategyValidateJob,
    StrategyValidateResult,
)
from desk.entrypoints.api.spec_paths import resolve_inside
from desk.entrypoints.api.spec_views import ConsistencyCheckView, display_path, spec_file_view
from desk.entrypoints.runners.crypto_pauses import StrategyPauseService
from desk.entrypoints.runners.data import fetch_history, import_csv_history, rebuild_history
from desk.entrypoints.runners.env import read_dotenv, scrub_credentials
from desk.entrypoints.runners.intelligence import default_intelligence_feeds
from desk.entrypoints.runners.network import ExchangeUnreachable, is_network_error
from desk.entrypoints.runners.progress import Cancelled, NetworkRunFailed, Reporter, RunFailed
from desk.entrypoints.runners.replay import ReplayRunner
from desk.entrypoints.runners.research import (
    BacktestEntry,
    BacktestRunner,
    Problem,
    Skipped,
    validate_specs,
)
from desk.intelligence.application.ingest import refresh_intelligence
from desk.intelligence.application.ports import CotFeed, NewsFeed, RateFeed
from desk.intelligence.infrastructure.sqlite_store import SqliteIntelligenceStore
from desk.market_data.application.ports import MinuteBarSource
from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS
from desk.market_data.infrastructure.funding_store import ParquetFundingStore
from desk.market_data.infrastructure.gateio_public import (
    GateCategory,
    GateMarketDataError,
    GatePublicMarketData,
)
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.operations.application.crypto_executor import (
    CryptoDecisionEntry,
    CryptoDecisionOutcome,
    CryptoExecutor,
    CryptoLaneMode,
    CryptoSignal,
)
from desk.operations.application.crypto_runner import CryptoLiveRunner
from desk.operations.application.ports import Notifier
from desk.operations.application.position_ownership import (
    has_loss_side_stop,
    ownership_skip_reason,
    position_owner_entry,
    positions_missing_stop,
)
from desk.operations.infrastructure.crypto_journal import JsonlCryptoDecisionJournal
from desk.operations.infrastructure.crypto_risk_book_store import (
    CryptoRiskBookStoreError,
    JsonCryptoRiskBookStore,
)
from desk.research.application.ports import TrialStore
from desk.research.application.trials import TrialRecorder
from desk.research.domain.crypto_ablation import (
    run_ablation_study,
    run_random_entry_benchmark,
)
from desk.research.domain.crypto_backtest import (
    CryptoBacktestConfig,
    CryptoBacktestResult,
    CryptoCostModel,
    run_crypto_backtest,
)
from desk.research.domain.crypto_benchmark import (
    CRYPTO_DAYS_PER_YEAR,
    compare_against_benchmark,
    crypto_daily_returns,
    run_buy_and_hold_benchmark,
)
from desk.research.domain.crypto_validation import run_crypto_validation
from desk.research.domain.fingerprint import bars_hash
from desk.research.domain.funding_capture import FundingCaptureConfig, run_funding_capture
from desk.research.domain.trial import ParamValue, TrialKind, config_hash
from desk.research.infrastructure.trial_store import JsonlTrialStore
from desk.risk.domain.crypto_policy import (
    CryptoOpenPosition as RiskOpenPosition,
)
from desk.risk.domain.crypto_policy import (
    CryptoRiskPolicy,
    FeeGateEvaluation,
    effective_crypto_limits,
    evaluate_crypto_risk,
    evaluate_fee_gate,
)
from desk.risk.domain.crypto_sizing import crypto_stop_out_loss_per_unit
from desk.risk.domain.policy import RiskPolicy
from desk.risk.infrastructure.crypto_policy_file import (
    CryptoRiskPolicyError,
    load_crypto_risk_policy,
)
from desk.risk.infrastructure.kill_switch import flag_engaged, write_flag
from desk.shared.domain.money import Money
from desk.shared.domain.primitives import Side
from desk.shared.infrastructure.database import connect, migrate
from desk.shared.infrastructure.paths import REPO_ROOT
from desk.strategies.application.consistency_checks import consistency_on_bars
from desk.strategies.application.ports import SpecFileError, StoredChecks
from desk.strategies.application.validate_inbox import FileReport
from desk.strategies.domain.blocks.base import BlockDefinition, TradeState
from desk.strategies.domain.session import SessionState, StrategySession
from desk.strategies.domain.spec import StrategySpec, build_strategy, spec_hash, validate_spec
from desk.strategies.domain.structure import build_market_map
from desk.strategies.infrastructure.check_results_file import JsonCheckResults
from desk.strategies.infrastructure.spec_file import load_spec_file
from desk.trading.application.crypto_ports import (
    CryptoBrokerPort,
)
from desk.trading.application.crypto_ports import (
    CryptoOpenPosition as BrokerOpenPosition,
)
from desk.trading.infrastructure.gateio_broker import (
    DryRunGateBroker,
    GateBroker,
    GateBrokerError,
    GateCredentials,
    GateTransportError,
)
from desk.trading.infrastructure.spot_paper_broker import (
    SpotPaperBroker,
    SpotPaperError,
    SpotPaperPosition,
)

log = logging.getLogger(__name__)

FETCH_CHUNK_DAYS = 7  # a fetch is checked for cancelling, and reports progress, every week

IntelligenceFeedsFactory = Callable[
    [], tuple[Sequence[NewsFeed], Sequence[RateFeed], Sequence[CotFeed]]
]


class DeskJobRunner:
    def __init__(
        self,
        *,
        strategies_root: Path,
        data_root: Path,
        reports_dir: Path,
        replays_dir: Path,
        registry_factory: Callable[[], Mapping[str, BlockDefinition]],
        policy_loader: Callable[[], RiskPolicy],
        source_factory: Callable[[Path], MinuteBarSource],
        today: Callable[[], date],
        clock: Callable[[], datetime],
        desk_db_path: Path | None = None,
        intelligence_feeds_factory: IntelligenceFeedsFactory | None = None,
        gateio_factory: Callable[[], GatePublicMarketData] | None = None,
        crypto_policy_loader: Callable[[], CryptoRiskPolicy] = load_crypto_risk_policy,
        gateio_broker_factory: Callable[[GateCredentials], GateBroker] | None = None,
        crypto_journal_path: Path | None = None,
        crypto_flag: Path | None = None,
        global_flag: Callable[[], Path] | None = None,
        env_path: Path = REPO_ROOT / ".env",
        strategy_pauses: StrategyPauseService,
        notifier: Notifier | None = None,
        trial_store: TrialStore | None = None,
    ) -> None:
        self._strategies = strategies_root
        self._data_root = data_root
        self._registry_factory = registry_factory
        self._source_factory = source_factory
        self._today = today
        self._clock = clock
        self._desk_db_path = desk_db_path or (replays_dir.parent / "desk.db")
        self._intelligence_feeds_factory = intelligence_feeds_factory or default_intelligence_feeds
        self._gateio_factory = gateio_factory or GatePublicMarketData
        self._crypto_policy_loader = crypto_policy_loader
        self._gateio_broker_factory = gateio_broker_factory
        self._crypto_journal_path = crypto_journal_path or (
            replays_dir.parent / "crypto_journal.jsonl"
        )
        self._crypto_flag = crypto_flag or (replays_dir.parent / "KILL_CRYPTO")
        self._global_flag = global_flag or (lambda: replays_dir.parent / "KILL")
        self._env_path = env_path
        self._pauses = strategy_pauses
        self._notifier = notifier
        self._check_results = JsonCheckResults(replays_dir.parent / "validation_checks.json")
        self._trials = TrialRecorder(
            trial_store or JsonlTrialStore(replays_dir.parent / "research_trials.jsonl"), clock
        )
        self._backtests = BacktestRunner(
            registry_factory=registry_factory,
            store_factory=lambda: ParquetBarStore(data_root),
            strategies_root=strategies_root,
            reports_dir=reports_dir,
            clock=clock,
            data_source=None,
            policy_loader=policy_loader,
            trials=self._trials,
        )
        self._replays = ReplayRunner(
            registry_factory=registry_factory,
            store_factory=lambda: ParquetBarStore(data_root),
            replays_dir=replays_dir,
            policy_loader=policy_loader,
        )

    def check(self, request: JobRequest) -> None:
        """Every spec path must resolve inside strategies/ (SpecPathError is a ValueError)."""
        match request:
            case BacktestJob() if request.params.spec is not None:
                resolve_inside(self._strategies, request.params.spec)
            case ReplayJob():
                resolve_inside(self._strategies, request.params.spec)
            case StrategyValidateJob():
                for raw in request.params.paths:
                    resolve_inside(self._strategies, raw, folders=True)
            case CryptoBacktestJob():
                _resolve_crypto_spec(self._strategies, request.params.spec)
            case CryptoRunStepJob():
                _resolve_crypto_spec(self._strategies, request.params.spec)
            case CryptoValidateJob():
                _resolve_crypto_spec(self._strategies, request.params.spec)

    def run(self, request: JobRequest, reporter: Reporter) -> JobOutcome:
        match request:
            case DataFetchJob():
                return self._fetch(request, reporter)
            case DataImportJob():
                return self._import(request, reporter)
            case RebuildBarsJob():
                return self._rebuild(request, reporter)
            case StrategyValidateJob():
                return self._validate(request, reporter)
            case BacktestJob():
                return self._backtest(request, reporter)
            case ReplayJob():
                return self._replay(request, reporter)
            case IntelligenceRefreshJob():
                return self._intelligence_refresh(reporter)
            case CryptoFetchJob():
                return self._crypto_fetch(request, reporter)
            case CryptoBacktestJob():
                return self._crypto_backtest(request, reporter)
            case CryptoFundingCaptureJob():
                return self._crypto_funding_capture(request, reporter)
            case CryptoRunStepJob():
                return self._crypto_run_step(request, reporter)
            case CryptoValidateJob():
                return self._crypto_validate(request, reporter)

    def _import(self, request: DataImportJob, reporter: Reporter) -> JobOutcome:
        p = request.params
        staged_dir = self._data_root / "imports" / p.batch_id
        try:
            outcome = import_csv_history(
                [staged_dir],
                ParquetBarStore(self._data_root),
                p.symbol,
                csv_format=p.csv_format,
                utc_offset_hours=p.utc_offset_hours,
                spread=p.spread,
                reporter=reporter,
            )
        finally:
            shutil.rmtree(staged_dir, ignore_errors=True)
        result = DataImportResult(
            kind="data_import",
            symbol=p.symbol,
            start=outcome.start,
            end=outcome.end,
            days_imported=len(outcome.report.fetched),
            assumed_spread=outcome.assumed_spread,
            source=outcome.source_name,
        )
        return JobOutcome(result, None)

    def _fetch(self, request: DataFetchJob, reporter: Reporter) -> JobOutcome:
        p = request.params
        outcome = fetch_history(
            self._source_factory(self._data_root),
            ParquetBarStore(self._data_root),
            p.symbol,
            p.start,
            p.end,
            today=self._today(),
            reporter=reporter,
            chunk_days=FETCH_CHUNK_DAYS,
        )
        report = outcome.report
        result = DataFetchResult(
            kind="data_fetch",
            symbol=p.symbol,
            start=outcome.start,
            end=outcome.end,
            end_moved=outcome.end_moved,
            fetched=list(report.fetched),
            empty=list(report.empty),
            failed=[DayFailureView(day=f.day, reason=f.reason) for f in report.failed],
            skipped=report.skipped,
        )
        failure = f"{len(report.failed)} days failed to download" if report.failed else None
        return JobOutcome(result, failure)

    def _rebuild(self, request: RebuildBarsJob, reporter: Reporter) -> JobOutcome:
        p = request.params
        outcome = rebuild_history(
            ParquetBarStore(self._data_root), p.symbol, p.start, p.end, reporter=reporter
        )
        result = RebuildBarsResult(
            kind="rebuild_bars",
            symbol=p.symbol,
            start=outcome.start,
            end=outcome.end,
            days_rebuilt=outcome.days,
        )
        return JobOutcome(result, None)

    def _validate(self, request: StrategyValidateJob, reporter: Reporter) -> JobOutcome:
        paths = [
            resolve_inside(self._strategies, raw, folders=True) for raw in request.params.paths
        ]
        reports = validate_specs(
            paths,
            registry=self._registry_factory(),
            strategies_root=self._strategies,
            bars=ParquetBarStore(self._data_root),
            now=self._clock(),
            checkpoint=reporter.checkpoint,
        )
        self._remember_checks(reports)
        reporter.progress(1.0)
        files = [spec_file_view(r, self._strategies) for r in reports]
        invalid = sum(not f.ok for f in files)
        reporter.log(f"{len(files)} files: {len(files) - invalid} ok, {invalid} invalid")
        # Invalid specs are what the report is about, not a failed job.
        result = StrategyValidateResult(
            kind="strategy_validate", files=files, valid=len(files) - invalid, invalid=invalid
        )
        return JobOutcome(result, None)

    def _remember_checks(self, reports: list[FileReport]) -> None:
        """Keep the checks that really ran (not the skipped ones) for the strategies list."""
        for report in reports:
            spec = report.report.spec
            if spec is None or report.checked_on is None or report.checked_at is None:
                continue
            self._check_results.save(
                display_path(report.path, self._strategies),
                StoredChecks(
                    spec_hash=spec_hash(spec),
                    checks=report.checks,
                    checked_on=report.checked_on,
                    checked_at=report.checked_at,
                ),
            )

    def _backtest(self, request: BacktestJob, reporter: Reporter) -> JobOutcome:
        p = request.params
        spec = None if p.spec is None else resolve_inside(self._strategies, p.spec)
        outcome = self._backtests.run(
            spec,
            baselines=p.baselines,
            pair=p.pair,
            start=p.start,
            end=p.end,
            reporter=reporter,
        )
        runs: list[BacktestRunView] = []
        skipped: list[str] = []
        problems: list[str] = []
        for event in outcome.events:
            match event:
                case BacktestEntry():
                    runs.append(_run_view(event))
                case Skipped():
                    skipped.append(event.text)
                case Problem():
                    problems.append(event.text)
        result = BacktestResult(kind="backtest", runs=runs, skipped=skipped, problems=problems)
        failure = "; ".join(problems) if outcome.failed else None
        return JobOutcome(result, failure)

    def _replay(self, request: ReplayJob, reporter: Reporter) -> JobOutcome:
        # Not recorded as a trial: a replay runs one spec forward on stored bars to inspect its
        # decisions; it selects between no alternatives, so it adds nothing to the count of tries.
        p = request.params
        outcome = self._replays.run(
            resolve_inside(self._strategies, p.spec),
            p.start,
            p.end,
            pair=p.pair,
            balance=p.balance,
            reporter=reporter,
        )
        s = outcome.summary
        result = ReplayResult(
            kind="replay",
            run_id=f"replay:{outcome.account_id}",
            account_id=outcome.account_id,
            strategy=s.strategy,
            pair=s.pair,
            bars=s.bars,
            trades=len(s.trades),
            winners=sum(1 for t in s.trades if t.pnl.amount > 0),
            currency=s.net_pnl.currency,
            net_pnl=format(s.net_pnl.amount, "f"),
            final_balance=format(s.final_balance.amount, "f"),
            open_positions=s.open_positions,
            decisions=dict(s.decisions),
            events=dict(s.events),
        )
        return JobOutcome(result, None)

    def _intelligence_refresh(self, reporter: Reporter) -> JobOutcome:
        reporter.log("fetching official news, policy rate, and positioning feeds")
        reporter.checkpoint()
        news_feeds, rate_feeds, cot_feeds = self._intelligence_feeds_factory()
        conn = connect(self._desk_db_path)
        try:
            migrate(conn)
            store = SqliteIntelligenceStore(conn)
            summary = refresh_intelligence(
                store,
                news_feeds=news_feeds,
                rate_feeds=rate_feeds,
                cot_feeds=cot_feeds,
                now=self._clock(),
            )
        finally:
            conn.close()
        reporter.log(
            f"saved {summary.news_saved} news, {summary.rates_saved} rates, {summary.cot_saved} COT"
        )
        for err in summary.errors:
            reporter.log(f"source warning: {err}")
        reporter.progress(1.0)
        result = IntelligenceRefreshResult(
            kind="intelligence_refresh",
            news_saved=summary.news_saved,
            rates_saved=summary.rates_saved,
            cot_saved=summary.cot_saved,
            errors=list(summary.errors),
        )
        return JobOutcome(result, None)

    def _crypto_fetch(self, request: CryptoFetchJob, reporter: Reporter) -> JobOutcome:
        p = request.params
        inst = CRYPTO_INSTRUMENTS[p.symbol]
        end = self._clock()
        start = end - timedelta(days=p.days)
        category: GateCategory = "spot" if inst.market_kind == "crypto_spot" else "linear"

        reporter.log(f"fetching {p.symbol} {p.timeframe} ({category}) for last {p.days} days")
        reporter.checkpoint()
        client = self._gateio_factory()
        tf = Timeframe(p.timeframe)
        bars = client.fetch_klines_range(
            p.symbol,
            tf,
            start=start,
            end=end,
            category=category,
        )
        bar_store = ParquetBarStore(self._data_root)
        if not bars.empty:
            bar_store.write(p.symbol, tf, bars)
        bars_fetched = len(bars)
        reporter.progress(0.4)

        funding_fetched = 0
        if inst.market_kind == "crypto_perp":
            reporter.checkpoint()
            rates = client.fetch_funding_range(p.symbol, start=start, end=end)
            ParquetFundingStore(self._data_root).write(p.symbol, rates)
            funding_fetched = len(rates)
            reporter.progress(0.7)
            spot_symbol = f"{p.symbol}_SPOT"
            if p.include_spot and spot_symbol in CRYPTO_INSTRUMENTS:
                reporter.checkpoint()
                spot_bars = client.fetch_klines_range(
                    spot_symbol,
                    tf,
                    start=start,
                    end=end,
                    category="spot",
                )
                if not spot_bars.empty:
                    bar_store.write(spot_symbol, tf, spot_bars)
                bars_fetched += len(spot_bars)

        reporter.log(f"fetched {bars_fetched} bars and {funding_fetched} funding rates")
        reporter.progress(1.0)
        result = CryptoFetchResult(
            kind="crypto_fetch",
            symbol=p.symbol,
            timeframe=p.timeframe,
            bars_fetched=bars_fetched,
            funding_fetched=funding_fetched,
            start=start,
            end=end,
        )
        return JobOutcome(result, None)

    def _crypto_backtest(self, request: CryptoBacktestJob, reporter: Reporter) -> JobOutcome:
        p = request.params
        spec_path = _resolve_crypto_spec(self._strategies, p.spec)
        registry = self._registry_factory()
        raw = load_spec_file(spec_path)
        report = validate_spec(raw, registry, CRYPTO_INSTRUMENTS)
        if not report.ok or report.spec is None:
            raise ValueError(f"invalid crypto strategy spec {p.spec!r}: {'; '.join(report.errors)}")
        spec = report.spec
        strategy = build_strategy(spec, registry, instruments=CRYPTO_INSTRUMENTS)
        inst = CRYPTO_INSTRUMENTS[p.symbol]

        reporter.log(f"loading stored {p.symbol} {spec.timeframe} bars for {spec.name}")
        reporter.checkpoint()
        bars = ParquetBarStore(self._data_root).read(p.symbol, spec.timeframe)
        if bars.empty:
            raise RunFailed(
                f"No stored bars for {p.symbol} {spec.timeframe} — "
                f"select {spec.timeframe} in Crypto → Fetch Gate.io data first."
            )

        funding_rates = (
            ParquetFundingStore(self._data_root).read(p.symbol)
            if inst.market_kind == "crypto_perp"
            else []
        )
        reporter.progress(0.4)
        reporter.checkpoint()

        costs = (
            CryptoCostModel.gateio_spot()
            if inst.market_kind == "crypto_spot"
            else CryptoCostModel.gateio_perp()
        )
        config = CryptoBacktestConfig(
            start_equity=p.start_equity,
            risk_pct=p.risk_pct,
            max_leverage=p.max_leverage,
            costs=costs,
        )
        bt = run_crypto_backtest(
            strategy,
            bars,
            inst,
            config,
            funding_rates=funding_rates,
        )
        benchmark = run_buy_and_hold_benchmark(
            bars,
            inst,
            start_equity=p.start_equity,
            fee_rate=costs.taker_fee_rate,
            slippage_bps=costs.slippage_bps,
        )
        comparison = compare_against_benchmark(
            strategy_return_pct=bt.metrics.return_pct,
            strategy_sharpe=bt.metrics.sharpe,
            strategy_max_drawdown_pct=bt.metrics.max_drawdown_pct,
            benchmark=benchmark,
        )
        self._record_crypto_backtest(spec, p.symbol, bars, bt, config)
        m = bt.metrics
        reporter.log(
            f"{spec.name} on {p.symbol} {spec.timeframe}: {m.trades} trades, "
            f"return {m.return_pct:.2f}% vs benchmark {benchmark.return_pct:.2f}%"
        )
        reporter.progress(1.0)
        result = CryptoBacktestJobResult(
            kind="crypto_backtest",
            strategy=spec.name,
            symbol=p.symbol,
            timeframe=str(spec.timeframe),
            bars_count=len(bars),
            funding_count=len(funding_rates),
            trades=m.trades,
            net_pnl=m.net_pnl,
            return_pct=m.return_pct,
            cagr_pct=m.cagr_pct,
            max_drawdown_pct=m.max_drawdown_pct,
            sharpe=m.sharpe,
            calmar=m.calmar,
            win_rate_pct=m.win_rate_pct,
            total_fees=m.total_fees,
            total_funding_pnl=m.total_funding_pnl,
            benchmark_return_pct=benchmark.return_pct,
            benchmark_sharpe=benchmark.sharpe,
            benchmark_max_drawdown_pct=benchmark.max_drawdown_pct,
            beats_benchmark=comparison.beats_benchmark,
        )
        return JobOutcome(result, None)

    def _crypto_funding_capture(
        self, request: CryptoFundingCaptureJob, reporter: Reporter
    ) -> JobOutcome:
        p = request.params
        spot_symbol = f"{p.perp_symbol}_SPOT"
        perp_inst = CRYPTO_INSTRUMENTS[p.perp_symbol]
        spot_inst = CRYPTO_INSTRUMENTS[spot_symbol]
        tf = Timeframe(p.timeframe)

        reporter.log(f"loading {p.perp_symbol} + {spot_symbol} {p.timeframe} bars and funding")
        reporter.checkpoint()
        bar_store = ParquetBarStore(self._data_root)
        perp_bars = bar_store.read(p.perp_symbol, tf)
        if perp_bars.empty:
            raise RunFailed(
                f"No stored bars for {p.perp_symbol} {p.timeframe} — "
                f"select {p.timeframe} in Crypto → Fetch Gate.io data first."
            )
        spot_bars = bar_store.read(spot_symbol, tf)
        if spot_bars.empty:
            raise RunFailed(
                f"No stored bars for {spot_symbol} {p.timeframe} — "
                f"select {p.timeframe} in Crypto → Fetch Gate.io data first."
            )
        funding_rates = ParquetFundingStore(self._data_root).read(p.perp_symbol)
        if not funding_rates:
            raise RunFailed(
                f"No stored funding rates for {p.perp_symbol} — "
                "open Crypto → Fetch Gate.io data first."
            )
        reporter.progress(0.4)
        reporter.checkpoint()

        config = FundingCaptureConfig(
            start_equity=p.start_equity,
            allocation_pct=p.allocation_pct,
            entry_annualized_pct=p.entry_annualized_pct,
            exit_annualized_pct=p.exit_annualized_pct,
        )
        fc = run_funding_capture(
            spot_bars,
            perp_bars,
            funding_rates,
            spot_instrument=spot_inst,
            perp_instrument=perp_inst,
            config=config,
        )
        fc_config = config.model_dump(mode="json")
        sizing = {k: fc_config.pop(k) for k in _FUNDING_SIZING}
        self._trials.named(
            "funding_capture",
            config_hash({"strategy": "funding_capture"}),
            p.perp_symbol,
            p.timeframe,
            kind="funding_capture",
            returns=crypto_daily_returns(fc.equity),
            periods_per_year=float(CRYPTO_DAYS_PER_YEAR),
            data_hash=bars_hash(perp_bars),
            start=perp_bars.index[0].to_pydatetime(),
            end=perp_bars.index[-1].to_pydatetime(),
            params=fc_config,
            settings=sizing,
        )
        m = fc.metrics
        reporter.log(
            f"Strategy B on {p.perp_symbol}/{spot_symbol} {p.timeframe}: {m.trades} trades, "
            f"funding PnL {m.total_funding_pnl:.2f}, return {m.return_pct:.2f}%"
        )
        reporter.progress(1.0)
        result = CryptoFundingCaptureJobResult(
            kind="crypto_funding_capture",
            perp_symbol=p.perp_symbol,
            spot_symbol=spot_symbol,
            timeframe=p.timeframe,
            trades=m.trades,
            net_pnl=m.net_pnl,
            return_pct=m.return_pct,
            cagr_pct=m.cagr_pct,
            max_drawdown_pct=m.max_drawdown_pct,
            sharpe=m.sharpe,
            calmar=m.calmar,
            total_fees=m.total_fees,
            total_funding_pnl=m.total_funding_pnl,
            benchmark_return_pct=fc.benchmark.return_pct,
            benchmark_sharpe=fc.benchmark.sharpe,
            benchmark_max_drawdown_pct=fc.benchmark.max_drawdown_pct,
            beats_benchmark=fc.comparison.beats_benchmark,
        )
        return JobOutcome(result, None)

    def _crypto_validate(self, request: CryptoValidateJob, reporter: Reporter) -> JobOutcome:
        p = request.params
        spec_path = _resolve_crypto_spec(self._strategies, p.spec)
        registry = self._registry_factory()
        try:
            raw = load_spec_file(spec_path)
        except SpecFileError as exc:
            raise RunFailed(f"Failed to load crypto strategy spec {p.spec!r}: {exc}") from exc
        report = validate_spec(raw, registry, CRYPTO_INSTRUMENTS)
        if not report.ok or report.spec is None:
            raise RunFailed(f"Invalid crypto strategy spec {p.spec!r}: {'; '.join(report.errors)}")
        spec = report.spec
        strategy = build_strategy(spec, registry, instruments=CRYPTO_INSTRUMENTS)
        inst = CRYPTO_INSTRUMENTS[p.symbol]
        tf = spec.timeframe

        reporter.log(f"loading stored {p.symbol} {tf} bars for {p.n_folds}-fold validation")
        reporter.checkpoint()
        bars = ParquetBarStore(self._data_root).read(p.symbol, tf)
        if bars.empty:
            raise RunFailed(
                f"No stored bars for {p.symbol} {tf} — "
                f"Select {tf} in Crypto → Fetch Gate.io data first."
            )
        funding_rates = (
            ParquetFundingStore(self._data_root).read(p.symbol)
            if inst.market_kind == "crypto_perp"
            else []
        )
        reporter.progress(0.35)
        reporter.checkpoint()

        costs = (
            CryptoCostModel.gateio_spot()
            if inst.market_kind == "crypto_spot"
            else CryptoCostModel.gateio_perp()
        )
        config = CryptoBacktestConfig(
            start_equity=p.start_equity,
            risk_pct=p.risk_pct,
            max_leverage=p.max_leverage,
            costs=costs,
        )
        try:
            validation = run_crypto_validation(
                strategy,
                bars,
                inst,
                config,
                funding_rates=funding_rates,
                n_folds=p.n_folds,
            )
        except ValueError as exc:
            raise RunFailed(f"{exc}. Select {tf} in Crypto → Fetch Gate.io data first.") from exc

        reporter.progress(0.7)
        reporter.checkpoint()
        random_entry = run_random_entry_benchmark(
            bars,
            strategy,
            instrument=inst,
            config=config,
            funding_rates=funding_rates,
            n_trials=20,
            seed=42,
            registry=registry,
        )
        # Each removed-filter variant is a try of its own, with its own returns. Walk-forward
        # here tunes nothing, so it is not a try; the full-sample run below is the strategy's.
        ablation_report = run_ablation_study(
            bars,
            strategy,
            instrument=inst,
            config=config,
            funding_rates=funding_rates,
            registry=registry,
            on_variant=lambda name, result: self._record_crypto_backtest(
                spec, p.symbol, bars, result, config, kind="ablation", params={"without": name}
            ),
        )

        full = run_crypto_backtest(strategy, bars, inst, config, funding_rates=funding_rates)
        self._record_crypto_backtest(spec, p.symbol, bars, full, config)
        reporter.checkpoint()
        checks, checked_on = consistency_on_bars(
            spec, p.symbol, bars, registry, CRYPTO_INSTRUMENTS, reporter.checkpoint
        )
        failed_checks = [c for c in checks if c.status == "fail"]
        gate_reasons = [
            *validation.gate_reasons,
            *(f"{c.name} check failed: {c.summary}" for c in failed_checks),
        ]
        gate_passed = validation.promotion_gate_passed and not failed_checks
        reporter.log(
            f"{spec.name} on {p.symbol} {tf}: {p.n_folds} folds, "
            f"{validation.walk_forward.total_oos_trades} OOS trades, "
            f"gate={'PASSED' if gate_passed else 'FAILED'}, "
            f"beats_random_median={random_entry.beats_random_median}"
        )
        reporter.progress(1.0)
        result = CryptoValidateJobResult(
            kind="crypto_validate",
            strategy=spec.name,
            symbol=p.symbol,
            timeframe=str(tf),
            bars_count=len(bars),
            funding_count=len(funding_rates),
            walk_forward=validation.walk_forward,
            stress_scenarios=list(validation.stress_scenarios),
            random_entry=random_entry,
            ablation=list(ablation_report.items),
            promotion_gate_passed=gate_passed,
            gate_reasons=gate_reasons,
            consistency=[
                ConsistencyCheckView(
                    name=c.name, status=c.status, summary=c.summary, details=list(c.details)
                )
                for c in checks
            ],
            consistency_on=checked_on,
        )
        return JobOutcome(result, None)

    def _record_crypto_backtest(
        self,
        spec: StrategySpec,
        symbol: str,
        bars: pd.DataFrame,
        result: CryptoBacktestResult,
        config: CryptoBacktestConfig,
        *,
        kind: TrialKind = "backtest",
        params: Mapping[str, ParamValue] | None = None,
    ) -> None:
        self._trials.curve(
            spec,
            symbol,
            kind=kind,
            returns=crypto_daily_returns(result.equity),
            periods_per_year=float(CRYPTO_DAYS_PER_YEAR),
            data_hash=bars_hash(bars),
            start=bars.index[0].to_pydatetime(),
            end=bars.index[-1].to_pydatetime(),
            params=params,
            settings=_crypto_config_params(config),
        )

    def _make_gate_broker(
        self,
        creds: GateCredentials,
        kill_check: Callable[[], bool],
    ) -> GateBroker:
        if self._gateio_broker_factory is not None:
            return self._gateio_broker_factory(creds)
        return GateBroker(
            account_mode="testnet",
            credentials=creds,
            kill_switch_check=kill_check,
            clock=self._clock,
            timeout=15.0,
        )

    def _testnet_secrets(self) -> tuple[str, str]:
        env = read_dotenv(self._env_path)
        return (
            env.get("GATE_TESTNET_API_KEY", "").strip(),
            env.get("GATE_TESTNET_API_SECRET", "").strip(),
        )

    def open_positions_missing_stop(self) -> tuple[str, ...]:
        """Read-only: the symbols of every open testnet futures position with no stop on its
        losing side, whether or not a lane covers the symbol. Raises when the keys are missing
        or the query fails (the caller treats that as a failed check, never as all clear)."""
        api_key, api_secret = self._testnet_secrets()
        if not api_key or not api_secret:
            raise RuntimeError(
                "Set GATE_TESTNET_API_KEY and GATE_TESTNET_API_SECRET in .env "
                "to check the open testnet positions."
            )
        broker = self._make_gate_broker(
            GateCredentials(api_key=api_key, api_secret=api_secret),
            lambda: flag_engaged(self._crypto_flag) or flag_engaged(self._global_flag()),
        )
        if broker.account_mode == "live":
            raise RuntimeError("The position stop check refuses live mode")
        try:
            return positions_missing_stop(broker.open_positions("linear"))
        except GateTransportError as exc:
            raise ExchangeUnreachable(scrub_credentials(str(exc), api_secret, api_key)) from exc
        except GateBrokerError as exc:
            raise GateBrokerError(scrub_credentials(str(exc), api_secret, api_key)) from exc

    def engage_crypto_kill_switch(self, reason: str, when: datetime) -> None:
        """Engage the crypto kill switch (flag file) and alert the owner; a no-op when it is
        already engaged. The same path the run step uses."""
        api_key, api_secret = self._testnet_secrets()
        self._engage_crypto_flag(reason, when, api_secret, api_key)

    def _engage_crypto_flag(
        self, reason: str, when: datetime, api_secret: str, api_key: str
    ) -> None:
        clean = scrub_credentials(reason, api_secret, api_key)
        try:
            written = write_flag(self._crypto_flag, clean, when)
        except Exception as exc:
            self._announce_kill_failed(clean, scrub_credentials(str(exc), api_secret, api_key))
            raise
        if written:  # False: it was already engaged
            self._announce_kill(clean)

    def _announce_kill_failed(self, reason: str, error: str) -> None:
        """Tell the owner the kill switch was needed but could NOT be engaged."""
        if self._notifier is None:
            return
        try:
            self._notifier.notify(
                f"The crypto kill switch could not be engaged ({error}); it was needed: "
                f"{reason}. Check the open positions and use Safety → Flatten now."
            )
        except Exception:
            log.exception("could not send the owner alert")

    def _announce_kill(self, reason: str) -> None:
        """Tell the owner the desk engaged the crypto kill switch. Never affects the run."""
        if self._notifier is None:
            return
        try:
            self._notifier.notify(
                f"The crypto kill switch was engaged by the desk: {reason}. "
                "Use Safety → Resume Crypto once you have checked."
            )
        except Exception:
            log.exception("could not send the owner alert")

    def _crypto_run_step(self, request: CryptoRunStepJob, reporter: Reporter) -> JobOutcome:
        api_key = ""
        api_secret = ""
        try:
            env = read_dotenv(self._env_path)
            api_key = env.get("GATE_TESTNET_API_KEY", "").strip()
            api_secret = env.get("GATE_TESTNET_API_SECRET", "").strip()
            return self._crypto_run_step_inner(
                request,
                reporter,
                api_key=api_key,
                api_secret=api_secret,
            )
        except Cancelled:
            raise
        except NetworkRunFailed as exc:
            raise NetworkRunFailed(scrub_credentials(str(exc), api_secret, api_key)) from exc
        except RunFailed as exc:
            raise RunFailed(scrub_credentials(str(exc), api_secret, api_key)) from exc
        except Exception as exc:
            failed = NetworkRunFailed if is_network_error(exc) else RunFailed
            raise failed(
                scrub_credentials(f"Crypto cycle failed: {exc}", api_secret, api_key)
            ) from exc

    def _crypto_run_step_inner(
        self,
        request: CryptoRunStepJob,
        reporter: Reporter,
        *,
        api_key: str,
        api_secret: str,
    ) -> JobOutcome:
        p = request.params
        try:
            policy = self._crypto_policy_loader()
        except CryptoRiskPolicyError as exc:
            raise RunFailed(str(exc)) from exc

        if policy.account_mode == "live":
            raise RunFailed("Crypto cycle runner refuses live mode")
        if p.execution_mode == "testnet" and policy.account_mode != "testnet":
            raise RunFailed(
                f"Testnet execution requires account_mode=testnet in config/crypto_risk.yaml "
                f"(current: {policy.account_mode})"
            )

        spec_path = _resolve_crypto_spec(self._strategies, p.spec)
        registry = self._registry_factory()
        try:
            raw = load_spec_file(spec_path)
        except SpecFileError as exc:
            raise RunFailed(f"Failed to load crypto strategy spec {p.spec!r}: {exc}") from exc
        report = validate_spec(raw, registry, CRYPTO_INSTRUMENTS)
        if not report.ok or report.spec is None:
            raise RunFailed(f"Invalid crypto strategy spec {p.spec!r}: {'; '.join(report.errors)}")
        spec = report.spec
        if p.symbol not in spec.pairs:
            raise RunFailed(
                f"Strategy {spec.name!r} does not trade {p.symbol} (pairs: {', '.join(spec.pairs)})"
            )
        strategy = build_strategy(spec, registry, instruments=CRYPTO_INSTRUMENTS)
        inst = CRYPTO_INSTRUMENTS[p.symbol]
        if p.execution_mode == "testnet" and inst.market_kind == "crypto_spot":
            raise RunFailed(
                "Gate.io testnet execution is futures-only; "
                "use spot_paper or dry_run for *_SPOT symbols."
            )
        if p.execution_mode == "spot_paper" and inst.market_kind != "crypto_spot":
            raise RunFailed("Spot paper execution is for *_SPOT symbols only.")
        tf = spec.timeframe
        session = StrategySession(strategy, inst, tf, registry=registry)
        # Auto-pause (reduce-only): a paused strategy still manages its open position but may
        # not open a new one. A dry run places nothing, so it is not a desk and is not paused.
        # The spot paper path checks after it has marked its positions to market, so a stop-out
        # in this very step counts before a new entry.
        entry_block: EntryBlock | None = None
        if p.execution_mode == "testnet":
            entry_block = pause_reason_for(
                self._pauses, "testnet", spec.name, policy, reporter, (api_secret, api_key), tf
            )

        def crypto_kill_check() -> bool:
            return flag_engaged(self._crypto_flag)

        def global_kill_check() -> bool:
            return flag_engaged(self._global_flag())

        def combined_kill_check() -> bool:
            return crypto_kill_check() or global_kill_check()

        def engage_crypto_kill(reason: str, when: datetime) -> None:
            self._engage_crypto_flag(reason, when, api_secret, api_key)

        reporter.log(f"loading {p.bars_source} {p.symbol} {tf} bars for {spec.name}")
        reporter.checkpoint()
        bar_category: GateCategory = "spot" if inst.market_kind == "crypto_spot" else "linear"
        if p.bars_source == "live":
            fetch_limit = max(500, min(1000, session.warmup_bars + 50))
            try:
                bars = self._gateio_factory().fetch_klines(
                    p.symbol, tf, limit=fetch_limit, category=bar_category
                )
            except GateMarketDataError as exc:
                failed = NetworkRunFailed if is_network_error(exc) else RunFailed
                raise failed(f"Live Gate.io bars unavailable: {exc}") from exc
        else:
            bars = ParquetBarStore(self._data_root).read(p.symbol, tf)
            if bars.empty:
                raise RunFailed(
                    f"No stored bars for {p.symbol} {tf} — "
                    f"select {tf} in Crypto → Fetch Gate.io data first."
                )

        now = self._clock()
        bar_index = pd.DatetimeIndex(bars.index)
        closed_mask = bar_index + pd.Timedelta(tf.duration) <= pd.Timestamp(now.astimezone(UTC))
        closed_bars = bars.loc[closed_mask]
        if closed_bars.empty:
            raise RunFailed(f"No closed {tf} bars available yet for {p.symbol}")
        last_closed_bar_time = pd.DatetimeIndex(closed_bars.index)[-1].to_pydatetime()
        reporter.progress(0.4)
        reporter.checkpoint()

        if p.execution_mode == "spot_paper":
            return self._crypto_run_step_spot_paper(
                request=request,
                reporter=reporter,
                policy=policy,
                spec_name=spec.name,
                tf=tf,
                session=session,
                closed_bars=closed_bars,
                last_closed_bar_time=last_closed_bar_time,
                now=now,
                crypto_kill_check=crypto_kill_check,
                global_kill_check=global_kill_check,
                engage_crypto_kill=engage_crypto_kill,
                api_key=api_key,
                api_secret=api_secret,
            )

        broker_positions: tuple[BrokerOpenPosition, ...] = ()
        equity_dec = Decimal("10000")
        broker: CryptoBrokerPort
        gate_broker: GateBroker | None = None
        dry_broker: DryRunGateBroker | None = None

        if p.execution_mode == "testnet":
            if not api_key or not api_secret:
                raise RunFailed(
                    "Set GATE_TESTNET_API_KEY and GATE_TESTNET_API_SECRET in .env "
                    "to run in Testnet mode."
                )
            creds = GateCredentials(api_key=api_key, api_secret=api_secret)
            gate_broker = self._make_gate_broker(creds, combined_kill_check)
            if gate_broker.account_mode == "live":
                raise RunFailed("Crypto cycle runner refuses live mode")
            try:
                gate_broker.verify_api_key()
                snapshot = gate_broker.account_snapshot()
                broker_positions = gate_broker.open_positions("linear")
            except GateBrokerError as exc:
                raise RunFailed(scrub_credentials(str(exc), api_secret, api_key)) from exc
            if snapshot.in_dual_mode:
                raise RunFailed(
                    "Gate.io testnet account is in dual/hedge position mode; "
                    "switch to single-position mode before running Testnet execution."
                )
            equity_dec = snapshot.equity
            broker = gate_broker
        else:
            dry_broker = DryRunGateBroker(inner=None, kill_switch_check=combined_kill_check)
            broker = dry_broker
            if api_key and api_secret:
                try:
                    creds = GateCredentials(api_key=api_key, api_secret=api_secret)
                    ro_broker = self._make_gate_broker(creds, combined_kill_check)
                    if ro_broker.account_mode != "live":
                        snapshot = ro_broker.account_snapshot()
                        broker_positions = ro_broker.open_positions("linear")
                        if snapshot.equity > 0:
                            equity_dec = snapshot.equity
                except (GateBrokerError, ValueError):
                    equity_dec = Decimal("10000")
                    broker_positions = ()

        if not equity_dec.is_finite() or equity_dec <= 0:
            raise RunFailed("Account equity must be positive")

        risk_positions = _to_risk_positions(broker_positions)
        risk_book_store = JsonCryptoRiskBookStore(
            self._crypto_journal_path.parent / f"crypto_risk_book_{p.execution_mode}.json"
        )
        capital_cap = policy.micro_mode.capital_cap_usdt if policy.micro_mode.enabled else None
        try:
            loaded = risk_book_store.load_and_roll_capped(
                exchange_equity=Money(amount=equity_dec, currency="USDT"),
                now=now,
                open_positions=risk_positions,
                capital_cap_usdt=capital_cap,
            )
            book = loaded.book
            risk_book_store.save(book, exchange_offset_usdt=loaded.exchange_offset_usdt)
        except CryptoRiskBookStoreError as exc:
            raise RunFailed(str(exc)) from exc

        if loaded.virtual_equity_exhausted:
            engage_crypto_kill("crypto virtual capital cap exhausted", now)
            raise RunFailed("Crypto virtual capital cap exhausted; KILL_CRYPTO engaged")

        equity_dec = book.equity.amount

        raw_journal = JsonlCryptoDecisionJournal(self._crypto_journal_path)
        scrubbing_journal = _ScrubbingCryptoJournal(
            raw_journal, api_secret, api_key, execution_mode=p.execution_mode
        )
        journal_rows = raw_journal.read_all()  # read once; the ownership checks below reuse it
        entry_outcomes: tuple[CryptoDecisionOutcome, ...] = (
            ("filled",) if p.execution_mode == "testnet" else ("dry_run", "filled")
        )
        sleeve_open_risk = testnet_sleeve_open_risk(
            policy, spec.name, broker_positions, risk_positions, journal_rows, entry_outcomes
        )
        executor = CryptoExecutor(
            policy=policy,
            broker=broker,
            crypto_kill_check=crypto_kill_check,
            global_kill_check=global_kill_check,
            engage_crypto_kill=engage_crypto_kill,
            journal=scrubbing_journal,
            clock=self._clock,
            strategy_open_risk_usdt=sleeve_open_risk,
        )
        live_runner = CryptoLiveRunner(
            policy=policy,
            executor=executor,
            broker=broker,
            crypto_kill_check=crypto_kill_check,
            global_kill_check=global_kill_check,
            allow_live=False,
            emergency_close_on_kill=False,
            clock=self._clock,
        )

        run_prefix = f"desk-{p.symbol.lower()}"
        deterministic_cid = _deterministic_client_order_id(
            spec.name, p.symbol, last_closed_bar_time
        )
        reporter.progress(0.75)
        reporter.checkpoint()

        existing_pos = next(
            (pos for pos in broker_positions if pos.symbol.replace("_", "").upper() == p.symbol),
            None,
        )
        if existing_pos is not None:
            # One owner per open position: the strategy of the newest opening fill manages it.
            # Everyone else (or nobody, when no fill is on record) leaves it alone.
            entry_record = position_owner_entry(
                journal_rows,
                symbol=p.symbol,
                side=existing_pos.side,
                outcomes=entry_outcomes,
            )
            owner = entry_record.strategy if entry_record is not None else None
            skip_reason = ownership_skip_reason(owner, spec.name)
            if skip_reason is not None:
                # Nobody here may manage this position, so one without a stop-loss on its
                # losing side would sit unprotected: fail closed (the owner flattens it from
                # Safety, then resumes).
                reasons = [skip_reason]
                stop_missing = not has_loss_side_stop(
                    existing_pos.side, existing_pos.avg_price, existing_pos.stop_loss
                )
                if stop_missing:
                    engage_crypto_kill(
                        f"{p.symbol} position has no verified stop-loss and no strategy here may "
                        "manage it; use Safety → Flatten, then Resume Crypto",
                        now,
                    )
                    reasons.insert(0, "position_stop_missing")
                step_res = live_runner.step((), book, run_prefix=run_prefix)
                if step_res.halt_reason:
                    reasons.insert(0, step_res.halt_reason)
                return _skip_behind_position_owner(
                    reporter=reporter,
                    raw_journal=raw_journal,
                    journal=scrubbing_journal,
                    session=session,
                    params=p,
                    spec_name=spec.name,
                    timeframe=tf,
                    closed_bars=closed_bars,
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=equity_dec,
                    now=now,
                    client_order_id=deterministic_cid,
                    owner=owner,
                    skip_reason=skip_reason,
                    reasons=reasons,
                    halted=step_res.halted,
                    halt_reason=step_res.halt_reason,
                    kill_engaged=stop_missing,
                )
            assert entry_record is not None  # past the ownership gate the owner is known
            entry_ts = pd.Timestamp(entry_record.time)
            entry_idx = int(closed_bars.index.searchsorted(entry_ts, side="right")) - 1
            entry_idx = min(entry_idx, len(closed_bars) - 1)

            since_entry = closed_bars.iloc[max(0, entry_idx) :]
            best_price = (
                float(since_entry["bid_high"].max())
                if existing_pos.side is Side.BUY
                else float(since_entry["ask_low"].min())
            )
            init_stop = (
                float(entry_record.stop_loss)
                if entry_record.stop_loss > 0
                else (
                    float(existing_pos.stop_loss)
                    if existing_pos.stop_loss is not None
                    else float(existing_pos.avg_price)
                )
            )
            # When an open position lacks an exchange stop-loss, use -inf/+inf for `stop` so
            # trailing/protective stop rules can propose a valid stop below/above avg_price.
            current_stop = (
                float(existing_pos.stop_loss)
                if existing_pos.stop_loss is not None
                else (float("-inf") if existing_pos.side is Side.BUY else float("inf"))
            )
            trade_state = TradeState(
                side=existing_pos.side,
                signal_index=entry_idx - 1,
                entry_index=entry_idx,
                entry_price=float(existing_pos.avg_price),
                initial_stop=init_stop,
                stop=current_stop,
                target=None,
                best_price=best_price,
            )
            pos_decision = session.on_bar_close(
                closed_bars, position=trade_state, state=SessionState()
            )
            step_res = live_runner.step((), book, run_prefix=run_prefix)
            if pos_decision.warming_up:
                reasons = ["warming_up"]
                if step_res.halt_reason:
                    reasons.insert(0, step_res.halt_reason)
                reporter.log(f"{spec.name} on {p.symbol} {tf}: warming up with open position")
                reporter.progress(1.0)
                return JobOutcome(
                    CryptoRunStepResult(
                        strategy=spec.name,
                        symbol=p.symbol,
                        timeframe=str(tf),
                        execution_mode=p.execution_mode,
                        bars_source=p.bars_source,
                        bars_evaluated=len(closed_bars),
                        last_closed_bar_time=last_closed_bar_time,
                        equity_usdt=str(equity_dec),
                        halted=step_res.halted,
                        halt_reason=step_res.halt_reason,
                        warming_up=True,
                        position_action="hold",
                        signal_found=False,
                        reasons=reasons,
                    ),
                    None,
                )

            if not step_res.halted:
                quant = Decimal(10) ** -inst.digits
                raw_close = float(closed_bars["bid_close"].iloc[-1])
                last_close_valid = math.isfinite(raw_close) and raw_close > 0
                last_close_dec = (
                    Decimal(str(raw_close)).quantize(quant)
                    if last_close_valid
                    else existing_pos.avg_price
                )

                # 1. Strategy exit signal -> close position and journal
                if pos_decision.close:
                    close_reason = pos_decision.close_reason or "strategy_exit"
                    if p.execution_mode == "testnet":
                        assert gate_broker is not None
                        gate_broker.close_position(p.symbol)
                        close_msg = f"position_closed: {close_reason}"
                        close_outcome: Literal["filled", "dry_run"] = "filled"
                        pos_action: Literal["closed", "dry_run_close"] = "closed"
                    else:
                        assert dry_broker is not None
                        dry_broker.close_position(p.symbol)
                        close_msg = f"dry_run_close: {close_reason}"
                        close_outcome = "dry_run"
                        pos_action = "dry_run_close"
                    scrubbing_journal.record(
                        CryptoDecisionEntry(
                            time=now,
                            strategy=spec.name,
                            symbol=p.symbol,
                            side=existing_pos.side,
                            client_order_id=deterministic_cid,
                            outcome=close_outcome,
                            qty=existing_pos.qty,
                            entry_price=last_close_dec,
                            stop_loss=existing_pos.stop_loss or Decimal(0),
                            bull_case=(
                                f"Open {existing_pos.side.value} position on {p.symbol} {tf}"
                            ),
                            bear_case=f"Strategy exit triggered ({close_reason})",
                            reasons=(close_msg,),
                            kill_switch_triggered=False,
                        )
                    )
                    reporter.log(
                        f"{spec.name} on {p.symbol} {tf} ({p.execution_mode}): {close_msg}"
                    )
                    reporter.progress(1.0)
                    return JobOutcome(
                        CryptoRunStepResult(
                            strategy=spec.name,
                            symbol=p.symbol,
                            timeframe=str(tf),
                            execution_mode=p.execution_mode,
                            bars_source=p.bars_source,
                            bars_evaluated=len(closed_bars),
                            last_closed_bar_time=last_closed_bar_time,
                            equity_usdt=str(equity_dec),
                            halted=False,
                            halt_reason=None,
                            warming_up=False,
                            position_action=pos_action,
                            signal_found=False,
                            outcome=close_outcome,
                            qty=str(existing_pos.qty),
                            entry_price=str(last_close_dec),
                            stop_loss=(
                                str(existing_pos.stop_loss)
                                if existing_pos.stop_loss is not None
                                else None
                            ),
                            client_order_id=deterministic_cid,
                            reasons=[close_msg],
                        ),
                        None,
                    )

                # 2. Strictly tighter stop proposed -> place new stop before cancelling old
                if (
                    pos_decision.stop is not None
                    and math.isfinite(pos_decision.stop)
                    and pos_decision.stop > 0
                ):
                    cand_stop = Decimal(str(pos_decision.stop)).quantize(quant)
                    on_loss_side = (
                        last_close_valid
                        and existing_pos.side.sign * (last_close_dec - cand_stop) > 0
                    )
                    strictly_tighter = existing_pos.stop_loss is None or (
                        (cand_stop > existing_pos.stop_loss)
                        if existing_pos.side is Side.BUY
                        else (cand_stop < existing_pos.stop_loss)
                    )
                    if cand_stop > 0 and on_loss_side and strictly_tighter:
                        if p.execution_mode == "testnet":
                            assert gate_broker is not None
                            gate_broker.update_stop_loss(
                                p.symbol, side=existing_pos.side, new_stop=cand_stop
                            )
                            stop_msg = f"stop_tightened: {existing_pos.stop_loss} -> {cand_stop}"
                            stop_outcome: Literal["filled", "dry_run"] = "filled"
                            stop_action: Literal["stop_tightened", "dry_run_stop_tightened"] = (
                                "stop_tightened"
                            )
                        else:
                            assert dry_broker is not None
                            dry_broker.update_stop_loss(
                                p.symbol, side=existing_pos.side, new_stop=cand_stop
                            )
                            stop_msg = (
                                f"dry_run_stop_tightened: {existing_pos.stop_loss} -> {cand_stop}"
                            )
                            stop_outcome = "dry_run"
                            stop_action = "dry_run_stop_tightened"
                        scrubbing_journal.record(
                            CryptoDecisionEntry(
                                time=now,
                                strategy=spec.name,
                                symbol=p.symbol,
                                side=existing_pos.side,
                                client_order_id=deterministic_cid,
                                outcome=stop_outcome,
                                qty=existing_pos.qty,
                                entry_price=existing_pos.avg_price,
                                stop_loss=cand_stop,
                                bull_case=(
                                    f"Open {existing_pos.side.value} position on {p.symbol} {tf}"
                                ),
                                bear_case=f"Trailing stop tightened to {cand_stop}",
                                reasons=(stop_msg,),
                                kill_switch_triggered=False,
                            )
                        )
                        reporter.log(
                            f"{spec.name} on {p.symbol} {tf} ({p.execution_mode}): {stop_msg}"
                        )
                        reporter.progress(1.0)
                        return JobOutcome(
                            CryptoRunStepResult(
                                strategy=spec.name,
                                symbol=p.symbol,
                                timeframe=str(tf),
                                execution_mode=p.execution_mode,
                                bars_source=p.bars_source,
                                bars_evaluated=len(closed_bars),
                                last_closed_bar_time=last_closed_bar_time,
                                equity_usdt=str(equity_dec),
                                halted=False,
                                halt_reason=None,
                                warming_up=False,
                                position_action=stop_action,
                                signal_found=False,
                                outcome=stop_outcome,
                                qty=str(existing_pos.qty),
                                entry_price=str(existing_pos.avg_price),
                                stop_loss=str(cand_stop),
                                client_order_id=deterministic_cid,
                                reasons=[stop_msg],
                            ),
                            None,
                        )

            # 3. Hold existing position (or halted by kill switch — do not modify stops)
            reasons = ["open_position_already_exists"]
            if step_res.halt_reason:
                reasons.insert(0, step_res.halt_reason)
            reporter.log(f"{spec.name} on {p.symbol} {tf}: open position held; skipping new entry")
            reporter.progress(1.0)
            return JobOutcome(
                CryptoRunStepResult(
                    strategy=spec.name,
                    symbol=p.symbol,
                    timeframe=str(tf),
                    execution_mode=p.execution_mode,
                    bars_source=p.bars_source,
                    bars_evaluated=len(closed_bars),
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=str(equity_dec),
                    halted=step_res.halted,
                    halt_reason=step_res.halt_reason,
                    warming_up=False,
                    position_action="hold",
                    signal_found=False,
                    reasons=reasons,
                ),
                None,
            )

        decision = session.on_bar_close(closed_bars, position=None, state=SessionState())

        if decision.warming_up:
            step_res = live_runner.step((), book, run_prefix=run_prefix)
            reasons = ["warming_up"]
            if step_res.halt_reason:
                reasons.insert(0, step_res.halt_reason)
            reporter.log(
                f"{spec.name} on {p.symbol} {tf}: warming up ({len(closed_bars)} closed bars)"
            )
            reporter.progress(1.0)
            return JobOutcome(
                CryptoRunStepResult(
                    strategy=spec.name,
                    symbol=p.symbol,
                    timeframe=str(tf),
                    execution_mode=p.execution_mode,
                    bars_source=p.bars_source,
                    bars_evaluated=len(closed_bars),
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=str(equity_dec),
                    halted=step_res.halted,
                    halt_reason=step_res.halt_reason,
                    warming_up=True,
                    signal_found=False,
                    reasons=reasons,
                ),
                None,
            )

        if decision.entry is None:
            step_res = live_runner.step((), book, run_prefix=run_prefix)
            reasons = [s.reason for s in decision.skips]
            if step_res.halt_reason:
                reasons.insert(0, step_res.halt_reason)
            reporter.log(
                f"{spec.name} on {p.symbol} {tf}: no entry signal on last closed bar "
                f"{last_closed_bar_time.isoformat()}"
            )
            reporter.progress(1.0)
            return JobOutcome(
                CryptoRunStepResult(
                    strategy=spec.name,
                    symbol=p.symbol,
                    timeframe=str(tf),
                    execution_mode=p.execution_mode,
                    bars_source=p.bars_source,
                    bars_evaluated=len(closed_bars),
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=str(equity_dec),
                    halted=step_res.halted,
                    halt_reason=step_res.halt_reason,
                    warming_up=False,
                    signal_found=False,
                    reasons=reasons,
                ),
                None,
            )

        processed_outcomes = (
            ("filled", "emergency_closed") if p.execution_mode == "testnet" else ("dry_run",)
        )
        already_processed = any(
            entry.strategy == spec.name
            and entry.symbol == p.symbol
            and entry.client_order_id == deterministic_cid
            and entry.outcome in processed_outcomes
            for entry in journal_rows
        )
        if already_processed:
            step_res = live_runner.step((), book, run_prefix=run_prefix)
            reasons = ["bar_already_processed"]
            if step_res.halt_reason:
                reasons.insert(0, step_res.halt_reason)
            reporter.log(
                f"{spec.name} on {p.symbol} {tf}: bar {last_closed_bar_time.isoformat()} "
                f"already processed ({deterministic_cid})"
            )
            reporter.progress(1.0)
            return JobOutcome(
                CryptoRunStepResult(
                    strategy=spec.name,
                    symbol=p.symbol,
                    timeframe=str(tf),
                    execution_mode=p.execution_mode,
                    bars_source=p.bars_source,
                    bars_evaluated=len(closed_bars),
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=str(equity_dec),
                    halted=step_res.halted,
                    halt_reason=step_res.halt_reason,
                    warming_up=False,
                    signal_found=False,
                    reasons=reasons,
                ),
                None,
            )

        quant = Decimal(10) ** -inst.digits
        raw_close = float(closed_bars["bid_close"].iloc[-1])
        if not math.isfinite(raw_close) or raw_close <= 0:
            step_res = live_runner.step((), book, run_prefix=run_prefix)
            reasons = ["invalid_entry_price"]
            if step_res.halt_reason:
                reasons.insert(0, step_res.halt_reason)
            scrubbing_journal.record(
                CryptoDecisionEntry(
                    time=now,
                    strategy=spec.name,
                    symbol=p.symbol,
                    side=decision.entry.side,
                    client_order_id=deterministic_cid,
                    outcome="rejected",
                    qty=Decimal(0),
                    entry_price=Decimal(0),
                    stop_loss=Decimal(0),
                    bull_case=(
                        f"{spec.name} {decision.entry.side.value} signal on {p.symbol} {tf} "
                        f"bar close {last_closed_bar_time.isoformat()}"
                    ),
                    bear_case=f"Rejected: invalid entry price ({raw_close})",
                    reasons=tuple(reasons),
                    kill_switch_triggered=step_res.halted,
                )
            )
            reporter.progress(1.0)
            return JobOutcome(
                CryptoRunStepResult(
                    strategy=spec.name,
                    symbol=p.symbol,
                    timeframe=str(tf),
                    execution_mode=p.execution_mode,
                    bars_source=p.bars_source,
                    bars_evaluated=len(closed_bars),
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=str(equity_dec),
                    halted=step_res.halted,
                    halt_reason=step_res.halt_reason,
                    warming_up=False,
                    signal_found=False,
                    reasons=reasons,
                ),
                None,
            )

        entry_dec = Decimal(str(raw_close)).quantize(quant)
        raw_stop = decision.entry.stop_for(float(entry_dec))
        stop_valid = math.isfinite(raw_stop) and raw_stop > 0
        stop_dec = Decimal(str(raw_stop)).quantize(quant) if stop_valid else Decimal(0)
        if not stop_valid or decision.entry.side.sign * (entry_dec - stop_dec) <= 0:
            step_res = live_runner.step((), book, run_prefix=run_prefix)
            reasons = ["invalid_stop_distance"]
            if step_res.halt_reason:
                reasons.insert(0, step_res.halt_reason)
            scrubbing_journal.record(
                CryptoDecisionEntry(
                    time=now,
                    strategy=spec.name,
                    symbol=p.symbol,
                    side=decision.entry.side,
                    client_order_id=deterministic_cid,
                    outcome="rejected",
                    qty=Decimal(0),
                    entry_price=entry_dec,
                    stop_loss=stop_dec,
                    bull_case=(
                        f"{spec.name} {decision.entry.side.value} signal on {p.symbol} {tf} "
                        f"bar close {last_closed_bar_time.isoformat()}"
                    ),
                    bear_case=(
                        f"Rejected: invalid stop distance (entry={entry_dec}, stop={stop_dec})"
                    ),
                    reasons=tuple(reasons),
                    kill_switch_triggered=step_res.halted,
                )
            )
            reporter.progress(1.0)
            return JobOutcome(
                CryptoRunStepResult(
                    strategy=spec.name,
                    symbol=p.symbol,
                    timeframe=str(tf),
                    execution_mode=p.execution_mode,
                    bars_source=p.bars_source,
                    bars_evaluated=len(closed_bars),
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=str(equity_dec),
                    halted=step_res.halted,
                    halt_reason=step_res.halt_reason,
                    warming_up=False,
                    signal_found=False,
                    reasons=reasons,
                ),
                None,
            )

        planned_target: Decimal | None = None
        research_note = ""
        if inst.market_kind == "crypto_spot":
            if decision.entry.side is Side.SELL:
                step_res = live_runner.step((), book, run_prefix=run_prefix)
                reasons = ["spot_long_only"]
                if step_res.halt_reason:
                    reasons.insert(0, step_res.halt_reason)
                scrubbing_journal.record(
                    CryptoDecisionEntry(
                        time=now,
                        strategy=spec.name,
                        symbol=p.symbol,
                        side=decision.entry.side,
                        client_order_id=deterministic_cid,
                        outcome="rejected",
                        qty=Decimal(0),
                        entry_price=entry_dec,
                        stop_loss=stop_dec,
                        bull_case=(
                            f"{spec.name} {decision.entry.side.value} signal on {p.symbol} {tf}"
                        ),
                        bear_case="Rejected: spot instruments are long-only",
                        reasons=tuple(reasons),
                        kill_switch_triggered=step_res.halted,
                    )
                )
                reporter.progress(1.0)
                return JobOutcome(
                    CryptoRunStepResult(
                        strategy=spec.name,
                        symbol=p.symbol,
                        timeframe=str(tf),
                        execution_mode=p.execution_mode,
                        bars_source=p.bars_source,
                        bars_evaluated=len(closed_bars),
                        last_closed_bar_time=last_closed_bar_time,
                        equity_usdt=str(equity_dec),
                        halted=step_res.halted,
                        halt_reason=step_res.halt_reason,
                        warming_up=False,
                        signal_found=True,
                        signal_side="sell",
                        outcome="rejected",
                        qty="0",
                        entry_price=str(entry_dec),
                        stop_loss=str(stop_dec),
                        client_order_id=deterministic_cid,
                        reasons=reasons,
                    ),
                    None,
                )

            per_side_fee, _, _ = self._fetch_spot_fee_and_mins(p.symbol)
            target_dec = _planned_spot_target(
                closed_bars,
                tf,
                entry_dec=entry_dec,
                stop_dec=stop_dec,
                quant=quant,
                min_rr=policy.micro_mode.min_reward_risk,
            )
            fee_gate = evaluate_fee_gate(
                policy,
                side=decision.entry.side,
                entry=entry_dec,
                stop=stop_dec,
                target=target_dec,
                round_trip_fee_rate=per_side_fee * Decimal("2"),
            )
            gate_ok, gate_reasons = fee_gate.approved, fee_gate.reasons
            planned_target = target_dec
            research_note = _research_note(fee_gate)
            if not gate_ok:
                step_res = live_runner.step((), book, run_prefix=run_prefix)
                reasons = list(gate_reasons)
                if step_res.halt_reason:
                    reasons.insert(0, step_res.halt_reason)
                scrubbing_journal.record(
                    CryptoDecisionEntry(
                        time=now,
                        strategy=spec.name,
                        symbol=p.symbol,
                        side=decision.entry.side,
                        client_order_id=deterministic_cid,
                        outcome="rejected",
                        qty=Decimal(0),
                        entry_price=entry_dec,
                        stop_loss=stop_dec,
                        bull_case=(
                            f"{spec.name} {decision.entry.side.value} signal on {p.symbol} {tf} "
                            f"(planned target={target_dec})"
                        ),
                        take_profit=target_dec,
                        bear_case=f"Rejected by fee & R:R gate: {'; '.join(gate_reasons)}",
                        reasons=tuple(reasons),
                        kill_switch_triggered=step_res.halted,
                    )
                )
                reporter.log(
                    f"{spec.name} on {p.symbol} {tf} ({p.execution_mode}): "
                    f"rejected by fee/RR gate ({'; '.join(gate_reasons)})"
                )
                reporter.progress(1.0)
                return JobOutcome(
                    CryptoRunStepResult(
                        strategy=spec.name,
                        symbol=p.symbol,
                        timeframe=str(tf),
                        execution_mode=p.execution_mode,
                        bars_source=p.bars_source,
                        bars_evaluated=len(closed_bars),
                        last_closed_bar_time=last_closed_bar_time,
                        equity_usdt=str(equity_dec),
                        halted=step_res.halted,
                        halt_reason=step_res.halt_reason,
                        warming_up=False,
                        signal_found=True,
                        signal_side="buy",
                        outcome="rejected",
                        qty="0",
                        entry_price=str(entry_dec),
                        stop_loss=str(stop_dec),
                        client_order_id=deterministic_cid,
                        reasons=reasons,
                    ),
                    None,
                )

        if entry_block is not None:
            step_res = live_runner.step((), book, run_prefix=run_prefix)
            return paused_entry_outcome(
                reporter=reporter,
                journal=scrubbing_journal,
                params=p,
                spec_name=spec.name,
                timeframe=tf,
                closed_bars=closed_bars,
                last_closed_bar_time=last_closed_bar_time,
                equity_usdt=equity_dec,
                now=now,
                client_order_id=deterministic_cid,
                side=decision.entry.side,
                entry=entry_dec,
                stop=stop_dec,
                target=planned_target,
                block=entry_block,
                halted=step_res.halted,
                halt_reason=step_res.halt_reason,
            )

        signal = CryptoSignal(
            strategy=spec.name,
            symbol=p.symbol,
            side=decision.entry.side,
            entry_price=entry_dec,
            stop_loss=stop_dec,
            bull_case=(
                f"{spec.name} {decision.entry.side.value} signal on {p.symbol} {tf} "
                f"bar close {last_closed_bar_time.isoformat()}{research_note}"
            ),
            bear_case=f"Stop-loss at {stop_dec} on {p.symbol} ({p.execution_mode} cycle)",
            planned_target=planned_target,
        )
        step_res = live_runner.step(
            [signal],
            book,
            run_prefix=run_prefix,
            id_time=last_closed_bar_time,
            client_order_ids=(deterministic_cid,),
        )
        exec_outcome = step_res.outcomes[0] if step_res.outcomes else None
        if step_res.halted and not step_res.outcomes:
            scrubbing_journal.record(
                CryptoDecisionEntry(
                    time=now,
                    strategy=spec.name,
                    symbol=p.symbol,
                    side=decision.entry.side,
                    client_order_id=deterministic_cid,
                    outcome="rejected",
                    qty=Decimal(0),
                    entry_price=entry_dec,
                    stop_loss=stop_dec,
                    bull_case=signal.bull_case,
                    bear_case=signal.bear_case,
                    reasons=(f"halted: {step_res.halt_reason}",),
                    kill_switch_triggered=True,
                )
            )
        reasons = (
            [scrub_credentials(r, api_secret, api_key) for r in exec_outcome.reasons]
            if exec_outcome is not None
            else []
        )
        if step_res.halt_reason and step_res.halt_reason not in reasons:
            reasons.insert(0, scrub_credentials(step_res.halt_reason, api_secret, api_key))

        signal_side: Literal["buy", "sell"] = (
            "buy" if decision.entry.side.value == "buy" else "sell"
        )
        reporter.log(
            f"{spec.name} on {p.symbol} {tf} ({p.execution_mode}): "
            f"signal={signal_side}, outcome={exec_outcome.outcome if exec_outcome else 'halted'}, "
            f"qty={exec_outcome.qty if exec_outcome else 0}"
        )
        reporter.progress(1.0)
        return JobOutcome(
            CryptoRunStepResult(
                strategy=spec.name,
                symbol=p.symbol,
                timeframe=str(tf),
                execution_mode=p.execution_mode,
                bars_source=p.bars_source,
                bars_evaluated=len(closed_bars),
                last_closed_bar_time=last_closed_bar_time,
                equity_usdt=str(equity_dec),
                halted=step_res.halted,
                halt_reason=(
                    scrub_credentials(step_res.halt_reason, api_secret, api_key)
                    if step_res.halt_reason
                    else None
                ),
                warming_up=False,
                signal_found=True,
                signal_side=signal_side,
                outcome=exec_outcome.outcome if exec_outcome is not None else None,
                qty=str(exec_outcome.qty) if exec_outcome is not None else "0",
                entry_price=str(entry_dec),
                stop_loss=str(stop_dec),
                client_order_id=(
                    exec_outcome.client_order_id if exec_outcome is not None else None
                ),
                reasons=reasons,
                kill_switch_triggered=(
                    exec_outcome.kill_switch_triggered if exec_outcome is not None else False
                ),
                kill_engage_failed=(
                    exec_outcome is not None and exec_outcome.kill_engage_error is not None
                ),
            ),
            None,
        )

    def _fetch_spot_fee_and_mins(self, symbol: str) -> tuple[Decimal, Decimal, Decimal | None]:
        inst = CRYPTO_INSTRUMENTS[symbol]
        try:
            rules = self._gateio_factory().fetch_spot_pair_rules(symbol)
            return rules.fee_rate, rules.min_quote_amount, rules.min_base_amount
        except Exception:
            return Decimal("0.002"), Decimal("3"), inst.min_qty

    def _crypto_run_step_spot_paper(
        self,
        *,
        request: CryptoRunStepJob,
        reporter: Reporter,
        policy: CryptoRiskPolicy,
        spec_name: str,
        tf: Timeframe,
        session: StrategySession,
        closed_bars: pd.DataFrame,
        last_closed_bar_time: datetime,
        now: datetime,
        crypto_kill_check: Callable[[], bool],
        global_kill_check: Callable[[], bool],
        engage_crypto_kill: Callable[[str, datetime], None],
        api_key: str,
        api_secret: str,
    ) -> JobOutcome:
        p = request.params
        inst = CRYPTO_INSTRUMENTS[p.symbol]
        quant = Decimal(10) ** -inst.digits
        per_side_fee, min_quote_amount, min_base_amount = self._fetch_spot_fee_and_mins(p.symbol)

        paper_broker = SpotPaperBroker(
            self._crypto_journal_path.parent / "spot_paper_state.json",
            kill_switch_check=lambda: crypto_kill_check() or global_kill_check(),
        )
        raw_journal = JsonlCryptoDecisionJournal(self._crypto_journal_path)
        scrubbing_journal = _ScrubbingCryptoJournal(
            raw_journal, api_secret, api_key, execution_mode="spot_paper"
        )
        deterministic_cid = _deterministic_client_order_id(
            spec_name, p.symbol, last_closed_bar_time
        )

        # 1. Mark-to-market open SpotPaperBroker positions first (auto-closing SL/TP hits)
        raw_close = float(closed_bars["bid_close"].iloc[-1])
        last_close_valid = math.isfinite(raw_close) and raw_close > 0
        last_close_dec = Decimal(str(raw_close)).quantize(quant) if last_close_valid else None
        try:
            paper_snap = (
                paper_broker.mark_to_market(
                    {p.symbol: last_close_dec},
                    now=now,
                    fee_rate=per_side_fee,
                )
                if last_close_dec is not None
                else paper_broker.snapshot()
            )
        except SpotPaperError as exc:
            raise RunFailed(str(exc)) from exc

        equity_dec = paper_snap.equity_usdt
        if not equity_dec.is_finite() or equity_dec <= 0:
            raise RunFailed("Spot paper account equity must be positive")

        # Auto-pause, checked after the mark-to-market above: a stop-out in this very step is
        # in the ledger before any new entry, and the ledger is read fresh.
        entry_block = pause_reason_for(
            self._pauses, "spot_paper", spec_name, policy, reporter, (api_secret, api_key), tf
        )

        # Roll UTC risk book with spot paper equity & open positions
        risk_positions = _to_spot_risk_positions(paper_snap.positions, fee_rate=per_side_fee)
        risk_book_store = JsonCryptoRiskBookStore(
            self._crypto_journal_path.parent / "crypto_risk_book_spot_paper.json"
        )
        try:
            book = risk_book_store.load_and_roll(
                equity=Money(amount=equity_dec, currency="USDT"),
                now=now,
                open_positions=risk_positions,
            )
            if paper_snap.peak_equity_usdt > book.peak_equity:
                book = book.model_copy(update={"peak_equity": paper_snap.peak_equity_usdt})
            risk_book_store.save(book)
        except CryptoRiskBookStoreError as exc:
            raise RunFailed(str(exc)) from exc

        eff_limits = effective_crypto_limits(policy, book)
        if book.peak_equity > 0:
            dd_pct = (book.peak_equity - book.equity.amount) / book.peak_equity * Decimal("100")
            if dd_pct >= eff_limits.max_drawdown_pct:
                engage_crypto_kill(
                    f"spot paper drawdown {dd_pct:.2f}% >= {eff_limits.max_drawdown_pct}% limit",
                    now,
                )

        killed_global = global_kill_check()
        killed_crypto = crypto_kill_check()
        halted = killed_global or killed_crypto
        halt_reason: str | None = None
        if killed_global and killed_crypto:
            halt_reason = "global_kill_switch, crypto_kill_switch"
        elif killed_global:
            halt_reason = "global_kill_switch"
        elif killed_crypto:
            halt_reason = "crypto_kill_switch"

        reporter.progress(0.75)
        reporter.checkpoint()

        # 2. If a spot paper position is already open for this symbol, manage or hold it
        existing_pos = next((pos for pos in paper_snap.positions if pos.symbol == p.symbol), None)
        if existing_pos is not None:
            skip_reason = ownership_skip_reason(existing_pos.strategy, spec_name)
            if skip_reason is not None:
                reasons = [skip_reason]
                if halt_reason:
                    reasons.insert(0, halt_reason)
                return _skip_behind_position_owner(
                    reporter=reporter,
                    raw_journal=raw_journal,
                    journal=scrubbing_journal,
                    session=session,
                    params=p,
                    spec_name=spec_name,
                    timeframe=tf,
                    closed_bars=closed_bars,
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=equity_dec,
                    now=now,
                    client_order_id=deterministic_cid,
                    owner=existing_pos.strategy,
                    skip_reason=skip_reason,
                    reasons=reasons,
                    halted=halted,
                    halt_reason=halt_reason,
                    kill_engaged=False,
                )
            entry_ts = pd.Timestamp(existing_pos.opened_at)
            entry_idx = int(closed_bars.index.searchsorted(entry_ts, side="right")) - 1
            entry_idx = max(0, min(entry_idx, len(closed_bars) - 1))
            since_entry = closed_bars.iloc[entry_idx:]
            best_price = float(since_entry["bid_high"].max())
            trade_state = TradeState(
                side=Side.BUY,
                signal_index=entry_idx - 1,
                entry_index=entry_idx,
                entry_price=float(existing_pos.entry_price),
                initial_stop=float(existing_pos.stop_loss),
                stop=float(existing_pos.stop_loss),
                target=float(existing_pos.take_profit) if existing_pos.take_profit else None,
                best_price=best_price,
            )
            pos_decision = session.on_bar_close(
                closed_bars, position=trade_state, state=SessionState()
            )
            if pos_decision.warming_up:
                reasons = ["warming_up"]
                if halt_reason:
                    reasons.insert(0, halt_reason)
                reporter.progress(1.0)
                return JobOutcome(
                    CryptoRunStepResult(
                        strategy=spec_name,
                        symbol=p.symbol,
                        timeframe=str(tf),
                        execution_mode="spot_paper",
                        bars_source=p.bars_source,
                        bars_evaluated=len(closed_bars),
                        last_closed_bar_time=last_closed_bar_time,
                        equity_usdt=str(equity_dec),
                        halted=halted,
                        halt_reason=halt_reason,
                        warming_up=True,
                        position_action="hold",
                        signal_found=False,
                        reasons=reasons,
                    ),
                    None,
                )

            if not halted and pos_decision.close and last_close_dec is not None:
                close_reason = pos_decision.close_reason or "strategy_exit"
                try:
                    closed_trade = paper_broker.close_position(
                        p.symbol,
                        exit_price=last_close_dec,
                        now=now,
                        reason=close_reason,
                        fee_rate=per_side_fee,
                    )
                except SpotPaperError as exc:
                    raise RunFailed(str(exc)) from exc
                close_msg = f"position_closed: {close_reason}"
                scrubbing_journal.record(
                    CryptoDecisionEntry(
                        time=now,
                        strategy=spec_name,
                        symbol=p.symbol,
                        side=Side.BUY,
                        client_order_id=deterministic_cid,
                        outcome="filled",
                        qty=closed_trade.qty,
                        entry_price=closed_trade.exit_price,
                        stop_loss=existing_pos.stop_loss,
                        bull_case=f"Open spot_paper buy position on {p.symbol} {tf}",
                        bear_case=f"Strategy exit triggered ({close_reason})",
                        reasons=(close_msg,),
                        kill_switch_triggered=False,
                    )
                )
                reporter.log(f"{spec_name} on {p.symbol} {tf} (spot_paper): {close_msg}")
                reporter.progress(1.0)
                return JobOutcome(
                    CryptoRunStepResult(
                        strategy=spec_name,
                        symbol=p.symbol,
                        timeframe=str(tf),
                        execution_mode="spot_paper",
                        bars_source=p.bars_source,
                        bars_evaluated=len(closed_bars),
                        last_closed_bar_time=last_closed_bar_time,
                        equity_usdt=str(paper_broker.snapshot().equity_usdt),
                        halted=False,
                        halt_reason=None,
                        warming_up=False,
                        position_action="closed",
                        signal_found=False,
                        outcome="filled",
                        qty=str(closed_trade.qty),
                        entry_price=str(closed_trade.exit_price),
                        stop_loss=str(existing_pos.stop_loss),
                        client_order_id=deterministic_cid,
                        reasons=[close_msg],
                    ),
                    None,
                )

            reasons = ["open_position_already_exists"]
            if halt_reason:
                reasons.insert(0, halt_reason)
            reporter.progress(1.0)
            return JobOutcome(
                CryptoRunStepResult(
                    strategy=spec_name,
                    symbol=p.symbol,
                    timeframe=str(tf),
                    execution_mode="spot_paper",
                    bars_source=p.bars_source,
                    bars_evaluated=len(closed_bars),
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=str(equity_dec),
                    halted=halted,
                    halt_reason=halt_reason,
                    warming_up=False,
                    position_action="hold",
                    signal_found=False,
                    reasons=reasons,
                ),
                None,
            )

        # 3. Evaluate strategy for a new entry signal
        decision = session.on_bar_close(closed_bars, position=None, state=SessionState())
        if decision.warming_up:
            reasons = ["warming_up"]
            if halt_reason:
                reasons.insert(0, halt_reason)
            reporter.progress(1.0)
            return JobOutcome(
                CryptoRunStepResult(
                    strategy=spec_name,
                    symbol=p.symbol,
                    timeframe=str(tf),
                    execution_mode="spot_paper",
                    bars_source=p.bars_source,
                    bars_evaluated=len(closed_bars),
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=str(equity_dec),
                    halted=halted,
                    halt_reason=halt_reason,
                    warming_up=True,
                    signal_found=False,
                    reasons=reasons,
                ),
                None,
            )

        if decision.entry is None:
            reasons = [s.reason for s in decision.skips]
            if halt_reason:
                reasons.insert(0, halt_reason)
            reporter.progress(1.0)
            return JobOutcome(
                CryptoRunStepResult(
                    strategy=spec_name,
                    symbol=p.symbol,
                    timeframe=str(tf),
                    execution_mode="spot_paper",
                    bars_source=p.bars_source,
                    bars_evaluated=len(closed_bars),
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=str(equity_dec),
                    halted=halted,
                    halt_reason=halt_reason,
                    warming_up=False,
                    signal_found=False,
                    reasons=reasons,
                ),
                None,
            )

        already_processed = any(
            entry.strategy == spec_name
            and entry.symbol == p.symbol
            and entry.client_order_id == deterministic_cid
            and entry.outcome in ("filled", "emergency_closed")
            for entry in raw_journal.read_all()
        )
        if already_processed:
            reasons = ["bar_already_processed"]
            if halt_reason:
                reasons.insert(0, halt_reason)
            reporter.progress(1.0)
            return JobOutcome(
                CryptoRunStepResult(
                    strategy=spec_name,
                    symbol=p.symbol,
                    timeframe=str(tf),
                    execution_mode="spot_paper",
                    bars_source=p.bars_source,
                    bars_evaluated=len(closed_bars),
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=str(equity_dec),
                    halted=halted,
                    halt_reason=halt_reason,
                    warming_up=False,
                    signal_found=False,
                    reasons=reasons,
                ),
                None,
            )

        if not last_close_valid or last_close_dec is None:
            reasons = ["invalid_entry_price"]
            if halt_reason:
                reasons.insert(0, halt_reason)
            scrubbing_journal.record(
                CryptoDecisionEntry(
                    time=now,
                    strategy=spec_name,
                    symbol=p.symbol,
                    side=decision.entry.side,
                    client_order_id=deterministic_cid,
                    outcome="rejected",
                    qty=Decimal(0),
                    entry_price=Decimal(0),
                    stop_loss=Decimal(0),
                    bull_case=f"{spec_name} {decision.entry.side.value} signal on {p.symbol} {tf}",
                    bear_case=f"Rejected: invalid entry price ({raw_close})",
                    reasons=tuple(reasons),
                    kill_switch_triggered=halted,
                )
            )
            reporter.progress(1.0)
            return JobOutcome(
                CryptoRunStepResult(
                    strategy=spec_name,
                    symbol=p.symbol,
                    timeframe=str(tf),
                    execution_mode="spot_paper",
                    bars_source=p.bars_source,
                    bars_evaluated=len(closed_bars),
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=str(equity_dec),
                    halted=halted,
                    halt_reason=halt_reason,
                    warming_up=False,
                    signal_found=False,
                    reasons=reasons,
                ),
                None,
            )

        entry_dec = last_close_dec
        raw_stop = decision.entry.stop_for(float(entry_dec))
        stop_valid = math.isfinite(raw_stop) and raw_stop > 0
        stop_dec = Decimal(str(raw_stop)).quantize(quant) if stop_valid else Decimal(0)
        signal_side: Literal["buy", "sell"] = (
            "buy" if decision.entry.side.value == "buy" else "sell"
        )

        # Rule 8: kill switch always wins before acting
        if halted:
            reasons = [f"halted: {halt_reason}"]
            scrubbing_journal.record(
                CryptoDecisionEntry(
                    time=now,
                    strategy=spec_name,
                    symbol=p.symbol,
                    side=decision.entry.side,
                    client_order_id=deterministic_cid,
                    outcome="rejected",
                    qty=Decimal(0),
                    entry_price=entry_dec,
                    stop_loss=stop_dec,
                    bull_case=f"{spec_name} {signal_side} signal on {p.symbol} {tf}",
                    bear_case=f"Halted by kill switch ({halt_reason})",
                    reasons=tuple(reasons),
                    kill_switch_triggered=True,
                )
            )
            reporter.progress(1.0)
            return JobOutcome(
                CryptoRunStepResult(
                    strategy=spec_name,
                    symbol=p.symbol,
                    timeframe=str(tf),
                    execution_mode="spot_paper",
                    bars_source=p.bars_source,
                    bars_evaluated=len(closed_bars),
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=str(equity_dec),
                    halted=True,
                    halt_reason=halt_reason,
                    warming_up=False,
                    signal_found=True,
                    signal_side=signal_side,
                    outcome="rejected",
                    qty="0",
                    entry_price=str(entry_dec),
                    stop_loss=str(stop_dec),
                    client_order_id=deterministic_cid,
                    reasons=reasons,
                    kill_switch_triggered=True,
                ),
                None,
            )

        # Spot is strictly long-only
        if decision.entry.side is Side.SELL:
            reasons = ["spot_long_only"]
            scrubbing_journal.record(
                CryptoDecisionEntry(
                    time=now,
                    strategy=spec_name,
                    symbol=p.symbol,
                    side=Side.SELL,
                    client_order_id=deterministic_cid,
                    outcome="rejected",
                    qty=Decimal(0),
                    entry_price=entry_dec,
                    stop_loss=stop_dec,
                    bull_case=f"{spec_name} sell signal on {p.symbol} {tf}",
                    bear_case="Rejected: spot instruments are long-only",
                    reasons=tuple(reasons),
                    kill_switch_triggered=False,
                )
            )
            reporter.progress(1.0)
            return JobOutcome(
                CryptoRunStepResult(
                    strategy=spec_name,
                    symbol=p.symbol,
                    timeframe=str(tf),
                    execution_mode="spot_paper",
                    bars_source=p.bars_source,
                    bars_evaluated=len(closed_bars),
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=str(equity_dec),
                    halted=False,
                    halt_reason=None,
                    warming_up=False,
                    signal_found=True,
                    signal_side="sell",
                    outcome="rejected",
                    qty="0",
                    entry_price=str(entry_dec),
                    stop_loss=str(stop_dec),
                    client_order_id=deterministic_cid,
                    reasons=reasons,
                ),
                None,
            )

        # Rule 5: mandatory valid stop-loss below entry
        if not stop_valid or entry_dec - stop_dec <= 0:
            reasons = ["invalid_stop_distance"]
            scrubbing_journal.record(
                CryptoDecisionEntry(
                    time=now,
                    strategy=spec_name,
                    symbol=p.symbol,
                    side=Side.BUY,
                    client_order_id=deterministic_cid,
                    outcome="rejected",
                    qty=Decimal(0),
                    entry_price=entry_dec,
                    stop_loss=stop_dec,
                    bull_case=f"{spec_name} buy signal on {p.symbol} {tf}",
                    bear_case=(
                        f"Rejected: invalid stop distance (entry={entry_dec}, stop={stop_dec})"
                    ),
                    reasons=tuple(reasons),
                    kill_switch_triggered=False,
                )
            )
            reporter.progress(1.0)
            return JobOutcome(
                CryptoRunStepResult(
                    strategy=spec_name,
                    symbol=p.symbol,
                    timeframe=str(tf),
                    execution_mode="spot_paper",
                    bars_source=p.bars_source,
                    bars_evaluated=len(closed_bars),
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=str(equity_dec),
                    halted=False,
                    halt_reason=None,
                    warming_up=False,
                    signal_found=False,
                    reasons=reasons,
                ),
                None,
            )

        # Fee & R:R gate (8x round-trip fee and >= min_reward_risk)
        target_dec = _planned_spot_target(
            closed_bars,
            tf,
            entry_dec=entry_dec,
            stop_dec=stop_dec,
            quant=quant,
            min_rr=policy.micro_mode.min_reward_risk,
        )
        fee_gate = evaluate_fee_gate(
            policy,
            side=Side.BUY,
            entry=entry_dec,
            stop=stop_dec,
            target=target_dec,
            round_trip_fee_rate=per_side_fee * Decimal("2"),
        )
        gate_ok, gate_reasons = fee_gate.approved, fee_gate.reasons
        if not gate_ok:
            reasons = list(gate_reasons)
            scrubbing_journal.record(
                CryptoDecisionEntry(
                    time=now,
                    strategy=spec_name,
                    symbol=p.symbol,
                    side=Side.BUY,
                    client_order_id=deterministic_cid,
                    outcome="rejected",
                    qty=Decimal(0),
                    entry_price=entry_dec,
                    stop_loss=stop_dec,
                    bull_case=(
                        f"{spec_name} buy signal on {p.symbol} {tf} (planned target={target_dec})"
                    ),
                    take_profit=target_dec,
                    bear_case=f"Rejected by fee & R:R gate: {'; '.join(gate_reasons)}",
                    reasons=tuple(reasons),
                    kill_switch_triggered=False,
                )
            )
            reporter.log(
                f"{spec_name} on {p.symbol} {tf} (spot_paper): "
                f"rejected by fee/RR gate ({'; '.join(gate_reasons)})"
            )
            reporter.progress(1.0)
            return JobOutcome(
                CryptoRunStepResult(
                    strategy=spec_name,
                    symbol=p.symbol,
                    timeframe=str(tf),
                    execution_mode="spot_paper",
                    bars_source=p.bars_source,
                    bars_evaluated=len(closed_bars),
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=str(equity_dec),
                    halted=False,
                    halt_reason=None,
                    warming_up=False,
                    signal_found=True,
                    signal_side="buy",
                    outcome="rejected",
                    qty="0",
                    entry_price=str(entry_dec),
                    stop_loss=str(stop_dec),
                    client_order_id=deterministic_cid,
                    reasons=reasons,
                ),
                None,
            )

        if entry_block is not None:
            return paused_entry_outcome(
                reporter=reporter,
                journal=scrubbing_journal,
                params=p,
                spec_name=spec_name,
                timeframe=tf,
                closed_bars=closed_bars,
                last_closed_bar_time=last_closed_bar_time,
                equity_usdt=equity_dec,
                now=now,
                client_order_id=deterministic_cid,
                side=Side.BUY,
                entry=entry_dec,
                stop=stop_dec,
                target=target_dec,
                block=entry_block,
                halted=False,
                halt_reason=None,
            )

        # Rule 3: Risk manager runs last and has final say
        limits = effective_crypto_limits(policy, book)
        verdict = evaluate_crypto_risk(
            policy,
            book,
            symbol=p.symbol,
            side=Side.BUY,
            entry=entry_dec,
            stop=stop_dec,
            multiplier=Decimal("1"),
            crypto_killed=killed_crypto,
            global_killed=killed_global,
            slippage_bps=Decimal("5"),
            entry_fee_rate=per_side_fee,
            exit_fee_rate=per_side_fee,
            cash_cap_usdt=paper_snap.cash_usdt,
            min_quote_amount=min_quote_amount,
            strategy_open_risk_usdt=spot_sleeve_open_risk(
                policy,
                spec_name,
                {pos.symbol: pos.strategy for pos in paper_snap.positions},
                risk_positions,
            ),
        )
        if verdict.triggers_kill_switch:
            engage_crypto_kill("; ".join(verdict.reasons) or "crypto risk limit hit", now)

        if not verdict.approved:
            reasons = list(verdict.reasons)
            scrubbing_journal.record(
                CryptoDecisionEntry(
                    time=now,
                    strategy=spec_name,
                    symbol=p.symbol,
                    side=Side.BUY,
                    client_order_id=deterministic_cid,
                    outcome="rejected",
                    qty=Decimal(0),
                    entry_price=entry_dec,
                    stop_loss=stop_dec,
                    bull_case=(
                        f"{spec_name} buy signal on {p.symbol} {tf} "
                        f"(fee_gate=ok, target={target_dec}, risk_pct={limits.risk_pct}%)"
                    ),
                    take_profit=target_dec,
                    bear_case=f"Rejected by risk manager: {'; '.join(reasons)}",
                    reasons=tuple(reasons),
                    kill_switch_triggered=verdict.triggers_kill_switch,
                )
            )
            reporter.progress(1.0)
            return JobOutcome(
                CryptoRunStepResult(
                    strategy=spec_name,
                    symbol=p.symbol,
                    timeframe=str(tf),
                    execution_mode="spot_paper",
                    bars_source=p.bars_source,
                    bars_evaluated=len(closed_bars),
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=str(equity_dec),
                    halted=verdict.triggers_kill_switch,
                    halt_reason="; ".join(reasons) if verdict.triggers_kill_switch else None,
                    warming_up=False,
                    signal_found=True,
                    signal_side="buy",
                    outcome="rejected",
                    qty="0",
                    entry_price=str(entry_dec),
                    stop_loss=str(stop_dec),
                    client_order_id=deterministic_cid,
                    reasons=reasons,
                    kill_switch_triggered=verdict.triggers_kill_switch,
                ),
                None,
            )

        # Open long via SpotPaperBroker
        try:
            pos = paper_broker.open_long(
                symbol=p.symbol,
                strategy=spec_name,
                qty=verdict.qty,
                price=entry_dec,
                stop_loss=stop_dec,
                take_profit=target_dec,
                fee_rate=per_side_fee,
                slippage_bps=Decimal("5"),
                min_quote_amount=min_quote_amount,
                min_base_amount=min_base_amount,
                now=now,
            )
        except SpotPaperError as exc:
            err_msg = f"spot_paper_rejected: {exc}"
            scrubbing_journal.record(
                CryptoDecisionEntry(
                    time=now,
                    strategy=spec_name,
                    symbol=p.symbol,
                    side=Side.BUY,
                    client_order_id=deterministic_cid,
                    outcome="rejected",
                    qty=Decimal(0),
                    entry_price=entry_dec,
                    stop_loss=stop_dec,
                    bull_case=f"{spec_name} buy signal on {p.symbol} {tf}",
                    take_profit=target_dec,
                    bear_case=err_msg,
                    reasons=(err_msg,),
                    kill_switch_triggered=False,
                )
            )
            reporter.progress(1.0)
            return JobOutcome(
                CryptoRunStepResult(
                    strategy=spec_name,
                    symbol=p.symbol,
                    timeframe=str(tf),
                    execution_mode="spot_paper",
                    bars_source=p.bars_source,
                    bars_evaluated=len(closed_bars),
                    last_closed_bar_time=last_closed_bar_time,
                    equity_usdt=str(equity_dec),
                    halted=False,
                    halt_reason=None,
                    warming_up=False,
                    signal_found=True,
                    signal_side="buy",
                    outcome="rejected",
                    qty="0",
                    entry_price=str(entry_dec),
                    stop_loss=str(stop_dec),
                    client_order_id=deterministic_cid,
                    reasons=[err_msg],
                ),
                None,
            )

        fill_reasons = [
            f"fee_gate_passed: target={target_dec}, fee={per_side_fee}{_research_note(fee_gate)}",
            f"risk_approved: qty={pos.qty}, risk_pct={limits.risk_pct}%",
        ]
        scrubbing_journal.record(
            CryptoDecisionEntry(
                time=now,
                strategy=spec_name,
                symbol=p.symbol,
                side=Side.BUY,
                client_order_id=deterministic_cid,
                outcome="filled",
                qty=pos.qty,
                entry_price=pos.entry_price,
                stop_loss=pos.stop_loss,
                bull_case=(
                    f"{spec_name} buy signal on {p.symbol} {tf} "
                    f"bar close {last_closed_bar_time.isoformat()} "
                    f"(target={target_dec}, micro={limits.is_micro_active})"
                ),
                bear_case=(
                    f"Stop-loss at {pos.stop_loss} on {p.symbol} "
                    f"(spot_paper, fee_rate={per_side_fee})"
                ),
                take_profit=target_dec,
                reasons=tuple(fill_reasons),
                kill_switch_triggered=False,
            )
        )
        reporter.log(
            f"{spec_name} on {p.symbol} {tf} (spot_paper): filled qty={pos.qty} "
            f"entry={pos.entry_price} sl={pos.stop_loss} tp={target_dec}"
        )
        reporter.progress(1.0)
        return JobOutcome(
            CryptoRunStepResult(
                strategy=spec_name,
                symbol=p.symbol,
                timeframe=str(tf),
                execution_mode="spot_paper",
                bars_source=p.bars_source,
                bars_evaluated=len(closed_bars),
                last_closed_bar_time=last_closed_bar_time,
                equity_usdt=str(paper_broker.snapshot().equity_usdt),
                halted=False,
                halt_reason=None,
                warming_up=False,
                signal_found=True,
                signal_side="buy",
                outcome="filled",
                qty=str(pos.qty),
                entry_price=str(pos.entry_price),
                stop_loss=str(pos.stop_loss),
                client_order_id=deterministic_cid,
                reasons=fill_reasons,
                kill_switch_triggered=False,
            ),
            None,
        )


class _ScrubbingCryptoJournal:
    """Scrubs credentials from decision text before delegating to the JSONL journal."""

    def __init__(
        self,
        inner: JsonlCryptoDecisionJournal,
        *secrets: str,
        execution_mode: CryptoLaneMode | None = None,
        dedupe_window: int = 1000,
    ) -> None:
        self._inner = inner
        self._execution_mode = execution_mode
        self._dedupe_window = dedupe_window
        self._secrets = tuple(s for s in secrets if s)

    def record(self, entry: CryptoDecisionEntry) -> None:
        if entry.outcome == "rejected" and self._already_rejected(entry):
            return
        scrubbed = entry.model_copy(
            update={
                "bull_case": scrub_credentials(entry.bull_case, *self._secrets),
                "bear_case": scrub_credentials(entry.bear_case, *self._secrets),
                "reasons": tuple(scrub_credentials(r, *self._secrets) for r in entry.reasons),
                "execution_mode": entry.execution_mode or self._execution_mode,
            }
        )
        self._inner.record(scrubbed)

    def _already_rejected(self, entry: CryptoDecisionEntry) -> bool:
        """A rejection for the same (strategy, symbol, bar, first reason) is written once, so a
        re-run or a restart on the same bar adds no row. The bar is in the deterministic client
        order id. Only the newest `dedupe_window` rows are scanned (a bar's rows are written
        within minutes, and a miss only writes one more row). Filled and emergency rows are never
        dropped."""
        first = scrub_credentials(entry.reasons[0], *self._secrets) if entry.reasons else None
        return any(
            row.outcome == "rejected"
            and row.strategy == entry.strategy
            and row.symbol == entry.symbol
            and row.client_order_id == entry.client_order_id
            and (row.reasons[0] if row.reasons else None) == first
            for row in self._inner.read_recent(self._dedupe_window)
        )


def _skip_behind_position_owner(
    *,
    reporter: Reporter,
    raw_journal: JsonlCryptoDecisionJournal,
    journal: _ScrubbingCryptoJournal,
    session: StrategySession,
    params: CryptoRunStepParams,
    spec_name: str,
    timeframe: Timeframe,
    closed_bars: pd.DataFrame,
    last_closed_bar_time: datetime,
    equity_usdt: Decimal,
    now: datetime,
    client_order_id: str,
    owner: str | None,
    skip_reason: str,
    reasons: list[str],
    halted: bool,
    halt_reason: str | None,
    kill_engaged: bool,
) -> JobOutcome:
    """A strategy that does not own the coin's open position leaves it alone and places nothing.

    It still evaluates its entry signal as if flat. Only when it would have entered does it
    journal (Rule 10) one `rejected` row (the outcome type has no neutral value) carrying the
    proposed entry and stop, the signal's bull case and a bear case naming the owner. No signal,
    no row, exactly like a flat run. One row per bar: a re-run, or a later halt, adds none."""
    symbol = params.symbol
    inst = CRYPTO_INSTRUMENTS[symbol]
    decision = session.on_bar_close(closed_bars, position=None, state=SessionState())
    entry = decision.entry
    if not decision.warming_up and entry is not None:
        quant = Decimal(10) ** -inst.digits
        raw_close = float(closed_bars["bid_close"].iloc[-1])
        raw_stop = entry.stop_for(raw_close) if math.isfinite(raw_close) and raw_close > 0 else 0.0
        entry_dec = Decimal(str(raw_close)).quantize(quant) if raw_close > 0 else Decimal(0)
        stop_valid = math.isfinite(raw_stop) and raw_stop > 0
        stop_dec = Decimal(str(raw_stop)).quantize(quant) if stop_valid else Decimal(0)
        enterable = (
            entry_dec > 0
            and stop_valid
            and entry.side.sign * (entry_dec - stop_dec) > 0
            and not (inst.market_kind == "crypto_spot" and entry.side is Side.SELL)
        )
        already_journaled = any(
            row.strategy == spec_name
            and row.symbol == symbol
            and row.client_order_id == client_order_id
            and row.outcome == "rejected"
            and skip_reason in row.reasons
            for row in raw_journal.read_all()
        )
        if enterable and not already_journaled:
            held = f"held by {owner}" if owner else "held by an unknown owner"
            journal.record(
                CryptoDecisionEntry(
                    time=now,
                    strategy=spec_name,
                    symbol=symbol,
                    side=entry.side,
                    client_order_id=client_order_id,
                    outcome="rejected",
                    qty=Decimal(0),
                    entry_price=entry_dec,
                    stop_loss=stop_dec,
                    bull_case=(
                        f"{spec_name} {entry.side.value} signal on {symbol} {timeframe} "
                        f"bar close {last_closed_bar_time.isoformat()}"
                    ),
                    bear_case=(
                        f"No entry placed: {symbol} is {held}, and only its owner manages it"
                    ),
                    reasons=tuple(reasons),
                    kill_switch_triggered=halted or kill_engaged,
                )
            )
    reporter.log(
        f"{spec_name} on {symbol} {timeframe} ({params.execution_mode}): {skip_reason}; skipping"
    )
    reporter.progress(1.0)
    return JobOutcome(
        CryptoRunStepResult(
            strategy=spec_name,
            symbol=symbol,
            timeframe=str(timeframe),
            execution_mode=params.execution_mode,
            bars_source=params.bars_source,
            bars_evaluated=len(closed_bars),
            last_closed_bar_time=last_closed_bar_time,
            equity_usdt=str(equity_usdt),
            halted=halted,
            halt_reason=halt_reason,
            warming_up=False,
            position_action="none",
            signal_found=False,
            reasons=reasons,
            kill_switch_triggered=kill_engaged,
        ),
        None,
    )


def _research_note(gate: FeeGateEvaluation) -> str:
    """Names the research multiple on a fill the research gate alone let through (the micro-mode
    multiple would have refused it), so it can be told apart from trades the promotion gate
    accepts. Empty otherwise."""
    if gate.approved and gate.research_gate_multiple is not None:
        return f" (research gate {gate.research_gate_multiple:f}x)"
    return ""


def _deterministic_client_order_id(strategy: str, symbol: str, bar_time: datetime) -> str:
    """Stable <= 36-char client order id for `(strategy, symbol, closed_bar_time)`."""
    bar_ts = bar_time.astimezone(UTC).strftime("%Y%m%dT%H%M")
    spec_hash6 = hashlib.sha256(f"{strategy}:{symbol}".encode()).hexdigest()[:6]
    return f"d-{symbol[:6].lower()}-{bar_ts}-{spec_hash6}"


def _planned_spot_target(
    closed_bars: pd.DataFrame,
    tf: Timeframe,
    *,
    entry_dec: Decimal,
    stop_dec: Decimal,
    quant: Decimal,
    min_rr: Decimal,
) -> Decimal:
    """Nearest causal resistance zone >= min_rr * R above entry, else max(2, min_rr) * R."""
    risk_dist = entry_dec - stop_dec
    min_target = entry_dec + min_rr * risk_dist
    mm = build_market_map(closed_bars, timeframe=tf)
    qualifying = [z.low for z in mm.zones if z.kind.value == "resistance" and z.low >= min_target]
    if qualifying:
        return min(qualifying).quantize(quant)
    fallback_mult = max(Decimal("2"), min_rr)
    return (entry_dec + fallback_mult * risk_dist).quantize(quant)


def _to_spot_risk_positions(
    positions: tuple[SpotPaperPosition, ...],
    *,
    fee_rate: Decimal,
) -> tuple[RiskOpenPosition, ...]:
    risk_positions: list[RiskOpenPosition] = []
    for pos in positions:
        pos_inst = CRYPTO_INSTRUMENTS.get(pos.symbol)
        if pos_inst is not None and pos.entry_price > pos.stop_loss:
            per_unit = crypto_stop_out_loss_per_unit(
                pos_inst,
                "USDT",
                side=Side.BUY,
                entry=pos.entry_price,
                stop=pos.stop_loss,
                slippage_bps=Decimal("5"),
                entry_fee_rate=fee_rate,
                exit_fee_rate=fee_rate,
            )
            risk_amt = pos.qty * per_unit
        else:
            risk_amt = pos.qty * pos.entry_price
        risk_positions.append(
            RiskOpenPosition(
                symbol=pos.symbol,
                side=Side.BUY,
                qty=pos.qty,
                risk_amount=max(Decimal(0), risk_amt),
            )
        )
    return tuple(risk_positions)


def _to_risk_positions(
    broker_positions: tuple[BrokerOpenPosition, ...],
) -> tuple[RiskOpenPosition, ...]:
    risk_positions: list[RiskOpenPosition] = []
    for pos in broker_positions:
        pos_inst = CRYPTO_INSTRUMENTS.get(pos.symbol)
        if (
            pos_inst is not None
            and pos.stop_loss is not None
            and pos.stop_loss > 0
            and pos.avg_price > 0
            and pos.side.sign * (pos.avg_price - pos.stop_loss) > 0
        ):
            per_unit = crypto_stop_out_loss_per_unit(
                pos_inst,
                "USDT",
                side=pos.side,
                entry=pos.avg_price,
                stop=pos.stop_loss,
                slippage_bps=Decimal("5"),
                entry_fee_rate=Decimal("0.00055"),
                exit_fee_rate=Decimal("0.00055"),
            )
            risk_amt = pos.qty * per_unit
        else:
            if not pos.avg_price.is_finite() or pos.avg_price <= 0:
                raise RunFailed(
                    f"Malformed open position for {pos.symbol}: non-positive avg_price "
                    f"{pos.avg_price}"
                )
            risk_amt = pos.qty * pos.avg_price
        risk_positions.append(
            RiskOpenPosition(
                symbol=pos.symbol,
                side=pos.side,
                qty=pos.qty,
                risk_amount=max(Decimal(0), risk_amt),
            )
        )
    return tuple(risk_positions)


_FUNDING_SIZING = ("start_equity", "allocation_pct")


def _crypto_config_params(config: CryptoBacktestConfig) -> dict[str, float]:
    return {
        "start_equity": config.start_equity,
        "risk_pct": config.risk_pct,
        "max_leverage": config.max_leverage,
    }


def _resolve_crypto_spec(strategies_root: Path, raw: str) -> Path:
    """Resolve `raw` strictly inside `strategies/crypto/`, accepting either
    `crypto_trend_4h.yaml`, `crypto/crypto_trend_4h.yaml`, or
    `strategies/crypto/crypto_trend_4h.yaml`."""
    crypto_dir = strategies_root / "crypto"
    stripped = raw.strip()
    if stripped and "\x00" not in stripped:
        path = Path(stripped)
        if not path.is_absolute() and ".." not in path.parts:
            if len(path.parts) == 1:
                stripped = f"crypto/{stripped}"
            elif len(path.parts) >= 2 and path.parts[:2] == ("strategies", "crypto"):
                stripped = str(Path(*path.parts[1:]))
    return resolve_inside(crypto_dir, stripped)


def _run_view(entry: BacktestEntry) -> BacktestRunView:
    run = entry.run
    warnings = [w for w in (run.data_warning, run.limit_warning) if w is not None]
    return BacktestRunView(
        strategy=run.spec.name,
        pair=run.pair,
        timeframe=str(run.spec.timeframe),
        first_bar=run.first_bar,
        last_bar=run.last_bar,
        bars=run.bars,
        metrics=run.result.metrics,
        verdict=None if entry.comparison is None else entry.comparison.verdict,
        warnings=warnings,
        report_markdown=str(entry.markdown),
        report_json=str(entry.json_path),
    )
