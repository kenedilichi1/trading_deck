"""Strategy-aware chart overlays computed from the same indicators the engine uses.

Pure domain module: no I/O, no lookahead. Each overlay series matches the input bar frame's
timestamps and omits NaN warm-up bars so charts render cleanly.
"""

from typing import Literal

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
from desk.strategies.domain.spec import StrategySpec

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


def _to_series(
    *,
    series_id: str,
    label: str,
    color: str,
    times: list[str],
    values: FloatArray,
    start_idx: int,
    line_style: OverlayLineStyle = "solid",
    line_width: Literal[1, 2, 3, 4] = 2,
) -> OverlaySeries:
    points = tuple(
        OverlayPoint(time=times[i], value=round(float(values[i]), 6))
        for i in range(start_idx, len(values))
        if np.isfinite(values[i])
    )
    return OverlaySeries(
        id=series_id,
        label=label,
        color=color,
        line_style=line_style,
        line_width=line_width,
        points=points,
    )


def _ma_type(raw: object) -> MaType:
    return "ema" if str(raw).lower() == "ema" else "sma"


def _range_breakout_overlays(
    frame: pd.DataFrame,
    times: list[str],
    start_idx: int,
    params: dict[str, object],
) -> list[OverlaySeries]:
    start_str = str(params.get("range_start", "00:00"))
    end_str = str(params.get("range_end", "07:00"))
    buffer_pips = float(params.get("buffer_pips", 0))  # type: ignore[arg-type]
    buf = buffer_pips * 0.0001

    idx = pd.DatetimeIndex(frame.index)
    idx = idx.tz_localize("UTC") if idx.tz is None else idx.tz_convert("UTC")
    hhmm = idx.strftime("%H:%M")
    dates = idx.date

    high = frame["bid_high"].to_numpy(np.float64)
    low = frame["bid_low"].to_numpy(np.float64)
    n = len(frame)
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
        t = hhmm[i]
        if start_str <= t < end_str:
            day_hi = high[i] if np.isnan(day_hi) else max(day_hi, high[i])
            day_lo = low[i] if np.isnan(day_lo) else min(day_lo, low[i])
        if np.isfinite(day_hi):
            hi_line[i] = day_hi + buf
        if np.isfinite(day_lo):
            lo_line[i] = day_lo - buf

    label_suffix = f" ({start_str}-{end_str}" + (f" +{buffer_pips:g}p)" if buffer_pips else ")")
    return [
        _to_series(
            series_id="range_high",
            label=f"Range high{label_suffix}",
            color="#2563eb",
            times=times,
            values=hi_line,
            start_idx=start_idx,
            line_style="dashed",
            line_width=1,
        ),
        _to_series(
            series_id="range_low",
            label=f"Range low{label_suffix}",
            color="#dc2626",
            times=times,
            values=lo_line,
            start_idx=start_idx,
            line_style="dashed",
            line_width=1,
        ),
    ]


