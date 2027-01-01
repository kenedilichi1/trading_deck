"""A trial: the record one research run leaves for the multiple-testing numbers.

Every backtest, walk-forward, validation, ablation or variant run is one trial. Trials of
the same strategy name form a family; variants (other settings, another spec content, other
data) are separate trials of that family. The record keeps what the Deflated Sharpe Ratio
and the Probability of Backtest Overfitting need later (see research.domain.honesty): the
count of observations, the Sharpe ratio per period and the skew and kurtosis of the returns,
plus the per-period returns themselves while they are short enough to store.
"""

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Final, Literal

import numpy as np
import pandas as pd
from pydantic import Field

from desk.shared.domain.record import Record
from desk.shared.domain.time import UtcDatetime

MAX_STORED_RETURNS: Final = 5000
# "walk_forward" is for a walk-forward that tunes (Optuna inside its training windows); the
# walk-forward the desk runs today tunes nothing and is not recorded.
TrialKind = Literal[
    "backtest", "baseline", "walk_forward", "validation", "ablation", "variant", "funding_capture"
]
ParamValue = str | int | float | bool | None


class ReturnStats(Record):
    n_obs: int
    sharpe: float  # mean / sample standard deviation, per period (not annualised)
    skew: float
    kurtosis: float  # raw: 3 for a normal distribution


class Trial(Record):
    trial_id: str  # first field on purpose: the store finds duplicates by this prefix
    recorded_at: UtcDatetime
    strategy: str  # the trial family
    spec_hash: str
    symbol: str
    timeframe: str
    kinds: tuple[TrialKind, ...]  # how it was produced: a backtest and a baseline run can be one
    data_start: UtcDatetime | None = None
    data_end: UtcDatetime | None = None
    data_hash: str | None = None
    # What was varied (part of the identity, e.g. the block an ablation removed).
    params: dict[str, ParamValue] = Field(default_factory=dict)
    # Pure sizing (risk per trade, starting equity): kept for the record, not part of identity.
    settings: dict[str, ParamValue] = Field(default_factory=dict)
    # Net-of-costs returns per period; None when the run kept no return series.
    n_obs: int | None = None
    sharpe: float | None = None  # per period, not annualised
    periods_per_year: float | None = None
    skew: float | None = None
    kurtosis: float | None = None
    returns_key: str | None = None  # a hash of the return dates: equal keys share one index
    # A hash of the returns divided by their standard deviation: equal for a series and any
    # scaled copy of it (another starting equity or risk size), so duplicates can be spotted.
    returns_signature: str | None = None
    returns: tuple[float, ...] | None = None


def return_stats(returns: Sequence[float] | np.ndarray) -> ReturnStats | None:
    """Sharpe (per period), skew and raw kurtosis of `returns`, or None when they can't be
    estimated: fewer than two values, a non-finite value, or no variation."""
    values = np.asarray(returns, dtype=np.float64)
    if len(values) < 2 or not np.isfinite(values).all():
        return None
    mean = float(values.mean())
    std = float(values.std(ddof=1))
    centred = values - mean
    m2 = float((centred**2).mean())
    if std == 0 or m2 == 0:
        return None
    return ReturnStats(
        n_obs=len(values),
        sharpe=mean / std,
        skew=float((centred**3).mean()) / m2**1.5,
        kurtosis=float((centred**4).mean()) / m2**2,
    )


def config_hash(content: Mapping[str, object]) -> str:
    """A hash of JSON-like content: key order doesn't change it."""
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def make_trial(
    *,
    strategy: str,
    spec_hash: str,
    symbol: str,
    timeframe: str,
    kind: TrialKind,
    recorded_at: datetime,
    data_hash: str | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
    params: Mapping[str, ParamValue] | None = None,
    settings: Mapping[str, ParamValue] | None = None,
    returns: pd.Series | Sequence[float] | None = None,
    periods_per_year: float | None = None,
) -> Trial:
    """One trial. `returns` is the per-period net return series of the run (a Series keeps
    its dates, so variants on the same dates can be compared by PBO).

    The id is a hash of what was varied: the strategy, the spec content, the symbol and
    timeframe and `params`. Not the time, the data, the kind of run or the sizing `settings`:
    running the same thing again, on newer data or as a baseline, is the same try and updates
    it rather than adding one."""
    given = {} if params is None else dict(params)
    identity = json.dumps(
        [strategy, spec_hash, symbol, timeframe, sorted(given.items())], separators=(",", ":")
    )
    values = None if returns is None else np.asarray(returns, dtype=np.float64)
    observed = values is not None and len(values) >= 2 and bool(np.isfinite(values).all())
    stats = None if not observed else return_stats(values)  # type: ignore[arg-type]
    keep = None
    key = None
    signature = None
    if observed and values is not None:
        signature = _signature(values)
        if len(values) <= MAX_STORED_RETURNS:
            keep = tuple(float(x) for x in values)
            if isinstance(returns, pd.Series):
                labels = ",".join(str(label) for label in returns.index)
                key = hashlib.sha256(labels.encode()).hexdigest()[:16]
    return Trial(
        trial_id=hashlib.sha256(identity.encode()).hexdigest()[:24],
        recorded_at=recorded_at,
        strategy=strategy,
        spec_hash=spec_hash,
        symbol=symbol,
        timeframe=timeframe,
        kinds=(kind,),
        data_start=start,
        data_end=end,
        data_hash=data_hash,
        params=given,
        settings={} if settings is None else dict(settings),
        n_obs=len(values) if observed and values is not None else None,
        sharpe=None if stats is None else stats.sharpe,
        periods_per_year=periods_per_year if observed else None,
        skew=None if stats is None else stats.skew,
        kurtosis=None if stats is None else stats.kurtosis,
        returns_key=key,
        returns_signature=signature,
        returns=keep,
    )


def _signature(values: np.ndarray) -> str:
    std = float(values.std(ddof=1))
    scaled = np.zeros_like(values) if std == 0 else values / std
    text = ",".join(f"{x:.5f}" for x in scaled)
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def annualised_sharpe(trial: Trial) -> float | None:
    """The trial's Sharpe scaled to a year, when it has one."""
    if trial.sharpe is None or trial.periods_per_year is None:
        return None
    value = trial.sharpe * math.sqrt(trial.periods_per_year)
    return value if math.isfinite(value) else None
