"""The per-family honesty report: trial count, best Sharpe, DSR, PBO and a plain verdict."""

from datetime import UTC, datetime

import numpy as np
import pandas as pd
import pytest

from desk.research.application.honesty import family_reports
from desk.research.domain.trial import Trial, make_trial

NOW = datetime(2025, 1, 1, tzinfo=UTC)


def _trial(
    returns: np.ndarray | None,
    *,
    strategy: str = "alpha",
    variant: int = 0,
    periods: int | None = None,
    start: str = "2020-01-01",
    periods_per_year: float = 252.0,
) -> Trial:
    series = (
        None
        if returns is None
        else pd.Series(returns, index=pd.date_range(start, periods=len(returns), freq="D"))
    )
    return make_trial(
        strategy=strategy,
        spec_hash="h",
        symbol="EURUSD",
        timeframe="H1",
        kind="variant",
        recorded_at=NOW,
        data_hash="d",
        params={"variant": variant},
        returns=series,
        periods_per_year=periods_per_year,
    )


def _noise(seed: int, n: int = 800, drift: float = 0.0) -> np.ndarray:
    return np.random.default_rng(seed).normal(drift, 0.01, n)


def test_no_trials_means_no_families() -> None:
    assert family_reports([]) == []


def test_families_are_keyed_by_strategy_name_and_sorted() -> None:
    reports = family_reports(
        [_trial(_noise(1), strategy="zeta"), _trial(_noise(2), strategy="alpha")]
    )
    assert [r.strategy for r in reports] == ["alpha", "zeta"]
    assert all(r.trials == 1 for r in reports)


def test_one_trial_reports_its_chance_against_zero_and_says_nothing_is_deflated() -> None:
    (report,) = family_reports([_trial(_noise(1, drift=0.001))])
    assert report.trials == 1 and report.pbo is None
    assert report.dsr is not None and 0.5 < report.dsr <= 1.0
    assert report.best_sharpe is not None and report.best_sharpe > 0
    assert "1 try" in report.verdict and "not adjusted" in report.verdict
    assert "PBO" in (report.pbo_note or "") or "variants" in (report.pbo_note or "")


def test_many_trials_deflate_the_best_sharpe() -> None:
    trials = [_trial(_noise(seed, drift=0.0004), variant=seed) for seed in range(14)]
    (report,) = family_reports(trials)
    assert report.trials == 14 and report.usable_trials == 14
    alone = family_reports([max(trials, key=lambda t: t.sharpe or 0.0)])[0]
    assert report.dsr is not None and alone.dsr is not None
    assert report.dsr < alone.dsr
    assert report.best_sharpe == pytest.approx(alone.best_sharpe)
    assert report.verdict.startswith("After 14 tries, the best Sharpe ")
    assert "% chance of being real skill, not luck" in report.verdict


def test_pbo_is_computed_for_variants_sharing_one_return_index() -> None:
    trials = [_trial(_noise(seed), variant=seed) for seed in range(6)]
    (report,) = family_reports(trials)
    assert report.pbo is not None and 0.0 <= report.pbo <= 1.0
    assert report.pbo_variants == 6
    assert "overfitting" in report.verdict


def test_pbo_is_not_computed_without_two_variants_on_the_same_index() -> None:
    trials = [
        _trial(_noise(1), variant=1, start="2020-01-01"),
        _trial(_noise(2), variant=2, start="2021-06-01"),  # another index
    ]
    (report,) = family_reports(trials)
    assert report.pbo is None
    assert report.pbo_note is not None and "same" in report.pbo_note


def test_runs_without_returns_are_not_counted_as_tries() -> None:
    # Documented choice: a run that left no return series (nothing to score) is not a try
    # that can inflate N; it is listed as an unscored run instead.
    trials = [_trial(None, variant=1), _trial(None, variant=2)]
    (report,) = family_reports(trials)
    assert report.trials == 0 and report.unscored_runs == 2 and report.usable_trials == 0
    assert report.dsr is None and report.best_sharpe is None
    assert "not enough" in report.verdict.lower()


def test_too_few_observations_are_not_enough() -> None:
    (report,) = family_reports([_trial(_noise(1, n=10))])
    assert report.dsr is None and "not enough" in report.verdict.lower()


