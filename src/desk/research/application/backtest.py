"""Backtest use cases: run a spec on stored or given bars, and compare it with the baselines."""

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Final

import pandas as pd

from desk.market_data.domain.calendar import missing_trade_days
from desk.market_data.domain.instrument import get_instrument
from desk.research.application.ports import BarReader
from desk.research.domain.config import BacktestConfig
from desk.research.domain.engine import run_backtest
from desk.research.domain.fingerprint import bars_hash
from desk.research.domain.result import BacktestResult
from desk.research.domain.split import ResearchSplit
from desk.risk.domain.policy import RiskPolicy
from desk.strategies.domain.blocks.base import BlockDefinition, FloatArray
from desk.strategies.domain.spec import StrategySpec, build_strategy, check_spec

MISSING_DAYS_SHOWN = 10


class NoBars(Exception):
    pass


class RiskAbovePolicy(ValueError):
    """The backtest would risk more per trade than the owner's policy allows."""


def backtest_config(policy: RiskPolicy) -> BacktestConfig:
    """Backtest settings from the owner's risk policy: risk per trade is
    per_trade.risk_pct; everything else is BacktestConfig's default."""
    return BacktestConfig(risk_pct=float(policy.per_trade.risk_pct))


def check_risk(config: BacktestConfig, policy: RiskPolicy) -> None:
    ceiling = policy.per_trade.max_risk_pct
    if Decimal(str(config.risk_pct)) > ceiling:
        raise RiskAbovePolicy(
            f"risk {config.risk_pct}% per trade is above the risk policy's"
            f" per_trade.max_risk_pct {ceiling}%"
        )


class DataNotAvailable(Exception):
    """The spec needs data the desk doesn't have yet (e.g. rate_differential before M4)."""


# Stored data sources whose bid/ask spread is assumed or unknown (market_data's labels).
ASSUMED_COST_SOURCES: Final = frozenset({"csv with assumed spread", "unknown"})


@dataclass(frozen=True)
class BacktestRun:
    spec: StrategySpec
    pair: str
    config: BacktestConfig
    start: datetime | None  # the range asked for: start inclusive, end exclusive
    end: datetime | None
    first_bar: datetime
    last_bar: datetime
    bars: int
    data_hash: str
    result: BacktestResult
    # Weekday FX trade dates in the range with no bars at all (see market_data calendar).
    missing_days: tuple[date, ...] = ()
    data_source: str | None = None  # where the bars came from, when known
    research_split: ResearchSplit | None = None

    @property
    def data_warning(self) -> str | None:
        """Plain warnings about missing trade dates, assumed costs, and locked test overlap."""
        warnings = [
            w
            for w in (
                self._missing_days_warning(),
                self._cost_warning(),
                self._locked_test_warning(),
            )
            if w
        ]
        return "; ".join(warnings) or None

    def _locked_test_warning(self) -> str | None:
        if self.research_split is None:
            return None
        return self.research_split.locked_test_warning(self.first_bar.date(), self.last_bar.date())

    @property
    def limit_warning(self) -> str | None:
        """One line when the policy's loss limits were hit in the run, or None."""
        breaches = self.result.breaches
        if not breaches:
            return None
        counts = Counter(b.limit for b in breaches)
        parts = [
            f"{counts[limit]} {label}"
            for limit, label in (
                ("daily", "daily"),
                ("weekly", "weekly"),
                ("drawdown", "drawdown (kill switch)"),
            )
            if counts[limit]
        ]
        return (
            f"loss limits hit: {', '.join(parts)}, first at {breaches[0].time.isoformat()};"
            " new entries were blocked and open positions kept their stops"
        )

    def _cost_warning(self) -> str | None:
        sources = set((self.data_source or "").split(", "))
        doubtful = sorted(sources & ASSUMED_COST_SOURCES)
        if not doubtful:
            return None
        return (
            f"costs are assumed, not real, on days from source {', '.join(doubtful)};"
            " don't promote on these results"
        )

    def _missing_days_warning(self) -> str | None:
        days = self.missing_days
        if not days:
            return None
        shown = ", ".join(d.isoformat() for d in days[:MISSING_DAYS_SHOWN])
        more = (
            f" and {len(days) - MISSING_DAYS_SHOWN} more" if len(days) > MISSING_DAYS_SHOWN else ""
        )
        noun = "date" if len(days) == 1 else "dates"
        source = f" (data source: {self.data_source})" if self.data_source else ""
        return (
            f"no bars on {len(days)} FX trade {noun} (Mon-Fri) in the range: {shown}{more}{source}"
        )


@dataclass(frozen=True)
class BaselineComparison:
    candidate: str
    pair: str
    timeframe: str
    currency: str
    candidate_net_pnl: float
    baseline: str | None  # the best baseline by net P&L; None when none matches
    baseline_net_pnl: float | None
    beats: bool | None

    @property
    def verdict(self) -> str:
        where = f"on {self.pair} {self.timeframe}"
        if self.baseline is None or self.baseline_net_pnl is None:
            return f"no baseline {where} to compare with (none on this timeframe)"
        word = "BEATS" if self.beats else "does NOT beat"
        return (
            f"{self.candidate} {word} the best baseline, {self.baseline}, {where}:"
            f" net P&L {self.candidate_net_pnl:,.2f} vs {self.baseline_net_pnl:,.2f}"
            f" {self.currency} (net of costs, same bars)"
        )


