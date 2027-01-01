"""Per-trade performance statistics in R (pure): expectancy, drawdown, streaks, PSR, MinTRL."""

import math
from collections.abc import Sequence
from statistics import NormalDist, fmean, stdev

from desk.shared.domain.record import Record


class TradeStats(Record):
    trades: int
    expectancy_r: float | None
    win_rate: float | None
    avg_win_r: float | None
    avg_loss_r: float | None
    profit_factor: float | None
    longest_losing_streak: int
    max_drawdown_r: float
    psr: float | None
    min_trl: int | None


_MIN_TRADES_FOR_SHARPE = 3


def longest_losing_streak(rs: Sequence[float]) -> int:
    """The most losing trades (R < 0) in a row; a break-even or winning trade ends a streak."""
    longest = current = 0
    for r in rs:
        current = current + 1 if r < 0 else 0
        longest = max(longest, current)
    return longest


def max_drawdown_r(rs: Sequence[float]) -> float:
    """The largest fall, in R, of the cumulative-R curve from its running peak (start = 0)."""
    peak = cumulative = worst = 0.0
    for r in rs:
        cumulative += r
        peak = max(peak, cumulative)
        worst = max(worst, peak - cumulative)
    return worst


def _sharpe_moments(rs: Sequence[float]) -> tuple[float, float, float, int] | None:
    """(per-trade Sharpe ratio, skewness, raw kurtosis, n), or None when they are undefined."""
    n = len(rs)
    if n < _MIN_TRADES_FOR_SHARPE:
        return None
    mean = fmean(rs)
    sd = stdev(rs)
    if sd <= 0:
        return None
    m2 = sum((x - mean) ** 2 for x in rs) / n
    m3 = sum((x - mean) ** 3 for x in rs) / n
    m4 = sum((x - mean) ** 4 for x in rs) / n
    return mean / sd, m3 / m2**1.5, m4 / m2**2, n


def _variance_factor(sr: float, skew: float, kurt: float) -> float:
    return 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr * sr


def probabilistic_sharpe_ratio(rs: Sequence[float], benchmark: float = 0.0) -> float | None:
    """Bailey and Lopez de Prado's PSR on per-trade R: the probability the true Sharpe ratio
    exceeds `benchmark`, allowing for skew and kurtosis:
    PSR = Phi((SR - SR*) * sqrt(n - 1) / sqrt(1 - g3 * SR + (g4 - 1) / 4 * SR^2))."""
    moments = _sharpe_moments(rs)
    if moments is None:
        return None
    sr, skew, kurt, n = moments
    factor = _variance_factor(sr, skew, kurt)
    if factor <= 0:
        return None
    return NormalDist().cdf((sr - benchmark) * math.sqrt(n - 1) / math.sqrt(factor))


def min_track_record_length(
    rs: Sequence[float], benchmark: float = 0.0, confidence: float = 0.95
) -> int | None:
    """Trades needed for `confidence` that the true Sharpe ratio exceeds `benchmark`:
    MinTRL = 1 + (1 - g3 * SR + (g4 - 1) / 4 * SR^2) * (z / (SR - SR*))^2, rounded up.
    None when the observed Sharpe ratio is not above the benchmark."""
    moments = _sharpe_moments(rs)
    if moments is None:
        return None
    sr, skew, kurt, _ = moments
    if sr <= benchmark:
        return None
    factor = _variance_factor(sr, skew, kurt)
    if factor <= 0:
        return None
    z = NormalDist().inv_cdf(confidence)
    return math.ceil(1.0 + factor * (z / (sr - benchmark)) ** 2)


def trade_stats(rs: Sequence[float]) -> TradeStats:
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r < 0]
    gross_loss = -sum(losses)
    return TradeStats(
        trades=len(rs),
        expectancy_r=fmean(rs) if rs else None,
        win_rate=len(wins) / len(rs) if rs else None,
        avg_win_r=fmean(wins) if wins else None,
        avg_loss_r=fmean(losses) if losses else None,
        profit_factor=sum(wins) / gross_loss if gross_loss > 0 else None,
        longest_losing_streak=longest_losing_streak(rs),
        max_drawdown_r=max_drawdown_r(rs),
        psr=probabilistic_sharpe_ratio(rs),
        min_trl=min_track_record_length(rs),
    )
