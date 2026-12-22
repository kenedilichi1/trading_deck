"""Counter-case ablation harness: measures each check in isolation before enabling it.

Every counter-case check starts disabled by default and must prove it improves net-of-cost
risk-adjusted results on the same bars before being switched on (CLAUDE.md rule 9).
"""

import math
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal

import pandas as pd

from desk.assessment.domain.config import AssessmentConfig
from desk.assessment.domain.context import AssessmentContext
from desk.assessment.domain.counter_case import COUNTER_CASE_CHECKS
from desk.assessment.domain.desk_head import assess
from desk.market_data.domain.instrument import Instrument, get_instrument
from desk.research.application.backtest import (
    DataNotAvailable,
    NoBars,
    backtest_config,
    check_risk,
)
from desk.research.domain.config import BacktestConfig
from desk.research.domain.engine import run_backtest
from desk.research.domain.result import Metrics
from desk.risk.domain.policy import RiskPolicy
from desk.shared.domain.primitives import Side
from desk.shared.domain.record import Record
from desk.strategies.domain.blocks.base import BlockDefinition, FloatArray
from desk.strategies.domain.blocks.registry import BLOCKS
from desk.strategies.domain.session import EntryIntent
from desk.strategies.domain.signal import Signal
from desk.strategies.domain.spec import StrategySpec, build_strategy, check_spec

ContextBuilder = Callable[[Signal, pd.DataFrame], AssessmentContext]

_EPS = 1e-9
_VALID_CHECKS = frozenset(COUNTER_CASE_CHECKS)


class AblationEntry(Record):
    """Before/after net-of-cost comparison for enabling a single counter-case check."""

    check_name: str
    baseline_return_pct: float
    with_check_return_pct: float
    baseline_profit_factor: float | None
    with_check_profit_factor: float | None
    baseline_max_drawdown_pct: float
    with_check_max_drawdown_pct: float
    baseline_trades: int
    with_check_trades: int
    signals_reduced: int
    signals_skipped: int
    improves: bool
    reason: str


class AblationReport(Record):
    """Full counter-case ablation report for one strategy on one symbol."""

    strategy: str
    symbol: str
    entries: tuple[AblationEntry, ...]
    recommended_checks: tuple[str, ...]


def _with_only_check(base_config: AssessmentConfig, check_name: str | None) -> AssessmentConfig:
    """Return a copy of `base_config` with all counter-case checks disabled except `check_name`."""
    updates: dict[str, object] = {}
    for name in COUNTER_CASE_CHECKS:
        check_cfg = getattr(base_config.counter_case, name)
        updates[name] = check_cfg.model_copy(update={"enabled": name == check_name})
    counter_case = base_config.counter_case.model_copy(update=updates)
    return base_config.model_copy(update={"counter_case": counter_case})


def _build_signal(
    spec: StrategySpec,
    symbol: str,
    instrument: Instrument,
    bars: pd.DataFrame,
    entry: EntryIntent,
) -> Signal | None:
    """Construct a point-in-time `Signal` at the close of `entry.signal_index`."""
    idx = entry.signal_index
    col = "ask_close" if entry.side is Side.BUY else "bid_close"
    ref_float = float(bars[col].iloc[idx])
    stop_float = entry.stop_for(ref_float)
    if not math.isfinite(ref_float) or not math.isfinite(stop_float):
        return None
    ref_dec = Decimal(repr(round(ref_float, 10))).quantize(instrument.tick)
    stop_dec = Decimal(repr(round(stop_float, 10))).quantize(instrument.tick)
    if ref_dec <= 0 or stop_dec <= 0 or entry.side.sign * (ref_dec - stop_dec) <= 0:
        return None
    return Signal(
        id=f"{spec.name}:{symbol}:{idx}",
        strategy=spec.name,
        strategy_version=spec.version,
        symbol=symbol,
        timeframe=spec.timeframe,
        side=entry.side,
        time=entry.signal_time + spec.timeframe.duration,
        reference_price=ref_dec,
        stop_price=stop_dec,
    )


def _fmt_pf(pf: float | None) -> str:
    return "n/a" if pf is None else f"{pf:.2f}"


def _evaluate_improvement(
    baseline: Metrics,
    with_check: Metrics,
    signals_reduced: int,
    signals_skipped: int,
) -> tuple[bool, str]:
    """Deterministic rule: enabling a check improves risk-adjusted outcome if it affected at
    least one signal AND either:
    - reduces max drawdown without hurting return, OR
    - improves return or profit factor without worsening max drawdown.
    """
    if signals_reduced + signals_skipped == 0:
        return False, "no signals reduced or skipped"

    return_improved = with_check.return_pct > baseline.return_pct + _EPS
    return_not_hurt = with_check.return_pct >= baseline.return_pct - _EPS
    dd_improved = with_check.max_drawdown_pct < baseline.max_drawdown_pct - _EPS
    dd_not_worsened = with_check.max_drawdown_pct <= baseline.max_drawdown_pct + _EPS

    pf_base = baseline.profit_factor
    pf_chk = with_check.profit_factor
    if pf_base is not None and pf_chk is not None:
        pf_improved = pf_chk > pf_base + _EPS
    elif pf_base is not None and pf_chk is None and with_check.trades > 0:
        pf_improved = with_check.return_pct > 0
    else:
        pf_improved = False

    improves = (dd_improved and return_not_hurt) or (
        (return_improved or pf_improved) and dd_not_worsened
    )
    summary = (
        f"return {baseline.return_pct:+.2f}% -> {with_check.return_pct:+.2f}%, "
        f"max DD {baseline.max_drawdown_pct:.2f}% -> {with_check.max_drawdown_pct:.2f}%, "
        f"PF {_fmt_pf(pf_base)} -> {_fmt_pf(pf_chk)} "
        f"({signals_skipped} skipped, {signals_reduced} reduced)"
    )
    if improves:
        return True, summary
    return False, f"did not improve risk-adjusted outcome: {summary}"


