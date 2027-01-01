"""Bar-by-bar consistency checks on a strategy and stored bars: look-ahead and warm-up.

Both run the strategy's own blocks through StrategySession (the one decision path the backtest
and the live desk share), so they test what actually trades.

Look-ahead check (as in Freqtrade's lookahead-analysis): run over the full history, then, for
a sample of bars t after the warm-up, run again on the history cut at t. Everything the
session decides at bar t must be identical: the permitted long and short signals, the initial
stop and what each exit says about an open position. A difference means the block used bars
after t. The sample is evenly spaced bars plus bars where the full run signals, because a
leak usually shows only where a signal fires.

Warm-up (recursive) check (as in Freqtrade's recursive-analysis): compare the signals at the
same bars computed with everything loaded against signals computed from only the last 1, 2
and 4 warm-up lengths of history. Recursive indicators (EMA, Wilder smoothing) remember their
seed; if the signal depends on how much history is loaded, the declared warm-up is too short
and a live desk, which loads a window, would trade differently from the backtest.

Thresholds: the look-ahead check fails on any difference. The warm-up check warns when any
sampled bar differs and fails when WARMUP_FAIL_RATE (10%) or more of the sampled bars differ
at any history length: a few boundary bars can flip on a float rounding or a day edge, but a
tenth of all signals changing means the strategy is not the same strategy live.

Only the most recent MAX_BARS bars are used, so a long history costs a bounded time. The
once-per-day rule is session state, not a signal, and is not compared.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

import numpy as np
import pandas as pd

from desk.shared.domain.primitives import Side
from desk.strategies.domain.blocks.base import (
    ExitInstruction,
    FloatArray,
    MarketContext,
    TradeState,
)
from desk.strategies.domain.session import PreparedBars, StrategySession

LOOKAHEAD_SAMPLES: Final = 50
WARMUP_SAMPLES: Final = 50
WARMUP_MULTIPLES: Final = (1, 2, 4)
WARMUP_FAIL_RATE: Final = 0.10
MAX_BARS: Final = 6000
MAX_DETAILS: Final = 5
_STOP_DISTANCE: Final = 0.005  # of price: the synthetic open trade the exits are probed with

Status = Literal["pass", "warn", "fail", "skipped"]


@dataclass(frozen=True)
class ConsistencyCheck:
    name: Literal["lookahead", "warmup"]
    status: Status
    summary: str  # plain words
    details: tuple[str, ...] = ()  # the bars and blocks behind a warn or fail, capped


def run_consistency_checks(
    session: StrategySession,
    bars: pd.DataFrame,
    *,
    rate_differential: FloatArray | None = None,
) -> tuple[ConsistencyCheck, ...]:
    return (
        check_lookahead(session, bars, rate_differential=rate_differential),
        check_warmup(session, bars, rate_differential=rate_differential),
    )


def check_lookahead(
    session: StrategySession,
    bars: pd.DataFrame,
    *,
    samples: int = LOOKAHEAD_SAMPLES,
    rate_differential: FloatArray | None = None,
) -> ConsistencyCheck:
    bars, rates = _recent(bars, rate_differential)
    warmup = session.warmup_bars
    if len(bars) < warmup + 2:
        return _skipped("lookahead", len(bars), warmup)
    full = session.prepare(bars, rates)
    times = _sample(len(bars), warmup, samples, full)
    problems: list[str] = []
    for t in times:
        cut_bars, cut_rates = bars.iloc[: t + 1], None if rates is None else rates[: t + 1]
        cut = session.prepare(cut_bars, cut_rates)
        problems.extend(_differences(session, bars, rates, full, cut, t))
    if not problems:
        return ConsistencyCheck(
            "lookahead",
            "pass",
            f"Same decision at all {len(times)} sampled bars when the later bars were hidden.",
        )
    bad = len({p.split(":")[0] for p in problems})
    return ConsistencyCheck(
        "lookahead",
        "fail",
        f"Uses future data: {bad} of {len(times)} sampled bars gave a different decision"
        " when the bars after them were hidden.",
        tuple(problems[:MAX_DETAILS]),
    )


def check_warmup(
    session: StrategySession,
    bars: pd.DataFrame,
    *,
    samples: int = WARMUP_SAMPLES,
    multiples: Sequence[int] = WARMUP_MULTIPLES,
    rate_differential: FloatArray | None = None,
) -> ConsistencyCheck:
    bars, rates = _recent(bars, rate_differential)
    warmup = session.warmup_bars
    if len(bars) < warmup + 2:
        return _skipped("warmup", len(bars), warmup)
    full = session.prepare(bars, rates)
    times = _sample(len(bars), warmup, samples, full)
    index = pd.DatetimeIndex(bars.index)
    lines: list[str] = []
    worst = 0.0
    any_differ = False
    for k in multiples:
        checked = differ = 0
        first: datetime | None = None
        for t in times:
            start = t - k * warmup
            if start < 0:
                continue
            window = session.prepare(
                bars.iloc[start : t + 1], None if rates is None else rates[start : t + 1]
            )
            checked += 1
            if bool(window.long[-1]) != bool(full.long[t]) or bool(window.short[-1]) != bool(
                full.short[t]
            ):
                differ += 1
                first = first or index[t].to_pydatetime()
        if checked and differ:
            any_differ = True
            worst = max(worst, differ / checked)
            lines.append(
                f"x{k} warm-up ({k * warmup} bars of history): {differ} of {checked} sampled"
                f" bars get a different signal than with the full history"
                f" (first at {first:%Y-%m-%d %H:%M} UTC)"
            )
    if not any_differ:
        return ConsistencyCheck(
            "warmup",
            "pass",
            f"Signals are the same from {', '.join(f'x{k}' for k in multiples)} the warm-up"
            f" ({warmup} bars) of history as from the full history.",
        )
    stem = "Signals depend on how much history is loaded"
    if worst >= WARMUP_FAIL_RATE:
        return ConsistencyCheck(
            "warmup",
            "fail",
            f"{stem}; warm-up is understated: up to {worst:.0%} of sampled bars change with a"
            f" {warmup}-bar warm-up.",
            tuple(lines),
        )
    return ConsistencyCheck(
        "warmup",
        "warn",
        f"{stem} (a few bars, at most {worst:.0%} of those sampled); the {warmup}-bar warm-up"
        " may be slightly short.",
        tuple(lines),
    )


# --- shared ---------------------------------------------------------------------------------


def _skipped(name: Literal["lookahead", "warmup"], have: int, warmup: int) -> ConsistencyCheck:
    return ConsistencyCheck(
        name,
        "skipped",
        f"Not enough stored history to test: {have} bars, the warm-up alone is {warmup}.",
    )


def _recent(bars: pd.DataFrame, rates: FloatArray | None) -> tuple[pd.DataFrame, FloatArray | None]:
    if len(bars) <= MAX_BARS:
        return bars, rates
    return bars.iloc[-MAX_BARS:], None if rates is None else rates[-MAX_BARS:]


def _sample(n: int, first: int, count: int, full: PreparedBars) -> list[int]:
    """Evenly spaced bars in [first, n) plus bars where the full run signals (up to half as
    many again), sorted and distinct."""
    even = np.linspace(first, n - 1, min(count, n - first)).astype(int)
    fired = np.flatnonzero(full.long | full.short)
    fired = fired[fired >= first]
    if len(fired) > count // 2:
        fired = fired[np.linspace(0, len(fired) - 1, count // 2).astype(int)]
    return sorted({int(t) for t in even} | {int(t) for t in fired})


def _differences(
    session: StrategySession,
    bars: pd.DataFrame,
    rates: FloatArray | None,
    full: PreparedBars,
    cut: PreparedBars,
    t: int,
) -> list[str]:
    when = f"{pd.DatetimeIndex(bars.index)[t]:%Y-%m-%d %H:%M} UTC"
    out: list[str] = []
    for side, a, b in (("long", full.long[t], cut.long[t]), ("short", full.short[t], cut.short[t])):
        if bool(a) != bool(b):
            where = _differing_block(session, bars, rates, t, side)
            out.append(
                f"{when}: {side} signal is {bool(a)} with the full history but {bool(b)} when"
                f" history stops at this bar ({where})"
            )
    price = float(bars["bid_close"].iloc[t])
    for side in (Side.BUY, Side.SELL):
        a_stop = float(full.stop_rule.initial_stop(t, side, price))
        b_stop = float(cut.stop_rule.initial_stop(t, side, price))
        if not np.isclose(a_stop, b_stop, rtol=1e-9, atol=1e-12, equal_nan=True):
            out.append(
                f"{when}: initial stop for a {side.name.lower()} is {a_stop:.6f} with the full"
                f" history but {b_stop:.6f} when history stops at this bar"
                f" (stop block '{session.strategy.spec.stop.block}')"
            )
        trade = _probe_trade(side, price, t)
        names = session.strategy.exit_names
        for name, full_exit, cut_exit in zip(names, full.exits, cut.exits, strict=True):
            if not _same_instruction(full_exit.on_close(t, trade), cut_exit.on_close(t, trade)):
                out.append(
                    f"{when}: exit '{name}' decides differently for an open"
                    f" {side.name.lower()} when history stops at this bar"
                )
    return out


def _probe_trade(side: Side, price: float, t: int) -> TradeState:
    stop = price - side.sign * _STOP_DISTANCE * price
    return TradeState(
        side=side,
        signal_index=max(t - 2, 0),
        entry_index=max(t - 1, 0),
        entry_price=price,
        initial_stop=stop,
        stop=stop,
        target=None,
        best_price=price,
    )


def _same_instruction(a: ExitInstruction, b: ExitInstruction) -> bool:
    return a.close == b.close and _same(a.stop, b.stop) and _same(a.target, b.target)


def _same(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return bool(np.isclose(a, b, rtol=1e-9, atol=1e-12, equal_nan=True))


def _differing_block(
    session: StrategySession,
    bars: pd.DataFrame,
    rates: FloatArray | None,
    t: int,
    side: str,
) -> str:
    """Name the entry trigger or filter whose own output at bar t changes when the later
    bars are hidden."""
    strategy = session.strategy
    spec = strategy.spec

    def outputs(frame: pd.DataFrame, rd: FloatArray | None) -> list[tuple[str, bool]]:
        ctx = MarketContext(
            bars=frame,
            instrument=session.instrument,
            timeframe=session.timeframe,
            rate_differential=rd,
        )
        entries = strategy.entry.entries(ctx)
        first = entries.long if side == "long" else entries.short
        found = [(f"entry block '{spec.entry.block}'", bool(first[t]))]
        for f, ref in zip(strategy.filters, spec.filters, strict=True):
            permission = f.permits(ctx)
            value = permission.long if side == "long" else permission.short
            found.append((f"filter '{ref.block}'", bool(value[t])))
        return found

    full = outputs(bars, rates)
    cut = outputs(bars.iloc[: t + 1], None if rates is None else rates[: t + 1])
    for (name, a), (_, b) in zip(full, cut, strict=True):
        if a != b:
            return f"first differing block: {name}"
    return "the combination of blocks"
