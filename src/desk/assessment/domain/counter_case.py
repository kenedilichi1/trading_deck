"""Pure counter-case engine: 10 separate, named, testable devil's-advocate checks."""

from desk.assessment.domain.assessment import Reason
from desk.assessment.domain.config import (
    CorrelatedExposureConfig,
    CounterCaseConfig,
    FundamentalsAgainstConfig,
    HistoricalBaseRateConfig,
    NewsDueConfig,
    OverextendedConfig,
    PoorLiquidityConfig,
    StrategyGoneColdConfig,
    TooCloseToLevelConfig,
    TrendAgainstConfig,
    WrongRegimeConfig,
)
from desk.assessment.domain.context import AssessmentContext
from desk.shared.domain.record import Record
from desk.strategies.domain.signal import Signal

COUNTER_CASE_CHECKS: tuple[str, ...] = (
    "trend_against",
    "too_close_to_level",
    "overextended",
    "wrong_regime",
    "news_due",
    "fundamentals_against",
    "correlated_exposure",
    "poor_liquidity",
    "strategy_gone_cold",
    "historical_base_rate",
)


class CounterCaseFinding(Record):
    """Result of one triggered counter-case check (either a hard veto or soft penalty)."""

    check: str
    reason: Reason
    is_veto: bool


def _finding(check: str, penalty: float, veto: bool, text: str) -> CounterCaseFinding:
    return CounterCaseFinding(
        check=check,
        reason=Reason(source=f"counter.{check}", score=-penalty, text=text),
        is_veto=veto,
    )


def check_trend_against(
    signal: Signal,
    ctx: AssessmentContext,
    cfg: TrendAgainstConfig,
) -> CounterCaseFinding | None:
    """1. Higher-timeframe trend opposes the signal direction."""
    if ctx.htf_trend_direction is None:
        return None
    if ctx.htf_trend_direction == -signal.side.sign:
        trend_word = "up" if ctx.htf_trend_direction > 0 else "down"
        return _finding(
            "trend_against",
            cfg.penalty,
            cfg.veto,
            f"Higher-timeframe trend is {trend_word}, opposing {signal.side.value} {signal.symbol}",
        )
    return None


def check_too_close_to_level(
    signal: Signal,
    ctx: AssessmentContext,
    cfg: TooCloseToLevelConfig,
) -> CounterCaseFinding | None:
    """2. Entry is too close to a blocking swing high/low or round level in the signal path."""
    if ctx.atr is None or ctx.nearest_level_distance is None:
        return None
    atr_ratio = ctx.nearest_level_distance / ctx.atr
    if atr_ratio < cfg.min_atr_multiple:
        return _finding(
            "too_close_to_level",
            cfg.penalty,
            cfg.veto,
            f"Nearest blocking level is {atr_ratio:.2f}x ATR away "
            f"(< {cfg.min_atr_multiple:.2f}x) for {signal.side.value} {signal.symbol}",
        )
    return None


def check_overextended(
    signal: Signal,
    ctx: AssessmentContext,
    cfg: OverextendedConfig,
) -> CounterCaseFinding | None:
    """3. Price is stretched too far from its moving average in the signal direction."""
    if ctx.atr is None or ctx.ma_distance is None:
        return None
    atr_ratio = (signal.side.sign * ctx.ma_distance) / ctx.atr
    if atr_ratio > cfg.max_atr_multiple:
        return _finding(
            "overextended",
            cfg.penalty,
            cfg.veto,
            f"Price is {atr_ratio:.2f}x ATR from moving average "
            f"(> {cfg.max_atr_multiple:.2f}x) for {signal.side.value} {signal.symbol}",
        )
    return None


