"""Strategy-aware chart overlays computed from the same indicators the engine uses.

Pure domain module: no I/O, no lookahead. Each overlay series matches the input bar frame's
timestamps and omits NaN warm-up bars so charts render cleanly.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import chain
from typing import Any, Literal

import numpy as np
import pandas as pd

from desk.shared.domain.record import Record
from desk.strategies.domain.indicators import (
    FloatArray,
    MaType,
    bollinger_bands,
    donchian_high,
    donchian_low,
    moving_average,
    sma,
)
from desk.strategies.domain.spec import BlockRef, StrategySpec

OverlayLineStyle = Literal["solid", "dashed", "dotted"]


class OverlayPoint(Record):
    time: str
    value: float


class OverlaySeries(Record):
    id: str
    label: str
    color: str
    line_style: OverlayLineStyle = "solid"
    line_width: Literal[1, 2, 3, 4] = 2
    points: tuple[OverlayPoint, ...]


def _iso_utc(ts: pd.Timestamp) -> str:
    ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
    return ts.isoformat().replace("+00:00", "Z")


Params = dict[str, Any]
LineWidth = Literal[1, 2, 3, 4]

_BLUE, _AMBER, _VIOLET, _SLATE = "#2563eb", "#d97706", "#7c3aed", "#64748b"
_GREEN, _RED, _STEEL = "#16a34a", "#dc2626", "#94a3b8"


@dataclass(frozen=True)
class _Bars:
    """A bar frame prepared for drawing: its timestamps, price arrays and first visible bar."""

    frame: pd.DataFrame
    times: list[str]
    start_idx: int
    close: FloatArray
    high: FloatArray
    low: FloatArray

    @classmethod
    def of(cls, frame: pd.DataFrame, tail: int | None) -> "_Bars":
        return cls(
            frame=frame,
            times=[_iso_utc(pd.Timestamp(ts)) for ts in frame.index],
            start_idx=max(0, len(frame) - tail) if tail is not None else 0,
            close=frame["bid_close"].to_numpy(np.float64),
            high=frame["bid_high"].to_numpy(np.float64),
            low=frame["bid_low"].to_numpy(np.float64),
        )

    def line(
        self,
        series_id: str,
        label: str,
        color: str,
        values: FloatArray,
        *,
        style: OverlayLineStyle = "solid",
        width: LineWidth = 2,
    ) -> OverlaySeries:
        """One series over the visible bars; warm-up (NaN) bars are left out."""
        points = tuple(
            OverlayPoint(time=self.times[i], value=round(float(values[i]), 6))
            for i in range(self.start_idx, len(values))
            if np.isfinite(values[i])
        )
        return OverlaySeries(
            id=series_id,
            label=label,
            color=color,
            line_style=style,
            line_width=width,
            points=points,
        )


def _dedupe(series: Iterable[OverlaySeries]) -> tuple[OverlaySeries, ...]:
    """Keep the first series per id and drop empty ones, so shared lines draw once."""
    seen: set[str] = set()
    kept: list[OverlaySeries] = []
    for s in series:
        if s.points and s.id not in seen:
            seen.add(s.id)
            kept.append(s)
    return tuple(kept)


def _ma_type(raw: object) -> MaType:
    return "ema" if str(raw).lower() == "ema" else "sma"


# --- blocks of a strategy spec ---------------------------------------------------------

BlockOverlay = Callable[[_Bars, Params], list[OverlaySeries]]


def _ma_cross(b: _Bars, p: Params) -> list[OverlaySeries]:
    fast, slow = int(p["fast"]), int(p["slow"])
    mt = _ma_type(p.get("ma_type", "ema"))
    return [
        b.line(f"{mt}_{fast}", f"{mt.upper()} {fast}", _BLUE, moving_average(b.close, fast, mt)),
        b.line(f"{mt}_{slow}", f"{mt.upper()} {slow}", _AMBER, moving_average(b.close, slow, mt)),
    ]


def _trend_direction(b: _Bars, p: Params) -> list[OverlaySeries]:
    period = int(p["period"])
    mt = _ma_type(p.get("ma_type", "sma"))
    return [
        b.line(
            f"{mt}_{period}", f"{mt.upper()} {period}", _VIOLET, moving_average(b.close, period, mt)
        )
    ]


def _band_reversion(b: _Bars, p: Params) -> list[OverlaySeries]:
    period, num_std = int(p["period"]), float(p["std"])
    bands = bollinger_bands(b.close, period, num_std)
    return [
        b.line(
            f"bb_upper_{period}", f"BB Upper ({period}, {num_std:g})", _BLUE, bands.upper, width=1
        ),
        b.line(
            f"bb_mid_{period}", f"BB Mid ({period})", _SLATE, bands.middle, style="dashed", width=1
        ),
        b.line(
            f"bb_lower_{period}", f"BB Lower ({period}, {num_std:g})", _BLUE, bands.lower, width=1
        ),
    ]


def _donchian_channel(b: _Bars, p: Params) -> list[OverlaySeries]:
    n = int(p["lookback"])
    return [
        b.line(
            f"donchian_hi_{n}", f"Donchian High ({n})", _GREEN, donchian_high(b.high, n), width=1
        ),
        b.line(f"donchian_lo_{n}", f"Donchian Low ({n})", _RED, donchian_low(b.low, n), width=1),
    ]


def _asian_range(b: _Bars, p: Params) -> list[OverlaySeries]:
    start_str = str(p.get("range_start", "00:00"))
    end_str = str(p.get("range_end", "07:00"))
    buffer_pips = float(p.get("buffer_pips", 0))
    buf = buffer_pips * 0.0001

    idx = pd.DatetimeIndex(b.frame.index)
    idx = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
    hhmm = idx.strftime("%H:%M")
    dates = idx.date

    n = len(b.frame)
    hi_line = np.full(n, np.nan, dtype=np.float64)
    lo_line = np.full(n, np.nan, dtype=np.float64)

    cur_date = None
    day_hi = np.nan
    day_lo = np.nan
    for i in range(n):
        d = dates[i]
        if d != cur_date:
            cur_date = d
            day_hi = np.nan
            day_lo = np.nan
        if start_str <= hhmm[i] < end_str:
            day_hi = b.high[i] if np.isnan(day_hi) else max(day_hi, b.high[i])
            day_lo = b.low[i] if np.isnan(day_lo) else min(day_lo, b.low[i])
        if np.isfinite(day_hi):
            hi_line[i] = day_hi + buf
        if np.isfinite(day_lo):
            lo_line[i] = day_lo - buf

    suffix = f" ({start_str}-{end_str}" + (f" +{buffer_pips:g}p)" if buffer_pips else ")")
    return [
        b.line("range_high", f"Range high{suffix}", _BLUE, hi_line, style="dashed", width=1),
        b.line("range_low", f"Range low{suffix}", _RED, lo_line, style="dashed", width=1),
    ]


def _trend_filter(b: _Bars, p: Params) -> list[OverlaySeries]:
    if str(p.get("timeframe", "same")) != "same":
        return []
    period = int(p["period"])
    mt = _ma_type(p.get("ma_type", "sma"))
    return [
        b.line(
            f"{mt}_{period}",
            f"Trend {mt.upper()} {period}",
            _VIOLET,
            moving_average(b.close, period, mt),
            style="dashed",
            width=1,
        )
    ]


def _channel_trailing(b: _Bars, p: Params) -> list[OverlaySeries]:
    n = int(p["lookback"])
    return [
        b.line(
            f"exit_ch_hi_{n}",
            f"Exit High ({n})",
            _STEEL,
            donchian_high(b.high, n),
            style="dashed",
            width=1,
        ),
        b.line(
            f"exit_ch_lo_{n}",
            f"Exit Low ({n})",
            _STEEL,
            donchian_low(b.low, n),
            style="dashed",
            width=1,
        ),
    ]


def _band_mid_target(b: _Bars, p: Params) -> list[OverlaySeries]:
    period = int(p["period"])
    return [
        b.line(
            f"bb_mid_{period}",
            f"Mid Target ({period})",
            _SLATE,
            sma(b.close, period),
            style="dashed",
            width=1,
        )
    ]


_ENTRY_OVERLAYS: dict[str, BlockOverlay] = {
    "ma_cross": _ma_cross,
    "trend_direction": _trend_direction,
    "band_reversion": _band_reversion,
    "channel_breakout": _donchian_channel,
    "turtle_soup": _donchian_channel,
    "range_breakout": _asian_range,
    "range_sweep": _asian_range,
}
_FILTER_OVERLAYS: dict[str, BlockOverlay] = {"trend_filter": _trend_filter}
_EXIT_OVERLAYS: dict[str, BlockOverlay] = {
    "channel_trailing": _channel_trailing,
    "band_mid_target": _band_mid_target,
}


def build_strategy_overlays(
    spec: StrategySpec,
    frame: pd.DataFrame,
    *,
    tail: int | None = None,
) -> tuple[OverlaySeries, ...]:
    """Compute chart overlay series for a StrategySpec over a bar frame.

    Computes indicators across the full `frame` (so long warm-ups like SMA 200 are seeded),
    then emits points only for the last `tail` bars when `tail` is provided. Blocks with no
    overlay draw nothing; a line two blocks share is drawn once, from the first block.
    """
    if frame.empty:
        return ()
    bars = _Bars.of(frame, tail)

    def overlays_of(table: dict[str, BlockOverlay], ref: BlockRef) -> list[OverlaySeries]:
        build = table.get(ref.block)
        return build(bars, dict(ref.params)) if build is not None else []

    return _dedupe(
        chain(
            overlays_of(_ENTRY_OVERLAYS, spec.entry),
            *(overlays_of(_FILTER_OVERLAYS, f) for f in spec.filters),
            *(overlays_of(_EXIT_OVERLAYS, x) for x in spec.exits),
        )
    )


# --- standalone indicators, picked by name on the chart --------------------------------

IndicatorOverlay = Callable[[_Bars], list[OverlaySeries]]


def _moving_average_indicator(
    kind: MaType, period: int, color: str, style: OverlayLineStyle = "solid"
) -> IndicatorOverlay:
    def build(b: _Bars) -> list[OverlaySeries]:
        return [
            b.line(
                f"ind_{kind}_{period}",
                f"{kind.upper()} {period}",
                color,
                moving_average(b.close, period, kind),
                style=style,
            )
        ]

    return build


def _bollinger_indicator(b: _Bars) -> list[OverlaySeries]:
    bands = bollinger_bands(b.close, 20, 2.0)
    return [
        b.line("ind_bb_upper", "BB Upper (20, 2)", "#0284c7", bands.upper, width=1),
        b.line("ind_bb_mid", "BB Mid (20)", _SLATE, bands.middle, style="dashed", width=1),
        b.line("ind_bb_lower", "BB Lower (20, 2)", "#0284c7", bands.lower, width=1),
    ]


def _donchian_indicator(b: _Bars) -> list[OverlaySeries]:
    return [
        b.line(
            "ind_donchian_hi_20", "Donchian High (20)", _GREEN, donchian_high(b.high, 20), width=1
        ),
        b.line("ind_donchian_lo_20", "Donchian Low (20)", _RED, donchian_low(b.low, 20), width=1),
    ]


_INDICATORS: dict[str, IndicatorOverlay] = {
    "ema_20": _moving_average_indicator("ema", 20, _BLUE),
    "ema_50": _moving_average_indicator("ema", 50, _AMBER),
    "ema_200": _moving_average_indicator("ema", 200, _VIOLET),
    "sma_200": _moving_average_indicator("sma", 200, _SLATE, "dashed"),
    "bollinger": _bollinger_indicator,
    "donchian_20": _donchian_indicator,
}
INDICATOR_IDS: tuple[str, ...] = tuple(_INDICATORS)


def build_indicator_overlays(
    names: tuple[str, ...] | list[str],
    frame: pd.DataFrame,
    *,
    tail: int | None = None,
) -> tuple[OverlaySeries, ...]:
    """Compute standalone chart indicators (mix & match independently of any strategy)."""
    if frame.empty or not names:
        return ()
    bars = _Bars.of(frame, tail)
    return _dedupe(
        series
        for raw in names
        if (build := _INDICATORS.get(raw.strip().lower())) is not None
        for series in build(bars)
    )
