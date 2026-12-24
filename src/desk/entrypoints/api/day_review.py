"""GET /api/day-review: evaluate every strategy independently for one UTC day."""

import math
from collections.abc import Callable, Mapping
from datetime import date
from pathlib import Path
from typing import Annotated, Literal, cast

import pandas as pd
from fastapi import APIRouter, Query

from desk.market_data.application.ports import BarStore
from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record
from desk.strategies.domain.blocks.base import (
    BlockDefinition,
    EntryTrigger,
    Filter,
    MarketContext,
    StopRule,
)
from desk.strategies.domain.spec import StrategySpec
from desk.strategies.infrastructure.spec_file import load_spec_file

_WARMUP_BARS = 600


class DaySignal(Record):
    time: str
    side: Literal["buy", "sell"]
    entry_price: str
    stop_price: str | None
    status: Literal["permitted", "blocked"]
    blocked_by: str | None = None


class DayStrategyReview(Record):
    name: str
    group: Literal["baseline", "inbox"]
    timeframe: str
    source: str
    status: Literal["ok", "no_data", "error"]
    signals: tuple[DaySignal, ...] = ()
    permitted_buy: int = 0
    permitted_sell: int = 0
    note: str = ""


class DayConsensus(Record):
    aligned_buy: int
    aligned_sell: int
    conflict: bool
    note: str


class DayReviewResponse(Record):
    symbol: str
    review_date: str | None
    available_pairs: tuple[str, ...]
    consensus: DayConsensus
    strategies: tuple[DayStrategyReview, ...]
    warnings: tuple[str, ...]


def _iso_utc(ts: pd.Timestamp) -> str:
    ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
    return ts.isoformat().replace("+00:00", "Z")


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


def _evaluate_strategy_day(
    *,
    group: Literal["baseline", "inbox"],
    spec: StrategySpec,
    symbol: str,
    target_day: date,
    store: BarStore,
    registry: Mapping[str, BlockDefinition],
) -> DayStrategyReview:
    instrument = INSTRUMENTS[symbol]
    precision = instrument.digits
    tf = Timeframe(spec.timeframe)
    try:
        full = store.read(symbol, tf)
    except Exception as e:
        return DayStrategyReview(
            name=spec.name,
            group=group,
            timeframe=str(tf),
            source=spec.source,
            status="error",
            note=f"Could not read {symbol} {tf} bars: {e}",
        )

    if full.empty:
        return DayStrategyReview(
            name=spec.name,
            group=group,
            timeframe=str(tf),
            source=spec.source,
            status="no_data",
            note=f"No {symbol} {tf} bars stored yet.",
        )

    idx = pd.DatetimeIndex(full.index)
    idx_utc = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
    day_end = pd.Timestamp(target_day, tz="UTC") + pd.Timedelta(days=1)
    # Strict point-in-time slice up to end of target day (no future bars).
    upto_day = full.loc[idx_utc < day_end]
    if upto_day.empty:
        return DayStrategyReview(
            name=spec.name,
            group=group,
            timeframe=str(tf),
            source=spec.source,
            status="no_data",
            note=f"No {symbol} {tf} bars on or before {target_day.isoformat()}.",
        )

    work = upto_day.tail(_WARMUP_BARS)
    work_idx = pd.DatetimeIndex(work.index)
    work_utc = work_idx.tz_localize("UTC") if work_idx.tz is None else work_idx.tz_convert("UTC")
    day_mask = work_utc.date == target_day
    if not bool(day_mask.any()):
        return DayStrategyReview(
            name=spec.name,
            group=group,
            timeframe=str(tf),
            source=spec.source,
            status="ok",
            note=f"No {tf} bars on {target_day.isoformat()} (market closed or gap).",
        )

    try:
        ctx = MarketContext(bars=work, instrument=instrument, timeframe=tf)
        entry_def = registry[spec.entry.block]
        entry_block = cast(
            EntryTrigger,
            entry_def.build(entry_def.params.model_validate(dict(spec.entry.params))),
        )
        entries = entry_block.entries(ctx)

        filter_blocks: list[tuple[str, Filter]] = []
        skipped_filters: list[str] = []
        for flt in spec.filters:
            if flt.block == "carry_filter":
                skipped_filters.append("carry_filter (no rate data loaded)")
                continue
            fdef = registry[flt.block]
            fblock = cast(Filter, fdef.build(fdef.params.model_validate(dict(flt.params))))
            filter_blocks.append((flt.block, fblock))

        permissions = [(name, blk.permits(ctx)) for name, blk in filter_blocks]

        stop_ctx = MarketContext(bars=work, instrument=instrument, timeframe=tf, entries=entries)
        stop_def = registry[spec.stop.block]
        stop_block = cast(
            StopRule, stop_def.build(stop_def.params.model_validate(dict(spec.stop.params)))
        )
        prepared_stop = stop_block.prepare(stop_ctx)
    except Exception as e:
        return DayStrategyReview(
            name=spec.name,
            group=group,
            timeframe=str(tf),
            source=spec.source,
            status="error",
            note=f"Evaluation error: {e}",
        )

    signals: list[DaySignal] = []
    permitted_buy = 0
    permitted_sell = 0
    seen_side_day: set[Side] = set()

    for i in range(len(work)):
        if not bool(day_mask[i]):
            continue
        for side, fired in ((Side.BUY, bool(entries.long[i])), (Side.SELL, bool(entries.short[i]))):
            if not fired:
                continue
            if entries.max_one_per_day and side in seen_side_day:
                continue
            blocked_by: str | None = None
            for fname, perm in permissions:
                ok = bool(perm.long[i]) if side is Side.BUY else bool(perm.short[i])
                if not ok:
                    blocked_by = fname
                    break
            entry_val = float(
                work["ask_close"].iloc[i] if side is Side.BUY else work["bid_close"].iloc[i]
            )
            stop_val = prepared_stop.initial_stop(i, side, entry_val)
            stop_str = f"{stop_val:.{precision}f}" if math.isfinite(stop_val) else None
            if blocked_by is None:
                if entries.max_one_per_day:
                    seen_side_day.add(side)
                if side is Side.BUY:
                    permitted_buy += 1
                else:
                    permitted_sell += 1
            signals.append(
                DaySignal(
                    time=_iso_utc(pd.Timestamp(work_utc[i])),
                    side="buy" if side is Side.BUY else "sell",
                    entry_price=f"{entry_val:.{precision}f}",
                    stop_price=stop_str,
                    status="permitted" if blocked_by is None else "blocked",
                    blocked_by=blocked_by,
                )
            )

    note = ""
    if skipped_filters:
        note = f"Note: skipped {', '.join(skipped_filters)}."
    elif not signals:
        note = "No signals triggered on this day."

    return DayStrategyReview(
        name=spec.name,
        group=group,
        timeframe=str(tf),
        source=spec.source,
        status="ok",
        signals=tuple(signals),
        permitted_buy=permitted_buy,
        permitted_sell=permitted_sell,
        note=note,
    )