def build_strategy_overlays(
    spec: StrategySpec,
    frame: pd.DataFrame,
    *,
    tail: int | None = None,
) -> tuple[OverlaySeries, ...]:
    """Compute chart overlay series for a StrategySpec over a bar frame.

    Computes indicators across the full `frame` (so long warm-ups like SMA 200 are seeded),
    then emits points only for the last `tail` bars when `tail` is provided.
    """
    if frame.empty:
        return ()

    close = frame["bid_close"].to_numpy(np.float64)
    high = frame["bid_high"].to_numpy(np.float64)
    low = frame["bid_low"].to_numpy(np.float64)
    times = [_iso_utc(pd.Timestamp(ts)) for ts in frame.index]
    start_idx = max(0, len(frame) - tail) if tail is not None else 0

    overlays: list[OverlaySeries] = []
    seen_ids: set[str] = set()

    def add(series: OverlaySeries) -> None:
        if series.id not in seen_ids and series.points:
            seen_ids.add(series.id)
            overlays.append(series)

    # Entry block overlays
    entry = spec.entry
    ep = dict(entry.params)
    if entry.block == "ma_cross":
        fast = int(ep["fast"])
        slow = int(ep["slow"])
        mt = _ma_type(ep.get("ma_type", "ema"))
        add(
            _to_series(
                series_id=f"{mt}_{fast}",
                label=f"{mt.upper()} {fast}",
                color="#2563eb",
                times=times,
                values=moving_average(close, fast, mt),
                start_idx=start_idx,
            )
        )
        add(
            _to_series(
                series_id=f"{mt}_{slow}",
                label=f"{mt.upper()} {slow}",
                color="#d97706",
                times=times,
                values=moving_average(close, slow, mt),
                start_idx=start_idx,
            )
        )
    elif entry.block == "trend_direction":
        period = int(ep["period"])
        mt = _ma_type(ep.get("ma_type", "sma"))
        add(
            _to_series(
                series_id=f"{mt}_{period}",
                label=f"{mt.upper()} {period}",
                color="#7c3aed",
                times=times,
                values=moving_average(close, period, mt),
                start_idx=start_idx,
            )
        )
    elif entry.block == "band_reversion":
        period = int(ep["period"])
        num_std = float(ep["std"])
        bands = bollinger_bands(close, period, num_std)
        add(
            _to_series(
                series_id=f"bb_upper_{period}",
                label=f"BB Upper ({period}, {num_std:g})",
                color="#2563eb",
                times=times,
                values=bands.upper,
                start_idx=start_idx,
                line_width=1,
            )
        )
        add(
            _to_series(
                series_id=f"bb_mid_{period}",
                label=f"BB Mid ({period})",
                color="#64748b",
                times=times,
                values=bands.middle,
                start_idx=start_idx,
                line_style="dashed",
                line_width=1,
            )
        )
        add(
            _to_series(
                series_id=f"bb_lower_{period}",
                label=f"BB Lower ({period}, {num_std:g})",
                color="#2563eb",
                times=times,
                values=bands.lower,
                start_idx=start_idx,
                line_width=1,
            )
        )
    elif entry.block in ("channel_breakout", "turtle_soup"):
        lookback = int(ep["lookback"])
        add(
            _to_series(
                series_id=f"donchian_hi_{lookback}",
                label=f"Donchian High ({lookback})",
                color="#16a34a",
                times=times,
                values=donchian_high(high, lookback),
                start_idx=start_idx,
                line_width=1,
            )
        )
        add(
            _to_series(
                series_id=f"donchian_lo_{lookback}",
                label=f"Donchian Low ({lookback})",
                color="#dc2626",
                times=times,
                values=donchian_low(low, lookback),
                start_idx=start_idx,
                line_width=1,
            )
        )
    elif entry.block in ("range_breakout", "range_sweep"):
        for s in _range_breakout_overlays(frame, times, start_idx, ep):
            add(s)

    # Filter overlays
    for flt in spec.filters:
        fp = dict(flt.params)
        if flt.block == "trend_filter" and str(fp.get("timeframe", "same")) == "same":
            period = int(fp["period"])
            mt = _ma_type(fp.get("ma_type", "sma"))
            add(
                _to_series(
                    series_id=f"{mt}_{period}",
                    label=f"Trend {mt.upper()} {period}",
                    color="#7c3aed",
                    times=times,
                    values=moving_average(close, period, mt),
                    start_idx=start_idx,
                    line_style="dashed",
                    line_width=1,
                )
            )

    # Exit overlays
    for exit_blk in spec.exits:
        xp = dict(exit_blk.params)
        if exit_blk.block == "channel_trailing":
            lookback = int(xp["lookback"])
            add(
                _to_series(
                    series_id=f"exit_ch_hi_{lookback}",
                    label=f"Exit High ({lookback})",
                    color="#94a3b8",
                    times=times,
                    values=donchian_high(high, lookback),
                    start_idx=start_idx,
                    line_style="dashed",
                    line_width=1,
                )
            )
            add(
                _to_series(
                    series_id=f"exit_ch_lo_{lookback}",
                    label=f"Exit Low ({lookback})",
                    color="#94a3b8",
                    times=times,
                    values=donchian_low(low, lookback),
                    start_idx=start_idx,
                    line_style="dashed",
                    line_width=1,
                )
            )
        elif exit_blk.block == "band_mid_target":
            period = int(xp["period"])
            add(
                _to_series(
                    series_id=f"bb_mid_{period}",
                    label=f"Mid Target ({period})",
                    color="#64748b",
                    times=times,
                    values=sma(close, period),
                    start_idx=start_idx,
                    line_style="dashed",
                    line_width=1,
                )
            )

    return tuple(overlays)


