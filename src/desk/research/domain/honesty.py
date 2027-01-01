"""Deflated Sharpe Ratio and Probability of Backtest Overfitting, as pure functions.

A strategy tried many times will show a good Sharpe ratio by luck alone. These two numbers
say how much of an observed edge survives that selection.

Deflated Sharpe Ratio (DSR). Bailey & Lopez de Prado, "The Deflated Sharpe Ratio:
Correcting for Selection Bias, Backtest Overfitting and Non-Normality", Journal of Portfolio
Management 40(5), 2014 (SSRN 2460551). With SR the observed Sharpe ratio per period (not
annualised), T the number of observations, g3 the skew and g4 the raw kurtosis (3 for a
normal) of the returns:

    PSR(SR*) = Phi( (SR - SR*) * sqrt(T - 1) / sqrt(1 - g3*SR + (g4 - 1)/4 * SR^2) )
    SR0      = sqrt(V) * ( (1 - gamma) * Phi^-1(1 - 1/N) + gamma * Phi^-1(1 - 1/(N*e)) )
    DSR      = PSR(SR0)

where N is the number of independent trials, V the variance of the Sharpe ratios across
them, gamma the Euler-Mascheroni constant and Phi the standard normal CDF. SR0 is the
expected best Sharpe of N trials with no skill at all. DSR is the probability that the
observed Sharpe beats it, i.e. that the edge is real rather than the luck of the best draw.
With one trial SR0 is 0 and DSR is the Probabilistic Sharpe Ratio against zero.

Probability of Backtest Overfitting (PBO). Bailey, Borwein, Lopez de Prado & Zhu, "The
Probability of Backtest Overfitting", Journal of Computational Finance 20(4), 2017 (SSRN
2326253), via combinatorially symmetric cross-validation (CSCV): split the T x N matrix of
returns of N variants into S blocks of rows; for each of the C(S, S/2) ways to choose half
the blocks as in-sample, find the variant with the best in-sample Sharpe, and its relative
out-of-sample rank w = rank / (N + 1) (rank 1 = worst, ties averaged). The logit
lambda = ln(w / (1 - w)) is at or below 0 when that variant ranks at or below the median
out of sample. PBO is the share of combinations with lambda <= 0.
"""

import math
from dataclasses import dataclass
from itertools import combinations
from statistics import NormalDist

import numpy as np
import numpy.typing as npt

EULER_MASCHERONI = 0.5772156649015329
DEFAULT_BLOCKS = 16
_NORMAL = NormalDist()


@dataclass(frozen=True)
class PboResult:
    pbo: float  # the share of combinations where the in-sample best is at or below the OOS median
    n_combinations: int
    n_variants: int
    n_blocks: int


def expected_max_sharpe(n_trials: int, sharpe_variance: float) -> float:
    """SR0: the best Sharpe (per period) expected from `n_trials` skill-less trials whose
    Sharpe ratios have variance `sharpe_variance`. 0 for one trial or zero variance."""
    if n_trials < 1:
        raise ValueError("n_trials must be at least 1")
    if not math.isfinite(sharpe_variance) or sharpe_variance < 0:
        raise ValueError("sharpe_variance must be a finite number, 0 or more")
    if n_trials == 1 or sharpe_variance == 0:
        return 0.0
    n = float(n_trials)
    best = (1 - EULER_MASCHERONI) * _NORMAL.inv_cdf(1 - 1 / n)
    best += EULER_MASCHERONI * _NORMAL.inv_cdf(1 - 1 / (n * math.e))
    return math.sqrt(sharpe_variance) * best


