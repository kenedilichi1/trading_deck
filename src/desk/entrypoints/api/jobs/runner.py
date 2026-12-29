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
    CryptoBacktestJob,
    CryptoBacktestJobResult,
    CryptoFetchJob,
    CryptoFetchResult,
    CryptoFundingCaptureJob,
    CryptoFundingCaptureJobResult,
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
from desk.entrypoints.runners.progress import Reporter, RunFailed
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
from desk.research.domain.crypto_backtest import (
    CryptoBacktestConfig,
    CryptoCostModel,
    run_crypto_backtest,
)
from desk.research.domain.crypto_benchmark import (
    compare_against_benchmark,
    run_buy_and_hold_benchmark,
)
from desk.research.domain.funding_capture import FundingCaptureConfig, run_funding_capture
from desk.risk.domain.policy import RiskPolicy
from desk.shared.infrastructure.database import connect, migrate
from desk.strategies.domain.blocks.base import BlockDefinition
from desk.strategies.domain.spec import build_strategy, validate_spec
from desk.strategies.infrastructure.spec_file import load_spec_file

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
            case CryptoBacktestJob():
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
        wire_symbol = f"{inst.base}{inst.quote}"
        bars = client.fetch_klines_range(
            wire_symbol,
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
            rates = client.fetch_funding_range(wire_symbol, start=start, end=end)
            ParquetFundingStore(self._data_root).write(p.symbol, rates)
            funding_fetched = len(rates)
            reporter.progress(0.7)
            spot_symbol = f"{p.symbol}_SPOT"
            if p.include_spot and spot_symbol in CRYPTO_INSTRUMENTS:
                reporter.checkpoint()
                spot_bars = client.fetch_klines_range(
                    wire_symbol,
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
                f"select {spec.timeframe} in Crypto → Fetch Bybit data first."
            )

        funding_rates = (
            ParquetFundingStore(self._data_root).read(p.symbol)
            if inst.market_kind == "crypto_perp"
            else []
        )
        reporter.progress(0.4)
        reporter.checkpoint()

        costs = (
            CryptoCostModel.bybit_spot()
            if inst.market_kind == "crypto_spot"
            else CryptoCostModel.bybit_perp()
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
                f"select {p.timeframe} in Crypto → Fetch Bybit data first."
            )
        spot_bars = bar_store.read(spot_symbol, tf)
        if spot_bars.empty:
            raise RunFailed(
                f"No stored bars for {spot_symbol} {p.timeframe} — "
                f"select {p.timeframe} in Crypto → Fetch Bybit data first."
            )
        funding_rates = ParquetFundingStore(self._data_root).read(p.perp_symbol)
        if not funding_rates:
            raise RunFailed(
                f"No stored funding rates for {p.perp_symbol} — "
                "open Crypto → Fetch Bybit data first."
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
