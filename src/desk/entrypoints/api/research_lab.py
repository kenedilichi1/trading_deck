"""GET /api/research/stress: cost-stress scenarios and Monte Carlo drawdown resampling."""

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Query

from desk.market_data.application.ports import BarStore
from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.research.domain.config import BacktestConfig
from desk.research.domain.engine import run_backtest
from desk.research.domain.regimes import RegimeBucketStats, compute_regime_breakdown
from desk.research.domain.stress import (
    MonteCarloSummary,
    StressScenarioResult,
    run_cost_stress,
)
from desk.shared.domain.record import Record
from desk.strategies.domain.blocks.base import BlockDefinition
from desk.strategies.domain.spec import StrategySpec, build_strategy
from desk.strategies.infrastructure.spec_file import load_spec_file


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


def _discover_specs(
    strategies_root: Path,
) -> list[tuple[Literal["baseline", "inbox"], StrategySpec]]:
    found: list[tuple[Literal["baseline", "inbox"], StrategySpec]] = []
    folders: tuple[tuple[str, Literal["baseline", "inbox"]], ...] = (
        ("baselines", "baseline"),
        ("inbox", "inbox"),
    )
    for folder_name, group in folders:
        folder = strategies_root / folder_name
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.yaml")):
            try:
                spec = StrategySpec.model_validate(load_spec_file(path))
            except Exception:
                continue
            found.append((group, spec))
    return found


def research_lab_router(
    store_factory: Callable[[], BarStore],
    registry_factory: Callable[[], Mapping[str, BlockDefinition]],
    strategies_root: Path,
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/research/stress")
    def get_research_stress(
        symbol: Annotated[str, Query()] = "EURUSD",
        strategy: Annotated[str, Query()] = "london_breakout",
        limit: Annotated[int, Query(ge=200, le=10000)] = 1000,
    ) -> ResearchStressResponse:
        sym = symbol.strip().upper()
        strat_name = strategy.strip()
        pairs = tuple(sorted(INSTRUMENTS))
        discovered = _discover_specs(strategies_root)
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
            cfg = BacktestConfig()
            scenarios, mc = run_cost_stress(built, window, INSTRUMENTS[sym], cfg)
            baseline_res = run_backtest(built, window, INSTRUMENTS[sym], cfg)
            regimes = compute_regime_breakdown(baseline_res.trades, window)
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
