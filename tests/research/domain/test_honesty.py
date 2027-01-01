"""Deflated Sharpe Ratio and Probability of Backtest Overfitting (pure functions).

Sources:
- DSR: Bailey & Lopez de Prado, "The Deflated Sharpe Ratio: Correcting for Selection Bias,
  Backtest Overfitting and Non-Normality" (2014), SSRN 2460551.
- PBO: Bailey, Borwein, Lopez de Prado & Zhu, "The Probability of Backtest Overfitting"
  (2015), SSRN 2326253 (combinatorially symmetric cross-validation, CSCV).
"""

import math

import numpy as np
import pytest

from desk.research.domain.honesty import (
    EULER_MASCHERONI,
    deflated_sharpe_ratio,
    expected_max_sharpe,
    probabilistic_sharpe_ratio,
    probability_of_backtest_overfitting,
)

# --- the hand-worked example ----------------------------------------------------------------
# Inputs at the scale of the paper's illustration: 5 years of daily returns (T = 1250), an
# annualised Sharpe of 2.5 (250 days a year), skew -3, kurtosis 10 (raw, normal = 3), N = 100
# trials whose annualised Sharpe variance is 0.5.
#   per-day SR          = 2.5 / sqrt(250)            = 0.158113883
#   per-day variance    = 0.5 / 250                  = 0.002
#   z1 = Phi^-1(1 - 1/100)                           = 2.326347874   (standard normal table)
#   z2 = Phi^-1(1 - 1/(100 e))                       = 2.680210445
#   SR0 = sqrt(0.002) * ((1 - 0.5772156649) * z1 + 0.5772156649 * z2) = 0.113172002
#   denominator = sqrt(1 - (-3)(0.158113883) + (10 - 1)/4 * 0.158113883^2) = 1.237170825
#   z = (0.158113883 - 0.113172002) * sqrt(1249) / 1.237170825                 = 1.283816037
#   DSR = Phi(1.283816037)                                                    = 0.90039683
SR = 2.5 / math.sqrt(250)
VARIANCE = 0.5 / 250


def test_expected_max_sharpe_matches_the_hand_worked_value() -> None:
    assert expected_max_sharpe(100, VARIANCE) == pytest.approx(0.113172002, abs=1e-8)
    assert pytest.approx(0.5772156649015329, abs=1e-15) == EULER_MASCHERONI


def test_deflated_sharpe_matches_the_hand_worked_value() -> None:
    dsr = deflated_sharpe_ratio(
        sharpe=SR, n_obs=1250, skew=-3.0, kurtosis=10.0, n_trials=100, sharpe_variance=VARIANCE
    )
    assert dsr == pytest.approx(0.90039683, abs=1e-6)


def test_one_trial_reduces_to_the_probabilistic_sharpe_against_zero() -> None:
    # PSR(0) = Phi((SR - 0) sqrt(T-1) / denominator) = Phi(z) with SR = 0.158113883:
    # z = 0.158113883 * sqrt(1249) / 1.237170825 = 4.5166..., Phi(z) = 0.99999686
    psr = probabilistic_sharpe_ratio(SR, 1250, -3.0, 10.0, benchmark=0.0)
    assert psr == pytest.approx(0.99999686, abs=1e-7)
    dsr = deflated_sharpe_ratio(
        sharpe=SR, n_obs=1250, skew=-3.0, kurtosis=10.0, n_trials=1, sharpe_variance=0.3
    )
    assert dsr == pytest.approx(psr, abs=1e-12)


def test_zero_variance_across_trials_means_no_deflation() -> None:
    assert expected_max_sharpe(50, 0.0) == 0.0
    plain = probabilistic_sharpe_ratio(SR, 1250, -3.0, 10.0, benchmark=0.0)
    dsr = deflated_sharpe_ratio(SR, 1250, -3.0, 10.0, n_trials=50, sharpe_variance=0.0)
    assert dsr == pytest.approx(plain, abs=1e-12)


def test_more_trials_deflate_more() -> None:
    values = [
        deflated_sharpe_ratio(0.08, 500, 0.0, 3.0, n_trials=n, sharpe_variance=0.001)
        for n in (1, 5, 50, 500)
    ]
    assert values == sorted(values, reverse=True)
    assert values[0] > values[-1]


