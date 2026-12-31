"""Support and resistance zones: swing clusters, prior day/week levels, round numbers."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

import numpy as np

from desk.strategies.domain.indicators import FloatArray
from desk.strategies.domain.structure.series import PriceSeries, to_price_decimal
from desk.strategies.domain.structure.swings import SwingPoint


class ZoneKind(StrEnum):
    SUPPORT = "support"
    RESISTANCE = "resistance"


class ZoneSource(StrEnum):
    SWING_CLUSTER = "swing_cluster"
    PRIOR_DAY = "prior_day"
    PRIOR_WEEK = "prior_week"
    ROUND_NUMBER = "round_number"


@dataclass(frozen=True)
class PriceZone:
    """A support or resistance zone with provenance and strength in [0, 1]."""

    low: Decimal
    high: Decimal
    kind: ZoneKind
    touches: int
    strength: float
    last_touch_index: int
    sources: tuple[ZoneSource, ...]


def _zone_kind(low: Decimal, high: Decimal, current_close: Decimal) -> ZoneKind:
    midpoint = (low + high) / Decimal(2)
    return ZoneKind.SUPPORT if midpoint <= current_close else ZoneKind.RESISTANCE


def _compute_strength(
    *,
    touches: int,
    last_touch_index: int,
    total_bars: int,
    touch_indices: Sequence[int],
    volumes: FloatArray,
    mean_volume: float,
) -> float:
    touch_score = min(1.0, touches / 5.0)
    age = max(0, (total_bars - 1) - last_touch_index)
    recency_score = max(0.0, 1.0 - age / max(1, total_bars))
    if mean_volume > 0.0 and touch_indices:
        avg_touch_vol = float(np.mean([volumes[idx] for idx in touch_indices]))
        volume_score = min(1.0, (avg_touch_vol / mean_volume) / 2.0)
    else:
        volume_score = 0.5
    raw = 0.45 * touch_score + 0.35 * recency_score + 0.20 * volume_score
    return float(min(1.0, max(0.0, raw)))


def _cluster_swings(
    series: PriceSeries,
    swings: Sequence[SwingPoint],
    *,
    tolerance: float,
    min_touches: int,
    current_close: Decimal,
    mean_volume: float,
) -> list[PriceZone]:
    if not swings or tolerance < 0:
        return []

    ordered = sorted(swings, key=lambda s: (float(s.price), s.index))
    clusters: list[list[SwingPoint]] = []
    current_cluster: list[SwingPoint] = [ordered[0]]
    anchor = float(ordered[0].price)

    for swing in ordered[1:]:
        if float(swing.price) - anchor <= tolerance:
            current_cluster.append(swing)
        else:
            clusters.append(current_cluster)
            current_cluster = [swing]
            anchor = float(swing.price)
    clusters.append(current_cluster)

    zones: list[PriceZone] = []
    for cluster in clusters:
        if len(cluster) < min_touches:
            continue
        low = min(s.price for s in cluster)
        high = max(s.price for s in cluster)
        indices = [s.index for s in cluster]
        last_touch = max(indices)
        strength = _compute_strength(
            touches=len(cluster),
            last_touch_index=last_touch,
            total_bars=len(series),
            touch_indices=indices,
            volumes=series.volume,
            mean_volume=mean_volume,
        )
        zones.append(
            PriceZone(
                low=low,
                high=high,
                kind=_zone_kind(low, high, current_close),
                touches=len(cluster),
                strength=strength,
                last_touch_index=last_touch,
                sources=(ZoneSource.SWING_CLUSTER,),
            )
        )
    return zones


def _prior_period_zones(
    series: PriceSeries,
    *,
    current_close: Decimal,
    mean_volume: float,
) -> list[PriceZone]:
    if len(series) < 2:
        return []

    zones: list[PriceZone] = []
    current_time = series.times[-1]
    current_day = current_time.date()
    current_week = current_time.isocalendar()[:2]

    # Most recent completed UTC calendar day strictly before current_day
    prior_day_indices: list[int] = []
    target_day = None
    for idx in range(len(series) - 1, -1, -1):
        d = series.times[idx].date()
        if d >= current_day:
            continue
        if target_day is None:
            target_day = d
        if d == target_day:
            prior_day_indices.append(idx)
        else:
            break

    if prior_day_indices:
        zones.extend(
            _high_low_zones_for_indices(
                series,
                prior_day_indices,
                source=ZoneSource.PRIOR_DAY,
                current_close=current_close,
                mean_volume=mean_volume,
            )
        )

    # Most recent completed ISO week strictly before current_week
    prior_week_indices: list[int] = []
    target_week = None
    for idx in range(len(series) - 1, -1, -1):
        wk = series.times[idx].isocalendar()[:2]
        if wk >= current_week:
            continue
        if target_week is None:
            target_week = wk
        if wk == target_week:
            prior_week_indices.append(idx)
        else:
            break

    if prior_week_indices:
        zones.extend(
            _high_low_zones_for_indices(
                series,
                prior_week_indices,
                source=ZoneSource.PRIOR_WEEK,
                current_close=current_close,
                mean_volume=mean_volume,
            )
        )

    return zones


def _high_low_zones_for_indices(
    series: PriceSeries,
    indices: Sequence[int],
    *,
    source: ZoneSource,
    current_close: Decimal,
    mean_volume: float,
) -> list[PriceZone]:
    high_idx = max(indices, key=lambda idx: (float(series.high[idx]), idx))
    low_idx = min(indices, key=lambda idx: (float(series.low[idx]), -idx))

    high_val = to_price_decimal(float(series.high[high_idx]))
    low_val = to_price_decimal(float(series.low[low_idx]))

    out: list[PriceZone] = []
    for level, idx in ((low_val, low_idx), (high_val, high_idx)):
        strength = _compute_strength(
            touches=1,
            last_touch_index=idx,
            total_bars=len(series),
            touch_indices=[idx],
            volumes=series.volume,
            mean_volume=mean_volume,
        )
        out.append(
            PriceZone(
                low=level,
                high=level,
                kind=_zone_kind(level, level, current_close),
                touches=1,
                strength=strength,
                last_touch_index=idx,
                sources=(source,),
            )
        )
    return out


def _round_number_zones(
    series: PriceSeries,
    *,
    current_close: Decimal,
    current_atr: float,
    atr_range: float,
) -> list[PriceZone]:
    close_f = float(current_close)
    if close_f <= 0.0 or not np.isfinite(current_atr) or current_atr <= 0.0:
        return []

    half_span = atr_range * current_atr
    if half_span <= 0.0:
        return []

    exponent = math.floor(math.log10(close_f)) - 1
    step = Decimal(10) ** exponent
    # Avoid generating excessive levels if ATR is very large relative to step.
    while step > 0 and (2.0 * half_span) / float(step) > 8.0:
        step *= Decimal(5)

    step_f = float(step)
    lo_bound = max(step_f, close_f - half_span)
    hi_bound = close_f + half_span
    first_k = math.ceil(lo_bound / step_f)
    last_k = math.floor(hi_bound / step_f)

    zones: list[PriceZone] = []
    for k in range(first_k, last_k + 1):
        level = step * Decimal(k)
        level_f = float(level)
        touch_indices = [
            idx
            for idx in range(len(series))
            if float(series.low[idx]) <= level_f <= float(series.high[idx])
        ]
        touches = len(touch_indices)
        last_touch = touch_indices[-1] if touch_indices else len(series) - 1
        # Psychological round numbers carry a modest base strength even before being touched.
        strength = min(1.0, 0.25 + 0.15 * min(touches, 4))
        zones.append(
            PriceZone(
                low=level,
                high=level,
                kind=_zone_kind(level, level, current_close),
                touches=touches,
                strength=strength,
                last_touch_index=last_touch,
                sources=(ZoneSource.ROUND_NUMBER,),
            )
        )
    return zones


def detect_zones(
    series: PriceSeries,
    swings: Sequence[SwingPoint],
    *,
    current_atr: float,
    cluster_atr_multiple: float = 0.5,
    min_touches: int = 2,
    include_prior_periods: bool = True,
    include_round_numbers: bool = True,
    round_number_atr_range: float = 3.0,
) -> tuple[PriceZone, ...]:
    """Build causal support and resistance zones from swings, prior day/week, and round numbers."""
    if len(series) == 0 or not np.isfinite(current_atr) or current_atr <= 0.0:
        return ()

    current_close = to_price_decimal(float(series.close[-1]))
    mean_volume = float(np.mean(series.volume)) if len(series) > 0 else 0.0

    zones: list[PriceZone] = []
    zones.extend(
        _cluster_swings(
            series,
            swings,
            tolerance=cluster_atr_multiple * current_atr,
            min_touches=min_touches,
            current_close=current_close,
            mean_volume=mean_volume,
        )
    )
    if include_prior_periods:
        zones.extend(
            _prior_period_zones(
                series,
                current_close=current_close,
                mean_volume=mean_volume,
            )
        )
    if include_round_numbers:
        zones.extend(
            _round_number_zones(
                series,
                current_close=current_close,
                current_atr=current_atr,
                atr_range=round_number_atr_range,
            )
        )

    zones.sort(key=lambda z: (z.low, z.high, z.sources[0].value))
    return tuple(zones)
