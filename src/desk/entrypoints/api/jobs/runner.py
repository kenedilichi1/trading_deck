"""The real work of each job kind: the same runners the CLI commands call, wired to the
stores, the risk policy and the report folders."""

import hashlib
import math
import shutil
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Literal

import pandas as pd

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
from desk.entrypoints.api.spec_views import spec_file_view
from desk.entrypoints.runners.data import fetch_history, import_csv_history, rebuild_history
from desk.entrypoints.runners.env import read_dotenv, scrub_credentials
from desk.entrypoints.runners.intelligence import default_intelligence_feeds
from desk.entrypoints.runners.progress import Cancelled, Reporter, RunFailed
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
    CryptoExecutor,
    CryptoSignal,
)
from desk.operations.application.crypto_runner import CryptoLiveRunner
from desk.operations.infrastructure.crypto_journal import JsonlCryptoDecisionJournal
from desk.operations.infrastructure.crypto_risk_book_store import (
    CryptoRiskBookStoreError,
    JsonCryptoRiskBookStore,
)
from desk.research.domain.crypto_backtest import (
    CryptoBacktestConfig,
    CryptoCostModel,
    run_crypto_backtest,
)
from desk.research.domain.crypto_benchmark import (
    compare_against_benchmark,
    run_buy_and_hold_benchmark,
)
from desk.research.domain.crypto_validation import run_crypto_validation
from desk.research.domain.funding_capture import FundingCaptureConfig, run_funding_capture
from desk.risk.domain.crypto_policy import (
    CryptoOpenPosition as RiskOpenPosition,
)
from desk.risk.domain.crypto_policy import (
    CryptoRiskPolicy,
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
from desk.strategies.application.ports import SpecFileError
from desk.strategies.domain.blocks.base import BlockDefinition, TradeState
from desk.strategies.domain.session import SessionState, StrategySession
from desk.strategies.domain.spec import build_strategy, validate_spec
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
)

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
        self._backtests = BacktestRunner(
            registry_factory=registry_factory,
            store_factory=lambda: ParquetBarStore(data_root),
            strategies_root=strategies_root,
            reports_dir=reports_dir,
            clock=clock,
            data_source=None,
            policy_loader=policy_loader,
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
            paths, registry=self._registry_factory(), strategies_root=self._strategies
        )
        reporter.progress(1.0)
        files = [spec_file_view(r, self._strategies) for r in reports]
        invalid = sum(not f.ok for f in files)
        reporter.log(f"{len(files)} files: {len(files) - invalid} ok, {invalid} invalid")
        # Invalid specs are what the report is about, not a failed job.
        result = StrategyValidateResult(
            kind="strategy_validate", files=files, valid=len(files) - invalid, invalid=invalid
        )
        return JobOutcome(result, None)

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
        funding_rates = ParquetFundingStore(self._data_root).read(p.symbol)
        reporter.progress(0.35)
        reporter.checkpoint()

        config = CryptoBacktestConfig(
            start_equity=p.start_equity,
            risk_pct=p.risk_pct,
            max_leverage=p.max_leverage,
            costs=CryptoCostModel.gateio_perp(),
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

        reporter.log(
            f"{spec.name} on {p.symbol} {tf}: {p.n_folds} folds, "
            f"{validation.walk_forward.total_oos_trades} OOS trades, "
            f"gate={'PASSED' if validation.promotion_gate_passed else 'FAILED'}"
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
            promotion_gate_passed=validation.promotion_gate_passed,
            gate_reasons=list(validation.gate_reasons),
        )
        return JobOutcome(result, None)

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
        except RunFailed as exc:
            raise RunFailed(scrub_credentials(str(exc), api_secret, api_key)) from exc
        except Exception as exc:
            raise RunFailed(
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
        tf = spec.timeframe
        session = StrategySession(strategy, inst, tf, registry=registry)

        def crypto_kill_check() -> bool:
            return flag_engaged(self._crypto_flag)

        def global_kill_check() -> bool:
            return flag_engaged(self._global_flag())

        def combined_kill_check() -> bool:
            return crypto_kill_check() or global_kill_check()

        def engage_crypto_kill(reason: str, when: datetime) -> None:
            write_flag(self._crypto_flag, scrub_credentials(reason, api_secret, api_key), when)

        reporter.log(f"loading {p.bars_source} {p.symbol} {tf} bars for {spec.name}")
        reporter.checkpoint()
        if p.bars_source == "live":
            fetch_limit = max(500, min(1000, session.warmup_bars + 50))
            try:
                bars = self._gateio_factory().fetch_klines(
                    p.symbol, tf, limit=fetch_limit, category="linear"
                )
            except GateMarketDataError as exc:
                raise RunFailed(f"Live Gate.io bars unavailable: {exc}") from exc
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
        scrubbing_journal = _ScrubbingCryptoJournal(raw_journal, api_secret, api_key)
        executor = CryptoExecutor(
            policy=policy,
            broker=broker,
            crypto_kill_check=crypto_kill_check,
            global_kill_check=global_kill_check,
            engage_crypto_kill=engage_crypto_kill,
            journal=scrubbing_journal,
            clock=self._clock,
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
            entry_outcomes = ("filled",) if p.execution_mode == "testnet" else ("dry_run", "filled")
            management_prefixes = (
                "position_closed:",
                "dry_run_close:",
                "stop_tightened:",
                "dry_run_stop_tightened:",
            )
            entry_record = next(
                (
                    entry
                    for entry in raw_journal.read_all()
                    if entry.strategy == spec.name
                    and entry.symbol == p.symbol
                    and entry.side is existing_pos.side
                    and entry.outcome in entry_outcomes
                    and not any(r.startswith(management_prefixes) for r in entry.reasons)
                ),
                None,
            )
            if entry_record is not None:
                entry_ts = pd.Timestamp(entry_record.time)
                entry_idx = int(closed_bars.index.searchsorted(entry_ts, side="right")) - 1
                entry_idx = min(entry_idx, len(closed_bars) - 1)
            else:
                entry_idx = len(closed_bars) - 1

            since_entry = closed_bars.iloc[max(0, entry_idx) :]
            best_price = (
                float(since_entry["bid_high"].max())
                if existing_pos.side is Side.BUY
                else float(since_entry["ask_low"].min())
            )
            init_stop = (
                float(entry_record.stop_loss)
                if entry_record is not None and entry_record.stop_loss > 0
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
            for entry in raw_journal.read_all()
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

        signal = CryptoSignal(
            strategy=spec.name,
            symbol=p.symbol,
            side=decision.entry.side,
            entry_price=entry_dec,
            stop_loss=stop_dec,
            bull_case=(
                f"{spec.name} {decision.entry.side.value} signal on {p.symbol} {tf} "
                f"bar close {last_closed_bar_time.isoformat()}"
            ),
            bear_case=f"Stop-loss at {stop_dec} on {p.symbol} ({p.execution_mode} cycle)",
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
            ),
            None,
        )


class _ScrubbingCryptoJournal:
    """Scrubs credentials from decision text before delegating to the JSONL journal."""

    def __init__(self, inner: JsonlCryptoDecisionJournal, *secrets: str) -> None:
        self._inner = inner
        self._secrets = tuple(s for s in secrets if s)

    def record(self, entry: CryptoDecisionEntry) -> None:
        scrubbed = entry.model_copy(
            update={
                "bull_case": scrub_credentials(entry.bull_case, *self._secrets),
                "bear_case": scrub_credentials(entry.bear_case, *self._secrets),
                "reasons": tuple(scrub_credentials(r, *self._secrets) for r in entry.reasons),
            }
        )
        self._inner.record(scrubbed)


def _deterministic_client_order_id(strategy: str, symbol: str, bar_time: datetime) -> str:
    """Stable <= 36-char client order id for `(strategy, symbol, closed_bar_time)`."""
    bar_ts = bar_time.astimezone(UTC).strftime("%Y%m%dT%H%M")
    spec_hash6 = hashlib.sha256(f"{strategy}:{symbol}".encode()).hexdigest()[:6]
    return f"d-{symbol[:6].lower()}-{bar_ts}-{spec_hash6}"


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
