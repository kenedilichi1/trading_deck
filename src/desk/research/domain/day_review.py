"""Day review: run one strategy's blocks over stored bars and say what it would have signalled
on a given UTC day, then sum the strategies up into a consensus.

Pure: the bars come in as a frame and the block registry as a mapping. Point-in-time: only bars
up to the end of the reviewed day are ever looked at."""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal, cast

import numpy as np
import pandas as pd

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import INSTRUMENTS
from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record
from desk.strategies.domain.blocks.base import (
    BlockDefinition,
    Entries,
    EntryTrigger,
    Filter,
    MarketContext,
    Permission,
    PreparedStop,
    StopRule,
)
from desk.strategies.domain.spec import StrategySpec

Group = Literal["baseline", "inbox"]

WARMUP_BARS = 600


class DaySignal(Record):
    time: str
    side: Literal["buy", "sell"]
    entry_price: str
    stop_price: str | None
    status: Literal["permitted", "blocked"]
    blocked_by: str | None = None


class DayStrategyReview(Record):
    name: str
    group: Group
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

    @classmethod
    def empty(cls, note: str) -> "DayConsensus":
        return cls(aligned_buy=0, aligned_sell=0, conflict=False, note=note)


def _iso_utc(ts: pd.Timestamp) -> str:
    ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
    return ts.isoformat().replace("+00:00", "Z")


def _utc_index(frame: pd.DataFrame) -> pd.DatetimeIndex:
    idx = pd.DatetimeIndex(frame.index)
    return idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")


def latest_day(bars: pd.DataFrame) -> date | None:
    """The UTC day of the newest bar, or None when there are no bars."""
    if bars.empty:
        return None
    return _utc_index(bars)[-1].date()


@dataclass(frozen=True)
class _Reviewer:
    """Builds a DayStrategyReview with the strategy's identity already filled in."""

    group: Group
    spec: StrategySpec
    timeframe: Timeframe

    def __call__(
        self,
        status: Literal["ok", "no_data", "error"],
        note: str = "",
        *,
        signals: tuple[DaySignal, ...] = (),
        permitted_buy: int = 0,
        permitted_sell: int = 0,
    ) -> DayStrategyReview:
        return DayStrategyReview(
            name=self.spec.name,
            group=self.group,
            timeframe=str(self.timeframe),
            source=self.spec.source,
            status=status,
            signals=signals,
            permitted_buy=permitted_buy,
            permitted_sell=permitted_sell,
            note=note,
        )


def unreadable_bars(
    group: Group, spec: StrategySpec, symbol: str, error: Exception
) -> DayStrategyReview:
    """The review for a strategy whose bars could not be read from the store."""
    tf = Timeframe(spec.timeframe)
    return _Reviewer(group, spec, tf)("error", f"Could not read {symbol} {tf} bars: {error}")


@dataclass(frozen=True)
class _Evaluated:
    entries: Entries
    permissions: list[tuple[str, Permission]]
    skipped_filters: list[str]
    stop: PreparedStop


def _evaluate_blocks(
    spec: StrategySpec,
    work: pd.DataFrame,
    symbol: str,
    timeframe: Timeframe,
    registry: Mapping[str, BlockDefinition],
) -> _Evaluated:
    instrument = INSTRUMENTS[symbol]
    ctx = MarketContext(bars=work, instrument=instrument, timeframe=timeframe)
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

    stop_ctx = MarketContext(bars=work, instrument=instrument, timeframe=timeframe, entries=entries)
    stop_def = registry[spec.stop.block]
    stop_block = cast(
        StopRule, stop_def.build(stop_def.params.model_validate(dict(spec.stop.params)))
    )
    return _Evaluated(entries, permissions, skipped_filters, stop_block.prepare(stop_ctx))


def _fired_sides(entries: Entries, i: int) -> list[Side]:
    sides: list[Side] = []
    if entries.long[i]:
        sides.append(Side.BUY)
    if entries.short[i]:
        sides.append(Side.SELL)
    return sides


def _first_blocker(permissions: list[tuple[str, Permission]], i: int, side: Side) -> str | None:
    """The first filter that does not permit `side` at bar `i`, if any."""
    for name, permission in permissions:
        allowed = permission.long[i] if side is Side.BUY else permission.short[i]
        if not allowed:
            return name
    return None


