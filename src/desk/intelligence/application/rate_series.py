"""Strictly causal alignment of policy-rate differentials onto a bar DatetimeIndex."""

from collections.abc import Sequence

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from desk.intelligence.domain.macro import RateObservation


def _align_currency(
    bar_ns: NDArray[np.int64],
    rates: Sequence[RateObservation],
    currency: str,
) -> NDArray[np.float64]:
    target = currency.strip().upper()
    matching = [obs for obs in rates if obs.currency.strip().upper() == target]
    if not matching:
        return np.full(len(bar_ns), np.nan, dtype=np.float64)

    # Sort by (observed_at, source); if multiple sources share a timestamp, keep the last.
    matching.sort(key=lambda obs: (obs.observed_at, obs.source))
    deduped_ns: list[int] = []
    deduped_vals: list[float] = []
    for obs in matching:
        ts_ns = pd.Timestamp(obs.observed_at).value
        if deduped_ns and deduped_ns[-1] == ts_ns:
            deduped_vals[-1] = obs.rate_pct
        else:
            deduped_ns.append(ts_ns)
            deduped_vals.append(obs.rate_pct)

    obs_ns = np.asarray(deduped_ns, dtype=np.int64)
    obs_vals = np.asarray(deduped_vals, dtype=np.float64)

    # side="right" - 1 gives the last observation with observed_at <= bar_open (zero lookahead).
    idx = np.searchsorted(obs_ns, bar_ns, side="right") - 1
    out = np.full(len(bar_ns), np.nan, dtype=np.float64)
    valid = idx >= 0
    out[valid] = obs_vals[idx[valid]]
    return out


def align_rate_differential(
    bar_index: pd.DatetimeIndex,
    rates: Sequence[RateObservation],
    base: str,
    quote: str,
) -> NDArray[np.float64]:
    """Align (base_rate - quote_rate) onto `bar_index` using strictly causal forward-fill.

    Returns `np.nan` for any bar prior to the first observation of either currency.
    """
    if len(bar_index) == 0:
        return np.empty(0, dtype=np.float64)
    if bar_index.tz is None:
        raise ValueError("bar_index must be timezone-aware")

    utc_index = bar_index.tz_convert("UTC")
    bar_ns = utc_index.as_unit("ns").asi8
    base_vals = _align_currency(bar_ns, rates, base)
    quote_vals = _align_currency(bar_ns, rates, quote)
    return base_vals - quote_vals