def test_a_sharpe_of_zero_with_one_trial_is_a_coin_flip() -> None:
    assert deflated_sharpe_ratio(0.0, 300, 0.0, 3.0, 1, 0.0) == pytest.approx(0.5)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"n_obs": 1},
        {"n_trials": 0},
        {"sharpe_variance": -0.1},
        {"kurtosis": math.nan},
    ],
)
def test_bad_inputs_are_refused(kwargs: dict[str, float]) -> None:
    base = {
        "sharpe": 0.1,
        "n_obs": 100,
        "skew": 0.0,
        "kurtosis": 3.0,
        "n_trials": 3,
        "sharpe_variance": 0.01,
    }
    with pytest.raises(ValueError):
        deflated_sharpe_ratio(**{**base, **kwargs})  # type: ignore[arg-type]


# --- PBO via CSCV ---------------------------------------------------------------------------


def _noise(t: int, n: int, seed: int) -> np.ndarray:
    return np.random.default_rng(seed).normal(0.0, 0.01, size=(t, n))


def test_pbo_is_near_zero_when_the_same_variant_is_best_everywhere() -> None:
    returns = _noise(1600, 6, seed=1)
    returns[:, 2] += 0.01  # variant 2 is a strong winner in every block
    result = probability_of_backtest_overfitting(returns, n_blocks=16)
    assert result.pbo == pytest.approx(0.0, abs=1e-12)
    assert result.n_combinations == 12870  # C(16, 8)
    assert result.n_variants == 6 and result.n_blocks == 16


def test_pbo_is_about_one_half_for_pure_noise() -> None:
    returns = _noise(1600, 10, seed=7)
    result = probability_of_backtest_overfitting(returns, n_blocks=16)
    assert result.pbo == pytest.approx(0.5, abs=0.1)


def test_pbo_is_high_when_the_in_sample_winner_is_the_out_of_sample_loser() -> None:
    # Each variant wins in exactly one half of the history and loses in the other.
    t = 1600
    returns = _noise(t, 2, seed=3)
    returns[: t // 2, 0] += 0.02
    returns[t // 2 :, 1] += 0.02
    result = probability_of_backtest_overfitting(returns, n_blocks=16)
    assert result.pbo > 0.5


def test_pbo_is_deterministic() -> None:
    returns = _noise(800, 4, seed=5)
    a = probability_of_backtest_overfitting(returns, n_blocks=8)
    b = probability_of_backtest_overfitting(returns, n_blocks=8)
    assert a == b


def test_pbo_needs_two_variants_an_even_block_count_and_enough_rows() -> None:
    with pytest.raises(ValueError, match="two variants"):
        probability_of_backtest_overfitting(_noise(100, 1, 0), n_blocks=4)
    with pytest.raises(ValueError, match="even"):
        probability_of_backtest_overfitting(_noise(100, 3, 0), n_blocks=5)
    with pytest.raises(ValueError, match="rows"):
        probability_of_backtest_overfitting(_noise(10, 3, 0), n_blocks=16)


def test_a_rank_exactly_at_the_median_counts_the_le_boundary() -> None:
    # The <= boundary. Two identical columns: the in-sample best (the first) ties with the
    # other out of sample,
    # its rank is 1.5 of 2, w = 1.5 / 3 = 0.5, and w <= 0.5 counts. The paper's convention
    # makes a tie at the median "not better than the median"; research.application.honesty
    # therefore drops duplicate variants before calling this.
    column = _noise(800, 1, seed=9)
    result = probability_of_backtest_overfitting(np.hstack([column, column]), n_blocks=8)
    assert result.pbo == 1.0


def test_rows_beyond_a_whole_number_of_blocks_are_ignored_from_the_end() -> None:
    base = _noise(800, 5, seed=2)
    extra = np.vstack([base, np.full((7, 5), 1e6)])  # 7 trailing rows that would dominate
    assert probability_of_backtest_overfitting(extra, 8) == probability_of_backtest_overfitting(
        base, 8
    )
    shifted = np.vstack([np.full((7, 5), 1e6), base])  # the same rows at the front do count
    assert probability_of_backtest_overfitting(shifted, 8) != probability_of_backtest_overfitting(
        base, 8
    )