def check_wrong_regime(
    signal: Signal,
    ctx: AssessmentContext,
    cfg: WrongRegimeConfig,
) -> CounterCaseFinding | None:
    """4. Strategy style mismatches current ADX volatility/trend regime."""
    if ctx.adx is None:
        return None
    if ctx.strategy_style == "trend" and ctx.adx < cfg.trend_min_adx:
        return _finding(
            "wrong_regime",
            cfg.penalty,
            cfg.veto,
            f"Trend strategy {signal.strategy} firing in choppy regime "
            f"(ADX {ctx.adx:.1f} < {cfg.trend_min_adx:.1f})",
        )
    if ctx.strategy_style == "mean_reversion" and ctx.adx > cfg.mean_reversion_max_adx:
        return _finding(
            "wrong_regime",
            cfg.penalty,
            cfg.veto,
            f"Mean-reversion strategy {signal.strategy} firing in strong trend "
            f"(ADX {ctx.adx:.1f} > {cfg.mean_reversion_max_adx:.1f})",
        )
    return None


def check_news_due(
    signal: Signal,
    ctx: AssessmentContext,
    cfg: NewsDueConfig,
) -> CounterCaseFinding | None:
    """5. Medium/high-impact economic release approaching within caution window."""
    if ctx.minutes_to_next_news is None:
        return None
    if ctx.minutes_to_next_news <= cfg.caution_minutes:
        return _finding(
            "news_due",
            cfg.penalty,
            cfg.veto,
            f"Scheduled release for {signal.symbol} in {ctx.minutes_to_next_news:.0f}m "
            f"(<= {cfg.caution_minutes:.0f}m caution window)",
        )
    return None


def check_fundamentals_against(
    signal: Signal,
    ctx: AssessmentContext,
    cfg: FundamentalsAgainstConfig,
) -> CounterCaseFinding | None:
    """6. Macro rate differential + news tone bias strongly opposes signal direction."""
    if ctx.snapshot is None:
        return None
    macro_bias = 0.6 * ctx.snapshot.rate_score + 0.4 * ctx.snapshot.news_score
    aligned = signal.side.sign * macro_bias
    if aligned <= -cfg.opposing_threshold:
        return _finding(
            "fundamentals_against",
            cfg.penalty,
            cfg.veto,
            f"Macro bias ({macro_bias:+.2f}: rate {ctx.snapshot.rate_score:+.2f}, "
            f"news {ctx.snapshot.news_score:+.2f}) opposes {signal.side.value} {signal.symbol}",
        )
    return None


def check_correlated_exposure(
    signal: Signal,
    ctx: AssessmentContext,
    cfg: CorrelatedExposureConfig,
) -> CounterCaseFinding | None:
    """7. Open positions already carry same-direction exposure on base or quote currency."""
    if not ctx.open_positions or len(signal.symbol) != 6:
        return None
    sig_base = signal.symbol[:3].upper()
    sig_quote = signal.symbol[3:].upper()
    sig_sign = signal.side.sign
    wanted = {sig_base: sig_sign, sig_quote: -sig_sign}

    overlapping: list[str] = []
    for pos in ctx.open_positions:
        if len(pos.symbol) != 6:
            continue
        pos_base = pos.symbol[:3].upper()
        pos_quote = pos.symbol[3:].upper()
        pos_exposures = {pos_base: pos.side.sign, pos_quote: -pos.side.sign}
        shared = [ccy for ccy, direction in wanted.items() if pos_exposures.get(ccy) == direction]
        if shared:
            overlapping.append(f"{pos.symbol}({','.join(shared)})")

    if len(overlapping) >= cfg.max_same_direction_currency_positions:
        return _finding(
            "correlated_exposure",
            cfg.penalty,
            cfg.veto,
            f"Same-direction currency exposure already open in {', '.join(overlapping)}",
        )
    return None


def check_poor_liquidity(
    signal: Signal,
    ctx: AssessmentContext,
    cfg: PoorLiquidityConfig,
) -> CounterCaseFinding | None:
    """8. Wide spread or thin-liquidity UTC session hour (rollover / early Asia)."""
    del signal
    reasons: list[str] = []
    if ctx.spread_multiple is not None and ctx.spread_multiple >= cfg.max_spread_multiple:
        reasons.append(
            f"spread {ctx.spread_multiple:.2f}x median (>= {cfg.max_spread_multiple:.2f}x)"
        )
    if ctx.now.hour in cfg.thin_hours_utc:
        reasons.append(f"thin-liquidity hour {ctx.now.hour:02d}:00 UTC")
    if reasons:
        return _finding(
            "poor_liquidity",
            cfg.penalty,
            cfg.veto,
            f"Poor liquidity conditions: {'; '.join(reasons)}",
        )
    return None


