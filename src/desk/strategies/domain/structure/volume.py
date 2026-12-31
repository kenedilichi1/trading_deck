"""Volume analysis: relative volume ratio and simple high-volume price nodes."""

from dataclasses import dataclass
from decimal import Decimal

import numpy as np

from desk.strategies.domain.structure.series import PriceSeries, to_price_decimal


@dataclass(frozen=True)
class VolumeNode:
    """One price bin in the volume profile."""

    low: Decimal
    high: Decimal
    volume: float
    share: float


@dataclass(frozen=True)
class VolumeSummary:
    """Causal volume ratio and high-volume price levels over a lookback."""

    current_volume: float
    average_volume: float | None
    relative_volume: float | None
    high_volume_nodes: tuple[VolumeNode, ...]
    point_of_control: Decimal | None


def empty_volume_summary() -> VolumeSummary:
    return VolumeSummary(
        current_volume=0.0,
        average_volume=None,
        relative_volume=None,
        high_volume_nodes=(),
        point_of_control=None,
    )


def analyze_volume(
    series: PriceSeries,
    *,
    avg_window: int = 20,
    profile_lookback: int = 50,
    profile_bins: int = 12,
    hvn_multiplier: float = 1.5,
    max_nodes: int = 3,
) -> VolumeSummary:
    """Compute volume vs rolling average and high-volume price nodes over a causal lookback."""
    if avg_window < 1:
        raise ValueError(f"avg_window must be >= 1, got {avg_window}")
    if profile_bins < 1:
        raise ValueError(f"profile_bins must be >= 1, got {profile_bins}")

    n = len(series)
    if n == 0:
        return empty_volume_summary()

    current_vol = float(series.volume[-1])
    if n >= avg_window:
        mean_vol = float(np.mean(series.volume[n - avg_window : n]))
        avg_vol: float | None = mean_vol
        rel_vol: float | None = current_vol / mean_vol if mean_vol > 0.0 else None
    else:
        avg_vol = None
        rel_vol = None

    start = max(0, n - profile_lookback)
    highs = series.high[start:n]
    lows = series.low[start:n]
    closes = series.close[start:n]
    vols = series.volume[start:n]

    total_vol = float(np.sum(vols))
    min_price = float(np.min(lows))
    max_price = float(np.max(highs))

    if total_vol <= 0.0 or max_price <= min_price:
        return VolumeSummary(
            current_volume=current_vol,
            average_volume=avg_vol,
            relative_volume=rel_vol,
            high_volume_nodes=(),
            point_of_control=None,
        )

    typical = (highs + lows + closes) / 3.0
    edges = np.linspace(min_price, max_price, profile_bins + 1)
    bin_volumes = np.zeros(profile_bins, dtype=np.float64)

    indices = np.searchsorted(edges, typical, side="right") - 1
    indices = np.clip(indices, 0, profile_bins - 1)
    np.add.at(bin_volumes, indices, vols)

    poc_idx = int(np.argmax(bin_volumes))
    poc_mid = (float(edges[poc_idx]) + float(edges[poc_idx + 1])) / 2.0
    poc = to_price_decimal(poc_mid)

    mean_bin_vol = total_vol / profile_bins
    threshold = hvn_multiplier * mean_bin_vol
    nodes = [
        VolumeNode(
            low=to_price_decimal(float(edges[idx])),
            high=to_price_decimal(float(edges[idx + 1])),
            volume=float(bin_volumes[idx]),
            share=float(bin_volumes[idx] / total_vol),
        )
        for idx in range(profile_bins)
        if bin_volumes[idx] >= threshold
    ]
    nodes.sort(key=lambda node: (-node.volume, node.low))

    return VolumeSummary(
        current_volume=current_vol,
        average_volume=avg_vol,
        relative_volume=rel_vol,
        high_volume_nodes=tuple(nodes[:max_nodes]),
        point_of_control=poc,
    )