def day_review_router(
    store_factory: Callable[[], BarStore],
    registry_factory: Callable[[], Mapping[str, BlockDefinition]],
    strategies_root: Path,
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/day-review")
    def get_day_review(
        symbol: Annotated[str, Query()] = "EURUSD",
        review_date: Annotated[date | None, Query(alias="date")] = None,
    ) -> DayReviewResponse:
        sym = symbol.strip().upper()
        pairs = tuple(sorted(INSTRUMENTS))
        if sym not in INSTRUMENTS:
            return DayReviewResponse(
                symbol=sym,
                review_date=review_date.isoformat() if review_date else None,
                available_pairs=pairs,
                consensus=DayConsensus(
                    aligned_buy=0,
                    aligned_sell=0,
                    conflict=False,
                    note=f"Unknown pair {sym}.",
                ),
                strategies=(),
                warnings=(f"Unknown pair {sym}. Pick a known pair from the dropdown.",),
            )

        store = store_factory()
        warnings: list[str] = []
        chosen_day = review_date
        if chosen_day is None:
            for tf in (Timeframe.H1, Timeframe.M15, Timeframe.H4, Timeframe.D1):
                try:
                    frame = store.read(sym, tf)
                except Exception:
                    continue
                if not frame.empty:
                    last_ts = pd.Timestamp(frame.index[-1])
                    last_utc = (
                        last_ts.tz_localize("UTC")
                        if last_ts.tzinfo is None
                        else last_ts.tz_convert("UTC")
                    )
                    chosen_day = last_utc.date()
                    break

        if chosen_day is None:
            return DayReviewResponse(
                symbol=sym,
                review_date=None,
                available_pairs=pairs,
                consensus=DayConsensus(
                    aligned_buy=0,
                    aligned_sell=0,
                    conflict=False,
                    note="No stored bars yet.",
                ),
                strategies=(),
                warnings=(f"No {sym} bars stored yet. Open Market data to fetch or rebuild bars.",),
            )

        registry = registry_factory()
        specs = _discover_specs(strategies_root)
        reviews = tuple(
            _evaluate_strategy_day(
                group=group,
                spec=spec,
                symbol=sym,
                target_day=chosen_day,
                store=store,
                registry=registry,
            )
            for group, spec in specs
        )

        aligned_buy = sum(1 for r in reviews if r.permitted_buy > 0)
        aligned_sell = sum(1 for r in reviews if r.permitted_sell > 0)
        conflict = aligned_buy > 0 and aligned_sell > 0
        if conflict:
            note = (
                f"Conflict: {aligned_buy} strategy(ies) signal BUY vs "
                f"{aligned_sell} strategy(ies) signal SELL (possible opposing hedge)."
            )
        elif aligned_buy > 0:
            note = f"{aligned_buy} strategy(ies) aligned BUY on {chosen_day.isoformat()}."
        elif aligned_sell > 0:
            note = f"{aligned_sell} strategy(ies) aligned SELL on {chosen_day.isoformat()}."
        else:
            note = f"No permitted signals across strategies on {chosen_day.isoformat()}."

        return DayReviewResponse(
            symbol=sym,
            review_date=chosen_day.isoformat(),
            available_pairs=pairs,
            consensus=DayConsensus(
                aligned_buy=aligned_buy,
                aligned_sell=aligned_sell,
                conflict=conflict,
                note=note,
            ),
            strategies=reviews,
            warnings=tuple(warnings),
        )

    return router