def backtest_bars(
    spec: StrategySpec,
    bars: pd.DataFrame,
    pair: str,
    registry: Mapping[str, BlockDefinition],
    config: BacktestConfig,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    data_source: str | None = None,
    policy: RiskPolicy,
    research_split: ResearchSplit | None = None,
    rate_differential: FloatArray | None = None,
) -> BacktestRun:
    """Run `spec` on a validated bar frame of `pair` at the spec's timeframe. A config
    risking more per trade than the policy's max_risk_pct is refused (RiskAbovePolicy)."""
    check_risk(config, policy)
    instrument = get_instrument(pair)
    unmet = tuple(
        u
        for u in check_spec(spec, registry).unmet_data
        if not (u == "rate_differential" and rate_differential is not None)
    )
    if unmet:
        raise DataNotAvailable(
            f"{spec.name} needs {', '.join(unmet)} data, which is not available yet (M4)"
        )
    strategy = build_strategy(spec, registry)
    if bars.empty:
        raise NoBars(f"no {pair} {spec.timeframe} bars to backtest")
    index = bars.index
    assert isinstance(index, pd.DatetimeIndex)
    window_start = start or index[0].to_pydatetime()
    window_end = end or (index[-1] + spec.timeframe.duration).to_pydatetime()
    return BacktestRun(
        spec=spec,
        pair=pair,
        config=config,
        start=start,
        end=end,
        first_bar=index[0].to_pydatetime(),
        last_bar=index[-1].to_pydatetime(),
        bars=len(bars),
        data_hash=bars_hash(bars),
        result=run_backtest(
            strategy, bars, instrument, config, policy=policy, rate_differential=rate_differential
        ),
        missing_days=tuple(missing_trade_days(index, window_start, window_end)),
        data_source=data_source,
        research_split=research_split,
    )


def read_bars(
    store: BarReader,
    pair: str,
    spec: StrategySpec,
    start: datetime | None = None,
    end: datetime | None = None,
) -> pd.DataFrame:
    """Bars of `pair` at the spec's timeframe with open time in [start, end)."""
    bars = store.read(pair, spec.timeframe, start, end)
    index = bars.index
    keep = pd.Series(True, index=index)
    if start is not None:
        keep &= index >= pd.Timestamp(start)
    if end is not None:
        keep &= index < pd.Timestamp(end)
    bars = bars.loc[keep.to_numpy()]
    if bars.empty:
        raise NoBars(
            f"no {pair} {spec.timeframe} bars in the range asked for;"
            " fetch them first: Market data → Update in the dashboard"
        )
    return bars


def stored_sources(
    store: BarReader, pair: str, start: datetime | None, end: datetime | None
) -> str | None:
    """The data-source label for a run: the store's sources for the range, sorted."""
    return ", ".join(sorted(store.sources(pair, start, end))) or None


def backtest_spec(
    spec: StrategySpec,
    store: BarReader,
    registry: Mapping[str, BlockDefinition],
    config: BacktestConfig,
    *,
    pair: str,
    start: datetime | None = None,
    end: datetime | None = None,
    data_source: str | None = None,
    policy: RiskPolicy,
    research_split: ResearchSplit | None = None,
    rate_differential: FloatArray | None = None,
) -> BacktestRun:
    check_risk(config, policy)  # before any data is read
    bars = read_bars(store, pair, spec, start, end)
    if data_source is None:
        data_source = stored_sources(store, pair, start, end)
    return backtest_bars(
        spec,
        bars,
        pair,
        registry,
        config,
        start=start,
        end=end,
        data_source=data_source,
        policy=policy,
        research_split=research_split,
        rate_differential=rate_differential,
    )


def compare_with_baselines(
    run: BacktestRun,
    bars: pd.DataFrame,
    baselines: Sequence[StrategySpec],
    registry: Mapping[str, BlockDefinition],
    config: BacktestConfig,
    *,
    policy: RiskPolicy,
    rate_differential: FloatArray | None = None,
    on_run: Callable[[BacktestRun], None] | None = None,
) -> BaselineComparison:
    """Run each baseline with the run's pair and timeframe on the same bars; the best by net
    P&L is the one to beat. Baselines needing unavailable data are left out. The baselines
    run under the same risk ceiling as the candidate. `on_run` sees each baseline's run."""
    check_risk(config, policy)
    has_rates = rate_differential is not None
    nets: dict[str, float] = {}
    for baseline in baselines:
        if not _comparable(baseline, run, registry, has_rates=has_rates):
            continue
        result = backtest_bars(
            baseline,
            bars,
            run.pair,
            registry,
            config,
            policy=policy,
            rate_differential=rate_differential,
        )
        nets[baseline.name] = result.result.metrics.net_pnl
        if on_run is not None:
            on_run(result)
    best = max(sorted(nets), key=lambda name: nets[name], default=None)
    candidate_net = run.result.metrics.net_pnl
    return BaselineComparison(
        candidate=run.spec.name,
        pair=run.pair,
        timeframe=str(run.spec.timeframe),
        currency=config.account_currency,
        candidate_net_pnl=candidate_net,
        baseline=best,
        baseline_net_pnl=None if best is None else nets[best],
        beats=None if best is None else candidate_net > nets[best],
    )


def _comparable(
    baseline: StrategySpec,
    run: BacktestRun,
    registry: Mapping[str, BlockDefinition],
    *,
    has_rates: bool = False,
) -> bool:
    report = check_spec(baseline, registry)
    unmet = tuple(u for u in report.unmet_data if not (u == "rate_differential" and has_rates))
    return (
        report.ok
        and not unmet
        and baseline.name != run.spec.name
        and baseline.timeframe is run.spec.timeframe
        and run.pair in baseline.pairs
    )