def probabilistic_sharpe_ratio(
    sharpe: float, n_obs: int, skew: float, kurtosis: float, benchmark: float = 0.0
) -> float:
    """PSR: the probability that the true Sharpe exceeds `benchmark` (both per period),
    given the estimate's sampling error for non-normal returns (raw kurtosis)."""
    if n_obs < 2:
        raise ValueError("n_obs must be at least 2")
    if not all(math.isfinite(x) for x in (sharpe, skew, kurtosis, benchmark)):
        raise ValueError("sharpe, skew, kurtosis and benchmark must be finite")
    variance_term = 1 - skew * sharpe + (kurtosis - 1) / 4 * sharpe**2
    if variance_term <= 0:
        raise ValueError("the Sharpe estimate's variance is not positive for these moments")
    z = (sharpe - benchmark) * math.sqrt(n_obs - 1) / math.sqrt(variance_term)
    return _NORMAL.cdf(z)


def deflated_sharpe_ratio(
    sharpe: float,
    n_obs: int,
    skew: float,
    kurtosis: float,
    n_trials: int,
    sharpe_variance: float,
) -> float:
    """The probability that `sharpe` (per period) is real skill after `n_trials` tries."""
    benchmark = expected_max_sharpe(n_trials, sharpe_variance)
    return probabilistic_sharpe_ratio(sharpe, n_obs, skew, kurtosis, benchmark)


def probability_of_backtest_overfitting(
    returns: npt.NDArray[np.float64], n_blocks: int = DEFAULT_BLOCKS
) -> PboResult:
    """PBO by CSCV over a T x N matrix of per-period returns (one column per variant).

    Rows beyond a multiple of `n_blocks` are dropped from the end. The performance measure
    is the Sharpe ratio of each variant over the chosen blocks."""
    matrix = np.asarray(returns, dtype=np.float64)
    if matrix.ndim != 2 or matrix.shape[1] < 2:
        raise ValueError("PBO needs a matrix with at least two variants (columns)")
    if n_blocks < 2 or n_blocks % 2:
        raise ValueError("n_blocks must be even and at least 2")
    rows, variants = matrix.shape
    if rows < 2 * n_blocks:
        raise ValueError(f"PBO needs at least {2 * n_blocks} rows for {n_blocks} blocks")
    if not np.isfinite(matrix).all():
        raise ValueError("returns must all be finite")
    size = rows // n_blocks
    blocks = matrix[: size * n_blocks].reshape(n_blocks, size, variants)
    block_sum = blocks.sum(axis=1)  # S x N
    block_sq = (blocks**2).sum(axis=1)
    total_sum, total_sq = block_sum.sum(axis=0), block_sq.sum(axis=0)
    chosen = np.array(list(combinations(range(n_blocks), n_blocks // 2)))
    in_sample = np.zeros((len(chosen), n_blocks))
    np.put_along_axis(in_sample, chosen, 1.0, axis=1)  # C x S membership
    count_is = size * (n_blocks // 2)
    count_oos = size * n_blocks - count_is
    sharpe_is = _sharpe(in_sample @ block_sum, in_sample @ block_sq, count_is)
    sharpe_oos = _sharpe(
        total_sum - in_sample @ block_sum, total_sq - in_sample @ block_sq, count_oos
    )
    best = sharpe_is.argmax(axis=1)  # first best on ties
    chosen_oos = sharpe_oos[np.arange(len(chosen)), best][:, None]
    below = (sharpe_oos < chosen_oos).sum(axis=1)
    equal = (sharpe_oos == chosen_oos).sum(axis=1)
    rank = below + (equal + 1) / 2  # 1 = worst, ties averaged
    relative = rank / (variants + 1)
    return PboResult(
        pbo=float((relative <= 0.5).mean()),
        n_combinations=len(chosen),
        n_variants=variants,
        n_blocks=n_blocks,
    )


def _sharpe(
    total: npt.NDArray[np.float64], total_sq: npt.NDArray[np.float64], count: int
) -> npt.NDArray[np.float64]:
    mean = total / count
    variance = np.maximum(total_sq / count - mean**2, 0.0)
    std = np.sqrt(variance)
    out = np.zeros_like(mean)
    np.divide(mean, std, out=out, where=std > 1e-15)
    return out