INDICATOR_IDS: tuple[str, ...] = (
    "ema_20",
    "ema_50",
    "ema_200",
    "sma_200",
    "bollinger",
    "donchian_20",
)


def build_indicator_overlays(
    names: tuple[str, ...] | list[str],
    frame: pd.DataFrame,
    *,
    tail: int | None = None,
) -> tuple[OverlaySeries, ...]:
    """Compute standalone chart indicators (mix & match independently of any strategy)."""
    if frame.empty or not names:
        return ()

    close = frame["bid_close"].to_numpy(np.float64)
    high = frame["bid_high"].to_numpy(np.float64)
    low = frame["bid_low"].to_numpy(np.float64)
    times = [_iso_utc(pd.Timestamp(ts)) for ts in frame.index]
    start_idx = max(0, len(frame) - tail) if tail is not None else 0

    overlays: list[OverlaySeries] = []
    seen: set[str] = set()

    def add(series: OverlaySeries) -> None:
        if series.id not in seen and series.points:
            seen.add(series.id)
            overlays.append(series)

    for raw in names:
        name = raw.strip().lower()
        if name == "ema_20":
            add(
                _to_series(
                    series_id="ind_ema_20",
                    label="EMA 20",
                    color="#2563eb",
                    times=times,
                    values=moving_average(close, 20, "ema"),
                    start_idx=start_idx,
                )
            )
        elif name == "ema_50":
            add(
                _to_series(
                    series_id="ind_ema_50",
                    label="EMA 50",
                    color="#d97706",
                    times=times,
                    values=moving_average(close, 50, "ema"),
                    start_idx=start_idx,
                )
            )
        elif name == "ema_200":
            add(
                _to_series(
                    series_id="ind_ema_200",
                    label="EMA 200",
                    color="#7c3aed",
                    times=times,
                    values=moving_average(close, 200, "ema"),
                    start_idx=start_idx,
                )
            )
        elif name == "sma_200":
            add(
                _to_series(
                    series_id="ind_sma_200",
                    label="SMA 200",
                    color="#64748b",
                    times=times,
                    values=moving_average(close, 200, "sma"),
                    start_idx=start_idx,
                    line_style="dashed",
                )
            )
        elif name == "bollinger":
            bands = bollinger_bands(close, 20, 2.0)
            add(
                _to_series(
                    series_id="ind_bb_upper",
                    label="BB Upper (20, 2)",
                    color="#0284c7",
                    times=times,
                    values=bands.upper,
                    start_idx=start_idx,
                    line_width=1,
                )
            )
            add(
                _to_series(
                    series_id="ind_bb_mid",
                    label="BB Mid (20)",
                    color="#64748b",
                    times=times,
                    values=bands.middle,
                    start_idx=start_idx,
                    line_style="dashed",
                    line_width=1,
                )
            )
            add(
                _to_series(
                    series_id="ind_bb_lower",
                    label="BB Lower (20, 2)",
                    color="#0284c7",
                    times=times,
                    values=bands.lower,
                    start_idx=start_idx,
                    line_width=1,
                )
            )
        elif name == "donchian_20":
            add(
                _to_series(
                    series_id="ind_donchian_hi_20",
                    label="Donchian High (20)",
                    color="#16a34a",
                    times=times,
                    values=donchian_high(high, 20),
                    start_idx=start_idx,
                    line_width=1,
                )
            )
            add(
                _to_series(
                    series_id="ind_donchian_lo_20",
                    label="Donchian Low (20)",
                    color="#dc2626",
                    times=times,
                    values=donchian_low(low, 20),
                    start_idx=start_idx,
                    line_width=1,
                )
            )

    return tuple(overlays)
