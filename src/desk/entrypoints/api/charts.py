"""GET /api/charts/bars: live/stored market bars with optional strategy overlays."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Literal, cast

import pandas as pd
from fastapi import APIRouter, Query

from desk.intelligence.infrastructure.sqlite_store import SqliteIntelligenceStore
from desk.market_data.application.ports import BarStore
from desk.market_data.domain.bar import StoredTimeframe, Timeframe
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record
from desk.shared.infrastructure.database import connect
from desk.strategies.domain.blocks.base import EntryTrigger, Filter, MarketContext
from desk.strategies.domain.blocks.registry import BLOCKS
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


class ChartMarkerItem(Record):
    time: str
    position: Literal["aboveBar", "belowBar"]
    shape: Literal["arrowUp", "arrowDown", "circle"]
    color: str
    text: str


class ChartBarsResponse(Record):
    symbol: str
    timeframe: StoredTimeframe
    precision: int
    strategy: str | None
    bars: tuple[ChartBarPoint, ...]
    overlays: tuple[OverlaySeries, ...]
    markers: tuple[ChartMarkerItem, ...] = ()
    available_pairs: tuple[str, ...]
    available_strategies: tuple[ChartStrategyOption, ...]
    warnings: tuple[str, ...]


def _build_strategy_markers(
    *,
    spec: StrategySpec,
    symbol: str,
    timeframe: StoredTimeframe,
    work_frame: pd.DataFrame,
    visible_start_idx: int,
) -> tuple[ChartMarkerItem, ...]:
    if timeframe == "M1" or symbol not in INSTRUMENTS or work_frame.empty:
        return ()
    tf = Timeframe(timeframe)
    instrument = INSTRUMENTS[symbol]
    ctx = MarketContext(bars=work_frame, instrument=instrument, timeframe=tf)
    try:
        entry_def = BLOCKS[spec.entry.block]
        entry_block = cast(
            EntryTrigger,
            entry_def.build(entry_def.params.model_validate(dict(spec.entry.params))),
        )
        entries = entry_block.entries(ctx)
        filters: list[tuple[str, Filter]] = []
        for flt in spec.filters:
            if flt.block == "carry_filter":
                continue
            fdef = BLOCKS[flt.block]
            filters.append(
                (flt.block, cast(Filter, fdef.build(fdef.params.model_validate(dict(flt.params)))))
            )
        permissions = [(name, blk.permits(ctx)) for name, blk in filters]
    except Exception:
        return ()

    idx = pd.DatetimeIndex(work_frame.index)
    idx_utc = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
    markers: list[ChartMarkerItem] = []
    seen_day_side: set[tuple[object, Side]] = set()
    for i in range(len(work_frame)):
        day_key = idx_utc[i].date()
        for side, fired in ((Side.BUY, bool(entries.long[i])), (Side.SELL, bool(entries.short[i]))):
            if not fired:
                continue
            if entries.max_one_per_day and (day_key, side) in seen_day_side:
                continue
            blocked_by: str | None = None
            for fname, perm in permissions:
                ok = bool(perm.long[i]) if side is Side.BUY else bool(perm.short[i])
                if not ok:
                    blocked_by = fname
                    break
            if blocked_by is None and entries.max_one_per_day:
                seen_day_side.add((day_key, side))
            if i < visible_start_idx:
                continue
            ts = _iso_utc(pd.Timestamp(idx_utc[i]))
            if blocked_by is not None:
                markers.append(
                    ChartMarkerItem(
                        time=ts,
                        position="belowBar" if side is Side.BUY else "aboveBar",
                        shape="circle",
                        color="#d97706",
                        text=f"SKIP ({blocked_by})",
                    )
                )
            elif side is Side.BUY:
                markers.append(
                    ChartMarkerItem(
                        time=ts,
                        position="belowBar",
                        shape="arrowUp",
                        color="#15803d",
                        text="BUY",
                    )
                )
            else:
                markers.append(
                    ChartMarkerItem(
                        time=ts,
                        position="aboveBar",
                        shape="arrowDown",
                        color="#b91c1c",
                        text="SELL",
                    )
                )
    return tuple(markers)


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


def _build_news_markers(
    *,
    intelligence_db: Path | None,
    symbol: str,
    visible_index: pd.DatetimeIndex,
) -> tuple[ChartMarkerItem, ...]:
    """Return high-impact calendar event markers overlapping the visible bar window."""
    if intelligence_db is None or not intelligence_db.is_file() or len(visible_index) == 0:
        return ()
    idx_utc = (
        visible_index.tz_localize("UTC")
        if visible_index.tz is None
        else visible_index.tz_convert("UTC")
    )
    start = idx_utc[0].to_pydatetime()
    end = idx_utc[-1].to_pydatetime()
    currencies = {symbol[:3].upper(), symbol[3:6].upper()} if len(symbol) >= 6 else {symbol.upper()}
    try:
        conn = connect(intelligence_db)
        try:
            store = SqliteIntelligenceStore(conn)
            events = store.calendar_events_in_window(start, end)
        finally:
            conn.close()
    except Exception:
        return ()

    markers: list[ChartMarkerItem] = []
    for ev in events:
        if ev.impact != "high" or ev.currency.upper() not in currencies:
            continue
        ev_ts = pd.Timestamp(ev.scheduled_at)
        ev_utc = ev_ts.tz_localize("UTC") if ev_ts.tzinfo is None else ev_ts.tz_convert("UTC")
        pos = int(idx_utc.searchsorted(ev_utc, side="right")) - 1
        bar_ts = _iso_utc(pd.Timestamp(idx_utc[max(0, min(pos, len(idx_utc) - 1))]))
        short_title = ev.title[:22].strip()
        markers.append(
            ChartMarkerItem(
                time=bar_ts,
                position="aboveBar",
                shape="circle",
                color="#f59f00",
                text=f"NEWS {ev.currency}: {short_title}",
            )
        )
    return tuple(markers)


def charts_router(
    store_factory: Callable[[], BarStore],
    strategies_root: Path,
    intelligence_db: Path | None = None,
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
        markers: tuple[ChartMarkerItem, ...] = ()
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
                markers = _build_strategy_markers(
                    spec=spec,
                    symbol=sym,
                    timeframe=timeframe,
                    work_frame=work_frame,
                    visible_start_idx=max(0, len(work_frame) - len(visible)),
                )

        news_markers = _build_news_markers(
            intelligence_db=intelligence_db,
            symbol=sym,
            visible_index=pd.DatetimeIndex(visible.index),
        )
        all_markers = tuple(sorted((*markers, *news_markers), key=lambda m: m.time))

        return ChartBarsResponse(
            symbol=sym,
            timeframe=timeframe,
            precision=precision,
            strategy=selected_strategy,
            bars=bars,
            overlays=overlays,
            markers=all_markers,
            available_pairs=pairs,
            available_strategies=options,
            warnings=tuple(warnings),
        )

    return router
