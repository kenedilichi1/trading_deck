"""Every overlay the chart can draw, pinned to the exact series the code produced before the
dispatch refactor: ids, labels, colours, line styles and the numbers on the line."""

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest

from desk.entrypoints.api.chart_overlays import (
    OverlaySeries,
    build_indicator_overlays,
    build_strategy_overlays,
)
from desk.strategies.domain.spec import StrategySpec
from desk.strategies.infrastructure.spec_file import load_spec_file

GOLDEN = Path(__file__).with_name("chart_overlays_golden.json")
BASELINES = Path(__file__).resolve().parents[3] / "strategies" / "baselines"


def _frame(n: int, freq: str) -> pd.DataFrame:
    idx = pd.date_range("2026-01-01", periods=n, freq=freq, tz="UTC")
    base = 1.10 + np.cumsum(np.sin(np.linspace(0, 12, n)) * 0.0005)
    return pd.DataFrame(
        {
            "bid_open": base,
            "bid_high": base + 0.0008,
            "bid_low": base - 0.0008,
            "bid_close": base + 0.0002,
            "volume": np.full(n, 100),
        },
        index=idx,
    )


H1 = _frame(300, "h")
M15 = _frame(300, "15min")


def _spec(entry: str, ep: dict[str, Any], filters: Any = (), exits: Any = None) -> StrategySpec:
    raw = dict(load_spec_file(BASELINES / "ema_crossover.yaml"))  # type: ignore[call-overload]
    raw["entry"] = {"block": entry, "params": ep}
    raw["filters"] = [{"block": b, "params": p} for b, p in filters]
    raw["exits"] = [{"block": b, "params": p} for b, p in (exits or [("fixed_rr", {})])]
    return StrategySpec.model_validate(raw)


def _digest(series: tuple[OverlaySeries, ...]) -> list[dict[str, Any]]:
    return [
        {
            "id": s.id,
            "label": s.label,
            "color": s.color,
            "line_style": s.line_style,
            "line_width": s.line_width,
            "n": len(s.points),
            "first": s.points[0].model_dump() if s.points else None,
            "last": s.points[-1].model_dump() if s.points else None,
            "sum": round(sum(p.value for p in s.points), 6),
        }
        for s in series
    ]


_SMA50 = ("trend_filter", {"period": 50, "ma_type": "sma"})
STRATEGY_CASES: dict[str, tuple[StrategySpec, pd.DataFrame, int | None]] = {
    "ma_cross_ema": (_spec("ma_cross", {"fast": 10, "slow": 30}), H1, None),
    "ma_cross_sma_tail": (_spec("ma_cross", {"fast": 5, "slow": 20, "ma_type": "sma"}), H1, 60),
    "trend_direction_default": (_spec("trend_direction", {"period": 50}), H1, None),
    "trend_direction_ema": (_spec("trend_direction", {"period": 50, "ma_type": "ema"}), H1, 80),
    "band_reversion": (_spec("band_reversion", {"period": 20, "std": 2.0}), H1, None),
    "band_reversion_wide": (_spec("band_reversion", {"period": 30, "std": 2.5}), H1, 90),
    "channel_breakout": (_spec("channel_breakout", {"lookback": 20}), H1, None),
    "turtle_soup": (_spec("turtle_soup", {"lookback": 15}), H1, 70),
    "range_breakout_buffer": (
        _spec("range_breakout", {"range_start": "00:00", "range_end": "03:00", "buffer_pips": 2}),
        M15,
        None,
    ),
    "range_sweep_defaults": (_spec("range_sweep", {}), M15, 120),
    "unknown_entry": (_spec("not_a_block", {}), H1, None),
    "filter_same_timeframe": (_spec("ma_cross", {"fast": 10, "slow": 30}, [_SMA50]), H1, None),
    "filter_other_timeframe": (
        _spec(
            "ma_cross",
            {"fast": 10, "slow": 30},
            [("trend_filter", {"period": 50, "timeframe": "H4"})],
        ),
        H1,
        None,
    ),
    "filter_dedupes_against_entry": (
        _spec("trend_direction", {"period": 50, "ma_type": "sma"}, [_SMA50]),
        H1,
        None,
    ),
    "exit_channel_trailing": (
        _spec("ma_cross", {"fast": 10, "slow": 30}, exits=[("channel_trailing", {"lookback": 10})]),
        H1,
        None,
    ),
    "exit_mid_target_dedupes_against_entry": (
        _spec(
            "band_reversion",
            {"period": 20, "std": 2.0},
            exits=[("band_mid_target", {"period": 20})],
        ),
        H1,
        None,
    ),
    "exit_mid_target_alone": (
        _spec("ma_cross", {"fast": 10, "slow": 30}, exits=[("band_mid_target", {"period": 25})]),
        H1,
        50,
    ),
    "short_frame_warmup": (_spec("trend_direction", {"period": 200}), _frame(120, "h"), None),
}

INDICATOR_CASES: dict[str, tuple[list[str], int | None]] = {
    "ema_20": (["ema_20"], None),
    "ema_50": (["ema_50"], None),
    "ema_200": (["ema_200"], None),
    "sma_200_tail": (["sma_200"], 80),
    "bollinger": (["bollinger"], None),
    "donchian_20": (["donchian_20"], 60),
    "all_in_order": (["donchian_20", "bollinger", "sma_200", "ema_200", "ema_50", "ema_20"], None),
    "messy_names": ([" EMA_20 ", "Bollinger", "nonsense", "ema_20"], None),
    "empty_names": ([], None),
}


def _results() -> dict[str, list[dict[str, Any]]]:
    out = {
        f"strategy:{name}": _digest(build_strategy_overlays(spec, frame, tail=tail))
        for name, (spec, frame, tail) in STRATEGY_CASES.items()
    }
    out |= {
        f"indicators:{name}": _digest(build_indicator_overlays(names, H1, tail=tail))
        for name, (names, tail) in INDICATOR_CASES.items()
    }
    return out


def test_the_golden_file_covers_every_case() -> None:
    golden = json.loads(GOLDEN.read_text())
    assert sorted(golden) == sorted(_results())


@pytest.mark.parametrize("case", sorted(_results()))
def test_overlays_match_the_recorded_series(case: str) -> None:
    assert _results()[case] == json.loads(GOLDEN.read_text())[case]
