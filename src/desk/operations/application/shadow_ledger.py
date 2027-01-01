"""Build and score the shadow ledger from the crypto journal and the bars.

Derived on every read: the journal's rejected rows that carry a proposed entry and stop become
signals (one per strategy, symbol, bar and reason), each scored with the triple barrier on the
bars that followed. An optional cache of resolved outcomes only saves work. Its key carries every
scoring input but not the bars, so only an outcome computed from fully closed bars with none
missing inside its window is cached (the caller supplies closed bars only; a window with a hole
is scored, warned about and left out of the cache)."""

import re
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Protocol

import pandas as pd
from pydantic import Field

from desk.market_data.domain.bar import Timeframe
from desk.market_data.domain.instrument import CRYPTO_INSTRUMENTS
from desk.operations.application.crypto_executor import CryptoDecisionEntry
from desk.operations.domain.crypto_autopilot import AutopilotDesk
from desk.operations.domain.shadow_ledger import (
    DEFAULT_SLIPPAGE_BPS,
    DEFAULT_TIME_LIMIT_BARS,
    ScoredShadow,
    ShadowBar,
    ShadowOutcome,
    ShadowSignal,
    reason_key,
    score_triple_barrier,
)
from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record


class StrategyShadowInfo(Record):
    """What scoring needs to know about a strategy: its bar size and its time limit."""

    timeframe: Timeframe
    time_stop_bars: int | None = Field(default=None, ge=1)

    @property
    def time_limit_bars(self) -> int:
        return self.time_stop_bars or DEFAULT_TIME_LIMIT_BARS


class ShadowCache(Protocol):
    def get(self, key: str) -> ShadowOutcome | None: ...

    def put(self, key: str, outcome: ShadowOutcome) -> None: ...


BarsFor = Callable[[str, Timeframe, datetime], pd.DataFrame]


_BAR_IN_CLIENT_ORDER_ID = re.compile(r"-(\d{8}T\d{4})-")


def _bar_time(client_order_id: str) -> datetime | None:
    """The signal bar's open time, from the runner's deterministic client order id."""
    found = _BAR_IN_CLIENT_ORDER_ID.search(client_order_id)
    if found is None:
        return None
    try:
        return datetime.strptime(found.group(1), "%Y%m%dT%H%M").replace(tzinfo=UTC)
    except ValueError:
        return None


def shadow_signals_from_journal(
    rows: Iterable[CryptoDecisionEntry], warnings: list[str]
) -> list[ShadowSignal]:
    """Signals the desk did not take: `rejected` rows with a usable entry and stop (the stop on
    the losing side) and a bar in their client order id. One per (strategy, symbol, bar, reason),
    the earliest journaled, so a re-run or a restart never counts a bar twice. A short on a spot
    pair is not a signal: spot is long-only, so it could never have been taken."""
    journal = list(rows)
    # A rejection the desk later took on the same bar (a re-run after the block cleared) was not
    # a missed signal.
    taken = {
        (e.strategy, e.symbol, e.client_order_id)
        for e in journal
        if e.outcome in ("filled", "dry_run")
    }
    found: dict[str, ShadowSignal] = {}
    unplaced = 0
    for entry in journal:
        if (
            entry.outcome != "rejected"
            or (entry.strategy, entry.symbol, entry.client_order_id) in taken
        ):
            continue
        inst = CRYPTO_INSTRUMENTS.get(entry.symbol)
        if (
            inst is None
            or entry.entry_price <= 0
            or entry.stop_loss <= 0
            or entry.side.sign * (entry.entry_price - entry.stop_loss) <= 0
            or (inst.market_kind == "crypto_spot" and entry.side is Side.SELL)
        ):
            continue
        bar_time = _bar_time(entry.client_order_id)
        if bar_time is None:
            unplaced += 1
            continue
        first = entry.reasons[0] if entry.reasons else None
        reason = reason_key(first)
        signal_id = f"{entry.strategy}|{entry.symbol}|{bar_time.isoformat()}|{reason}"
        signal = ShadowSignal(
            signal_id=signal_id,
            desk=_desk_of(entry, inst.market_kind == "crypto_spot"),
            strategy=entry.strategy,
            symbol=entry.symbol,
            side=entry.side,
            bar_time=bar_time,
            journaled_at=entry.time,
            reason=reason,
            reason_text=first or "",
            entry_price=entry.entry_price,
            stop_loss=entry.stop_loss,
            take_profit=entry.take_profit,
        )
        kept = found.get(signal_id)
        if kept is None or signal.journaled_at < kept.journaled_at:
            found[signal_id] = signal
    if unplaced:
        warnings.append(
            f"{unplaced} rejected journal row(s) had no bar time in their order id and were left "
            "out of the shadow ledger."
        )
    return sorted(found.values(), key=lambda s: (s.bar_time, s.signal_id))