def run_counter_case_ablation(
    spec: StrategySpec,
    bars: pd.DataFrame,
    context_builder: ContextBuilder,
    base_config: AssessmentConfig,
    policy: RiskPolicy,
    *,
    symbol: str | None = None,
    registry: Mapping[str, BlockDefinition] = BLOCKS,
    config: BacktestConfig | None = None,
    checks: Sequence[str] = COUNTER_CASE_CHECKS,
    rate_differential: FloatArray | None = None,
) -> AblationReport:
    """Measure each counter-case check in isolation against an all-checks-disabled baseline.

    Strict no-lookahead: `context_builder` only ever receives `bars.iloc[: idx + 1]` up to
    and including the signal bar `idx`. All metrics are net of spread, slippage, and commission.
    """
    for name in checks:
        if name not in _VALID_CHECKS:
            raise ValueError(f"unknown counter-case check: {name!r}")

    if symbol is None:
        if not spec.pairs:
            raise ValueError("symbol must be provided when spec.pairs is empty")
        pair = spec.pairs[0]
    else:
        pair = symbol

    bt_config = config if config is not None else backtest_config(policy)
    check_risk(bt_config, policy)

    if bars.empty:
        raise NoBars(f"no {pair} {spec.timeframe} bars for ablation")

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

    baseline_cfg = _with_only_check(base_config, None)

    def _run_with_config(assess_cfg: AssessmentConfig) -> tuple[Metrics, int, int]:
        reduced = 0
        skipped = 0

        def _multiplier(entry: EntryIntent) -> Decimal:
            nonlocal reduced, skipped
            signal = _build_signal(spec, pair, instrument, bars, entry)
            if signal is None:
                return Decimal(1)
            seen_bars = bars.iloc[: entry.signal_index + 1]
            ctx = context_builder(signal, seen_bars)
            check_mult = assess(signal, ctx, assess_cfg).size_multiplier
            if assess_cfg is not baseline_cfg:
                base_mult = assess(signal, ctx, baseline_cfg).size_multiplier
                if check_mult == Decimal(0) and base_mult > Decimal(0):
                    skipped += 1
                elif Decimal(0) < check_mult < base_mult:
                    reduced += 1
            return check_mult

        result = run_backtest(
            strategy,
            bars,
            instrument,
            bt_config,
            policy=policy,
            rate_differential=rate_differential,
            entry_multiplier=_multiplier,
        )
        return result.metrics, reduced, skipped

    baseline_metrics, _, _ = _run_with_config(baseline_cfg)

    entries: list[AblationEntry] = []
    for check_name in checks:
        check_cfg = _with_only_check(base_config, check_name)
        check_metrics, signals_reduced, signals_skipped = _run_with_config(check_cfg)
        improves, reason = _evaluate_improvement(
            baseline_metrics, check_metrics, signals_reduced, signals_skipped
        )
        entries.append(
            AblationEntry(
                check_name=check_name,
                baseline_return_pct=baseline_metrics.return_pct,
                with_check_return_pct=check_metrics.return_pct,
                baseline_profit_factor=baseline_metrics.profit_factor,
                with_check_profit_factor=check_metrics.profit_factor,
                baseline_max_drawdown_pct=baseline_metrics.max_drawdown_pct,
                with_check_max_drawdown_pct=check_metrics.max_drawdown_pct,
                baseline_trades=baseline_metrics.trades,
                with_check_trades=check_metrics.trades,
                signals_reduced=signals_reduced,
                signals_skipped=signals_skipped,
                improves=improves,
                reason=reason,
            )
        )

    recommended = tuple(e.check_name for e in entries if e.improves)
    return AblationReport(
        strategy=spec.name,
        symbol=pair,
        entries=tuple(entries),
        recommended_checks=recommended,
    )


def format_ablation_markdown(report: AblationReport) -> str:
    """Render an `AblationReport` as a clean, human-readable Markdown table."""
    lines = [
        f"# Counter-case ablation: {report.strategy} ({report.symbol})",
        "",
        (
            "| Check | Return (%) | Max DD (%) | Profit Factor | Trades"
            " | Reduced | Skipped | Improves | Reason |"
        ),
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for e in report.entries:
        ret = f"{e.baseline_return_pct:+.2f} -> {e.with_check_return_pct:+.2f}"
        dd = f"{e.baseline_max_drawdown_pct:.2f} -> {e.with_check_max_drawdown_pct:.2f}"
        pf = f"{_fmt_pf(e.baseline_profit_factor)} -> {_fmt_pf(e.with_check_profit_factor)}"
        trades = f"{e.baseline_trades} -> {e.with_check_trades}"
        verdict = "yes" if e.improves else "no"
        lines.append(
            f"| {e.check_name} | {ret} | {dd} | {pf} | {trades} | "
            f"{e.signals_reduced} | {e.signals_skipped} | {verdict} | {e.reason} |"
        )
    rec = ", ".join(report.recommended_checks) if report.recommended_checks else "none"
    lines.extend(["", f"**Recommended checks:** {rec}"])
    return "\n".join(lines)
