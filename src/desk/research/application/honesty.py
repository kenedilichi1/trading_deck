"""The honesty report: what the recorded trials say about how much of a strategy's best
result could be luck (research.domain.honesty has the formulas).

A trial family is a strategy name. A trial is what was varied (spec content, parameters,
symbol, timeframe), so re-running it or running it as a baseline is the same trial.

What counts as a try (N): every trial of the family that has a return series, however short.
A run that left no returns (nothing to score) is listed as an `unscored_run` and does not
count toward N, so it can neither inflate nor hide the deflation. Only trials with at least
MIN_OBSERVATIONS returns and some variation feed the spread of Sharpe ratios and the
best-Sharpe pick. This is evidence for the owner; nothing here gates a promotion.
"""

import math
from collections import defaultdict
from collections.abc import Sequence
from statistics import variance

import numpy as np

from desk.research.domain.honesty import (
    DEFAULT_BLOCKS,
    deflated_sharpe_ratio,
    probability_of_backtest_overfitting,
)
from desk.research.domain.trial import Trial, annualised_sharpe
from desk.shared.domain.record import Record

MIN_OBSERVATIONS = 30  # fewer returns than this: the Sharpe ratio is too noisy to judge
_NOT_ENOUGH = "Not enough trials or observations to judge yet"


class FamilyHonesty(Record):
    strategy: str
    trials: int  # N: distinct tries that have returns, judgeable or not
    usable_trials: int  # tries with enough returns to estimate a Sharpe ratio
    unscored_runs: int  # recorded runs with no returns: not counted in `trials`
    best_sharpe: float | None  # annualised, of the best usable trial
    best_trial: str | None  # where it was run, e.g. "EURUSD H1 (backtest)"
    best_n_obs: int | None
    dsr: float | None  # the chance the best Sharpe is real skill, after N tries
    pbo: float | None
    pbo_variants: int | None
    pbo_note: str | None  # why the PBO is missing, when it is
    verdict: str


def family_reports(trials: Sequence[Trial]) -> list[FamilyHonesty]:
    """One report per strategy name, sorted by name."""
    families: dict[str, dict[str, Trial]] = defaultdict(dict)
    for trial in trials:
        families[trial.strategy].setdefault(trial.trial_id, trial)
    return [_report(name, list(families[name].values())) for name in sorted(families)]


def _scored(trial: Trial) -> bool:
    return trial.n_obs is not None


def _usable(trial: Trial) -> bool:
    return (
        trial.n_obs is not None
        and trial.n_obs >= MIN_OBSERVATIONS
        and trial.sharpe is not None
        and trial.skew is not None
        and trial.kurtosis is not None
        and annualised_sharpe(trial) is not None
    )


def _report(strategy: str, every_run: list[Trial]) -> FamilyHonesty:
    trials = [t for t in every_run if _scored(t)]
    usable = [t for t in trials if _usable(t)]
    pbo, pbo_variants, pbo_note = _pbo(trials)
    base = {
        "strategy": strategy,
        "trials": len(trials),
        "unscored_runs": len(every_run) - len(trials),
        "usable_trials": len(usable),
        "pbo": pbo,
        "pbo_variants": pbo_variants,
        "pbo_note": pbo_note,
    }
    if not usable:
        return FamilyHonesty(
            **base,
            best_sharpe=None,
            best_trial=None,
            best_n_obs=None,
            dsr=None,
            verdict=f"{_NOT_ENOUGH}: {len(trials)} counted, none has {MIN_OBSERVATIONS}"
            " or more periods of returns.",
        )
    best = max(usable, key=lambda t: annualised_sharpe(t) or -math.inf)
    best_sharpe = annualised_sharpe(best)
    assert best_sharpe is not None and best.sharpe is not None
    shown = {
        "best_sharpe": best_sharpe,
        "best_trial": f"{best.symbol} {best.timeframe} ({', '.join(best.kinds)})",
        "best_n_obs": best.n_obs,
    }
    if len(trials) > 1 and len(usable) < 2:
        return FamilyHonesty(
            **base,
            **shown,
            dsr=None,
            verdict=f"{_NOT_ENOUGH}: {len(trials)} tries recorded but only"
            f" {len(usable)} has enough returns, so the spread of results is unknown.",
        )
    spread = _sharpe_spread(usable, best)
    assert best.n_obs is not None and best.skew is not None and best.kurtosis is not None
    try:
        dsr = deflated_sharpe_ratio(
            best.sharpe, best.n_obs, best.skew, best.kurtosis, len(trials), spread
        )
    except ValueError:
        return FamilyHonesty(
            **base,
            **shown,
            dsr=None,
            verdict=f"{_NOT_ENOUGH}: the best result's returns are too extreme to score.",
        )
    return FamilyHonesty(
        **base, **shown, dsr=dsr, verdict=_verdict(len(trials), best_sharpe, dsr, pbo, pbo_variants)
    )


def _sharpe_spread(usable: list[Trial], best: Trial) -> float:
    """Variance of the usable trials' Sharpe ratios in the best trial's periods: each is
    annualised, then scaled to the best trial's number of periods per year."""
    if len(usable) < 2:
        return 0.0
    assert best.periods_per_year is not None
    scale = math.sqrt(best.periods_per_year)
    values = [(annualised_sharpe(t) or 0.0) / scale for t in usable]
    return float(variance(values))


def _verdict(
    trials: int, sharpe: float, dsr: float, pbo: float | None, pbo_variants: int | None
) -> str:
    if trials == 1:
        text = (
            f"Only 1 try so far: its Sharpe {sharpe:.2f} has a {dsr:.0%} chance of beating"
            " zero (not adjusted for multiple testing yet)."
        )
    else:
        text = (
            f"After {trials} tries, the best Sharpe {sharpe:.2f} has a {dsr:.0%} chance of"
            " being real skill, not luck."
        )
    if pbo is not None:
        text += f" Probability of backtest overfitting: {pbo:.0%} across {pbo_variants} variants."
    return text


def _pbo(trials: list[Trial]) -> tuple[float | None, int | None, str | None]:
    """PBO over the largest group of distinct trials whose returns share one index of dates.
    A trial whose returns equal another's (or are a scaled copy of them) is the same variant
    and counted once."""
    groups: dict[str, dict[str, Trial]] = defaultdict(dict)
    for trial in trials:
        if trial.returns is not None and trial.returns_key is not None:
            groups[trial.returns_key].setdefault(trial.returns_signature or trial.trial_id, trial)
    if not groups:
        return None, None, "PBO needs 2 or more variants with stored returns; none here."
    group = list(max(groups.values(), key=len).values())
    if len(group) < 2:
        return (
            None,
            None,
            "PBO needs 2 or more distinct variants on the same return dates;"
            " no two here are distinct and share them.",
        )
    matrix = np.column_stack([np.asarray(t.returns, dtype=np.float64) for t in group])
    if matrix.shape[0] < 2 * DEFAULT_BLOCKS:
        return (
            None,
            None,
            f"PBO needs at least {2 * DEFAULT_BLOCKS} periods of returns;"
            f" the variants share {matrix.shape[0]}.",
        )
    result = probability_of_backtest_overfitting(matrix, DEFAULT_BLOCKS)
    return result.pbo, result.n_variants, None
