"""The real work of each job kind: the same runners the CLI commands call, wired to the
stores, the risk policy and the report folders."""

import shutil
from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, timedelta
from pathlib import Path

from desk.entrypoints.api.jobs.models import (
    BacktestJob,
    BacktestResult,
    BacktestRunView,
    CryptoFetchJob,
    CryptoFetchResult,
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
from desk.entrypoints.runners.intelligence import default_intelligence_feeds
from desk.entrypoints.runners.progress import Reporter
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
from desk.market_data.infrastructure.bybit_public import BybitCategory, BybitPublicMarketData
from desk.market_data.infrastructure.funding_store import ParquetFundingStore
from desk.market_data.infrastructure.parquet_store import ParquetBarStore
from desk.risk.domain.policy import RiskPolicy
from desk.shared.infrastructure.database import connect, migrate
from desk.strategies.domain.blocks.base import BlockDefinition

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
        bybit_factory: Callable[[], BybitPublicMarketData] | None = None,
    ) -> None:
        self._strategies = strategies_root
        self._data_root = data_root
        self._registry_factory = registry_factory
        self._source_factory = source_factory
        self._today = today
        self._clock = clock
        self._desk_db_path = desk_db_path or (replays_dir.parent / "desk.db")
        self._intelligence_feeds_factory = intelligence_feeds_factory or default_intelligence_feeds
        self._bybit_factory = bybit_factory or BybitPublicMarketData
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
        category: BybitCategory = "spot" if inst.market_kind == "crypto_spot" else "linear"

        reporter.log(f"fetching {p.symbol} {p.timeframe} ({category}) for last {p.days} days")
        reporter.checkpoint()
        client = self._bybit_factory()
        tf = Timeframe(p.timeframe)
        bars = client.fetch_klines_range(
            p.symbol,
            tf,
            start=start,
            end=end,
            category=category,
        )
        if not bars.empty:
            ParquetBarStore(self._data_root).write(p.symbol, tf, bars)
        bars_fetched = len(bars)
        reporter.progress(0.5)

        funding_fetched = 0
        if inst.market_kind == "crypto_perp":
            reporter.checkpoint()
            rates = client.fetch_funding_range(p.symbol, start=start, end=end)
            ParquetFundingStore(self._data_root).write(p.symbol, rates)
            funding_fetched = len(rates)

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