def check_strategy_gone_cold(
    signal: Signal,
    ctx: AssessmentContext,
    cfg: StrategyGoneColdConfig,
) -> CounterCaseFinding | None:
    """9. Strategy's recent rolling win rate or expectancy has dropped below threshold."""
    if ctx.recent_trade_count < cfg.min_trades:
        return None
    if ctx.recent_win_rate is not None and ctx.recent_win_rate < cfg.min_win_rate:
        return _finding(
            "strategy_gone_cold",
            cfg.penalty,
            cfg.veto,
            f"Strategy {signal.strategy} rolling win rate {ctx.recent_win_rate:.0%} "
            f"over {ctx.recent_trade_count} trades (< {cfg.min_win_rate:.0%})",
        )
    if ctx.recent_expectancy_r is not None and ctx.recent_expectancy_r < cfg.min_expectancy_r:
        return _finding(
            "strategy_gone_cold",
            cfg.penalty,
            cfg.veto,
            f"Strategy {signal.strategy} rolling expectancy {ctx.recent_expectancy_r:+.2f}R "
            f"over {ctx.recent_trade_count} trades (< {cfg.min_expectancy_r:+.2f}R)",
        )
    return None


def check_historical_base_rate(
    signal: Signal,
    ctx: AssessmentContext,
    cfg: HistoricalBaseRateConfig,
) -> CounterCaseFinding | None:
    """10. Weak historical expectancy for this strategy on this UTC hour/session bucket."""
    if ctx.hour_sample_count < cfg.min_samples or ctx.hour_base_rate_expectancy_r is None:
        return None
    if ctx.hour_base_rate_expectancy_r < cfg.min_expectancy_r:
        return _finding(
            "historical_base_rate",
            cfg.penalty,
            cfg.veto,
            f"Strategy {signal.strategy} historical expectancy at {ctx.now.hour:02d}:00 UTC "
            f"is {ctx.hour_base_rate_expectancy_r:+.2f}R across {ctx.hour_sample_count} samples "
            f"(< {cfg.min_expectancy_r:+.2f}R)",
        )
    return None


def evaluate_counter_cases(
    signal: Signal,
    ctx: AssessmentContext,
    config: CounterCaseConfig,
) -> tuple[tuple[Reason, ...], tuple[Reason, ...]]:
    """Run all enabled counter-case checks and return `(bear_case, vetoes)`."""
    findings: list[CounterCaseFinding | None] = []
    if config.trend_against.enabled:
        findings.append(check_trend_against(signal, ctx, config.trend_against))
    if config.too_close_to_level.enabled:
        findings.append(check_too_close_to_level(signal, ctx, config.too_close_to_level))
    if config.overextended.enabled:
        findings.append(check_overextended(signal, ctx, config.overextended))
    if config.wrong_regime.enabled:
        findings.append(check_wrong_regime(signal, ctx, config.wrong_regime))
    if config.news_due.enabled:
        findings.append(check_news_due(signal, ctx, config.news_due))
    if config.fundamentals_against.enabled:
        findings.append(check_fundamentals_against(signal, ctx, config.fundamentals_against))
    if config.correlated_exposure.enabled:
        findings.append(check_correlated_exposure(signal, ctx, config.correlated_exposure))
    if config.poor_liquidity.enabled:
        findings.append(check_poor_liquidity(signal, ctx, config.poor_liquidity))
    if config.strategy_gone_cold.enabled:
        findings.append(check_strategy_gone_cold(signal, ctx, config.strategy_gone_cold))
    if config.historical_base_rate.enabled:
        findings.append(check_historical_base_rate(signal, ctx, config.historical_base_rate))

    bear_case: list[Reason] = []
    vetoes: list[Reason] = []
    for finding in findings:
        if finding is None:
            continue
        if finding.is_veto:
            vetoes.append(finding.reason)
        else:
            bear_case.append(finding.reason)
    return tuple(bear_case), tuple(vetoes)