def _signal_at(
    evaluated: _Evaluated,
    work: pd.DataFrame,
    work_utc: pd.DatetimeIndex,
    i: int,
    side: Side,
    blocked_by: str | None,
    precision: int,
) -> DaySignal:
    price_column = "ask_close" if side is Side.BUY else "bid_close"
    entry_val = float(work[price_column].iloc[i])
    stop_val = evaluated.stop.initial_stop(i, side, entry_val)
    return DaySignal(
        time=_iso_utc(pd.Timestamp(work_utc[i])),
        side="buy" if side is Side.BUY else "sell",
        entry_price=f"{entry_val:.{precision}f}",
        stop_price=f"{stop_val:.{precision}f}" if math.isfinite(stop_val) else None,
        status="permitted" if blocked_by is None else "blocked",
        blocked_by=blocked_by,
    )


def _signals_on_day(
    evaluated: _Evaluated,
    work: pd.DataFrame,
    work_utc: pd.DatetimeIndex,
    day_mask: np.ndarray,
    precision: int,
) -> tuple[tuple[DaySignal, ...], int, int]:
    """Every entry the strategy fired on the day, with the first filter that blocked it."""
    entries = evaluated.entries
    signals: list[DaySignal] = []
    seen_side_day: set[Side] = set()

    for i in map(int, np.flatnonzero(day_mask)):
        for side in _fired_sides(entries, i):
            if entries.max_one_per_day and side in seen_side_day:
                continue
            blocked_by = _first_blocker(evaluated.permissions, i, side)
            signals.append(_signal_at(evaluated, work, work_utc, i, side, blocked_by, precision))
            if blocked_by is None and entries.max_one_per_day:
                seen_side_day.add(side)

    permitted = [s.side for s in signals if s.status == "permitted"]
    return tuple(signals), permitted.count("buy"), permitted.count("sell")


def review_strategy_day(
    *,
    group: Group,
    spec: StrategySpec,
    symbol: str,
    target_day: date,
    bars: pd.DataFrame,
    registry: Mapping[str, BlockDefinition],
) -> DayStrategyReview:
    """What `spec` would have signalled on `symbol` on `target_day`, from its timeframe's `bars`."""
    tf = Timeframe(spec.timeframe)
    review = _Reviewer(group, spec, tf)

    if bars.empty:
        return review("no_data", f"No {symbol} {tf} bars stored yet.")

    day_end = pd.Timestamp(target_day, tz="UTC") + pd.Timedelta(days=1)
    # Strict point-in-time slice up to end of target day (no future bars).
    upto_day = bars.loc[_utc_index(bars) < day_end]
    if upto_day.empty:
        return review("no_data", f"No {symbol} {tf} bars on or before {target_day.isoformat()}.")

    work = upto_day.tail(WARMUP_BARS)
    work_utc = _utc_index(work)
    day_mask = work_utc.date == target_day
    if not bool(day_mask.any()):
        return review("ok", f"No {tf} bars on {target_day.isoformat()} (market closed or gap).")

    try:
        evaluated = _evaluate_blocks(spec, work, symbol, tf, registry)
    except Exception as e:
        return review("error", f"Evaluation error: {e}")

    signals, permitted_buy, permitted_sell = _signals_on_day(
        evaluated, work, work_utc, day_mask, INSTRUMENTS[symbol].digits
    )
    note = ""
    if evaluated.skipped_filters:
        note = f"Note: skipped {', '.join(evaluated.skipped_filters)}."
    elif not signals:
        note = "No signals triggered on this day."
    return review(
        "ok",
        note,
        signals=signals,
        permitted_buy=permitted_buy,
        permitted_sell=permitted_sell,
    )


def day_consensus(reviews: Sequence[DayStrategyReview], day: date) -> DayConsensus:
    """How many strategies were aligned long or short on the day, and whether they disagree."""
    aligned_buy = sum(1 for r in reviews if r.permitted_buy > 0)
    aligned_sell = sum(1 for r in reviews if r.permitted_sell > 0)
    conflict = aligned_buy > 0 and aligned_sell > 0
    if conflict:
        note = (
            f"Conflict: {aligned_buy} strategy(ies) signal BUY vs "
            f"{aligned_sell} strategy(ies) signal SELL (possible opposing hedge)."
        )
    elif aligned_buy > 0:
        note = f"{aligned_buy} strategy(ies) aligned BUY on {day.isoformat()}."
    elif aligned_sell > 0:
        note = f"{aligned_sell} strategy(ies) aligned SELL on {day.isoformat()}."
    else:
        note = f"No permitted signals across strategies on {day.isoformat()}."
    return DayConsensus(
        aligned_buy=aligned_buy, aligned_sell=aligned_sell, conflict=conflict, note=note
    )
