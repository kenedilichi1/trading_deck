"""GET /api/research/stress: cost-stress scenarios and Monte Carlo drawdown resampling."""

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Query

from desk.market_data.application.ports import BarStore
from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.research.application.honesty import FamilyHonesty, family_reports
from desk.research.application.ports import TrialStore
from desk.research.domain.config import BacktestConfig
from desk.research.domain.regimes import RegimeBucketStats, compute_regime_breakdown
from desk.research.domain.stress import (
    MonteCarloSummary,
    StressScenarioResult,
    run_cost_stress_with_trades,
)
from desk.shared.domain.record import Record
from desk.strategies.domain.blocks.base import BlockDefinition
from desk.strategies.domain.spec import build_strategy
from desk.strategies.infrastructure.spec_file import discover_specs


class ResearchStrategyOption(Record):
    name: str
    group: Literal["baseline", "inbox"]
    timeframe: str


class ResearchStressResponse(Record):
    symbol: str
    strategy: str
    timeframe: str | None
    bars_used: int
    scenarios: tuple[StressScenarioResult, ...]
    monte_carlo: MonteCarloSummary | None
    regimes: tuple[RegimeBucketStats, ...] = ()
    available_pairs: tuple[str, ...]
    available_strategies: tuple[ResearchStrategyOption, ...]
    warnings: tuple[str, ...]


class ResearchHonestyResponse(Record):
    """How much of each strategy's best result could be luck, from the recorded trials."""

    families: tuple[FamilyHonesty, ...]
    trials_recorded: int
    note: str


_HONESTY_NOTE = (
    "Every backtest, walk-forward, ablation and variant run is recorded as one try. The more"
    " tries of a strategy, the less its best Sharpe can be trusted: the deflated Sharpe ratio"
    " says how likely that best result is real skill. Evidence only; it changes no promotion."
)
_NO_TRIALS_NOTE = "No runs recorded yet: run a backtest from Research or Crypto to start the count."


def research_lab_router(
    store_factory: Callable[[], BarStore],
    registry_factory: Callable[[], Mapping[str, BlockDefinition]],
    strategies_root: Path,
    trial_store: TrialStore | None = None,
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/research/honesty")
    def get_research_honesty(
        strategy: Annotated[str | None, Query()] = None,
    ) -> ResearchHonestyResponse:
        trials = [] if trial_store is None else trial_store.all()
        if strategy is not None:
            name = strategy.strip()
            shown = [t for t in trials if t.strategy == name]
        else:
            name, shown = None, trials
        families = family_reports(shown)
        if not trials:
            note = _NO_TRIALS_NOTE
        elif not shown:
            note = (
                f"No runs recorded for '{name}'. Other strategies have runs; pick one of those"
                " or run a backtest of this one."
            )
        else:
            note = _HONESTY_NOTE
        return ResearchHonestyResponse(
            families=tuple(families), trials_recorded=len(shown), note=note
        )

    @router.get("/api/research/stress")
    def get_research_stress(
        symbol: Annotated[str, Query()] = "EURUSD",
        strategy: Annotated[str, Query()] = "london_breakout",
        limit: Annotated[int, Query(ge=200, le=10000)] = 1000,
    ) -> ResearchStressResponse:
        sym = symbol.strip().upper()
        strat_name = strategy.strip()
        pairs = tuple(sorted(INSTRUMENTS))
        discovered = discover_specs(strategies_root)
        options = tuple(
            ResearchStrategyOption(name=spec.name, group=group, timeframe=str(spec.timeframe))
            for group, spec in discovered
        )

        if sym not in INSTRUMENTS:
            return ResearchStressResponse(
                symbol=sym,
                strategy=strat_name,
                timeframe=None,
                bars_used=0,
                scenarios=(),
                monte_carlo=None,
                available_pairs=pairs,
                available_strategies=options,
                warnings=(f"Unknown pair {sym}. Pick a pair from the dropdown.",),
            )

        spec_map = {spec.name: spec for _, spec in discovered}
        spec = spec_map.get(strat_name)
        if spec is None:
            return ResearchStressResponse(
                symbol=sym,
                strategy=strat_name,
                timeframe=None,
                bars_used=0,
                scenarios=(),
                monte_carlo=None,
                available_pairs=pairs,
                available_strategies=options,
                warnings=(
                    f"Strategy '{strat_name}' was not found. Pick one from the Strategy dropdown.",
                ),
            )

        tf = Timeframe(spec.timeframe)
        store = store_factory()
        try:
            bars = store.read(sym, tf)
        except Exception as exc:
            return ResearchStressResponse(
                symbol=sym,
                strategy=spec.name,
                timeframe=str(tf),
                bars_used=0,
                scenarios=(),
                monte_carlo=None,
                available_pairs=pairs,
                available_strategies=options,
                warnings=(
                    f"Could not read {sym} {tf} bars ({exc}). "
                    "Open Market data to check your files.",
                ),
            )

        if bars.empty:
            return ResearchStressResponse(
                symbol=sym,
                strategy=spec.name,
                timeframe=str(tf),
                bars_used=0,
                scenarios=(),
                monte_carlo=None,
                available_pairs=pairs,
                available_strategies=options,
                warnings=(
                    f"No {sym} {tf} bars stored yet. Open Market data to fetch or rebuild bars.",
                ),
            )

        window = bars.tail(limit)
        warnings: list[str] = []
        if len(window) < 200:
            warnings.append(
                f"Only {len(window)} {sym} {tf} bars available; results may be noisy. "
                "Open Market data to fetch more history."
            )

        try:
            built = build_strategy(spec, registry_factory())
            scenarios, mc, baseline_trades = run_cost_stress_with_trades(
                built, window, INSTRUMENTS[sym], BacktestConfig()
            )
            regimes = compute_regime_breakdown(baseline_trades, window)
        except Exception as exc:
            return ResearchStressResponse(
                symbol=sym,
                strategy=spec.name,
                timeframe=str(tf),
                bars_used=len(window),
                scenarios=(),
                monte_carlo=None,
                regimes=(),
                available_pairs=pairs,
                available_strategies=options,
                warnings=(f"Could not run stress test for {spec.name}: {exc}",),
            )

        return ResearchStressResponse(
            symbol=sym,
            strategy=spec.name,
            timeframe=str(tf),
            bars_used=len(window),
            scenarios=scenarios,
            monte_carlo=mc,
            regimes=regimes,
            available_pairs=pairs,
            available_strategies=options,
            warnings=tuple(warnings),
        )

    return router
