"""Causal MarketMap orchestrator: combines structure, zones, volume, positioning & momentum."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import numpy as np

from desk.market_data.domain.bar import Timeframe
from desk.strategies.domain.indicators import atr
from desk.strategies.domain.structure.momentum import (
    MomentumVolatility,
    analyze_momentum_volatility,
    empty_momentum_volatility,
)
from desk.strategies.domain.structure.positioning import (
    FundingInput,
    OpenInterestSnapshot,
    PositioningSummary,
    analyze_positioning,
    empty_positioning_summary,
)
from desk.strategies.domain.structure.series import (
    BarInput,
    coerce_series,
    to_price_decimal,
)
from desk.strategies.domain.structure.swings import (
    StructureBreak,
    SwingPoint,
    Trend,
    detect_swings,
    structure_breaks,
    trend_of,
)
from desk.strategies.domain.structure.volume import (
    VolumeSummary,
    analyze_volume,
    empty_volume_summary,
)
from desk.strategies.domain.structure.zones import (
    PriceZone,
    ZoneKind,
    detect_zones,
)


@dataclass(frozen=True)
class MarketMapParams:
    """Parameters governing MarketMap calculation (all with sane defaults)."""

    fractal_bars: int = 2
    atr_period: int = 14
    swing_atr_multiple: float = 0.5
    zone_cluster_atr_multiple: float = 0.5
    zone_min_touches: int = 2
    include_prior_periods: bool = True
    include_round_numbers: bool = True
    round_number_atr_range: float = 3.0
    volume_avg_window: int = 20
    volume_profile_lookback: int = 50
    volume_profile_bins: int = 12
    volume_hvn_multiplier: float = 1.5
    roc_period: int = 10
    adx_period: int = 14
    atr_percentile_lookback: int = 100
    trend_adx_threshold: float = 25.0
    volatile_atr_percentile: float = 85.0
    crowded_long_funding_rate: Decimal = Decimal("0.0005")
    crowded_short_funding_rate: Decimal = Decimal("-0.0005")
    squeeze_oi_change_pct: float = 5.0
    squeeze_price_change_pct: float = 2.0
    positioning_lookback_bars: int = 24


@dataclass(frozen=True)
class MarketMap:
    """Complete causal market-structure snapshot as of `as_of_index`."""

    as_of_index: int
    as_of_time: datetime | None
    close: Decimal | None
    swings: tuple[SwingPoint, ...]
    trend: Trend
    breaks: tuple[StructureBreak, ...]
    last_break: StructureBreak | None
    zones: tuple[PriceZone, ...]
    nearest_support: PriceZone | None
    nearest_resistance: PriceZone | None
    volume: VolumeSummary
    positioning: PositioningSummary
    momentum: MomentumVolatility


def _empty_market_map() -> MarketMap:
    return MarketMap(
        as_of_index=-1,
        as_of_time=None,
        close=None,
        swings=(),
        trend=Trend.RANGE,
        breaks=(),
        last_break=None,
        zones=(),
        nearest_support=None,
        nearest_resistance=None,
        volume=empty_volume_summary(),
        positioning=empty_positioning_summary(),
        momentum=empty_momentum_volatility(),
    )


def _nearest_zones(
    zones: Sequence[PriceZone],
    current_close: Decimal,
) -> tuple[PriceZone | None, PriceZone | None]:
    supports = [z for z in zones if z.kind is ZoneKind.SUPPORT]
    resistances = [z for z in zones if z.kind is ZoneKind.RESISTANCE]
    nearest_support = (
        min(supports, key=lambda z: (abs(current_close - z.high), -z.strength))
        if supports
        else None
    )
    nearest_resistance = (
        min(resistances, key=lambda z: (abs(z.low - current_close), -z.strength))
        if resistances
        else None
    )
    return nearest_support, nearest_resistance


def build_market_map(
    bars: BarInput,
    as_of_index: int | None = None,
    *,
    params: MarketMapParams | None = None,
    funding: Sequence[FundingInput] | None = None,
    open_interest: Sequence[OpenInterestSnapshot] | None = None,
    timeframe: Timeframe | None = None,
) -> MarketMap:
    """Build a strictly causal MarketMap as of `as_of_index` (defaults to the last bar).

    Bars strictly after `as_of_index` are sliced away before any calculation runs,
    guaranteeing zero look-ahead.
    """
    cfg = params if params is not None else MarketMapParams()
    full_series = coerce_series(bars, timeframe=timeframe)
    if len(full_series) == 0:
        if as_of_index is not None:
            raise IndexError("as_of_index out of range for empty bars")
        return _empty_market_map()

    resolved_index = len(full_series) - 1 if as_of_index is None else as_of_index
    if resolved_index < 0 or resolved_index >= len(full_series):
        raise IndexError(f"as_of_index {resolved_index} out of range for {len(full_series)} bars")

    # Strict causal slice: nothing after resolved_index can ever be read.
    series = full_series.head(resolved_index + 1)
    atr_arr = atr(series.high, series.low, series.close, cfg.atr_period)
    current_atr = float(atr_arr[-1]) if len(atr_arr) > 0 else float("nan")

    swings = detect_swings(
        series,
        atr_arr,
        fractal_bars=cfg.fractal_bars,
        atr_multiple=cfg.swing_atr_multiple,
    )
    trend = trend_of(swings)
    breaks = structure_breaks(series, swings)
    last_break = breaks[-1] if breaks else None

    current_close = to_price_decimal(float(series.close[-1]))
    zones = detect_zones(
        series,
        swings,
        current_atr=current_atr if np.isfinite(current_atr) else float("nan"),
        cluster_atr_multiple=cfg.zone_cluster_atr_multiple,
        min_touches=cfg.zone_min_touches,
        include_prior_periods=cfg.include_prior_periods,
        include_round_numbers=cfg.include_round_numbers,
        round_number_atr_range=cfg.round_number_atr_range,
    )
    nearest_support, nearest_resistance = _nearest_zones(zones, current_close)

    vol_summary = analyze_volume(
        series,
        avg_window=cfg.volume_avg_window,
        profile_lookback=cfg.volume_profile_lookback,
        profile_bins=cfg.volume_profile_bins,
        hvn_multiplier=cfg.volume_hvn_multiplier,
    )

    resolved_tf = series.timeframe
    cutoff_time = (
        series.times[-1] + resolved_tf.duration if resolved_tf is not None else series.times[-1]
    )
    positioning = analyze_positioning(
        series,
        funding=funding,
        open_interest=open_interest,
        as_of_time=cutoff_time,
        lookback_bars=cfg.positioning_lookback_bars,
        crowded_long_funding_rate=cfg.crowded_long_funding_rate,
        crowded_short_funding_rate=cfg.crowded_short_funding_rate,
        squeeze_oi_change_pct=cfg.squeeze_oi_change_pct,
        squeeze_price_change_pct=cfg.squeeze_price_change_pct,
    )

    momentum = analyze_momentum_volatility(
        series,
        roc_period=cfg.roc_period,
        atr_period=cfg.atr_period,
        adx_period=cfg.adx_period,
        atr_percentile_lookback=cfg.atr_percentile_lookback,
        trend_adx_threshold=cfg.trend_adx_threshold,
        volatile_atr_percentile=cfg.volatile_atr_percentile,
        atr_series=atr_arr,
    )

    return MarketMap(
        as_of_index=resolved_index,
        as_of_time=series.times[-1],
        close=current_close,
        swings=swings,
        trend=trend,
        breaks=breaks,
        last_break=last_break,
        zones=zones,
        nearest_support=nearest_support,
        nearest_resistance=nearest_resistance,
        volume=vol_summary,
        positioning=positioning,
        momentum=momentum,
    )
