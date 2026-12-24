"""GET /api/charts/bars: live/stored market bars with optional strategy overlays."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import pandas as pd
from fastapi import APIRouter, Query

from desk.market_data.application.ports import BarStore
from desk.market_data.domain.bar import StoredTimeframe, Timeframe
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.shared.domain.record import Record
from desk.strategies.domain.overlays import OverlaySeries, build_strategy_overlays
from desk.strategies.domain.spec import StrategySpec
from desk.strategies.infrastructure.spec_file import load_spec_file

_WARMUP_BARS = 300


class ChartBarPoint(Record):
    time: str
    open: str
    high: str
    low: str
    close: str
    volume: int


class ChartStrategyOption(Record):
    name: str
    group: str
    timeframe: str
    source: str
    summary: str


class ChartBarsResponse(Record):
    symbol: str
    timeframe: StoredTimeframe
    precision: int
    strategy: str | None
    bars: tuple[ChartBarPoint, ...]
    overlays: tuple[OverlaySeries, ...]
    available_pairs: tuple[str, ...]
    available_strategies: tuple[ChartStrategyOption, ...]
    warnings: tuple[str, ...]


def _iso_utc(ts: pd.Timestamp) -> str:
    ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
    return ts.isoformat().replace("+00:00", "Z")


def _discover_strategies(strategies_root: Path) -> list[tuple[ChartStrategyOption, Path]]:
    found: list[tuple[ChartStrategyOption, Path]] = []
    for group in ("baselines", "inbox"):
        folder = strategies_root / group
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.yaml")):
            try:
                spec = StrategySpec.model_validate(load_spec_file(path))
            except Exception:
                continue
            filters = ", ".join(f.block for f in spec.filters) or "none"
            exits = ", ".join(e.block for e in spec.exits) or "none"
            summary = (
                f"Entry: {spec.entry.block} · Filters: {filters} · "
                f"Stop: {spec.stop.block} · Exits: {exits}"
            )
            option = ChartStrategyOption(
                name=spec.name,
                group="baseline" if group == "baselines" else "inbox",
                timeframe=str(spec.timeframe),
                source=spec.source,
                summary=summary,
            )
            found.append((option, path))
    return found


def charts_router(
    store_factory: Callable[[], BarStore],
    strategies_root: Path,
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/charts/bars")
    def get_chart_bars(
        symbol: Annotated[str, Query()] = "EURUSD",
        timeframe: Annotated[StoredTimeframe, Query()] = Timeframe.H1,
        limit: Annotated[int, Query(ge=20, le=2000)] = 300,
        strategy: Annotated[str | None, Query()] = None,
    ) -> ChartBarsResponse:
        sym = symbol.strip().upper()
        instrument = INSTRUMENTS.get(sym)
        precision = instrument.digits if instrument is not None else 5
        pairs = tuple(sorted(INSTRUMENTS))
        discovered = _discover_strategies(strategies_root)
        options = tuple(opt for opt, _ in discovered)
        spec_by_name = {opt.name: path for opt, path in discovered}
        warnings: list[str] = []

        if instrument is None:
            return ChartBarsResponse(
                symbol=sym,
                timeframe=timeframe,
                precision=precision,
                strategy=strategy,
                bars=(),
                overlays=(),
                available_pairs=pairs,
                available_strategies=options,
                warnings=(f"Unknown pair {sym}. Pick a known pair from the dropdown.",),
            )

        store = store_factory()
        try:
            frame = store.read(sym, timeframe)
        except Exception as e:
            return ChartBarsResponse(
                symbol=sym,
                timeframe=timeframe,
                precision=precision,
                strategy=strategy,
                bars=(),
                overlays=(),
                available_pairs=pairs,
                available_strategies=options,
                warnings=(f"Could not read {sym} {timeframe} bars: {e}",),
            )

        if frame.empty:
            return ChartBarsResponse(
                symbol=sym,
                timeframe=timeframe,
                precision=precision,
                strategy=strategy,
                bars=(),
                overlays=(),
                available_pairs=pairs,
                available_strategies=options,
                warnings=(
                    f"No {sym} {timeframe} bars stored yet. "
                    "Open Market data to fetch or rebuild bars.",
                ),
            )

        # Keep extra warm-up bars before `limit` so SMA 200 / ATR / Donchian are fully seeded.
        work_frame = frame.tail(limit + _WARMUP_BARS)
        visible = work_frame.tail(limit)
        visible_index = [_iso_utc(pd.Timestamp(ts)) for ts in visible.index]
        bars = tuple(
            ChartBarPoint(
                time=visible_index[i],
                open=f"{float(row['bid_open']):.{precision}f}",
                high=f"{float(row['bid_high']):.{precision}f}",
                low=f"{float(row['bid_low']):.{precision}f}",
                close=f"{float(row['bid_close']):.{precision}f}",
                volume=int(row["volume"]) if "volume" in row else 0,
            )
            for i, (_, row) in enumerate(visible.iterrows())
        )

        overlays: tuple[OverlaySeries, ...] = ()
        selected_strategy: str | None = None
        if strategy and strategy.strip():
            key = strategy.strip()
            path = spec_by_name.get(key)
            if path is None:
                warnings.append(f"Strategy {key!r} not found.")
            else:
                spec = StrategySpec.model_validate(load_spec_file(path))
                selected_strategy = spec.name
                overlays = build_strategy_overlays(spec, work_frame, tail=len(visible))

        return ChartBarsResponse(
            symbol=sym,
            timeframe=timeframe,
            precision=precision,
            strategy=selected_strategy,
            bars=bars,
            overlays=overlays,
            available_pairs=pairs,
            available_strategies=options,
            warnings=tuple(warnings),
        )

    return router
