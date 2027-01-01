import math

import pytest

from desk.operations.domain.performance_stats import (
    longest_losing_streak,
    max_drawdown_r,
    min_track_record_length,
    probabilistic_sharpe_ratio,
    trade_stats,
)

# Hand-checked sample: mean 0.6875, sample sd 1.46232, SR 0.47014, skew 0.19059, kurtosis 1.79301.
SAMPLE = [1.0, -1.0, 2.0, -0.5, 1.5, -1.0, 0.5, 3.0]


def test_longest_losing_streak_counts_consecutive_losses() -> None:
    assert longest_losing_streak([1, -1, -2, -0.5, 1, -1]) == 3
    assert longest_losing_streak([1, 2]) == 0
    assert longest_losing_streak([]) == 0


def test_a_break_even_trade_ends_a_streak() -> None:
    assert longest_losing_streak([-1, -1, 0, -1]) == 2


def test_max_drawdown_is_peak_to_trough_of_cumulative_r_from_zero() -> None:
    # cumulative: 1, 0, -1, 1 -> peak 1 (or the starting 0), trough -1: drawdown 2
    assert max_drawdown_r([1, -1, -1, 2]) == pytest.approx(2.0)
    assert max_drawdown_r([-1, -1]) == pytest.approx(2.0)  # the start at 0 is the peak
    assert max_drawdown_r([1, 1]) == 0.0
    assert max_drawdown_r([]) == 0.0


def test_psr_matches_bailey_lopez_de_prado_on_a_known_sample() -> None:
    assert probabilistic_sharpe_ratio(SAMPLE) == pytest.approx(0.898556, abs=1e-5)


def test_min_trl_matches_the_formula_on_a_known_sample() -> None:
    # 1 + (1 - g3*SR + (g4-1)/4*SR^2) * (z95 / SR)^2 = 12.68 -> rounded up to 13 trades
    assert min_track_record_length(SAMPLE) == 13


def test_psr_is_one_half_when_the_mean_equals_the_benchmark() -> None:
    sample = [1.0, -1.0, 2.0, -2.0]
    assert probabilistic_sharpe_ratio(sample) == pytest.approx(0.5, abs=1e-9)


def test_psr_and_min_trl_need_three_trades_and_some_variance() -> None:
    assert probabilistic_sharpe_ratio([1.0, 2.0]) is None
    assert probabilistic_sharpe_ratio([1.0, 1.0, 1.0]) is None
    assert min_track_record_length([1.0, 2.0]) is None


def test_min_trl_is_none_when_expectancy_is_not_positive() -> None:
    assert min_track_record_length([-1.0, 2.0, -2.0, 0.5]) is None


def test_trade_stats_summarises_a_sample() -> None:
    stats = trade_stats(SAMPLE)
    assert stats.trades == 8
    assert stats.expectancy_r == pytest.approx(0.6875)
    assert stats.win_rate == pytest.approx(5 / 8)
    assert stats.avg_win_r == pytest.approx(8.0 / 5)
    assert stats.avg_loss_r == pytest.approx(-2.5 / 3)
    assert stats.profit_factor == pytest.approx(8.0 / 2.5)
    assert stats.longest_losing_streak == 1
    assert stats.max_drawdown_r == pytest.approx(1.0)
    assert stats.psr == pytest.approx(0.898556, abs=1e-5)
    assert stats.min_trl == 13


def test_trade_stats_of_nothing_is_empty_not_an_error() -> None:
    stats = trade_stats([])
    assert stats.trades == 0
    assert stats.expectancy_r is None
    assert stats.win_rate is None
    assert stats.profit_factor is None
    assert stats.psr is None


def test_profit_factor_is_none_without_losses() -> None:
    assert trade_stats([1.0, 2.0]).profit_factor is None
    assert math.isclose(trade_stats([1.0, -1.0]).profit_factor or 0.0, 1.0)