def test_unscored_runs_do_not_change_n_or_the_deflated_sharpe() -> None:
    usable = [_trial(_noise(s), variant=s) for s in range(3)]
    blind = [_trial(None, variant=10 + k) for k in range(4)]
    (with_blind,) = family_reports(usable + blind)
    (without,) = family_reports(usable)
    assert with_blind.trials == without.trials == 3 and with_blind.unscored_runs == 4
    assert with_blind.dsr == without.dsr


def test_one_scored_try_among_unscored_runs_shows_the_single_try_psr() -> None:
    trials = [_trial(_noise(1), variant=1), _trial(None, variant=2), _trial(None, variant=3)]
    (report,) = family_reports(trials)
    assert report.trials == 1 and report.unscored_runs == 2 and report.dsr is not None
    assert report.verdict.startswith("Only 1 try so far")


def test_sharpe_spread_is_compared_in_the_best_trials_units() -> None:
    # Same returns, two data frequencies: the annualised Sharpe differs by sqrt(ppy ratio),
    # and the report must not mix per-day and per-hour Sharpes as if they were alike.
    daily = _trial(_noise(1, drift=0.0005), variant=1, periods_per_year=252.0)
    hourly = _trial(_noise(2, drift=0.0005), variant=2, periods_per_year=252.0 * 24)
    (report,) = family_reports([daily, hourly])
    assert report.best_sharpe is not None
    best = max((daily, hourly), key=lambda t: t.sharpe * t.periods_per_year**0.5)  # type: ignore[operator]
    assert report.best_sharpe == pytest.approx(best.sharpe * best.periods_per_year**0.5)  # type: ignore[operator]


def _direct(
    strategy: str, sharpe: float, ppy: float, *, kinds: tuple[str, ...] = ("backtest",)
) -> Trial:
    return Trial(
        trial_id=f"{sharpe}-{ppy}",
        recorded_at=NOW,
        strategy=strategy,
        spec_hash="h",
        symbol="EURUSD",
        timeframe="H1",
        kinds=kinds,
        n_obs=500,
        sharpe=sharpe,
        periods_per_year=ppy,
        skew=0.0,
        kurtosis=3.0,
    )


def test_the_deflated_sharpe_of_a_three_trial_family_is_pinned_to_a_hand_worked_value() -> None:
    # Best trial: daily returns, per-day Sharpe 0.15 (annualised 2.381), T = 500, skew 0,
    # kurtosis 3.
    # Two hourly trials with per-hour Sharpe 0.02 and 0.01: annualised 1.555 and 0.778
    # (x sqrt(252*24)), which is 0.097980 and 0.048990 per day. The spread is the variance of
    # the three per-DAY Sharpe ratios [0.15, 0.097980, 0.048990] = 0.0025515.
    # N = 3: z1 = Phi^-1(2/3) = 0.430727, z2 = Phi^-1(1 - 1/(3e)) = 1.161957
    # SR0 = sqrt(0.0025515) * (0.422784 * z1 + 0.577216 * z2) = 0.043077
    # denominator = sqrt(1 + (3 - 1)/4 * 0.15^2) = 1.005609
    # z = (0.15 - 0.043077) * sqrt(499) / 1.005609 = 2.375146; DSR = Phi(z) = 0.991229.
    # (The raw per-period variance of [0.15, 0.02, 0.01], 0.0061, would give 0.968022.)
    trials = [_direct("x", 0.15, 252.0), _direct("x", 0.02, 6048.0), _direct("x", 0.01, 6048.0)]
    trials[1] = trials[1].model_copy(update={"trial_id": "b"})
    trials[2] = trials[2].model_copy(update={"trial_id": "c"})
    (report,) = family_reports(trials)
    assert report.trials == 3
    assert report.dsr == pytest.approx(0.991229, abs=2e-6)
    assert report.best_sharpe == pytest.approx(2.3811762, abs=1e-6)


def test_identical_and_scaled_variants_are_one_variant_for_the_pbo() -> None:
    base = _noise(1)
    trials = [
        _trial(base, variant=1),
        _trial(base * 3.0, variant=2),  # the same strategy at another size
        _trial(base.copy(), variant=3),
    ]
    (report,) = family_reports(trials)
    assert report.pbo is None
    assert report.pbo_note is not None and "distinct" in report.pbo_note
    more = [*trials, _trial(_noise(2), variant=4), _trial(_noise(3), variant=5)]
    (with_others,) = family_reports(more)
    assert with_others.pbo_variants == 3  # the three copies count once