def _desk_of(entry: CryptoDecisionEntry, spot_symbol: bool) -> AutopilotDesk:
    """The lane the row was written in: spot paper runs are the spot paper desk, and testnet or
    dry-run rows are the testnet desk, as the testnet ledger labels them, even on a spot pair.
    Rows from before the lane was recorded fall back to the symbol's market."""
    if entry.execution_mode == "spot_paper":
        return "spot_paper"
    if entry.execution_mode in ("testnet", "dry_run"):
        return "testnet"
    return "spot_paper" if spot_symbol else "testnet"


def _shadow_bars(
    frame: pd.DataFrame, side: Side, after: datetime, until: datetime
) -> list[ShadowBar]:
    """Bars with open time in (after, until], on the side the trade exits on (bid for a long,
    ask for a short)."""
    if frame.empty:
        return []
    prefix = "bid" if side is Side.BUY else "ask"
    index = pd.DatetimeIndex(frame.index)
    chosen = frame[(index > pd.Timestamp(after)) & (index <= pd.Timestamp(until))]
    times = pd.DatetimeIndex(chosen.index).to_pydatetime()
    highs = chosen[f"{prefix}_high"].tolist()
    lows = chosen[f"{prefix}_low"].tolist()
    closes = chosen[f"{prefix}_close"].tolist()
    return [
        ShadowBar(
            time=t,
            high=Decimal(str(h)),
            low=Decimal(str(lo)),
            close=Decimal(str(c)),
        )
        for t, h, lo, c in zip(times, highs, lows, closes, strict=True)
    ]


def score_shadow_signals(
    signals: Iterable[ShadowSignal],
    *,
    strategies: Mapping[str, StrategyShadowInfo],
    bars_for: BarsFor,
    fee_rate_for: Callable[[str], Decimal],
    min_reward_risk: Decimal,
    cache: ShadowCache | None,
    warnings: list[str],
    slippage_bps: Decimal = DEFAULT_SLIPPAGE_BPS,
) -> list[ScoredShadow]:
    """Score each signal with the triple barrier. A strategy the desk no longer has cannot be
    timed, so its signals stay pending with a warning."""
    scored: list[ScoredShadow] = []
    unknown: set[str] = set()
    holes = 0
    for signal in signals:
        info = strategies.get(signal.strategy)
        if info is None:
            unknown.add(signal.strategy)
            scored.append(ScoredShadow(signal=signal, outcome=ShadowOutcome(status="pending")))
            continue
        step = info.timeframe.duration
        limit = info.time_limit_bars
        round_trip = 2 * fee_rate_for(signal.symbol)
        key = "|".join(
            str(part)
            for part in (
                signal.signal_id,
                signal.side.value,
                signal.entry_price,
                signal.stop_loss,
                signal.take_profit,
                limit,
                step,
                min_reward_risk,
                round_trip,
                slippage_bps,
            )
        )
        outcome = cache.get(key) if cache is not None else None
        if outcome is None:
            deadline = signal.bar_time + step * limit
            frame = bars_for(signal.symbol, info.timeframe, signal.bar_time)
            bars = _shadow_bars(frame, signal.side, signal.bar_time, deadline + step)
            later_bars = not frame.empty and bool(
                (pd.DatetimeIndex(frame.index) > pd.Timestamp(deadline)).any()
            )
            outcome = score_triple_barrier(
                side=signal.side,
                entry=signal.entry_price,
                stop=signal.stop_loss,
                take_profit=signal.take_profit,
                min_reward_risk=min_reward_risk,
                signal_time=signal.bar_time,
                bar_step=step,
                time_limit_bars=limit,
                round_trip_fee_rate=round_trip,
                slippage_bps=slippage_bps,
                bars=bars,
            )
            has_hole = (
                later_bars
                if outcome.status == "pending"
                else outcome.bars_seen != _steps(outcome, signal.bar_time, step)
            )
            if has_hole:
                holes += 1
            elif cache is not None and outcome.status == "resolved":
                cache.put(key, outcome)
        scored.append(ScoredShadow(signal=signal, outcome=outcome))
    if holes:
        warnings.append(
            f"{holes} shadow signal(s) have bars missing inside their scoring window; their "
            "results are not cached and may change once the bars are fetched."
        )
    for name in sorted(unknown):
        warnings.append(
            f"Strategy {name!r} has no spec on disk, so its shadow signals cannot be timed and "
            "stay pending."
        )
    return scored


def _steps(outcome: ShadowOutcome, bar_time: datetime, step: timedelta) -> int:
    """How many bars lie between the signal bar and the exit bar, counting the exit bar."""
    assert outcome.exit_time is not None
    return int((outcome.exit_time - bar_time) / step)
